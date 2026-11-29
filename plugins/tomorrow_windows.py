"""明日空档：按星期几和小时的历史节律，估算明天最像深度窗口与最安静的时段。"""

import datetime
import time

PLUGIN = {
    "id": "tomorrow_windows",
    "name": "明日空档",
    "version": "1.0",
    "author": "时迹内置",
    "description": "用过去 4 周同一星期几的会话节律，估算明天的深度窗口与安静窗口；只是历史平均，不是承诺。",
}

FOCUS = {"开发", "阅读", "办公"}
LOOKBACK_DAYS = 28
WINDOW = 2
FIRST_HOUR = 8
LAST_HOUR = 22


def _shift(day, n):
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _tomorrow(day=None):
    return _shift(day or time.strftime("%Y-%m-%d"), 1)


def _day_start(day):
    y, m, d = [int(x) for x in day.split("-")]
    return time.mktime((y, m, d, 0, 0, 0, 0, 0, -1))


def _weekday(day):
    return "一二三四五六日"[datetime.date.fromisoformat(day).weekday()]


def _rows(ctx, start_day, end_day):
    rows = ctx.db.q(
        "SELECT day, category, start_ts, end_ts FROM sessions "
        "WHERE day >= ? AND day < ? ORDER BY start_ts ASC",
        (start_day, end_day),
    )
    return [dict(r) for r in rows]


def _hourly(rows):
    by_day = {}
    for row in rows:
        day = str(row.get("day") or "")
        if not day:
            continue
        bucket = by_day.setdefault(day, {"active": [0.0] * 24, "focus": [0.0] * 24})
        try:
            start = float(row.get("start_ts") or 0)
            end = float(row.get("end_ts") or 0)
        except Exception:
            continue
        if end <= start:
            continue
        base = _day_start(day)
        category = str(row.get("category") or "")
        for hour in range(24):
            hs = base + hour * 3600
            he = hs + 3600
            overlap = max(0.0, min(end, he) - max(start, hs))
            if overlap <= 0:
                continue
            minutes = overlap / 60
            bucket["active"][hour] += minutes
            if category in FOCUS:
                bucket["focus"][hour] += minutes
    return by_day


def _average(by_day, target_weekday):
    same = [
        data for day, data in by_day.items()
        if datetime.date.fromisoformat(day).weekday() == target_weekday
        and sum(data["active"]) > 0
    ]
    used_weekday = bool(same)
    if not same:
        same = [data for data in by_day.values() if sum(data["active"]) > 0]
    if not same:
        return None
    n = len(same)
    active = [sum(data["active"][h] for data in same) / n for h in range(24)]
    focus = [sum(data["focus"][h] for data in same) / n for h in range(24)]
    return {"active": active, "focus": focus, "days": n, "used_weekday": used_weekday}


def _pick(avg):
    focus_windows = []
    quiet_windows = []
    for start in range(FIRST_HOUR, LAST_HOUR - WINDOW + 1):
        active = sum(avg["active"][start:start + WINDOW])
        focus = sum(avg["focus"][start:start + WINDOW])
        focus_windows.append({"start": start, "active": active, "focus": focus})
        quiet_windows.append({"start": start, "active": active, "focus": focus})
    focus = max(focus_windows, key=lambda w: (w["focus"], w["active"], -w["start"]))
    focus_start = focus["start"] if focus["focus"] > 0 else None
    non_overlap = [
        w for w in quiet_windows
        if focus_start is None
        or w["start"] + WINDOW <= focus_start or w["start"] >= focus_start + WINDOW
    ]
    quiet = min(non_overlap or quiet_windows, key=lambda w: (w["active"], w["start"]))
    return {
        "focus_start": focus_start,
        "focus_minutes": focus["focus"],
        "focus_active": focus["active"],
        "quiet_start": quiet["start"] if quiet else None,
        "quiet_active": quiet["active"] if quiet else 0.0,
    }


def _window(start):
    if start is None:
        return "--:--–--:--"
    return f"{start:02d}:00–{start + WINDOW:02d}:00"


def _summary(ctx, day):
    tomorrow = _tomorrow(day)
    start = _shift(tomorrow, -LOOKBACK_DAYS)
    avg = _average(_hourly(_rows(ctx, start, tomorrow)), datetime.date.fromisoformat(tomorrow).weekday())
    if not avg:
        return None
    picked = _pick(avg)
    return {
        "day": tomorrow,
        "weekday": _weekday(tomorrow),
        "days": avg["days"],
        "used_weekday": avg["used_weekday"],
        "avg": avg,
        **picked,
    }


def _source_text(data):
    if data["used_weekday"]:
        return f"基于过去 {data['days']} 个周{data['weekday']}"
    return f"周{data['weekday']}历史不足，按最近 {data['days']} 天估算"


