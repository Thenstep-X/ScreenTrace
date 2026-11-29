"""分心入口雷达：找出把你从专注里拉走的入口，以及回到专注要花多久。"""

import time

PLUGIN = {
    "id": "distraction_radar",
    "name": "分心入口雷达",
    "version": "1.0",
    "author": "时迹内置",
    "description": "从会话顺序里识别“专注 → 娱乐/游戏/沟通/浏览 → 重新专注”的折返，统计入口、次数与绕路成本。",
}

FOCUS = {"开发", "阅读", "办公"}
DISTRACT = {"娱乐", "游戏", "沟通", "浏览"}
MIN_DISTRACT_SEC = 30
MIN_FOCUS_SEC = 60
MAX_GAP_SEC = 300
MAX_DETOUR_SEC = 120 * 60


def _label(app):
    try:
        from screentrace.util import app_label
        return app_label(app)
    except Exception:
        return (app or "").replace(".exe", "") or "未知"


def _shift(day, n):
    import datetime
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _sessions(ctx, day):
    rows = ctx.db.q(
        "SELECT app, title, category, start_ts, end_ts, secs FROM sessions "
        "WHERE day = ? ORDER BY start_ts ASC",
        (day,),
    )
    return [dict(r) for r in rows]


def _analyze(sessions):
    """返回可闭合的折返事件；没有回到专注的不计入，避免把晚间收尾当成分心。"""
    events = []
    for i in range(1, len(sessions) - 1):
        cur, prev = sessions[i], sessions[i - 1]
        if cur.get("category") not in DISTRACT:
            continue
        if float(cur.get("secs") or 0) < MIN_DISTRACT_SEC:
            continue
        if prev.get("category") not in FOCUS or float(prev.get("secs") or 0) < MIN_FOCUS_SEC:
            continue
        if float(cur["start_ts"]) - float(prev["end_ts"]) > MAX_GAP_SEC:
            continue
        nxt = None
        for later in sessions[i + 1:]:
            if float(later["start_ts"]) - float(cur["end_ts"]) > MAX_DETOUR_SEC:
                break
            if later.get("category") in FOCUS:
                nxt = later
                break
        if not nxt:
            continue
        detour = (float(nxt["start_ts"]) - float(cur["start_ts"])) / 60
        if detour <= 0 or detour * 60 > MAX_DETOUR_SEC:
            continue
        back = max(0.0, (float(nxt["start_ts"]) - float(cur["end_ts"])) / 60)
        events.append({
            "app": cur.get("app", ""),
            "label": _label(cur.get("app", "")),
            "title": cur.get("title", ""),
            "detour": detour,
            "back": back,
            "ts": float(cur["start_ts"]),
        })
    return events


def _summary(events):
    by = {}
    for event in events:
        item = by.setdefault(event["label"], {
            "label": event["label"], "count": 0, "detour": 0.0, "back": 0.0,
        })
        item["count"] += 1
        item["detour"] += event["detour"]
        item["back"] += event["back"]
    for item in by.values():
        item["avg_back"] = item["back"] / item["count"] if item["count"] else 0
        item["avg_detour"] = item["detour"] / item["count"] if item["count"] else 0
    top = sorted(by.values(), key=lambda x: (x["count"], x["detour"]), reverse=True)
    return {
        "count": len(events),
        "detour": sum(e["detour"] for e in events),
        "avg_back": (sum(e["back"] for e in events) / len(events)) if events else 0,
        "top": top,
    }


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def widget(ctx):
    day = time.strftime("%Y-%m-%d")
    data = _summary(_analyze(_sessions(ctx, day)))
    if not data["count"]:
        return {
            "title": "分心入口雷达",
            "html": ("<div style='color:#8b96ad;font-size:12px;line-height:1.8'>"
                     "今天还没有检测到「从专注中被拉走又回来」的折返。<br>"
                     "保持住——没有被打断，本身就是一种效率。</div>"),
        }
    top = data["top"][:3]
    max_detour = max(item["detour"] for item in top) or 1
    rows = []
    for item in top:
        pct = max(3, int(item["detour"] / max_detour * 100))
        rows.append(
            "<div style='margin:9px 0'>"
            "<div style='display:flex;justify-content:space-between;font-size:12px;color:#c6cede'>"
            f"<span>{_esc(item['label'])}</span>"
            f"<span style='color:#8b96ad'>{item['count']} 次 · 平均绕路 {item['avg_detour']:.0f} 分</span></div>"
            "<div style='height:6px;border-radius:6px;background:rgba(255,255,255,.07);overflow:hidden;margin-top:5px'>"
            "<div style='height:6px;border-radius:6px;"
            f"width:{pct}%;background:linear-gradient(90deg,#FF7FA3,#FF8A5C)'></div></div></div>"
        )
    head = (
        "<div style='display:flex;gap:20px;margin-bottom:10px'>"
        f"<div><div style='font-size:22px;color:#e8edf7'>{data['count']}</div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>次被打断</div></div>"
        f"<div><div style='font-size:22px;color:#e8edf7'>{data['avg_back']:.0f}<span style='font-size:11px'> 分</span></div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>回到专注平均</div></div>"
        f"<div><div style='font-size:22px;color:#ffcf9a'>{data['detour']:.0f}<span style='font-size:11px'> 分</span></div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>累计绕路</div></div>"
        "</div>"
    )
    return {
        "title": "分心入口雷达",
        "html": head + "".join(rows) +
                "<div style='color:#6f7b91;font-size:10.5px;margin-top:8px;line-height:1.7'>"
                "折返 = 专注中打开娱乐/游戏/沟通/浏览，且在 2 小时内回到专注；绕路从被拉走算起。</div>",
    }


def commands(ctx):
    return [
        {"id": "report", "label": "近 7 天分心报告"},
        {"id": "explain", "label": "统计口径"},
    ]


def run_command(ctx, cmd):
    if cmd == "report":
        today = time.strftime("%Y-%m-%d")
        events = []
        for i in range(7):
            events.extend(_analyze(_sessions(ctx, _shift(today, -i))))
        data = _summary(events)
        if not data["count"]:
            return {"ok": True, "message": "近 7 天没有检测到从专注中离开又返回的折返。"}
        tops = "、".join(
            f"{item['label']} {item['count']} 次（平均 {item['avg_detour']:.0f} 分）"
            for item in data["top"][:4]
        )
        return {"ok": True, "message": (
            f"近 7 天：被打断 {data['count']} 次，累计绕路 {data['detour']:.0f} 分钟，"
            f"回到专注平均 {data['avg_back']:.0f} 分钟。主要入口：{tops}。"
        )}
    if cmd == "explain":
        return {"ok": True, "message": (
            "统计口径：前一段属于开发/阅读/办公，下一段属于娱乐/游戏/沟通/浏览，"
            "间隔不超过 5 分钟，且 2 小时内又回到专注类应用，才算一次折返。"
            "绕路 = 从离开专注到重新专注的总时长；回到专注平均 = 关闭分心应用后到再次专注的间隔。"
        )}
    return {"ok": False, "message": "未知命令"}


def on_digest(ctx, stats):
    day = stats.get("date") or time.strftime("%Y-%m-%d")
    data = _summary(_analyze(_sessions(ctx, day)))
    if not data["count"]:
        return None
    is_today = day == time.strftime("%Y-%m-%d")
    lead = "今天" if is_today else "这一天"
    top = data["top"][0]
    return (f"分心雷达：{lead}从专注里被拉走 {data['count']} 次，累计绕路 "
            f"{data['detour']:.0f} 分钟；最常见入口是「{top['label']}」（{top['count']} 次）。")