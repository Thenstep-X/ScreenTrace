"""换乘地图：把一天里应用之间的切换，看成一张有线路和枢纽的交通图。"""

import time

PLUGIN = {
    "id": "transit_map",
    "name": "换乘地图",
    "version": "1.0",
    "author": "时迹内置",
    "description": "统计应用之间的换乘线路、最忙线路与换乘枢纽；不评价好坏，只把注意力的流向画出来。",
}

MAX_GAP_SEC = 300
MIN_SECS = 15
TOP_ROUTES = 4
TOP_HUBS = 5


def _label(app):
    try:
        from screentrace.util import app_label
        return app_label(app)
    except Exception:
        return (app or "").replace(".exe", "") or "未知"


def _shift(day, n):
    import datetime
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _short(text, limit=16):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _sessions(ctx, day):
    rows = ctx.db.q(
        "SELECT app, title, category, start_ts, end_ts, secs FROM sessions "
        "WHERE day = ? ORDER BY start_ts ASC",
        (day,),
    )
    return [dict(r) for r in rows]


def _transitions(sessions):
    routes = {}
    total = 0
    quick = 0
    for prev, cur in zip(sessions, sessions[1:]):
        try:
            prev_end = float(prev.get("end_ts") or 0)
            cur_start = float(cur.get("start_ts") or 0)
            prev_secs = float(prev.get("secs") or 0)
            cur_secs = float(cur.get("secs") or 0)
        except Exception:
            continue
        if prev_secs < MIN_SECS or cur_secs < MIN_SECS:
            continue
        gap = max(0.0, cur_start - prev_end)
        if gap > MAX_GAP_SEC:
            continue
        a, b = _label(prev.get("app")), _label(cur.get("app"))
        if not a or not b or a == b:
            continue
        key = (a, b)
        item = routes.setdefault(key, {
            "from": a, "to": b, "count": 0, "gap": 0.0, "last": 0.0,
        })
        item["count"] += 1
        item["gap"] += gap
        item["last"] = max(item["last"], cur_start)
        total += 1
        if gap <= 60:
            quick += 1
    return routes, total, quick


def _summary(routes, total, quick):
    items = list(routes.values())
    for item in items:
        item["avg_gap"] = item["gap"] / item["count"] if item["count"] else 0
    ranked = sorted(items, key=lambda x: (x["count"], x["last"]), reverse=True)
    hubs = {}
    for item in items:
        hubs[item["from"]] = hubs.get(item["from"], 0) + item["count"]
        hubs[item["to"]] = hubs.get(item["to"], 0) + item["count"]
    hub_list = [{"label": k, "count": v} for k, v in hubs.items()]
    hub_list.sort(key=lambda x: x["count"], reverse=True)
    return {
        "count": total,
        "quick": quick,
        "routes": ranked,
        "hubs": hub_list,
        "route_count": len(items),
        "avg_gap": (sum(i["gap"] for i in items) / total) if total else 0,
    }


def _analyze(ctx, day):
    return _summary(*_transitions(_sessions(ctx, day)))


def _aggregate(ctx, days):
    routes = {}
    total = 0
    quick = 0
    for day in days:
        day_routes, day_total, day_quick = _transitions(_sessions(ctx, day))
        total += day_total
        quick += day_quick
        for key, item in day_routes.items():
            merged = routes.setdefault(key, {
                "from": item["from"], "to": item["to"], "count": 0, "gap": 0.0, "last": 0.0,
            })
            merged["count"] += item["count"]
            merged["gap"] += item["gap"]
            merged["last"] = max(merged["last"], item["last"])
    return _summary(routes, total, quick)


def _route_text(item):
    return f"{item['from']} → {item['to']}"


def _line(item):
    return f"{_route_text(item)}（{item['count']} 次）"


