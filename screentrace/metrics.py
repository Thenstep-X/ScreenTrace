from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter, defaultdict

from .categorize import CATEGORIES, COLORS
from .util import (
    app_label, clamp, day_end_ts, day_start_ts, day_str, fmt_hm,
    normalize_app, shift_day, today_str,
)

log = logging.getLogger("metrics")

FOCUS_CATS = {"开发", "阅读", "办公"}
LEISURE_CATS = {"娱乐", "游戏"}
WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _overlap(a1, a2, b1, b2):
    return max(0.0, min(a2, b2) - max(a1, b1))


def _r(value, ndigits=0):
    try:
        return round(float(value), ndigits)
    except Exception:
        return 0


class Metrics:
    def __init__(self, db, cfg):
        self.db = db
        self.cfg = cfg
        self._lock = threading.RLock()
        self._cache = {}
        self._light_cache = {}
        self._live_cache = (0.0, None)

    def invalidate(self, day: str | None = None):
        with self._lock:
            if day is None:
                self._cache.clear()
                self._light_cache.clear()
                self._live_cache = (0.0, None)
            else:
                self._cache.pop(day, None)
                self._light_cache.pop(day, None)
                if day == today_str():
                    self._live_cache = (0.0, None)

    # ---------------- sessions ----------------
    def sessions_for(self, day: str) -> list[dict]:
        rows = self.db.q(
            "SELECT id, app, title, category, start_ts, end_ts, secs, closed, is_demo "
            "FROM sessions WHERE day = ? ORDER BY start_ts ASC",
            (day,),
        )
        now = time.time()
        out = []
        for row in rows:
            start = float(row["start_ts"])
            end = float(row["end_ts"])
            if not row["closed"]:
                end = max(end, now)
            if end <= start:
                continue
            out.append({
                "id": row["id"], "app": normalize_app(row["app"] or ""), "title": row["title"] or "",
                "category": row["category"] or "其他", "start_ts": start,
                "end_ts": end, "secs": end - start, "demo": bool(row["is_demo"]),
            })
        return out

    # ---------------- day ----------------
    def compute_day(self, day: str, use_cache: bool = True, with_prev: bool = True) -> dict:
        cacheable = day != today_str()
        if cacheable and use_cache:
            with self._lock:
                cache = self._cache if with_prev else self._light_cache
                if day in cache:
                    return cache[day]
        data = self._compute(day, with_prev=with_prev)
        if cacheable:
            with self._lock:
                cache = self._cache if with_prev else self._light_cache
                cache[day] = data
        return data

    def _compute(self, day: str, with_prev: bool = True) -> dict:
        sessions = self.sessions_for(day)
        d_start, d_end = day_start_ts(day), day_end_ts(day)
        now = time.time()
        active = sum(s["secs"] for s in sessions)
        demo = any(s["demo"] for s in sessions)
        has_data = active >= 30

        apps = defaultdict(lambda: {"secs": 0.0, "sessions": 0, "cat": defaultdict(float),
                                    "first": None, "last": None})
        cats = defaultdict(float)
        hourly = [0.0] * 24
        late_secs = 0.0
        late_first = None
        for s in sessions:
            a = apps[s["app"]]
            a["secs"] += s["secs"]
            a["sessions"] += 1
            a["cat"][s["category"]] += s["secs"]
            if a["first"] is None or s["start_ts"] < a["first"]:
                a["first"] = s["start_ts"]
            a["last"] = max(a["last"] or 0, s["end_ts"])
            cats[s["category"]] += s["secs"]

            # 每小时占比
            cursor = s["start_ts"]
            end = s["end_ts"]
            while cursor < end:
                hour = int((cursor - d_start) // 3600)
                if hour < 0 or hour > 23:
                    break
                next_boundary = d_start + (hour + 1) * 3600
                piece = min(end, next_boundary) - cursor
                if piece > 0:
                    hourly[hour] += piece
                cursor = next_boundary

            for w_start, w_end in ((d_start, d_start + 6 * 3600), (d_start + 23 * 3600, d_end)):
                ov = _overlap(s["start_ts"], s["end_ts"], w_start, w_end)
                if ov > 0:
                    late_secs += ov
                    candidate = max(s["start_ts"], w_start)
                    late_first = candidate if late_first is None else min(late_first, candidate)

        app_rows = []
        for app, a in apps.items():
            cat = max(a["cat"].items(), key=lambda kv: kv[1])[0] if a["cat"] else "其他"
            app_rows.append({
                "app": app, "label": app_label(app), "category": cat,
                "secs": _r(a["secs"]), "sessions": a["sessions"],
                "share": _r(a["secs"] / active, 3) if active else 0,
                "first_ts": a["first"], "last_ts": a["last"],
            })
        app_rows.sort(key=lambda x: x["secs"], reverse=True)

        cat_rows = []
        for cat in CATEGORIES:
            secs = cats.get(cat, 0.0)
            if secs > 0:
                cat_rows.append({
                    "category": cat, "color": COLORS.get(cat, "#64748B"),
                    "secs": _r(secs), "share": _r(secs / active, 3) if active else 0,
                })
        cat_rows.sort(key=lambda x: x["secs"], reverse=True)

        timeline = self._timeline(sessions, d_start)
        focus = self._focus_blocks(sessions)
        switches, switch_per_hour, switch_tax = self._switches(sessions, active)

        deep_blocks = [b for b in focus if b["deep"]]
        deep_minutes = sum(b["minutes"] for b in deep_blocks)
        focus_minutes = sum(b["minutes"] for b in focus)
        longest = max([b["minutes"] for b in focus], default=0)
        avg_session_min = (active / len(sessions) / 60) if sessions else 0
        late_minutes = late_secs / 60

        score = self._score(active, deep_minutes, avg_session_min, late_minutes,
                            cats, longest)
        budgets = self._budgets(cats)
        shots = self._shots_summary(day)
        digest_row = self.db.q1("SELECT day, ts, trigger FROM digests WHERE day = ?", (day,))

        prev_day = shift_day(day, -1)
        if with_prev:
            prev = self.compute_day(prev_day, with_prev=False)
            prev_info = {
                "date": prev_day,
                "active_sec": prev["active_sec"],
                "score": prev["score"]["total"],
                "delta_pct": None,
                "has_data": prev["has_data"],
            }
        else:
            prev_info = {"date": prev_day, "active_sec": 0, "score": 0,
                         "delta_pct": None, "has_data": False}
        prev_info["active_sec_same_time"] = prev_info["active_sec"]
        if with_prev and day == today_str():
            try:
                offset = max(0.0, min(86400.0, now - d_start))
                prev_start = day_start_ts(prev_day)
                same = 0.0
                for s in self.sessions_for(prev_day):
                    same += max(0.0, min(s["end_ts"], prev_start + offset)
                                - max(s["start_ts"], prev_start))
                prev_info["active_sec_same_time"] = _r(same)
                prev_info["has_data_same_time"] = same >= 30
            except Exception:
                prev_info["has_data_same_time"] = prev_info["has_data"]
        else:
            prev_info["has_data_same_time"] = prev_info["has_data"]
        delta = None
        if prev_info["has_data"] and has_data:
            delta = _r((active - prev_info["active_sec"]) / max(prev_info["active_sec"], 1) * 100, 1)
        prev_info["delta_pct"] = delta

        return {
            "date": day,
            "has_data": has_data,
            "demo": demo,
            "active_sec": _r(active),
            "score": score,
            "grade": self._grade(score["total"]),
            "apps": app_rows,
            "cats": cat_rows,
            "timeline": timeline,
            "hourly": [_r(v) for v in hourly],
            "focus_blocks": focus[:12],
            "deep_blocks": deep_blocks[:8],
            "deep_minutes": _r(deep_minutes, 1),
            "focus_minutes": _r(focus_minutes, 1),
            "longest_block_min": _r(longest, 1),
            "switches": switches,
            "switches_per_hour": _r(switch_per_hour, 1),
            "switch_tax_min": _r(switch_tax, 1),
            "avg_session_min": _r(avg_session_min, 1),
            "session_count": len(sessions),
            "late_minutes": _r(late_minutes, 1),
            "late_start_ts": late_first,
            "first_ts": sessions[0]["start_ts"] if sessions else None,
            "last_ts": sessions[-1]["end_ts"] if sessions else None,
            "budgets": budgets,
            "shots": shots,
            "digest": {"exists": bool(digest_row), "ts": digest_row["ts"] if digest_row else None,
                       "trigger": digest_row["trigger"] if digest_row else None},
            "prev": prev_info,
            "top_app_label": app_rows[0]["label"] if app_rows else "",
            "top_category": cat_rows[0]["category"] if cat_rows else "",
            "now_ts": now if day == today_str() else None,
        }

    def _timeline(self, sessions, d_start):
        merged = []
        for s in sessions:
            if s["secs"] < 1:
                continue
            if merged and merged[-1]["app"] == s["app"] and merged[-1]["title"] == s["title"] \
                    and s["start_ts"] - merged[-1]["end_ts"] <= 60:
                merged[-1]["end_ts"] = s["end_ts"]
            else:
                merged.append({
                    "app": s["app"], "app_label": app_label(s["app"]),
                    "title": s["title"][:120], "category": s["category"],
                    "start_ts": s["start_ts"], "end_ts": s["end_ts"],
                })
        out = []
        for m in merged:
            start_min = max(0.0, (m["start_ts"] - d_start) / 60)
            end_min = min(1440.0, (m["end_ts"] - d_start) / 60)
            if end_min - start_min < 0.2:
                continue
            out.append({
                "start": _r(start_min, 1), "end": _r(end_min, 1),
                "app": m["app"], "label": m["app_label"], "title": m["title"],
                "category": m["category"],
                "start_ts": m["start_ts"], "end_ts": m["end_ts"],
            })
        return out

    def _focus_blocks(self, sessions):
        blocks = []
        cur = None
        for s in sessions:
            if s["secs"] < 2:
                continue
            is_focus = s["category"] in FOCUS_CATS
            if cur is not None:
                gap = s["start_ts"] - cur["end"]
                if gap > 300:
                    self._close_block(blocks, cur)
                    cur = None
                elif not is_focus and s["secs"] >= 60:
                    self._close_block(blocks, cur)
                    cur = None
            if is_focus:
                if cur is None:
                    cur = {"start": s["start_ts"], "end": s["end_ts"],
                           "apps": {s["app"]}, "cats": {s["category"]}, "secs": s["secs"]}
                else:
                    cur["end"] = max(cur["end"], s["end_ts"])
                    cur["secs"] += s["secs"]
                    cur["apps"].add(s["app"])
                    cur["cats"].add(s["category"])
        if cur is not None:
            self._close_block(blocks, cur)
        return blocks

    def _close_block(self, blocks, cur):
        minutes = (cur["end"] - cur["start"]) / 60
        if minutes < 3:
            return
        threshold = float(self.cfg.get("deep_block_minutes") or 20)
        blocks.append({
            "start_ts": cur["start"], "end_ts": cur["end"],
            "minutes": _r(minutes, 1),
            "apps": [app_label(a) for a in sorted(cur["apps"])],
            "categories": sorted(cur["cats"]),
            "deep": minutes >= threshold,
        })

    def _switches(self, sessions, active_sec):
        switches = 0
        prev = None
        for s in sessions:
            if s["secs"] < 2:
                continue
            if prev is not None:
                gap = s["start_ts"] - prev["end_ts"]
                if gap <= 300 and s["app"].lower() != prev["app"].lower():
                    switches += 1
            prev = s
        hours = max(active_sec / 3600, 0.05)
        per_hour = switches / hours if active_sec > 300 else 0
        tax = switches * float(self.cfg.get("switch_tax_minutes") or 2)
        return switches, per_hour, tax

    def _score(self, active_sec, deep_minutes, avg_session_min, late_minutes, cats, longest_min):
        if active_sec < 30:
            return {"total": 0, "parts": {"focus": 0, "fragment": 0, "rhythm": 0, "balance": 0, "immersion": 0}}
        active_min = max(active_sec / 60, 1)
        focus_ratio = deep_minutes / active_min
        focus = clamp(focus_ratio / 0.85 * 100)
        fragment = clamp(avg_session_min / 10 * 100)
        overuse = max(0.0, active_min - 540) / 60 * 3
        rhythm = clamp(100 - late_minutes * 1.0 - overuse)
        work_share = sum(secs for cat, secs in cats.items() if cat in FOCUS_CATS) / max(active_sec, 1)
        leisure_share = sum(secs for cat, secs in cats.items() if cat in LEISURE_CATS) / max(active_sec, 1)
        balance = clamp(58 + work_share * 38 - max(0.0, leisure_share - 0.32) * 130)
        immersion = clamp(longest_min / 180 * 100)
        total = (0.35 * focus + 0.15 * fragment + 0.20 * rhythm + 0.15 * balance + 0.15 * immersion)
        return {
            "total": _r(total),
            "parts": {
                "focus": _r(focus), "fragment": _r(fragment), "rhythm": _r(rhythm),
                "balance": _r(balance), "immersion": _r(immersion),
            },
        }

    def _grade(self, score):
        if not score:
            return "暂无"
        if score >= 85:
            return "优秀"
        if score >= 70:
            return "良好"
        if score >= 55:
            return "一般"
        return "需要调整"

    def _budgets(self, cats):
        rows = self.db.q("SELECT category, minutes FROM budgets WHERE minutes > 0")
        out = []
        for row in rows:
            cat = row["category"]
            used = cats.get(cat, 0) / 60
            budget = float(row["minutes"])
            out.append({
                "category": cat, "color": COLORS.get(cat, "#64748B"),
                "budget_min": _r(budget), "used_min": _r(used, 1),
                "ratio": _r(used / budget, 3) if budget else 0,
                "over": used > budget,
                "remain_min": _r(max(0.0, budget - used), 1),
            })
        out.sort(key=lambda x: x["ratio"], reverse=True)
        return out

    def _shots_summary(self, day):
        rows = self.db.q(
            "SELECT id, ts, app, title, category, keywords, thumb, path, is_demo FROM shots "
            "WHERE day = ? ORDER BY ts DESC",
            (day,),
        )
        if not rows:
            return {"count": 0, "by_cat": {}, "keywords": [], "recent": []}
        by_cat = Counter()
        kw = Counter()
        recent = []
        for row in rows:
            by_cat[row["category"] or "其他"] += 1
            try:
                for word in json.loads(row["keywords"] or "[]"):
                    kw[word] += 1
            except Exception:
                pass
            if len(recent) < 8:
                recent.append({
                    "id": row["id"], "ts": row["ts"], "app": row["app"],
                    "label": app_label(row["app"]), "title": row["title"],
                    "category": row["category"], "thumb": bool(row["thumb"]),
                    "demo": bool(row["is_demo"]),
                })
        return {
            "count": len(rows),
            "by_cat": dict(by_cat),
            "keywords": [w for w, _ in kw.most_common(10)],
            "recent": recent,
        }

    # ---------------- live ----------------
    def live_summary(self) -> dict:
        now = time.time()
        with self._lock:
            ts, cached = self._live_cache
            if cached and now - ts < 2.0:
                return cached
        today = today_str()
        sessions = self.sessions_for(today)
        active = sum(s["secs"] for s in sessions)
        cats = defaultdict(float)
        for s in sessions:
            cats[s["category"]] += s["secs"]
        focus = self._focus_blocks(sessions)
        deep_min = sum(b["minutes"] for b in focus if b["deep"])
        longest = max([b["minutes"] for b in focus], default=0)
        late_secs = 0.0
        d_start, d_end = day_start_ts(today), day_end_ts(today)
        for s in sessions:
            late_secs += _overlap(s["start_ts"], s["end_ts"], d_start, d_start + 6 * 3600)
            late_secs += _overlap(s["start_ts"], s["end_ts"], d_start + 23 * 3600, d_end)
        switches, _, _ = self._switches(sessions, active)
        avg_session = active / len(sessions) / 60 if sessions else 0
        score = self._score(active, deep_min, avg_session, late_secs / 60, cats, longest)
        top_label = ""
        if sessions:
            counter = Counter()
            for s in sessions:
                counter[s["app"]] += s["secs"]
            top_label = app_label(counter.most_common(1)[0][0])
        data = {
            "active_sec": _r(active),
            "score": score["total"],
            "deep_minutes": _r(deep_min),
            "switches": switches,
            "late_minutes": _r(late_secs / 60),
            "top_app": top_label,
            "has_data": active >= 30,
            "updated": now,
        }
        with self._lock:
            self._live_cache = (now, data)
        return data

    # ---------------- heatmap / apps ----------------
    def heatmap(self, days: int = 35) -> dict:
        days = max(7, min(int(days or 35), 120))
        today = today_str()
        start = shift_day(today, -(days - 1))
        rows = self.db.q(
            "SELECT day, SUM(secs) AS secs, MAX(is_demo) AS demo FROM sessions "
            "WHERE day >= ? AND day <= ? GROUP BY day",
            (start, today),
        )
        totals = {r["day"]: (float(r["secs"] or 0), bool(r["demo"])) for r in rows}
        series = []
        for i in range(days):
            day = shift_day(start, i)
            secs, demo = totals.get(day, (0.0, False))
            series.append({"day": day, "secs": _r(secs), "demo": demo})

        grid_start = shift_day(today, -27)
        sess = self.db.q(
            "SELECT start_ts, end_ts, secs, category FROM sessions WHERE day >= ? AND day <= ?",
            (grid_start, today),
        )
        sums = [[0.0] * 24 for _ in range(7)]
        hourly_sums = [0.0] * 24
        for s in sess:
            cursor, end = float(s["start_ts"]), float(s["end_ts"])
            while cursor < end:
                lt = time.localtime(cursor)
                weekday = lt.tm_wday
                hour = lt.tm_hour
                boundary = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, lt.tm_hour + 1, 0, 0, 0, 0, -1))
                piece = min(end, boundary) - cursor
                if piece > 0:
                    sums[weekday][hour] += piece
                    hourly_sums[hour] += piece
                cursor = max(cursor + 1, boundary)
        weekday_counts = [0] * 7
        d = grid_start
        while d <= today:
            weekday_counts[time.strptime(d, "%Y-%m-%d").tm_wday] += 1
            d = shift_day(d, 1)
        grid = []
        for wd in range(7):
            count = max(1, weekday_counts[wd])
            grid.append([_r(sums[wd][h] / count / 60, 1) for h in range(24)])

        trend = []
        for i in range(14):
            day = shift_day(today, -(13 - i))
            item = {"day": day, "score": None, "active_sec": _r(totals.get(day, (0.0, False))[0])}
            if totals.get(day, (0.0, False))[0] > 30:
                item["score"] = self.compute_day(day)["score"]["total"]
            trend.append(item)

        best_day = max(series, key=lambda x: x["secs"], default={"day": today, "secs": 0})
        best_hour = 0
        best_hour_val = 0.0
        for h in range(24):
            total = sum(grid[wd][h] for wd in range(7))
            if total > best_hour_val:
                best_hour_val = total
                best_hour = h
        active_days = [x for x in series if x["secs"] > 60]
        avg = sum(x["secs"] for x in active_days) / len(active_days) if active_days else 0
        late_days = 0
        for x in series:
            if x["secs"] >= 60:
                st = self.compute_day(x["day"])
                if st["late_minutes"] >= 20:
                    late_days += 1

        return {
            "series": series,
            "grid": grid,
            "hourly": [_r(v / 28 / 60, 1) for v in hourly_sums],
            "weekdays": WEEKDAY_LABELS,
            "trend": trend,
            "insights": {
                "best_day": best_day,
                "best_hour": best_hour,
                "avg_secs": _r(avg),
                "late_days": late_days,
                "total_secs": _r(sum(x["secs"] for x in series)),
            },
        }

    def apps_summary(self, days: int = 14) -> dict:
        days = max(2, min(int(days or 14), 90))
        today = today_str()
        start = shift_day(today, -(days - 1))
        rows = self.db.q(
            "SELECT day, app, category, SUM(secs) AS secs, COUNT(*) AS cnt FROM sessions "
            "WHERE day >= ? AND day <= ? GROUP BY day, app, category",
            (start, today),
        )
        agg = {}
        for r in rows:
            key = r["app"]
            item = agg.setdefault(key, {"app": key, "label": app_label(key), "secs": 0.0,
                                        "days": {}, "cat": defaultdict(float), "sessions": 0})
            item["secs"] += float(r["secs"] or 0)
            item["days"][r["day"]] = item["days"].get(r["day"], 0) + float(r["secs"] or 0)
            item["cat"][r["category"]] += float(r["secs"] or 0)
            item["sessions"] += int(r["cnt"] or 0)
        day_list = [shift_day(start, i) for i in range(days)]
        out = []
        for item in agg.values():
            category = max(item["cat"].items(), key=lambda kv: kv[1])[0] if item["cat"] else "其他"
            out.append({
                "app": item["app"], "label": item["label"], "category": category,
                "secs": _r(item["secs"]), "sessions": item["sessions"],
                "spark": [_r(item["days"].get(d, 0)) for d in day_list],
            })
        out.sort(key=lambda x: x["secs"], reverse=True)
        return {"days": days, "app_list": out, "day_list": day_list,
                "total_secs": _r(sum(x["secs"] for x in out))}

    def app_detail(self, app: str, days: int = 30) -> dict:
        app = normalize_app(app)
        days = max(2, min(int(days or 30), 180))
        today = today_str()
        start = shift_day(today, -(days - 1))
        rows = self.db.q(
            "SELECT day, title, category, start_ts, end_ts, secs FROM sessions "
            "WHERE app = ? AND day >= ? ORDER BY start_ts DESC",
            (app, start),
        )
        if not rows:
            return {"app": app, "label": app_label(app), "has_data": False}
        total = 0.0
        cats = defaultdict(float)
        per_day = defaultdict(float)
        hourly = [0.0] * 24
        titles = defaultdict(float)
        for r in rows:
            secs = float(r["secs"] or 0)
            total += secs
            cats[r["category"]] += secs
            per_day[r["day"]] += secs
            titles[(r["title"] or "")[:150]] += secs
            lt = time.localtime(float(r["start_ts"]))
            hourly[lt.tm_hour] += secs
        day_list = [shift_day(start, i) for i in range(days)]
        shots = self.db.q(
            "SELECT id, ts, title, category, thumb FROM shots WHERE app = ? AND day >= ? "
            "ORDER BY ts DESC LIMIT 12",
            (app, start),
        )
        category = max(cats.items(), key=lambda kv: kv[1])[0] if cats else "其他"
        top_titles = sorted(titles.items(), key=lambda kv: kv[1], reverse=True)[:12]
        first_row = self.db.q1(
            "SELECT MIN(start_ts) AS first, MAX(end_ts) AS last FROM sessions WHERE app = ? AND day >= ?",
            (app, start),
        )
        return {
            "app": app, "label": app_label(app), "category": category,
            "has_data": True, "total_secs": _r(total),
            "days": days, "per_day": [_r(per_day.get(d, 0)) for d in day_list],
            "day_list": day_list, "hourly": [_r(v) for v in hourly],
            "top_titles": [{"title": t or "（无标题）", "secs": _r(s)} for t, s in top_titles],
            "shots": [{"id": s["id"], "ts": s["ts"], "category": s["category"],
                       "title": s["title"], "thumb": bool(s["thumb"])} for s in shots],
            "first_ts": first_row["first"] if first_row else None,
            "last_ts": first_row["last"] if first_row else None,
        }

    def digest_payload(self, day: str) -> dict | None:
        row = self.db.q1("SELECT * FROM digests WHERE day = ?", (day,))
        if not row:
            return None
        try:
            suggestions = json.loads(row["suggestions"] or "[]")
        except Exception:
            suggestions = []
        try:
            stats = json.loads(row["stats"] or "{}")
        except Exception:
            stats = {}
        return {
            "day": row["day"], "ts": row["ts"], "trigger": row["trigger"],
            "one_liner": row["one_liner"], "summary": row["summary"],
            "suggestions": suggestions, "stats": stats, "demo": bool(row["is_demo"]),
        }