def _text(data):
    if not data:
        return "历史还不够，暂时无法估算明天的空档。"
    parts = [f"按{_source_text(data)}，明天（周{data['weekday']}）"]
    if data["focus_minutes"] > 0:
        parts.append(f"最像深度窗口的是 {_window(data['focus_start'])}")
    else:
        parts.append("还没有稳定的深度窗口")
    if data["quiet_start"] is not None:
        parts.append(f"最安静的时段是 {_window(data['quiet_start'])}")
    return "；".join(parts) + "。"


def widget(ctx):
    data = _summary(ctx, time.strftime("%Y-%m-%d"))
    if not data:
        return {
            "title": "明日空档",
            "html": ("<div style='color:#8b96ad;font-size:12px;line-height:1.9'>"
                     "历史还不够，明天再来看看。<br>"
                     "这里需要至少一天有记录的同一星期几，才会开始估算。</div>"),
        }
    avg = data["avg"]
    maxv = max(avg["active"][FIRST_HOUR:LAST_HOUR]) or 1
    bars = []
    for hour in range(FIRST_HOUR, LAST_HOUR):
        height = 6 + int(avg["active"][hour] / maxv * 24)
        color = "#324463"
        if data["focus_start"] is not None and data["focus_start"] <= hour < data["focus_start"] + WINDOW:
            color = "#5EE0C0"
        elif data["quiet_start"] is not None and data["quiet_start"] <= hour < data["quiet_start"] + WINDOW:
            color = "#B79CFF"
        bars.append(
            f"<div title='{hour:02d}:00 · 平均在线 {avg['active'][hour]:.0f} 分' "
            "style='flex:1;display:flex;align-items:flex-end;justify-content:center;height:36px'>"
            f"<div style='width:62%;height:{height}px;border-radius:4px;background:{color}'></div></div>"
        )
    focus_text = (
        f"平均专注 {data['focus_minutes']:.0f} 分 / 2 小时"
        if data["focus_minutes"] > 0 else "还没有稳定专注记录"
    )
    quiet_text = f"平均在线 {data['quiet_active']:.0f} 分 / 2 小时"
    return {
        "title": "明日空档",
        "html": (
            f"<div style='font-size:10px;letter-spacing:2px;color:#8b96ad'>明天 · 周{data['weekday']} · "
            f"{_source_text(data)}</div>"
            "<div style='display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:10px 0'>"
            "<div style='padding:9px;border-radius:10px;background:rgba(94,224,192,.07);"
            "border:1px solid rgba(94,224,192,.19)'>"
            "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>深度窗口</div>"
            f"<div style='font-size:16px;color:#dffbf3;margin:3px 0'>{_window(data['focus_start'])}</div>"
            f"<div style='font-size:10px;color:#5EE0C0'>{focus_text}</div></div>"
            "<div style='padding:9px;border-radius:10px;background:rgba(183,156,255,.07);"
            "border:1px solid rgba(183,156,255,.2)'>"
            "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>安静窗口</div>"
            f"<div style='font-size:16px;color:#f0eaff;margin:3px 0'>{_window(data['quiet_start'])}</div>"
            f"<div style='font-size:10px;color:#cfc3ff'>{quiet_text}</div></div>"
            "</div>"
            f"<div style='display:flex;gap:2px;align-items:flex-end'>{''.join(bars)}</div>"
            "<div style='display:flex;justify-content:space-between;font-size:9.5px;color:#6f7b91;margin-top:2px'>"
            f"<span>{FIRST_HOUR:02d}:00</span><span>12:00</span><span>16:00</span><span>{LAST_HOUR:02d}:00</span></div>"
            "<div style='color:#6f7b91;font-size:10px;margin-top:6px;line-height:1.7'>"
            "按历史平均估算，不保证明天；只读会话表，不新增采集。绿=深度窗口，紫=安静窗口。</div>"
        ),
    }


def commands(ctx):
    return [
        {"id": "report", "label": "明天怎么排"},
        {"id": "explain", "label": "估算方法"},
    ]


def run_command(ctx, cmd):
    if cmd == "report":
        data = _summary(ctx, time.strftime("%Y-%m-%d"))
        return {"ok": True, "message": _text(data)}
    if cmd == "explain":
        return {"ok": True, "message": (
            "取过去 28 天里与明天同一星期几的会话，按小时计算平均在线与专注分钟；"
            "从 08:00 到 22:00 找 2 小时滑动窗口，专注分钟最高的作为深度窗口，"
            "在线分钟最低且不与深度窗口重叠的作为安静窗口。"
            "同星期几样本不足时退回最近有记录的日子。它只是历史平均，不预测具体事件，也不读取窗口标题。"
        )}
    return {"ok": False, "message": "未知命令"}


def on_digest(ctx, stats):
    day = stats.get("date") or time.strftime("%Y-%m-%d")
    data = _summary(ctx, day)
    if not data:
        return None
    return "明日空档：" + _text(data)