def widget(ctx):
    day = time.strftime("%Y-%m-%d")
    data = _analyze(ctx, day)
    if not data["count"]:
        return {
            "title": "换乘地图",
            "html": ("<div style='color:#8b96ad;font-size:12px;line-height:1.8'>"
                     "今天还没有形成换乘。<br>"
                     "当你在应用之间来回切换时，这里会长出线路和枢纽。</div>"),
        }
    top = data["routes"][:TOP_ROUTES]
    max_count = max(i["count"] for i in top) or 1
    rows = []
    for item in top:
        pct = max(5, int(item["count"] / max_count * 100))
        rows.append(
            "<div style='margin:9px 0'>"
            "<div style='display:flex;justify-content:space-between;font-size:12px;color:#c6cede'>"
            f"<span>{_esc(_short(item['from']))} → {_esc(_short(item['to']))}</span>"
            f"<span style='color:#8b96ad'>{item['count']} 次</span></div>"
            "<div style='height:6px;border-radius:6px;background:rgba(255,255,255,.07);overflow:hidden;margin-top:5px'>"
            "<div style='height:6px;border-radius:6px;"
            f"width:{pct}%;background:linear-gradient(90deg,#6EA8FE,#B79CFF)'></div></div></div>"
        )
    hub_chips = "".join(
        f"<span style='display:inline-block;margin:3px 5px 0 0;padding:3px 8px;border-radius:999px;"
        f"background:rgba(183,156,255,.1);color:#cfc3ff;font-size:10.5px'>"
        f"{_esc(_short(item['label'], 12))} · {item['count']}</span>"
        for item in data["hubs"][:TOP_HUBS]
    )
    head = (
        "<div style='display:flex;gap:18px;margin-bottom:8px'>"
        f"<div><div style='font-size:22px;color:#e8edf7'>{data['count']}</div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>次换乘</div></div>"
        f"<div><div style='font-size:22px;color:#e8edf7'>{data['route_count']}</div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>条线路</div></div>"
        f"<div><div style='font-size:22px;color:#9fd8ff'>{_esc(_short(data['hubs'][0]['label'], 10))}</div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>最忙枢纽</div></div>"
        "</div>"
    )
    return {
        "title": "换乘地图",
        "html": head + "".join(rows) +
                f"<div style='margin-top:10px;font-size:10.5px;color:#8b96ad;line-height:1.7'>"
                f"枢纽：{hub_chips or '暂无'} · 其中 {data['quick']} 次在 1 分钟内完成 · "
                f"平均间隔 {data['avg_gap']:.0f} 秒</div>"
                "<div style='color:#6f7b91;font-size:10.5px;margin-top:6px;line-height:1.7'>"
                "只统计相邻会话、应用不同、间隔 ≤ 5 分钟的换乘；同一应用换标题不算。</div>",
    }


def commands(ctx):
    return [
        {"id": "report", "label": "近 7 天换乘报告"},
        {"id": "explain", "label": "统计口径"},
    ]


def run_command(ctx, cmd):
    if cmd == "report":
        today = time.strftime("%Y-%m-%d")
        data = _aggregate(ctx, [_shift(today, -i) for i in range(7)])
        if not data["count"]:
            return {"ok": True, "message": "近 7 天还没有形成应用之间的换乘。"}
        top_routes = "、".join(_line(item) for item in data["routes"][:4])
        top_hubs = "、".join(f"{h['label']} {h['count']} 次" for h in data["hubs"][:3])
        return {"ok": True, "message": (
            f"近 7 天：换乘 {data['count']} 次，涉及 {data['route_count']} 条线路；"
            f"最忙线路是 {_route_text(data['routes'][0])}（{data['routes'][0]['count']} 次）。"
            f"主要线路：{top_routes}。换乘枢纽：{top_hubs}。"
        )}
    if cmd == "explain":
        return {"ok": True, "message": (
            "换乘 = 相邻两段会话的应用不同、间隔不超过 5 分钟，且两段都不少于 15 秒。"
            "枢纽按每条线路两端的进出次数累计；它描述注意力的流向，不代表效率高低。"
            "同一应用只换窗口标题，不算换乘。"
        )}
    return {"ok": False, "message": "未知命令"}


def on_digest(ctx, stats):
    day = stats.get("date") or time.strftime("%Y-%m-%d")
    data = _analyze(ctx, day)
    if not data["count"]:
        return None
    lead = "今天" if day == time.strftime("%Y-%m-%d") else "这一天"
    route = data["routes"][0]
    hub = data["hubs"][0]
    return (f"换乘地图：{lead}在应用之间换乘 {data['count']} 次，最忙线路是 "
            f"{_route_text(route)}（{route['count']} 次）；换乘枢纽是「{hub['label']}」"
            f"（{hub['count']} 次进出）。")
