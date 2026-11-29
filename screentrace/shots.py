from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

from PIL import Image, ImageGrab

from . import ocr
from .collector import get_foreground
from .util import day_str, shift_day, today_str, normalize_app

log = logging.getLogger("shots")

SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff]+")
MAX_SHOTS_PER_DAY = 600

_user32 = ctypes.windll.user32 if os.name == "nt" else None
_dwmapi = ctypes.windll.dwmapi if os.name == "nt" else None


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """取窗口可见外框（优先 DWM 扩展边框，避免把不可见阴影截进来）。"""
    if os.name != "nt" or not hwnd:
        return None
    rect = wt.RECT()
    try:
        if _dwmapi and _dwmapi.DwmGetWindowAttribute(
                wt.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    try:
        if _user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect)):
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def _monitor_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if os.name != "nt" or not hwnd:
        return None
    try:
        monitor = _user32.MonitorFromWindow(wt.HWND(hwnd), 2)  # NEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if monitor and _user32.GetMonitorInfoW(wt.HMONITOR(monitor), ctypes.byref(info)):
            r = info.rcMonitor
            if r.right > r.left and r.bottom > r.top:
                return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


class ShotService(threading.Thread):
    def __init__(self, app):
        super().__init__(name="shots", daemon=True)
        self.app = app
        self.cfg = app.cfg
        self.db = app.db
        self.rules = app.rules
        self.collector = app.collector
        self.stop_event = threading.Event()
        self.last_capture = 0.0
        self.last_path = ""
        self.last_error = ""
        self._cleanup_at = 0.0
        self.count_today = 0

    def stop(self):
        self.stop_event.set()

    # ---------------- loop ----------------
    def run(self):
        log.info("截图分析服务启动")
        try:
            log.info("OCR 预热：%s", ocr.warmup(15))
        except Exception:
            log.exception("OCR 预热失败")
        while not self.stop_event.is_set():
            try:
                now = time.time()
                if now - self._cleanup_at > 3600:
                    self._cleanup_at = now
                    self.cleanup()
                if self._due(now):
                    self.capture_once()
            except Exception:
                log.exception("截图循环异常")
            self.stop_event.wait(5)

    def _ocr_probe(self):
        try:
            sample = self.app.cfg.shots_dir / "_ocr_probe.txt"
            result = ocr.status()
            if not result.get("checked"):
                log.info("OCR 状态：%s", result)
        except Exception:
            pass

    def _due(self, now):
        if not self.cfg.get("screenshots_enabled") or self.cfg.get("paused"):
            return False
        if self.app.demo_active():
            return False
        interval = max(30.0, float(self.cfg.get("screenshot_interval") or 300))
        if now - self.last_capture < interval:
            return False
        snap = self.collector.snapshot()
        if snap.get("idle") or snap.get("idle_secs", 0) > 60:
            return False
        if not snap.get("current"):
            return False
        return True

    def _context(self):
        snap = self.collector.snapshot()
        cur = snap.get("current")
        if cur:
            return cur["app"], cur.get("title") or ""
        fg = get_foreground()
        if fg:
            return fg["app"], fg["title"]
        return None, ""

    def _excluded(self, app_name, title):
        if (app_name or "").lower() == "explorer.exe":
            desk = (title or "").strip().lower()
            if not desk or desk in ("program manager", "desktop", "桌面"):
                return "桌面"
        haystack = f"{app_name} {title}".lower()
        if "时迹" in haystack or "screentrace" in haystack:
            return "时迹自身"
        for keyword in self.cfg.get("exclude_keywords") or []:
            if keyword and str(keyword).lower() in haystack:
                return str(keyword)
        return None

    def _grab_area(self, fg: dict | None) -> tuple[int, int, int, int] | None:
        scope = str(self.cfg.get("shot_scope") or "active_screen")
        if scope == "all_screens":
            return None
        hwnd = int((fg or {}).get("hwnd") or 0)
        rect = _window_rect(hwnd) if scope == "active_window" else _monitor_rect(hwnd)
        if rect and rect[2] - rect[0] > 40 and rect[3] - rect[1] > 40:
            return rect
        return None

    def _count_today(self) -> int:
        row = self.db.q1("SELECT COUNT(*) AS c FROM shots WHERE day = ?", (today_str(),))
        return int(row["c"] if row else 0)

    # ---------------- capture ----------------
    def capture_once(self, force: bool = False) -> dict | None:
        if self.app.demo_active():
            return None
        if not force:
            if not self.cfg.get("screenshots_enabled") or self.cfg.get("paused"):
                return None
        fg = get_foreground()
        if fg and int(fg.get("pid") or 0) == os.getpid() and not force:
            log.info("跳过截图：当前窗口就是时迹自身")
            return None
        app_name, title = self._context()
        if not app_name:
            return None
        app_name = normalize_app(app_name)
        hit = self._excluded(app_name, title)
        if hit == "时迹自身" and force:
            hit = None
        if hit:
            log.info("跳过敏感窗口（命中关键词 %s）", hit)
            return None
        if self._count_today() >= MAX_SHOTS_PER_DAY:
            log.warning("今日截图数量已达上限，暂停截图")
            return None

        now = time.time()
        day = day_str(now)
        folder = Path(self.cfg.shots_dir) / day
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%H%M%S", time.localtime(now))
        safe = SAFE_RE.sub("_", app_name)[:24] or "app"
        filename = f"{stamp}_{safe}.jpg"
        path = folder / filename
        thumb_path = folder / f"t_{stamp}_{safe}.jpg"

        scope = str(self.cfg.get("shot_scope") or "active_screen")
        bbox = self._grab_area(fg)
        try:
            image = ImageGrab.grab(bbox=bbox, all_screens=(bbox is None and scope == "all_screens"))
        except Exception as exc:
            self.last_error = repr(exc)
            log.warning("截图失败：%r", exc)
            return None
        if image.mode != "RGB":
            image = image.convert("RGB")
        max_width = int(self.cfg.get("screenshot_max_width") or 1280)
        if image.width > max_width:
            ratio = max_width / image.width
            image = image.resize((max_width, max(1, int(image.height * ratio))), Image.LANCZOS)
        quality = int(self.cfg.get("screenshot_jpeg_quality") or 72)
        try:
            image.save(path, "JPEG", quality=quality, optimize=True)
            thumb = image.copy()
            thumb.thumbnail((420, 420), Image.LANCZOS)
            thumb.save(thumb_path, "JPEG", quality=60, optimize=True)
        except Exception as exc:
            self.last_error = repr(exc)
            log.warning("截图保存失败：%r", exc)
            return None

        row_id = self.db.ex(
            "INSERT INTO shots(ts, day, app, title, category, path, thumb, ocr_text, keywords, w, h) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (now, day, app_name, title[:400], "其他", str(path), str(thumb_path), "", "[]",
             image.width, image.height),
        )
        self.last_capture = now
        self.last_path = str(path)

        ocr_text = ""
        try:
            ocr_text = ocr.extract_text(str(path))
        except Exception as exc:
            log.warning("截图 OCR 失败：%r", exc)
        keywords = ocr.keywords_for(title, ocr_text)
        category = self.rules.categorize(app_name, title, extra=ocr_text[:800])
        try:
            self.db.ex(
                "UPDATE shots SET ocr_text = ?, keywords = ?, category = ? WHERE id = ?",
                (ocr_text[:6000], json.dumps(keywords, ensure_ascii=False), category, row_id),
            )
        except Exception:
            log.exception("截图结果回写失败")

        log.info("截图 %s | %s | %s | OCR %d 字 | 关键词 %s",
                 category, app_name, time.strftime("%H:%M:%S"), len(ocr_text), "/".join(keywords[:6]))
        shot = {
            "id": row_id, "ts": now, "app": app_name, "title": title,
            "category": category, "keywords": keywords, "ocr_text": ocr_text,
            "path": str(path),
        }
        try:
            self.app.plugins.on_shot(shot)
        except Exception:
            log.exception("截图插件回调失败")
        return shot

    # ---------------- cleanup ----------------
    def cleanup(self):
        retention = max(1, int(self.cfg.get("screenshot_retention_days") or 7))
        cutoff = shift_day(today_str(), -retention)
        base = Path(self.cfg.shots_dir)
        removed_dirs = 0
        try:
            for child in base.iterdir():
                if child.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", child.name) and child.name < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
                    removed_dirs += 1
        except Exception:
            log.exception("清理截图目录失败")
        deleted = 0
        try:
            before = self.db.q1("SELECT COUNT(*) AS c FROM shots WHERE day < ?", (cutoff,))
            self.db.ex("DELETE FROM shots WHERE day < ?", (cutoff,))
            deleted = int(before["c"] if before else 0)
        except Exception:
            log.exception("清理截图记录失败")
        try:
            ocr_days = max(1, int(self.cfg.get("ocr_retention_days") or 7))
            ocr_cutoff = time.time() - ocr_days * 86400
            self.db.ex("UPDATE shots SET ocr_text = '' WHERE ts < ? AND ocr_text <> ''", (ocr_cutoff,))
            title_days = max(1, int(self.cfg.get("title_retention_days") or 30))
            title_cutoff = time.time() - title_days * 86400
            self.db.ex("UPDATE shots SET title = '' WHERE ts < ? AND title <> ''", (title_cutoff,))
            self.db.ex("UPDATE sessions SET title = '' WHERE start_ts < ? AND title <> ''", (title_cutoff,))
        except Exception:
            log.debug("隐私字段保留清理失败", exc_info=True)
        if removed_dirs or deleted:
            log.info("清理过期截图：%d 个目录 / %d 条记录（保留 %d 天）", removed_dirs, deleted, retention)

    def status(self):
        return {
            "enabled": bool(self.cfg.get("screenshots_enabled")),
            "interval": int(self.cfg.get("screenshot_interval") or 300),
            "retention_days": int(self.cfg.get("screenshot_retention_days") or 7),
            "scope": str(self.cfg.get("shot_scope") or "active_screen"),
            "ocr_retention_days": int(self.cfg.get("ocr_retention_days") or 7),
            "title_retention_days": int(self.cfg.get("title_retention_days") or 30),
            "last_capture": self.last_capture,
            "last_error": self.last_error,
            "count_today": self._count_today(),
            "ocr": ocr.status(),
        }