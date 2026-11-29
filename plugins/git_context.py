"""项目账本：从 IDE 窗口标题里认出项目，按项目累计今天的投入时间。"""

import time

PLUGIN = {
    "id": "git_context",
    "name": "项目账本",
    "version": "1.0",
    "author": "时迹内置",
    "description": "从 VS Code / Cursor / IDEA 的窗口标题提取项目名，按项目统计今天投入的时间。",
}

IDE_APPS = {
    "code.exe", "cursor.exe", "devenv.exe", "idea64.exe", "pycharm64.exe",
    "webstorm64.exe", "goland64.exe", "clion64.exe", "rider64.exe",
    "qoder cn.exe", "qoder.exe",
}
SUFFIXES = [
    " - visual studio code", " - cursor", " - intellij idea", " - pycharm",
    " - webstorm", " - goland", " - clion", " - rider", " - qoder",
]


def _project_of(title: str) -> str | None:
    t = (title or "").strip()
    if not t:
        return None
    low = t.lower()
    for suffix in SUFFIXES:
        if low.endswith(suffix):
            t = t[: -len(suffix)].strip()
            break
    if " – " in t:
        return t.split(" – ")[0].strip()[:60] or None
    if " - " in t:
        parts = [p.strip() for p in t.split(" - ") if p.strip()]
        if len(parts) >= 2:
            return parts[-1][:60]
        if parts:
            return parts[0][:60]
    return None


def on_session(ctx, session):
    app = (session.get("app") or "").lower()
    if app not in IDE_APPS or session.get("secs", 0) < 30:
        return
    project = _project_of(session.get("title", ""))
    if not project or project.lower() in {"welcome", "欢迎", "settings", "设置"}:
        return
    today = time.strftime("%Y-%m-%d")
    data = ctx.kv_get("projects", {}) or {}
    if not isinstance(data, dict):
        data = {}
    day = data.get(today, {})
    day[project] = round(day.get(project, 0) + session["secs"], 1)
    if len(day) > 40:
        day = dict(sorted(day.items(), key=lambda kv: kv[1], reverse=True)[:40])
    data = {today: day}
    ctx.kv_set("projects", data)


def widget(ctx):
    today = time.strftime("%Y-%m-%d")
    data = ctx.kv_get("projects", {}) or {}
    day = data.get(today, {}) if isinstance(data, dict) else {}
    if not day:
        return {
            "title": "项目账本",
            "html": "<div style='color:#8b96ad;font-size:12px'>今天还没有在 IDE 里打开的记录。</div>",
        }
    total = sum(day.values()) or 1
    rows = []
    for name, secs in sorted(day.items(), key=lambda kv: kv[1], reverse=True)[:6]:
        pct = int(secs / total * 100)
        minutes = int(secs // 60)
        rows.append(
            "<div style='margin:7px 0'>"
            f"<div style='display:flex;justify-content:space-between;font-size:12px;color:#c6cede'>"
            f"<span>{_esc(name)}</span><span style='color:#8b96ad'>{minutes} 分</span></div>"
            "<div style='height:5px;border-radius:5px;background:rgba(255,255,255,.08);overflow:hidden;margin-top:4px'>"
            f"<div style='height:5px;width:{pct}%;border-radius:5px;background:linear-gradient(90deg,#6EA8FE,#5EE0C0)'></div>"
            "</div></div>"
        )
    return {"title": "项目账本", "html": "".join(rows)}


def on_digest(ctx, stats):
    today = stats.get("date") or time.strftime("%Y-%m-%d")
    data = ctx.kv_get("projects", {}) or {}
    day = data.get(today, {}) if isinstance(data, dict) else {}
    if not day:
        return None
    top = sorted(day.items(), key=lambda kv: kv[1], reverse=True)[0]
    return f"项目账本：今天在「{top[0]}」上投入了 {int(top[1] // 60)} 分钟。"


def _esc(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))