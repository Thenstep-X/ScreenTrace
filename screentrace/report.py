from __future__ import annotations

from .util import shift_day, today_str

FOCUS_CATS = ("开发", "阅读", "办公")
LEISURE_CATS = ("娱乐", "游戏")
RANGE_DAYS = {"week": 7, "month": 30}


def _blank():
    return {
        "active_sec": 0.0, "deep_minutes": 0.0, "switch_tax_min": 0.0,
        "switches": 0, "late_minutes": 0.0, "score": 0.0,
        "focus_sec": 0.0, "leisure_sec": 0.0, "data_days": 0,
        "cats": {}, "daily": [],
    }


def aggregate(metrics, days: list[str]) -> dict:
    out = _blank()
    score_sum = 0.0
    score_days = 0
    for day in days:
        try:
            st = metrics.compute_day(day, with_prev=False)
        except Exception:
            continue
        if not st.get("has_data"):
            continue
        out["active_sec"] += float(st.get("active_sec") or 0)
        out["deep_minutes"] += float(st.get("deep_minutes") or 0)
        out["switch_tax_min"] += float(st.get("switch_tax_min") or 0)
        out["switches"] += int(st.get("switches") or 0)
        out["late_minutes"] += float(st.get("late_minutes") or 0)
        score_sum += float((st.get("score") or {}).get("total") or 0)
        score_days += 1
        out["data_days"] += 1
        for item in st.get("cats") or []:
            cat = item.get("category")
            secs = float(item.get("secs") or 0)
            out["cats"][cat] = out["cats"].get(cat, 0.0) + secs
            if cat in FOCUS_CATS:
                out["focus_sec"] += secs
            elif cat in LEISURE_CATS:
                out["leisure_sec"] += secs
        out["daily"].append({
            "date": day,
            "active_sec": float(st.get("active_sec") or 0),
            "score": float((st.get("score") or {}).get("total") or 0),
        })
    out["score"] = score_sum / score_days if score_days else 0.0
    out["focus_share"] = out["focus_sec"] / out["active_sec"] if out["active_sec"] else 0.0
    out["leisure_share"] = out["leisure_sec"] / out["active_sec"] if out["active_sec"] else 0.0
    out["avg_active_sec"] = out["active_sec"] / out["data_days"] if out["data_days"] else 0.0
    out["cats"] = sorted(
        [{"category": k, "secs": round(v)} for k, v in out["cats"].items()],
        key=lambda x: x["secs"], reverse=True,
    )
    for key in ("active_sec", "deep_minutes", "switch_tax_min", "late_minutes",
                "score", "focus_sec", "leisure_sec", "focus_share", "leisure_share",
                "avg_active_sec"):
        out[key] = round(float(out[key]), 1)
    return out


def _delta(cur, prev, digits=1):
    return round(float(cur) - float(prev), digits)


def _pct(cur, prev):
    if not prev:
        return None
    return round((float(cur) - float(prev)) / float(prev) * 100, 1)


def _fmt_min(minutes):
    minutes = int(round(float(minutes or 0)))
    if abs(minutes) >= 60:
        sign = "-" if minutes < 0 else ""
        minutes = abs(minutes)
        return f"{sign}{minutes // 60} 小时 {minutes % 60} 分"
    return f"{minutes} 分钟"


def _driver(key, label, cur, prev, unit, good, impact, text):
    return {
        "key": key, "label": label,
        "current": round(float(cur), 1), "previous": round(float(prev), 1),
        "delta": _delta(cur, prev),
        "unit": unit, "good": good, "impact": round(float(impact), 3),
        "text": text,
    }


def _drivers(cur, prev):
    out = []
    deep_delta = _delta(cur["deep_minutes"], prev["deep_minutes"])
    out.append(_driver(
        "deep", "深度工作", cur["deep_minutes"], prev["deep_minutes"], "min",
        "up", abs(deep_delta) / max(prev["deep_minutes"], 30),
        ("深度工作多了 " + _fmt_min(deep_delta) + "，专注块在变长。") if deep_delta >= 0
        else ("深度工作少了 " + _fmt_min(-deep_delta) + "，注意力被切得更碎。"),
    ))
    switch_delta = _delta(cur["switch_tax_min"], prev["switch_tax_min"])
    out.append(_driver(
        "switch", "切换税", cur["switch_tax_min"], prev["switch_tax_min"], "min",
        "down", abs(switch_delta) / max(prev["switch_tax_min"], 15),
        ("切换税下降 " + _fmt_min(-switch_delta) + "，被打断的成本在变小。") if switch_delta <= 0
        else ("切换税上升 " + _fmt_min(switch_delta) + "，多出来的时间耗在来回切换上。"),
    ))
    late_delta = _delta(cur["late_minutes"], prev["late_minutes"])
    out.append(_driver(
        "late", "深夜使用", cur["late_minutes"], prev["late_minutes"], "min",
        "down", abs(late_delta) / max(prev["late_minutes"], 20),
        ("深夜少了 " + _fmt_min(-late_delta) + "，睡眠边界守住了。") if late_delta <= 0
        else ("深夜多了 " + _fmt_min(late_delta) + "，第二天的专注会更贵。"),
    ))
    cur_leisure = round(cur["leisure_share"] * 100, 1)
    prev_leisure = round(prev["leisure_share"] * 100, 1)
    leisure_delta = _delta(cur_leisure, prev_leisure)
    out.append(_driver(
        "leisure", "娱乐占比", cur_leisure, prev_leisure, "pp",
        "down", abs(leisure_delta) / 5,
        ("娱乐占比下降 " + f"{abs(leisure_delta):.1f}" + " 个百分点，留白回来了。") if leisure_delta <= 0
        else ("娱乐占比上升 " + f"{leisure_delta:.1f}" + " 个百分点，注意它开始挤占深度时间。"),
    ))
    score_delta = _delta(cur["score"], prev["score"])
    out.append(_driver(
        "score", "健康分", cur["score"], prev["score"], "",
        "up", abs(score_delta) / 10,
        ("健康分上升 " + f"{score_delta:.1f}" + " 分，整体节奏更好。") if score_delta >= 0
        else ("健康分下降 " + f"{abs(score_delta):.1f}" + " 分，先从最大的那个变量改起。"),
    ))
    active_delta = _delta(cur["active_sec"], prev["active_sec"])
    out.append(_driver(
        "active", "活跃时长", cur["active_sec"], prev["active_sec"], "sec",
        "neutral", abs(active_delta) / max(prev["active_sec"], 3600),
        ("活跃时长增加 " + _fmt_min(active_delta / 60) + "，注意区分投入和消耗。") if active_delta >= 0
        else ("活跃时长减少 " + _fmt_min(-active_delta / 60) + "，如果是有意休息，这是好事。"),
    ))
    out.sort(key=lambda x: x["impact"], reverse=True)
    return out[:4]


