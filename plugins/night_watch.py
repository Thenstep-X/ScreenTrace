"""深夜守护：22:45 之后仍在活跃时，每隔半小时轻声提醒收尾。"""

import time

PLUGIN = {
    "id": "night_watch",
    "name": "深夜守护",
    "version": "1.0",
    "author": "时迹内置",
    "description": "深夜仍在使用电脑时，每隔 30 分钟提醒一次收尾；不会重复轰炸。",
}

QUIET_START = (22, 45)
COOLDOWN_MIN = 30
COUNTER_KEY = "night_count"


def _night_now():
    lt = time.localtime()
    return lt.tm_hour >= 23 or (lt.tm_hour == 22 and lt.tm_min >= 45) or lt.tm_hour < 6


def on_tick(ctx):
    if not _night_now():
        return
    snap = ctx.snapshot()
    if snap.get("paused") or snap.get("idle"):
        return
    now = time.time()
    last = float(ctx.kv_get("last_notice", 0) or 0)
    if now - last < COOLDOWN_MIN * 60:
        return
    ctx.kv_set("last_notice", now)
    today = time.strftime("%Y-%m-%d")
    if ctx.kv_get("count_day") != today:
        ctx.kv_set("count_day", today)
        ctx.kv_set(COUNTER_KEY, 0)
    count = int(ctx.kv_get(COUNTER_KEY, 0) or 0) + 1
    ctx.kv_set(COUNTER_KEY, count)
    clock = time.strftime("%H:%M")
    if count == 1:
        msg = f"已经 {clock} 了。今天要不要在这里收个尾？"
    elif count == 2:
        msg = f"{clock} 还在屏幕前。把明天最重要的一件事写下来，然后去休息吧。"
    else:
        msg = f"{clock} 了。深夜的产出通常最贵，明早见。"
    ctx.notify("深夜守护", msg)
    ctx.log(f"深夜提醒 #{count} {clock}")


def on_digest(ctx, stats):
    if float(stats.get("late_minutes") or 0) >= 20:
        return "深夜守护：今天有超过 20 分钟落在 23 点之后，明晚试着提前半小时收尾。"
    return None