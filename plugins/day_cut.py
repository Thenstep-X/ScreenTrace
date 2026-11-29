"""今日片单：把一天的屏幕时间剪成一张电影海报。

只读会话聚合（应用、分类、切换、专注块、深夜分钟），
不读截图文件、不读 OCR 全文、不联网。
"""
from __future__ import annotations

import html
import random

PLUGIN = {
    "id": "day_cut",
    "name": "今日片单",
    "version": "1.0",
    "author": "时迹",
    "description": "把今天剪成一张电影海报：片名、类型、片长、主演与一句影评。只读会话表。",
}

_TITLE_POOLS = {
    "late": ["《午夜场》", "《凌晨以后》", "《夜航》", "《灯还亮着》", "《夜戏》"],
    "switch": ["《四十次转身》", "《碎片风暴》", "《切换之间》", "《注意力过山车》", "《跳切》"],
    "deep": ["《深水区》", "《一口气》", "《沉入》", "《长镜头》", "《不被打断的下午》"],
    "leisure": ["《公路片》", "《漫游者》", "《今日逃亡》", "《沙发上的远方》"],
    "plain": ["《一天的形状》", "《屏幕上的漂流》", "《未完待续》", "《普通的一天》"],
}

_COLORS = {
    "开发": "#6EA8FE", "阅读": "#5EE0C0", "办公": "#F5B45E", "沟通": "#B79CFF",
    "浏览": "#67C7F5", "娱乐": "#FF7FA3", "游戏": "#FF8A5C", "系统": "#8B96AD",
    "其他": "#64748B",
}


def _esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def _short(value, limit=14) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _traits(stats: dict) -> dict:
    apps = stats.get("apps") or []
    cats = stats.get("cats") or []
    active = float(stats.get("active_sec") or 0)
    deep = float(stats.get("deep_minutes") or 0)
    switches = int(stats.get("switches") or 0)
    late = float(stats.get("late_minutes") or 0)
    score = float((stats.get("score") or {}).get("total") or 0)
    leisure = sum(float(c.get("secs") or 0) for c in cats
                  if c.get("category") in ("娱乐", "游戏", "浏览")) / max(active, 1)
    return {
        "active": active,
        "active_min": round(active / 60),
        "deep": deep,
        "deep_ratio": deep / max(active / 60, 1),
        "switches": switches,
        "late": late,
        "score": score,
        "leisure": leisure,
        "top_app": apps[0]["label"] if apps else "屏幕",
        "cast": [a["label"] for a in apps[:3]],
        "sessions": int(stats.get("session_count") or 0),
        "longest": float(stats.get("longest_block_min") or 0),
        "switch_tax": float(stats.get("switch_tax_min") or 0),
        "top_cat": (cats[0].get("category") if cats else "其他") or "其他",
        "date": str(stats.get("date") or ""),
    }


def _identity(stats: dict, variant: int) -> dict:
    t = _traits(stats)
    if t["late"] >= 30:
        pool, genre = _TITLE_POOLS["late"], "黑色电影 / 夜场"
    elif t["switches"] >= 40:
        pool, genre = _TITLE_POOLS["switch"], "动作 / 悬疑"
    elif t["deep"] >= 45:
        pool, genre = _TITLE_POOLS["deep"], "纪录片 / 剧情"
    elif t["leisure"] >= 0.38:
        pool, genre = _TITLE_POOLS["leisure"], "喜剧 / 公路"
    else:
        pool, genre = _TITLE_POOLS["plain"], "生活流 / 散文电影"
    if t["active"] < 3600:
        rating = "点映场 · 样本不足"
    elif t["score"] >= 85:
        rating = "★★★★★"
    elif t["score"] >= 70:
        rating = "★★★★☆"
    elif t["score"] >= 55:
        rating = "★★★☆☆"
    else:
        rating = "★★☆☆☆"
    rng = random.Random(f"{t['date']}|{variant}|{t['top_app']}")
    title = rng.choice(pool)
    if t["active"] >= 3600 and rng.random() < 0.28:
        title = f"《与{_short(t['top_app'], 10)}共处的一天》"
    if t["active"] < 1800:
        title = "《片头留白》"
        genre = "待开机"
        rating = "未定级"
    if t["late"] >= 30:
        cert = "夜场 · 建议 23:00 前散场"
    elif t["switches"] >= 40:
        cert = "PG-13 · 高切换"
    elif t["deep"] >= 45:
        cert = "PG · 长镜头"
    else:
        cert = "PG · 日常"
    if t["deep"] >= 45:
        review = "长镜头撑住了整部片。"
    elif t["switches"] >= 40:
        review = "剪辑很碎，但每一帧都是你。"
    elif t["late"] >= 30:
        review = "夜戏偏多，给明天留一点光。"
    elif t["leisure"] >= 0.38:
        review = "有点公路片气质，逃离也是一种叙事。"
    else:
        review = "普通的一天，也值得一个片尾。"
    if t["active"] < 1800:
        review = "今天还没开机，片头字幕先留白。"
    return {**t, "title": title, "genre": genre, "rating": rating,
            "cert": cert, "review": review}


