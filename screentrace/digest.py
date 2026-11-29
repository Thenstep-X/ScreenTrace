from __future__ import annotations

import json
import logging
import threading
import time

from . import insights
from .util import day_start_ts, fmt_hm, fmt_short, shift_day, today_str

log = logging.getLogger("digest")

TRIGGER_LABELS = {
    "manual": "手动生成",
    "clock": "每日定时",
    "idle": "长空闲",
    "shutdown": "关机前",
    "suspend": "睡眠前",
    "catchup": "清晨补推",
}


class DigestManager(threading.Thread):
    def __init__(self, app):
        super().__init__(name="digest", daemon=True)
        self.app = app
        self.cfg = app.cfg
        self.db = app.db
        self.metrics = app.metrics
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self.last_generated = None

    def stop(self):
        self.stop_event.set()

    # ---------------- 生成 ----------------
    def generate(self, day: str | None = None, trigger: str = "manual",
                 allow_llm: bool = True, notify: bool = False) -> dict:
        day = day or today_str()
        with self._lock:
            stats = self.metrics.compute_day(day)
            if not stats["has_data"]:
                return {"ok": False, "reason": "这一天的数据还太少（不足 1 分钟），先让它记录一会儿吧。", "day": day}
            one_liner = insights.one_liner(stats)
            summary = insights.build_summary(stats)
            suggestions = insights.build_suggestions(stats)
            engine = "local"
            if allow_llm:
                refined = insights.llm_refine(self.cfg, stats, summary, suggestions)
                if refined:
                    one_liner = refined.get("one_liner") or one_liner
                    summary = refined.get("summary") or summary
                    suggestions = refined.get("suggestions") or suggestions
                    engine = "llm"

            try:
                sections = self.app.plugins.digest_sections(stats)
            except Exception:
                sections = []
            if sections:
                summary += "\n\n插件观察\n" + "\n".join(f"· {s}" for s in sections)

            plugin_stats = {
                "date": day,
                "active_sec": stats["active_sec"],
                "score": stats["score"],
                "grade": stats["grade"],
                "deep_minutes": stats["deep_minutes"],
                "longest_block_min": stats["longest_block_min"],
                "switches": stats["switches"],
                "switch_tax_min": stats["switch_tax_min"],
                "late_minutes": stats["late_minutes"],
                "session_count": stats["session_count"],
                "avg_session_min": stats["avg_session_min"],
                "cats": stats["cats"],
                "apps": [{"label": a["label"], "secs": a["secs"], "category": a["category"]}
                         for a in stats["apps"][:6]],
                "shots": {"count": stats["shots"]["count"], "keywords": stats["shots"]["keywords"]},
                "budgets": stats["budgets"],
                "demo": stats["demo"],
            }
            self.db.ex(
                "INSERT INTO digests(day, ts, trigger, one_liner, summary, suggestions, stats, is_demo) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET "
                "ts=excluded.ts, trigger=excluded.trigger, one_liner=excluded.one_liner, "
                "summary=excluded.summary, suggestions=excluded.suggestions, "
                "stats=excluded.stats, is_demo=excluded.is_demo",
                (day, time.time(), trigger, one_liner, summary,
                 json.dumps(suggestions, ensure_ascii=False),
                 json.dumps(plugin_stats, ensure_ascii=False), 1 if stats["demo"] else 0),
            )
            self.metrics.invalidate(day)
            self.db.event("digest", f"{day} {trigger} {engine}")
            payload = self.metrics.digest_payload(day)
            self.last_generated = (day, time.time(), trigger)

        if notify:
            title = "时迹 · 今日思考" if day == today_str() else f"时迹 · {day} 复盘"
            self.app.notifier.toast(title, one_liner + " · 打开面板看完整复盘")
        log.info("生成复盘 %s trigger=%s engine=%s", day, trigger, engine)
        return {"ok": True, "day": day, "trigger": trigger, "engine": engine, "digest": payload}

    def ensure(self, day: str | None = None, trigger: str = "clock",
               allow_llm: bool = True, notify: bool = True) -> dict | None:
        day = day or today_str()
        if self.db.q1("SELECT 1 FROM digests WHERE day = ?", (day,)):
            return None
        return self.generate(day, trigger=trigger, allow_llm=allow_llm, notify=notify)

    # ---------------- 调度 ----------------
    def run(self):
        log.info("复盘调度器启动")
        while not self.stop_event.is_set():
            try:
                self._check()
            except Exception:
                log.exception("复盘调度失败")
            self.stop_event.wait(30)

    def _check(self):
        if getattr(self.app, "demo_active", lambda: False)():
            # 演示数据不参与定时/空闲/补推，避免假数据产生真通知
            return
        now = time.time()
        lt = time.localtime(now)
        today = today_str()
        hh, mm = self._digest_time()
        after_target = (lt.tm_hour, lt.tm_min) >= (hh, mm)
        exists_today = self.db.q1("SELECT 1 FROM digests WHERE day = ?", (today,))
        paused = bool(self.cfg.get("paused"))

        if after_target and not exists_today and not paused:
            stats = self.metrics.live_summary()
            if stats.get("active_sec", 0) >= 60:
                self.generate(today, trigger="clock", notify=True)

        if (self.cfg.get("digest_on_long_idle") and not paused and not exists_today
                and lt.tm_hour >= 20):
            idle = 0.0
            try:
                idle = self.app.collector.idle_secs
            except Exception:
                pass
            threshold = float(self.cfg.get("long_idle_minutes") or 20) * 60
            if idle >= threshold:
                stats = self.metrics.live_summary()
                if stats.get("active_sec", 0) >= 60:
                    self.generate(today, trigger="idle", notify=True)

        if lt.tm_hour >= 7:
            key = "catchup_" + today
            if self.db.meta_get(key) != "1":
                self.db.meta_set(key, "1")
                yesterday = shift_day(today, -1)
                if not self.db.q1("SELECT 1 FROM digests WHERE day = ?", (yesterday,)):
                    stats = self.metrics.compute_day(yesterday)
                    if stats["has_data"] and stats["active_sec"] >= 300:
                        self.generate(yesterday, trigger="catchup", notify=True)

    def _digest_time(self):
        raw = str(self.cfg.get("digest_time") or "22:30")
        try:
            hh, mm = raw.split(":")[:2]
            return max(0, min(23, int(hh))), max(0, min(59, int(mm)))
        except Exception:
            return 22, 30

    # ---------------- 系统事件 ----------------
    def on_system_shutdown(self):
        if not self.cfg.get("digest_on_shutdown"):
            return
        if getattr(self.app, "demo_active", lambda: False)():
            return
        try:
            self.app.collector.stop_current("shutdown")
        except Exception:
            pass
        try:
            today = today_str()
            if not self.db.q1("SELECT 1 FROM digests WHERE day = ?", (today,)):
                stats = self.metrics.compute_day(today)
                if stats["has_data"]:
                    self.generate(today, trigger="shutdown", allow_llm=False, notify=True)
        except Exception:
            log.exception("关机前生成复盘失败")

    def on_suspend(self):
        try:
            if getattr(self.app, "demo_active", lambda: False)():
                return
            today = today_str()
            if time.localtime().tm_hour >= 19 and not self.db.q1(
                    "SELECT 1 FROM digests WHERE day = ?", (today,)):
                stats = self.metrics.compute_day(today)
                if stats["has_data"]:
                    self.generate(today, trigger="suspend", allow_llm=False, notify=False)
        except Exception:
            log.exception("睡眠前生成复盘失败")