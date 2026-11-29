"""时间胶囊：回看几天前同一时刻的你在做什么，并把此刻封存下来。"""

import time

PLUGIN = {
    "id": "time_capsule",
    "name": "时间胶囊",
    "version": "1.0",
    "author": "时迹内置",
    "description": "找到 7/3/1 天前同一时刻的前台应用，做一次跨时间的对照；也可以一键封存此刻，留给以后打开。",
}

OFFSETS = (7, 3, 1)


def _label(app):
    try:
        from screentrace.util import app_label
        return app_label(app)
    except Exception:
        return (app or "").replace(".exe", "") or "未知"


def _shift(day, n):
    import datetime
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _day_start(day):
    y, m, d = [int(x) for x in day.split("-")]
    return time.mktime((y, m, d, 0, 0, 0, 0, 0, -1))


def _sessions(ctx, day):
    rows = ctx.db.q(
        "SELECT app, title, category, start_ts, end_ts, secs FROM sessions "
        "WHERE day = ? ORDER BY start_ts ASC",
        (day,),
    )
    return [dict(r) for r in rows]


def _find_at(sessions, target_ts, tolerance=2700):
    best, best_diff = None, None
    for row in sessions:
        start = float(row["start_ts"])
        end = float(row["end_ts"])
        if start <= target_ts <= end:
            return row, 0.0
        diff = min(abs(start - target_ts), abs(end - target_ts))
        if best_diff is None or diff < best_diff:
            best, best_diff = row, diff
    if best is not None and best_diff is not None and best_diff <= tolerance:
        return best, best_diff
    return None, None


def _echo_at(ctx, now_ts):
    lt = time.localtime(now_ts)
    day = time.strftime("%Y-%m-%d", lt)
    seconds = lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec
    for offset in OFFSETS:
        target_day = _shift(day, -offset)
        sessions = _sessions(ctx, target_day)
        if not sessions:
            continue
        found, _ = _find_at(sessions, _day_start(target_day) + seconds)
        if found:
            return {
                "offset": offset,
                "day": target_day,
                "app": found.get("app", ""),
                "label": _label(found.get("app", "")),
                "title": found.get("title", ""),
                "secs": float(found.get("secs") or 0),
                "ts": float(found.get("start_ts") or 0),
            }
    return None


def _anchor_today(ctx, now_ts):
    """有活跃窗口就用此刻；空闲时用今天最后一次活跃时间，避免胶囊在夜间失效。"""
    snap = ctx.snapshot() or {}
    if snap.get("current"):
        return now_ts
    day = time.strftime("%Y-%m-%d", time.localtime(now_ts))
    row = ctx.db.q1("SELECT MAX(end_ts) AS ts FROM sessions WHERE day = ?", (day,))
    if row and row["ts"]:
        return max(0.0, float(row["ts"]) - 60)
    return now_ts


def _today_recent(ctx, now_ts):
    cur = (ctx.snapshot() or {}).get("current")
    if cur:
        return {
            "app": cur.get("app", ""), "label": _label(cur.get("app", "")),
            "title": cur.get("title", ""), "ts": float(cur.get("start_ts") or now_ts),
            "live": True,
        }
    day = time.strftime("%Y-%m-%d", time.localtime(now_ts))
    found, diff = _find_at(_sessions(ctx, day), now_ts, tolerance=7200)
    if not found:
        return None
    return {
        "app": found.get("app", ""), "label": _label(found.get("app", "")),
        "title": found.get("title", ""), "ts": float(found.get("start_ts") or 0),
        "live": False, "diff": diff,
    }


def _hm(ts):
    return time.strftime("%H:%M", time.localtime(ts)) if ts else "--:--"


def _short(text, limit=72):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _fmt_secs(sec):
    sec = int(max(0, sec or 0))
    if sec >= 3600:
        return f"{sec // 3600} 小时 {sec % 3600 // 60} 分"
    return f"{max(1, sec // 60)} 分钟"


def _echo_text(echo):
    if not echo:
        return ""
    return (f"{echo['offset']} 天前的这个时刻（{_hm(echo['ts'])}），"
            f"你在「{echo['label']}」——{_short(echo['title']) or '停留'}，持续 {_fmt_secs(echo['secs'])}。")


def _capsules(ctx):
    data = ctx.kv_get("capsules", [])
    return data if isinstance(data, list) else []


def _is_demo(ctx):
    try:
        return bool(ctx.app.demo_active())
    except Exception:
        return False