def _frames(stats: dict) -> str:
    timeline = stats.get("timeline") or []
    if not timeline:
        return "".join("<span class='dc-frame' style='background:#1b2336'></span>" for _ in range(12))
    start = min(float(seg.get("start") or 0) for seg in timeline)
    end = max(float(seg.get("end") or 0) for seg in timeline)
    span = max(end - start, 1.0)
    parts = []
    for i in range(12):
        a = start + span * i / 12
        b = start + span * (i + 1) / 12
        best, overlap = None, 0.0
        for seg in timeline:
            ov = min(b, float(seg.get("end") or 0)) - max(a, float(seg.get("start") or 0))
            if ov > overlap:
                best, overlap = seg, ov
        if best is None:
            parts.append("<span class='dc-frame' style='background:#1b2336'></span>")
        else:
            color = _COLORS.get(best.get("category"), "#64748B")
            tip = f"{a:.0f}–{b:.0f} 分 · {_short(best.get('label'), 12)}"
            parts.append(
                f"<span class='dc-frame' style='background:{color}' title='{_esc(tip)}'></span>"
            )
    return "".join(parts)


def _poster(stats: dict, variant: int) -> str:
    d = _identity(stats, variant)
    cast = " / ".join(_esc(x) for x in d["cast"]) or "尚未开机"
    return f"""
<style>
.dc-card{{font-family:var(--sans, "Segoe UI", "Microsoft YaHei", sans-serif);}}
.dc-poster{{position:relative;overflow:hidden;border-radius:14px;padding:18px 18px 14px;
  background:
    radial-gradient(120% 160% at 0% 0%, rgba(110,168,254,.24), transparent 58%),
    radial-gradient(120% 160% at 100% 100%, rgba(255,127,163,.16), transparent 55%),
    #0b111d;
  border:1px solid rgba(255,255,255,.1);}}
.dc-kicker{{font-size:9.5px;letter-spacing:2.4px;color:#8b96ad;text-transform:uppercase;display:flex;gap:8px;align-items:center}}
.dc-kicker b{{color:#5EE0C0;font-weight:600;letter-spacing:1px}}
.dc-title{{font-family:var(--serif, Georgia), "Noto Serif SC", serif;font-size:26px;line-height:1.35;
  margin:10px 0 5px;color:#f2f6ff;letter-spacing:.5px;}}
.dc-genre{{font-size:11.5px;color:#c6cede;letter-spacing:.6px;}}
.dc-rating{{color:#ffcf9a;letter-spacing:2px;font-size:11px;margin-top:7px;}}
.dc-meta{{display:flex;gap:14px;flex-wrap:wrap;margin-top:10px;font-size:10.5px;color:#8b96ad;}}
.dc-meta b{{display:block;color:#e8edf7;font-size:13px;font-weight:600;margin-top:2px}}
.dc-strip{{display:flex;gap:3px;margin:14px 0 10px;height:12px;opacity:.9}}
.dc-frame{{flex:1;border-radius:2px;min-width:3px}}
.dc-cast{{font-size:10.5px;color:#8b96ad;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.dc-cast b{{color:#cfd7e6;font-weight:500}}
.dc-actions{{display:flex;gap:8px;margin-top:12px}}
.dc-btn{{padding:6px 12px;border-radius:9px;border:1px solid rgba(122,162,255,.4);
  background:rgba(122,162,255,.12);color:#dbe7ff;font-size:11px;cursor:pointer;}}
.dc-btn:hover{{background:rgba(122,162,255,.22)}}
.dc-btn.alt{{border-color:rgba(94,224,192,.35);background:rgba(94,224,192,.1);color:#d7fff5}}
.dc-note{{margin-top:10px;font-size:10px;color:#6f7b91;line-height:1.7}}
</style>
<div class="dc-card">
  <div class="dc-poster">
    <div class="dc-kicker"><b>NOW SHOWING</b><span>{_esc(d['date'])}</span><span>·</span><span>本地首映</span></div>
    <div class="dc-title">{_esc(d['title'])}</div>
    <div class="dc-genre">{_esc(d['genre'])} · {_esc(d['cert'])}</div>
    <div class="dc-rating">{_esc(d['rating'])}</div>
    <div class="dc-meta">
      <div>片长<b>{d['active_min']} 分钟</b></div>
      <div>场次<b>{d['sessions']}</b></div>
      <div>跳切<b>{d['switches']}</b></div>
      <div>最佳镜头<b>{round(d['longest'])} 分钟</b></div>
    </div>
    <div class="dc-strip">{_frames(stats)}</div>
    <div class="dc-cast">主演 <b>{cast}</b></div>
  </div>
  <div class="dc-actions">
    <button class="dc-btn" data-dc-recut>重剪一版</button>
    <button class="dc-btn alt" data-dc-review>看影评</button>
  </div>
  <div class="dc-note">导演：你 · 编剧：时迹 · 素材只来自本机会话表，不读取截图与 OCR 原文。</div>
</div>
"""


