"""时间明信片：把今天的一句话印成一张小卡片。"""

import html

PLUGIN = {
    "id": "daily_postcard",
    "name": "时间明信片",
    "version": "1.0",
    "author": "时迹内置",
    "description": "用今天的真实数据生成一张明信片：一句话 + 健康分 + 最主要的投入。",
}


def _fmt(sec):
    sec = int(sec or 0)
    h, m = divmod(sec // 60, 60)
    return f"{h} 小时 {m} 分" if h else f"{m} 分钟"


def widget(ctx):
    stats = ctx.day_stats()
    if not stats.get("has_data"):
        html_body = "<div style='color:#8b96ad;font-size:12px'>等今天记录几分钟，这里会出现一张只属于你的明信片。</div>"
        return {"title": "时间明信片", "html": html_body}
    top = (stats.get("apps") or [{}])[0]
    score = int(round((stats.get("score") or {}).get("total", 0) or 0))
    one = (
        f"今天把 {_fmt(top.get('secs', 0))} 留给了「{top.get('label', '屏幕')}」，"
        f"健康分 {score}。"
    )
    html_body = (
        "<div style='border-radius:16px;padding:18px;background:"
        "radial-gradient(120% 120% at 0% 0%, rgba(110,168,254,.22), rgba(94,224,192,.12) 45%, rgba(183,156,255,.16));"
        "border:1px solid rgba(255,255,255,.08)'>"
        f"<div style='font-size:11px;letter-spacing:2px;color:#9aa4b8'>{stats['date']} · 时迹</div>"
        f"<div style='font-size:18px;line-height:1.7;margin:12px 0 14px;color:#e8edf7'>{html.escape(one)}</div>"
        "<div style='display:flex;gap:16px;font-size:12px;color:#9aa4b8'>"
        f"<span>活跃 {_fmt(stats['active_sec'])}</span>"
        f"<span>最长专注 {int(stats.get('longest_block_min', 0))} 分</span>"
        f"<span>切换 {stats.get('switches', 0)} 次</span>"
        "</div></div>"
    )
    return {"title": "时间明信片", "html": html_body}