def widget(ctx):
    now = time.time()
    echo = _echo_at(ctx, _anchor_today(ctx, now))
    recent = _today_recent(ctx, now)
    caps = _capsules(ctx)
    if echo:
        main = (
            "<div style='display:flex;align-items:center;gap:8px;font-size:10px;letter-spacing:2px;color:#8b96ad'>"
            f"<span class='dot' style='background:#B79CFF'></span>{echo['offset']} 天前的这个时刻</div>"
            f"<div style='font-size:17px;line-height:1.75;color:#e8edf7;margin:10px 0 6px'>"
            f"你在「{_esc(echo['label'])}」——{_esc(_short(echo['title']) or '停留')}</div>"
            f"<div style='font-size:11px;color:#8b96ad'>{_hm(echo['ts'])} 开始 · 持续 {_fmt_secs(echo['secs'])}</div>"
        )
    else:
        main = ("<div style='font-size:13px;color:#c6cede;line-height:1.8'>时间还不够长。<br>"
                "<span style='color:#8b96ad;font-size:11px'>再过三天或七天，这里会打开一封来自过去的回声。</span></div>")
    if recent:
        live = "此刻" if recent.get("live") else f"今天最近一次（{_hm(recent['ts'])}）"
        title = str(recent.get("title") or "").strip()
        suffix = ""
        if title and title.lower() != str(recent.get("label") or "").strip().lower():
            suffix = " · " + _esc(_short(title, 40))
        today_line = (f"<div style='margin-top:12px;padding-top:10px;border-top:1px solid rgba(255,255,255,.06);"
                      "font-size:11px;color:#8b96ad;line-height:1.7'>"
                      f"{live}：<b style='color:#c6cede'>{_esc(recent['label'])}</b>{suffix}</div>")
    else:
        today_line = ("<div style='margin-top:12px;padding-top:10px;border-top:1px solid rgba(255,255,255,.06);"
                      "font-size:11px;color:#8b96ad'>此刻没有活跃窗口，屏幕是安静的。</div>")
    if caps:
        last = caps[0]
        caps_line = (f"<div style='margin-top:8px;font-size:10.5px;color:#6f7b91'>"
                     f"已封存 {len(caps)} 个时刻 · 最近：{_hm(last.get('ts'))} {_esc(last.get('label', ''))}</div>")
    else:
        caps_line = "<div style='margin-top:8px;font-size:10.5px;color:#6f7b91'>还没有封存过时刻。</div>"
    if _is_demo(ctx):
        action = ("<div style='margin-top:10px;font-size:10.5px;color:#6f7b91'>"
                  "演示模式下不封存；清除演示数据后即可使用。</div>")
        js = ""
    else:
        action = ("<div style='margin-top:10px'>"
                  "<button data-tc-capture='1' style='padding:5px 11px;border-radius:9px;border:1px solid rgba(183,156,255,.4);"
                  "background:rgba(183,156,255,.14);color:#e1d8ff;font-size:11px;cursor:pointer'>封存此刻</button>"
                  "</div>")
        js = """
    const btn = container.querySelector('[data-tc-capture]');
    if (btn) btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'time_capsule', command: 'capture'}});
        toast(r.message || '已封存', r.ok ? 'ok' : 'err');
        if (r.ok) setTimeout(() => location.reload(), 650);
      } catch (e) { toast(e.message, 'err'); }
      finally { btn.disabled = false; }
    });
    """
    html = main + today_line + caps_line + action
    return {"title": "时间胶囊", "html": html, "js": js}


def _capture(ctx):
    if _is_demo(ctx):
        return {"ok": False, "message": "演示模式下不封存时刻；清除演示数据后再试。"}
    now = time.time()
    snap = ctx.snapshot() or {}
    cur = snap.get("current")
    if cur:
        entry = {
            "app": cur.get("app", ""), "label": _label(cur.get("app", "")),
            "title": cur.get("title", ""), "category": cur.get("category", ""),
            "secs": float(cur.get("secs") or max(0, now - float(cur.get("start_ts") or now))),
            "ts": now, "source": "live",
        }
    else:
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        rows = _sessions(ctx, day)
        if not rows:
            return {"ok": False, "message": "此刻没有可封存的窗口，先让屏幕亮一会儿吧。"}
        last = rows[-1]
        entry = {
            "app": last.get("app", ""), "label": _label(last.get("app", "")),
            "title": last.get("title", ""), "category": last.get("category", ""),
            "secs": float(last.get("secs") or 0),
            "ts": now, "source": "last",
        }
    caps = [entry] + _capsules(ctx)
    ctx.kv_set("capsules", caps[:30])
    return {"ok": True, "message": f"已封存 {_hm(now)} · {entry['label']} · {_short(entry['title'], 30)}"}


def commands(ctx):
    return [
        {"id": "capture", "label": "封存此刻"},
        {"id": "recent", "label": "最近封存"},
        {"id": "echo", "label": "打开回声"},
    ]


def run_command(ctx, cmd):
    if cmd == "capture":
        return _capture(ctx)
    if cmd == "recent":
        caps = _capsules(ctx)
        if not caps:
            return {"ok": False, "message": "还没有封存过时刻。"}
        lines = []
        for item in caps[:5]:
            lines.append(f"{_hm(item.get('ts'))} · {item.get('label', '')} · {_short(item.get('title'), 40)}")
        return {"ok": True, "message": "最近封存：\n" + "\n".join(lines)}
    if cmd == "echo":
        echo = _echo_at(ctx, _anchor_today(ctx, time.time()))
        if not echo:
            return {"ok": True, "message": "时间还不够长，暂时没有可对照的回声。"}
        return {"ok": True, "message": _echo_text(echo)}
    return {"ok": False, "message": "未知命令"}


def on_digest(ctx, stats):
    day = stats.get("date") or time.strftime("%Y-%m-%d")
    today = time.strftime("%Y-%m-%d")
    caps = [c for c in _capsules(ctx) if _hm(c.get("ts")) and time.strftime("%Y-%m-%d", time.localtime(float(c.get("ts") or 0))) == day]
    if caps:
        last = caps[0]
        return (f"时间胶囊：今天封存了 {len(caps)} 个时刻，最近一次是 {_hm(last.get('ts'))} "
                f"的「{last.get('label', '')}」。")
    if day == today:
        echo = _echo_at(ctx, _anchor_today(ctx, time.time()))
        if echo:
            return (f"时间胶囊：{echo['offset']} 天前的这个时间，你在「{echo['label']}」"
                    f"（{_short(echo['title'], 48)}），持续 {_fmt_secs(echo['secs'])}。")
    return None