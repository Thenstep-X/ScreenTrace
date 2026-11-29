"""专注斋戒：给自己划一段不碰娱乐/社交的窗口，记录破戒与连续守住天数。"""

import time

PLUGIN = {
    "id": "focus_fast",
    "name": "专注斋戒",
    "version": "1.0",
    "author": "时迹内置",
    "description": "自定义每日免打扰窗口；窗口内出现娱乐/游戏/沟通/浏览会记为破戒，并统计连续守住的使用日。",
}

DEFAULT_START = "09:30"
DEFAULT_END = "11:30"
DISTRACT = {"娱乐", "游戏", "沟通", "浏览"}
PRESETS = {
    "morning": ("上午", "09:30", "11:30"),
    "afternoon": ("下午", "14:00", "16:00"),
    "evening": ("夜间", "20:00", "22:00"),
}


def _parse_hm(text, fallback):
    try:
        hh, mm = str(text).split(":")[:2]
        hh, mm = int(hh), int(mm)
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
        return hh, mm
    except Exception:
        return fallback


def _settings(ctx):
    enabled = bool(ctx.kv_get("enabled", True))
    start = str(ctx.kv_get("start", DEFAULT_START))
    end = str(ctx.kv_get("end", DEFAULT_END))
    _parse_hm(start, (9, 30))
    _parse_hm(end, (11, 30))
    return enabled, start, end


def _bounds(day, start, end):
    y, m, d = [int(x) for x in day.split("-")]
    sh, sm = _parse_hm(start, (9, 30))
    eh, em = _parse_hm(end, (11, 30))
    begin = time.mktime((y, m, d, sh, sm, 0, 0, 0, -1))
    finish = time.mktime((y, m, d, eh, em, 0, 0, 0, -1))
    if finish <= begin:
        finish += 86400
    return begin, finish


def _label(app):
    try:
        from screentrace.util import app_label
        return app_label(app)
    except Exception:
        return (app or "").replace(".exe", "") or "未知"


def _shift(day, n):
    import datetime
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _overlap(a1, a2, b1, b2):
    return max(0.0, min(a2, b2) - max(a1, b1))


def _day_data(ctx, day, start, end):
    begin, finish = _bounds(day, start, end)
    rows = ctx.db.q(
        "SELECT app, category, start_ts, end_ts FROM sessions WHERE day = ? ORDER BY start_ts ASC",
        (day,),
    )
    active = 0.0
    distract = 0.0
    by_app = {}
    for row in rows:
        piece = _overlap(float(row["start_ts"]), float(row["end_ts"]), begin, finish)
        if piece <= 0:
            continue
        active += piece
        if row["category"] in DISTRACT:
            distract += piece
            label = _label(row["app"])
            by_app[label] = by_app.get(label, 0.0) + piece
    return {
        "active": active,
        "distract": distract,
        "by_app": sorted(by_app.items(), key=lambda kv: kv[1], reverse=True),
        "window_min": (finish - begin) / 60,
    }


def _streak(ctx, today, start, end, include_today=False):
    streak = 0
    if include_today:
        today_data = _day_data(ctx, today, start, end)
        if today_data["active"] >= 600:
            if today_data["distract"] > 0:
                return 0
            streak += 1
    for i in range(1, 8):
        data = _day_data(ctx, _shift(today, -i), start, end)
        if data["active"] < 600:
            continue
        if data["distract"] <= 0:
            streak += 1
        else:
            break
    return streak


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _button(label, attr_name, value, primary=False):
    style = ("background:rgba(110,168,254,.18);border-color:rgba(110,168,254,.45);color:#dbe8ff"
             if primary else "background:rgba(255,255,255,.04);border-color:rgba(255,255,255,.1);color:#aeb9cc")
    return (f"<button {attr_name}=\"{value}\" style=\"padding:5px 10px;border-radius:9px;border:1px solid;"
            f"font-size:11px;cursor:pointer;{style}\">{label}</button>")