def _suggestions(cur, prev, drivers):
    out = []
    d = {x["key"]: x for x in drivers}
    if d.get("late", {}).get("delta", 0) >= 20:
        out.append("这周深夜明显变长：把 22:30 后的第一件事固定成关屏，而不是刷完这一条。")
    if d.get("switch", {}).get("delta", 0) >= 15:
        out.append("切换税在上升：把消息窗口集中到两段固定时间，其余时间关通知。")
    if d.get("deep", {}).get("delta", 0) <= -30:
        out.append("深度工作在缩水：明天先安排一个 45 分钟、只做一件事的块，再开其他窗口。")
    if d.get("leisure", {}).get("delta", 0) >= 5:
        out.append("娱乐占比在上升：给娱乐设开始时间，而不只是设结束时间。")
    if not out:
        if cur["score"] >= prev["score"]:
            out.append("趋势平稳或向好，守住当前节奏；别为了数字增加无意义的忙碌。")
        else:
            out.append("变化不大，但分数略降：先复盘一次切换最多的那天，找具体入口。")
    return out[:3]


def _absolute_suggestions(cur):
    out = []
    if cur["late_minutes"] >= 30:
        out.append("最近深夜使用偏多：先把 22:30 后的第一件事固定成关屏。")
    if cur["switch_tax_min"] >= 45:
        out.append("切换税已经超过 45 分钟：把消息窗口集中，其余时间关通知。")
    if cur["deep_minutes"] < 120:
        out.append("深度工作时间偏少：明天先安排一个 45 分钟、只做一件事的块。")
    if not out:
        out.append("记录还不多，先保持现在的节奏；等两个完整周期后再看趋势。")
    return out[:3]


def build_report(metrics, range_key: str = "week", end_day: str | None = None) -> dict:
    range_key = range_key if range_key in RANGE_DAYS else "week"
    days = RANGE_DAYS[range_key]
    end_day = end_day or today_str()
    current_days = [shift_day(end_day, -i) for i in range(days)][::-1]
    previous_days = [shift_day(end_day, -days - i) for i in range(days)][::-1]
    current = aggregate(metrics, current_days)
    previous = aggregate(metrics, previous_days)
    has_data = current["data_days"] > 0
    has_previous = previous["data_days"] > 0
    if has_data and has_previous:
        drivers = _drivers(current, previous)
        headline = (
            f"最近 {days} 天活跃 {_fmt_min(current['active_sec'] / 60)}，"
            f"深度工作 {_fmt_min(current['deep_minutes'])}，"
            f"健康分 {current['score']:.1f}；"
            f"与之前 {days} 天相比，{drivers[0]['text'] if drivers else '数据还不够形成明显趋势。'}"
        )
        suggestions = _suggestions(current, previous, drivers)
    elif has_data:
        drivers = []
        headline = (
            f"最近 {days} 天活跃 {_fmt_min(current['active_sec'] / 60)}，"
            f"深度工作 {_fmt_min(current['deep_minutes'])}，健康分 {current['score']:.1f}；"
            f"之前 {days} 天没有足够记录，先不做对比。"
        )
        suggestions = _absolute_suggestions(current)
    else:
        drivers = []
        headline = f"最近 {days} 天还没有足够的记录，先让时迹陪你工作几天。"
        suggestions = ["前 3 天先不做评价，只观察；有数据后再看趋势。"]
    return {
        "range": range_key,
        "days": days,
        "start": current_days[0],
        "end": current_days[-1],
        "previous_start": previous_days[0],
        "previous_end": previous_days[-1],
        "has_data": has_data,
        "has_previous": has_previous,
        "comparison_available": has_data and has_previous,
        "current": current,
        "previous": previous,
        "delta": {
            "active_sec": _delta(current["active_sec"], previous["active_sec"]),
            "deep_minutes": _delta(current["deep_minutes"], previous["deep_minutes"]),
            "switch_tax_min": _delta(current["switch_tax_min"], previous["switch_tax_min"]),
            "late_minutes": _delta(current["late_minutes"], previous["late_minutes"]),
            "score": _delta(current["score"], previous["score"]),
            "active_pct": _pct(current["active_sec"], previous["active_sec"]),
            "deep_pct": _pct(current["deep_minutes"], previous["deep_minutes"]),
            "switch_tax_pct": _pct(current["switch_tax_min"], previous["switch_tax_min"]),
            "late_pct": _pct(current["late_minutes"], previous["late_minutes"]),
        },
        "drivers": drivers,
        "headline": headline,
        "suggestions": suggestions,
    }