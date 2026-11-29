from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
import time
from ctypes import wintypes as wt

import psutil

from .util import day_str, fmt_hm, day_end_ts, normalize_app

log = logging.getLogger("collector")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
kernel32.GetTickCount.argtypes = []
kernel32.GetTickCount.restype = wt.DWORD
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]

MEDIA_RE = re.compile(
    r"(bilibili|哔哩|youtube|netflix|iqiyi|爱奇艺|腾讯视频|优酷|抖音|douyin|twitch|vlc|potplayer|mpc-hc|正在播放|视频)",
    re.I,
)
IDLE_APPS = {"lockapp.exe", "logonui.exe", "shellexperiencehost.exe"}


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def get_idle_seconds() -> float:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now = kernel32.GetTickCount() & 0xFFFFFFFF
    return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0


def _proc_name(pid: int) -> str:
    try:
        return psutil.Process(pid).name() or f"pid-{pid}"
    except Exception:
        pass
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if handle:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value)
                if name:
                    return name
        finally:
            kernel32.CloseHandle(handle)
    return f"pid-{pid}"


def get_foreground():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    length = user32.GetWindowTextLengthW(hwnd)
    title = ""
    if length > 0:
        buf = ctypes.create_unicode_buffer(min(length + 2, 514))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = (buf.value or "").strip()[:500]
    app = _proc_name(pid.value)
    return {"hwnd": int(hwnd), "pid": int(pid.value), "app": app, "title": title}


class Collector(threading.Thread):
    """每秒采样前台窗口，聚合成连续会话写入 SQLite。"""

    def __init__(self, cfg, rules, db):
        super().__init__(name="collector", daemon=True)
        self.cfg = cfg
        self.rules = rules
        self.db = db
        self.stop_event = threading.Event()
        self._lock = threading.RLock()
        self.current = None
        self.idle = False
        self.idle_secs = 0.0
        self.last_tick = time.time()
        self.last_error = ""
        self.on_session_closed = None
        self._last_flush = 0.0

    # ---------- public ----------
    def snapshot(self):
        now = time.time()
        with self._lock:
            cur = None
            if self.current:
                cur = {
                    "app": self.current["app"],
                    "title": self.current["title"],
                    "category": self.current["category"],
                    "start_ts": self.current["start_ts"],
                    "secs": max(0.0, now - self.current["start_ts"]),
                }
            return {
                "paused": bool(self.cfg.get("paused")),
                "idle": self.idle,
                "idle_secs": round(self.idle_secs, 1),
                "current": cur,
                "last_tick": self.last_tick,
                "last_error": self.last_error,
            }

    def stop(self):
        self.stop_event.set()

    def stop_current(self, reason="manual"):
        self._close_current(time.time(), reason)

    # ---------- loop ----------
    def run(self):
        log.info("采集器启动")
        while not self.stop_event.is_set():
            try:
                self._tick()
            except Exception as exc:  # 采集失败不应杀死线程
                self.last_error = repr(exc)
                log.exception("采集 tick 失败")
            interval = float(self.cfg.get("sample_interval") or 1.0)
            time.sleep(max(0.3, interval))
        self._close_current(time.time(), "shutdown")
        log.info("采集器停止")

    def _tick(self):
        now = time.time()
        self.last_tick = now
        if self.cfg.get("paused"):
            self._close_current(now, "paused")
            self.idle = False
            self.idle_secs = 0.0
            return
        guard = getattr(self, "demo_guard", None)
        if guard and guard():
            # 演示数据展示期间不记录真实窗口，避免两种数据混在一起
            self._close_current(now, "demo")
            self.idle = False
            self.idle_secs = 0.0
            return

        fg = get_foreground()
        self.idle_secs = get_idle_seconds()
        idle_limit = float(self.cfg.get("idle_seconds") or 120)
        is_idle = self.idle_secs >= idle_limit or fg is None or fg["app"].lower() in IDLE_APPS

        with self._lock:
            media = bool(self.current and MEDIA_RE.search(self.current["title"] or ""))

        if is_idle and not media:
            self._close_current(now, "idle")
            self.idle = True
            return

        self.idle = False
        if not fg or not fg["title"]:
            self._close_current(now, "empty")
            return

        with self._lock:
            cur = self.current
            same = bool(cur and cur["app"].lower() == fg["app"].lower()
                        and cur["title"] == fg["title"] and cur["day"] == day_str(now))
        if not same:
            self._close_current(now, "switch")
            self._start_session(fg, now)
        else:
            self._flush(now)

    def _start_session(self, fg, now):
        category = self.rules.categorize(fg["app"], fg["title"])
        day = day_str(now)
        app_name = normalize_app(fg["app"])
        row_id = self.db.ex(
            "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, closed) VALUES (?,?,?,?,?,?,?,0)",
            (day, app_name, fg["title"], category, now, now, 0),
        )
        with self._lock:
            self.current = {
                "id": row_id,
                "day": day,
                "app": app_name,
                "title": fg["title"],
                "category": category,
                "start_ts": now,
            }
        self._last_flush = now

    def _flush(self, now):
        with self._lock:
            cur = self.current
        if not cur:
            return
        if now - self._last_flush < 10:
            return
        self._last_flush = now
        secs = max(0.0, min(now, day_end_ts(cur["day"])) - cur["start_ts"])
        self.db.ex(
            "UPDATE sessions SET end_ts=?, secs=? WHERE id=?",
            (min(now, day_end_ts(cur["day"])), secs, cur["id"]),
        )

    def _close_current(self, now, reason=""):
        with self._lock:
            cur = self.current
            self.current = None
        if not cur:
            return
        end = min(now, day_end_ts(cur["day"]))
        secs = max(0.0, end - cur["start_ts"])
        self.db.ex(
            "UPDATE sessions SET end_ts=?, secs=?, closed=1 WHERE id=?",
            (end, secs, cur["id"]),
        )
        if secs >= 1 and self.on_session_closed:
            try:
                self.on_session_closed({
                    "id": cur["id"], "app": cur["app"], "title": cur["title"],
                    "category": cur["category"], "start_ts": cur["start_ts"],
                    "end_ts": end, "secs": secs,
                })
            except Exception:
                log.exception("on_session_closed 回调失败")
        if secs >= 30:
            log.debug("会话结束 %s %s %.0fs (%s)", cur["app"], fmt_hm(cur["start_ts"]), secs, reason)