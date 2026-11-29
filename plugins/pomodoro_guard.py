"""番茄守卫：连续专注过久时提醒起身，不打断短任务。"""

import time

PLUGIN = {
    "id": "pomodoro_guard",
    "name": "番茄守卫",
    "version": "1.0",
    "author": "时迹内置",
    "description": "连续使用超过 45 分钟时提醒你起身活动，30 分钟内不重复打扰。",
}

LIMIT_MIN = 45
COOLDOWN_MIN = 30


def on_tick(ctx):
    snap = ctx.snapshot()
    if snap.get("paused") or snap.get("idle") or not snap.get("current"):
        return
    secs = snap["current"].get("secs", 0)
    if secs < LIMIT_MIN * 60:
        return
    now = time.time()
    last = float(ctx.kv_get("last_notice", 0) or 0)
    if now - last < COOLDOWN_MIN * 60:
        return
    ctx.kv_set("last_notice", now)
    ctx.kv_set("longest", max(float(ctx.kv_get("longest", 0) or 0), secs))
    ctx.notify("番茄守卫", f"连续专注 {int(secs // 60)} 分钟了，起身走两步会更好。")
    ctx.log(f"提醒起身，连续 {int(secs // 60)} 分钟")


def on_digest(ctx, stats):
    longest = stats.get("longest_block_min") or 0
    if longest >= LIMIT_MIN:
        return f"番茄守卫：今天最长一次连续专注 {int(longest)} 分钟，记得给身体留一点空档。"
    return None