def _js() -> str:
    return """
    const recut = container.querySelector('[data-dc-recut]');
    if (recut) recut.addEventListener('click', async () => {
      recut.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'day_cut', command: 'recut'}});
        toast(r.message || '正在重剪', r.ok ? 'ok' : 'err');
        if (r.ok) setTimeout(() => location.reload(), 500);
      } catch (e) { toast(e.message, 'err'); }
      finally { recut.disabled = false; }
    });
    const review = container.querySelector('[data-dc-review]');
    if (review) review.addEventListener('click', async () => {
      review.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'day_cut', command: 'premiere'}});
        if (!r.ok) { toast(r.message || '放映失败', 'err'); return; }
        if (r.message && r.message.length > 120 && typeof openModal === 'function') {
          openModal({title: '今日片单 · 影评', sub: '时迹 · 本机生成', narrow: true,
            body: `<div class="code-box" style="white-space:pre-wrap;line-height:1.9">${esc(r.message)}</div>`});
        } else {
          toast(r.message || '已放映', 'ok');
        }
      } catch (e) { toast(e.message, 'err'); }
      finally { review.disabled = false; }
    });
    """


def widget(ctx):
    stats = ctx.day_stats()
    variant = int(ctx.kv_get("variant", 0) or 0)
    return {"title": "今日片单", "html": _poster(stats, variant), "js": _js()}


def commands(ctx):
    return [
        {"id": "premiere", "label": "放映今日片单"},
        {"id": "recut", "label": "重剪今日片名"},
    ]


def _review_text(stats: dict, variant: int) -> str:
    d = _identity(stats, variant)
    cast = "、".join(d["cast"]) or "尚未开机"
    return "\n".join([
        f"{d['title']}  ·  {d['genre']}",
        f"片长 {d['active_min']} 分钟 · {d['sessions']} 场 · {d['rating']} · {d['cert']}",
        f"主演：{cast}",
        f"最佳镜头：{round(d['longest'])} 分钟连续专注",
        f"剪辑：{d['switches']} 次切换，切换税约 {round(d['switch_tax'])} 分钟",
        f"影评：{d['review']}",
        "片尾字幕：所有素材只来自本机会话表，未读取截图与 OCR 原文。",
    ])


def run_command(ctx, cmd):
    variant = int(ctx.kv_get("variant", 0) or 0)
    if cmd == "recut":
        ctx.kv_set("variant", variant + 1)
        d = _identity(ctx.day_stats(), variant + 1)
        return {"ok": True, "message": f"重剪完成：{d['title']} · {d['genre']}"}
    if cmd == "premiere":
        return {"ok": True, "message": _review_text(ctx.day_stats(), variant)}
    return {"ok": False, "message": f"未知命令：{cmd}"}


def on_digest(ctx, stats):
    variant = int(ctx.kv_get("variant", 0) or 0)
    d = _identity(stats, variant)
    return f"今日片单：{d['title']} · {d['genre']} · {d['rating']}"
