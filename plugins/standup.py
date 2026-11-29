"""站会助手：一键生成“昨天/本周我做了什么”的总结。"""

import time

PLUGIN = {
    "id": "standup",
    "name": "站会助手",
    "version": "1.0",
    "author": "时迹内置",
    "description": "在插件工坊里点一下，就把昨天或本周的时间账本总结出来，可直接贴进日报。",
}


def _fmt(sec):
    sec = int(sec or 0)
    h, m = divmod(sec // 60, 60)
    return f"{h} 小时 {m} 分" if h else f"{m} 分钟"


def _day_text(stats):
    if not stats.get("has_data"):
        return None
    apps = "、".join(f"{a['label']} {_fmt(a['secs'])}" for a in (stats.get("apps") or [])[:4])
    cats = "、".join(f"{c['category']} {_fmt(c['secs'])}" for c in (stats.get("cats") or [])[:3])
    blocks = stats.get("deep_blocks") or []
    block_txt = ""
    if blocks:
        block_txt = "；专注块：" + "、".join(
            f"{int(b['minutes'])} 分钟（{'/'.join(b['apps'][:2])}）" for b in blocks[:3]
        )
    return f"{stats['date']}：活跃 {_fmt(stats['active_sec'])}。应用：{apps}。分类：{cats}{block_txt}。"


def commands(ctx):
    return [
        {"id": "yesterday", "label": "生成昨日小结"},
        {"id": "week", "label": "生成本周小结"},
    ]


def run_command(ctx, command_id):
    if command_id == "yesterday":
        day = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        stats = ctx.day_stats(day)
        text = _day_text(stats)
        if not text:
            return {"ok": False, "message": "昨天没有足够的数据"}
        ctx.notify("站会助手 · 昨日小结", text[:180])
        return {"ok": True, "message": text}
    if command_id == "week":
        lines = []
        total = 0.0
        for i in range(7):
            day = time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400))
            stats = ctx.day_stats(day)
            if stats.get("has_data"):
                total += stats["active_sec"]
                lines.append(
                    f"{day}：{_fmt(stats['active_sec'])}，"
                    f"{(stats.get('apps') or [{}])[0].get('label', '')}"
                )
        if not lines:
            return {"ok": False, "message": "本周还没有足够的数据"}
        text = f"本周共活跃 {_fmt(total)}，覆盖 {len(lines)} 天。\n" + "\n".join(lines)
        ctx.notify("站会助手 · 本周小结", f"本周共活跃 {_fmt(total)}，覆盖 {len(lines)} 天。")
        return {"ok": True, "message": text}
    return {"ok": False, "message": "未知命令"}