def widget(ctx):
    enabled, start, end = _settings(ctx)
    today = time.strftime("%Y-%m-%d")
    now = time.time()
    begin, finish = _bounds(today, start, end)
    data = _day_data(ctx, today, start, end)
    include_today = enabled and now >= finish
    streak = _streak(ctx, today, start, end, include_today=include_today)
    if not enabled:
        state = "已关闭"
        detail = "打开后，窗口内出现娱乐/社交/浏览会被记录为破戒。"
    elif now < begin:
        state = "等待开始"
        detail = f"还有 {max(0, int((begin - now) / 60))} 分钟进入斋戒窗口。"
    elif now < finish:
        state = "进行中"
        detail = f"还剩 {max(1, int((finish - now) / 60))} 分钟。"
    else:
        state = "今日已结束"
        detail = "明天的同一时间，窗口会再次打开。"
    elapsed_min = data["window_min"]
    if enabled and begin <= now < finish:
        elapsed_min = max(1.0, (min(now, finish) - begin) / 60)
    distract_min = data["distract"] / 60
    adherence = 100.0 if elapsed_min <= 0 else max(0.0, 100 - distract_min / elapsed_min * 100)
    apps = "、".join(f"{label} {secs / 60:.0f} 分" for label, secs in data["by_app"][:3])
    color = "#5EE0C0" if distract_min <= 0 else "#FF7FA3"
    if distract_min > 0:
        verdict = f"破戒 {distract_min:.0f} 分钟"
        if apps:
            verdict += f"（{apps}）"
    elif data["active"] >= 60:
        verdict = "守住了"
    else:
        verdict = "窗口内还没有屏幕活动"
    html = (
        "<div style='display:flex;align-items:center;justify-content:space-between;gap:10px'>"
        f"<div><div style='font-size:20px;color:{color}'>{verdict}</div>"
        f"<div style='font-size:11px;color:#8b96ad;margin-top:3px'>{start} – {end} · {state}</div></div>"
        f"<div style='text-align:right'><div style='font-size:18px;color:#e8edf7'>{adherence:.0f}%</div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>窗口守住率</div></div></div>"
        "<div style='height:6px;border-radius:6px;background:rgba(255,255,255,.07);overflow:hidden;margin:10px 0 8px'>"
        f"<div style='height:6px;border-radius:6px;width:{max(2, min(100, adherence)):.0f}%;"
        "background:linear-gradient(90deg,#6EA8FE,#5EE0C0)'></div></div>"
        f"<div style='font-size:11px;color:#8b96ad;line-height:1.7'>{_esc(detail)}<br>"
        f"连续守住：<b style='color:#c6cede'>{streak}</b> 个使用日</div>"
        "<div style='display:flex;gap:6px;flex-wrap:wrap;margin-top:10px'>"
        + _button("关闭斋戒" if enabled else "开启斋戒", "data-ff-toggle", "1", True)
        + _button("上午", "data-ff-preset", "morning")
        + _button("下午", "data-ff-preset", "afternoon")
        + _button("夜间", "data-ff-preset", "evening")
        + "</div>"
    )
    js = """
    const call = async (cmd) => {
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'focus_fast', command: cmd}});
        toast(r.message || '已更新', r.ok ? 'ok' : 'err');
        setTimeout(() => location.reload(), 650);
      } catch (e) { toast(e.message, 'err'); }
    };
    const toggle = container.querySelector('[data-ff-toggle]');
    if (toggle) toggle.addEventListener('click', () => call('toggle'));
    container.querySelectorAll('[data-ff-preset]').forEach((btn) => {
      btn.addEventListener('click', () => call(btn.getAttribute('data-ff-preset')));
    });
    """
    return {"title": "专注斋戒", "html": html, "js": js}


def commands(ctx):
    return [
        {"id": "status", "label": "查看今日斋戒"},
        {"id": "toggle", "label": "开启 / 关闭"},
        {"id": "morning", "label": "上午窗口"},
        {"id": "afternoon", "label": "下午窗口"},
        {"id": "evening", "label": "夜间窗口"},
    ]


def run_command(ctx, cmd):
    enabled, start, end = _settings(ctx)
    if cmd == "toggle":
        enabled = not enabled
        ctx.kv_set("enabled", enabled)
        if enabled:
            return {"ok": True, "message": f"专注斋戒已开启：{start}–{end}"}
        return {"ok": True, "message": "专注斋戒已关闭"}
    if cmd in PRESETS:
        name, new_start, new_end = PRESETS[cmd]
        ctx.kv_set("enabled", True)
        ctx.kv_set("start", new_start)
        ctx.kv_set("end", new_end)
        ctx.kv_set("preset", cmd)
        return {"ok": True, "message": f"已切换为{name}窗口：{new_start}–{new_end}"}
    if cmd == "status":
        today = time.strftime("%Y-%m-%d")
        data = _day_data(ctx, today, start, end)
        status = "开启" if enabled else "关闭"
        apps = "、".join(f"{label} {secs / 60:.0f} 分" for label, secs in data["by_app"][:3])
        message = (f"斋戒{status} · 窗口 {start}–{end} · 今天窗口内分心 "
                   f"{data['distract'] / 60:.0f} 分钟")
        if apps:
            message += f"（{apps}）"
        message += f" · 此前连续守住 {_streak(ctx, today, start, end)} 个使用日。"
        return {"ok": True, "message": message}
    return {"ok": False, "message": "未知命令"}


def on_digest(ctx, stats):
    day = stats.get("date") or time.strftime("%Y-%m-%d")
    enabled, start, end = _settings(ctx)
    data = _day_data(ctx, day, start, end)
    if data["active"] < 600:
        return None
    if data["distract"] <= 0:
        return f"专注斋戒：{start}–{end} 的窗口守住了。"
    apps = "、".join(f"{label} {secs / 60:.0f} 分" for label, secs in data["by_app"][:2])
    suffix = f"，主要是{apps}" if apps else ""
    return (f"专注斋戒：{start}–{end} 的窗口里出现了 {data['distract'] / 60:.0f} 分钟"
            f"娱乐/社交/浏览{suffix}。")