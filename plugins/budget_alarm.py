"""预算警报：娱乐/游戏等分类超出每日预算时，当天只提醒一次。"""

import time

PLUGIN = {
    "id": "budget_alarm",
    "name": "预算警报",
    "version": "1.0",
    "author": "时迹内置",
    "description": "读取设置里的分类预算，超出后当天提醒一次，避免无声超支。",
}


def _state(ctx):
    today = time.strftime("%Y-%m-%d")
    if ctx.kv_get("day") != today:
        ctx.kv_set("day", today)
        ctx.kv_set("notified", [])
        ctx.kv_set("last_check", 0)
    return today, list(ctx.kv_get("notified", []) or [])


def on_tick(ctx):
    now = time.time()
    last = float(ctx.kv_get("last_check", 0) or 0)
    if now - last < 300:
        return
    today, notified = _state(ctx)
    ctx.kv_set("last_check", now)
    stats = ctx.day_stats(today)
    changed = False
    for item in stats.get("budgets", []):
        if not item.get("over"):
            continue
        cat = item["category"]
        if cat in notified:
            continue
        notified.append(cat)
        changed = True
        over = int(item["used_min"] - item["budget_min"])
        ctx.notify("预算警报", f"{cat}今天超出预算 {over} 分钟。要不要先离开屏幕十分钟？")
        ctx.log(f"{cat} 超出预算 {over} 分钟")
    if changed:
        ctx.kv_set("notified", notified)


def widget(ctx):
    stats = ctx.day_stats()
    rows = []
    for item in stats.get("budgets", []):
        pct = min(100, int(item["ratio"] * 100))
        color = "#FF7FA3" if item["over"] else item["color"]
        rows.append(
            f"<div style='margin:6px 0'><div style='display:flex;justify-content:space-between;"
            f"font-size:12px;color:#9aa4b8'><span>{item['category']}</span>"
            f"<span>{int(item['used_min'])}/{int(item['budget_min'])} 分</span></div>"
            f"<div style='height:6px;border-radius:6px;background:rgba(255,255,255,.08);overflow:hidden'>"
            f"<div style='height:6px;width:{pct}%;background:{color};border-radius:6px'></div></div></div>"
        )
    html = "".join(rows) or "<div style='color:#8b96ad;font-size:12px'>还没有设置分类预算</div>"
    return {"title": "预算警报", "html": html}