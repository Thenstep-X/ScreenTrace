"""语音指令：用 Windows 本机中文识别器执行“开始专注 / 暂停记录 / 生成复盘”等短命令。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

PLUGIN = {
    "id": "voice_command",
    "name": "语音指令",
    "version": "1.0",
    "author": "时迹内置",
    "description": "默认关闭。开启后用 Windows 本机中文语音识别执行开始专注、暂停/恢复记录、生成复盘、打开面板等短命令；音频不落盘、不上传。",
}

FOCUS_MINUTES = 25
OPEN_RETRY_SECONDS = 45.0
MAX_LOG_LINES = 6

ALIASES = {
    "开始专注": "focus_start", "开始专注工作": "focus_start", "开始工作": "focus_start",
    "专注模式": "focus_start",
    "暂停记录": "pause", "暂停": "pause", "停止记录": "pause",
    "恢复记录": "resume", "继续记录": "resume", "继续": "resume",
    "生成复盘": "digest", "生成今日复盘": "digest", "今日总结": "digest", "写复盘": "digest",
    "打开面板": "open", "打开时迹": "open", "打开界面": "open",
    "结束专注": "focus_end", "停止专注": "focus_end",
    "关闭语音": "disable", "停止监听": "disable", "关掉语音": "disable",
}
ACTIONS = {
    "focus_start": "开始专注",
    "focus_end": "结束专注",
    "pause": "暂停记录",
    "resume": "恢复记录",
    "digest": "生成复盘",
    "open": "打开面板",
    "disable": "关闭语音",
}

_LOCK = threading.RLock()
_PROC = None
_READER = None
_STOP = None
_NEXT_RETRY = 0.0
_READY = False
_LAST_TEXT = ""
_LAST_ACTION = ""
_LAST_AT = 0.0
_LAST_CONF = 0.0
_LAST_ERROR = ""
_COMMAND_COUNT = 0
_ACTION_COUNTS = {}
_FOCUS_UNTIL = 0.0
_FOCUS_NOTIFIED = False
_DAY = time.strftime("%Y-%m-%d")
_DIGEST_LOCK = threading.Lock()


def _today():
    return time.strftime("%Y-%m-%d")


def _normalize(text):
    return re.sub(r"[\s，。！？、,.!?;；:：]", "", str(text or ""))


def _canonical(text):
    cleaned = _normalize(text)
    if cleaned in ALIASES:
        return ALIASES[cleaned]
    for alias in sorted(ALIASES, key=len, reverse=True):
        if alias and alias in cleaned:
            return ALIASES[alias]
    return None


def _script_path():
    return Path(__file__).resolve().parent.parent / "assets" / "voice_command.ps1"


def _powershell():
    return shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"


def _reset_day(now=None):
    global _DAY, _COMMAND_COUNT, _ACTION_COUNTS
    day = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
    if day != _DAY:
        _DAY = day
        _COMMAND_COUNT = 0
        _ACTION_COUNTS = {}


def _load_state(ctx):
    global _LAST_TEXT, _LAST_ACTION, _LAST_AT, _LAST_CONF, _COMMAND_COUNT
    global _ACTION_COUNTS, _FOCUS_UNTIL, _FOCUS_NOTIFIED, _DAY
    saved = ctx.kv_get("state") or {}
    if not isinstance(saved, dict):
        return
    _DAY = saved.get("day") or _today()
    _LAST_TEXT = str(saved.get("last_text") or "")
    _LAST_ACTION = str(saved.get("last_action") or "")
    _LAST_AT = float(saved.get("last_at") or 0)
    _LAST_CONF = float(saved.get("last_conf") or 0)
    _COMMAND_COUNT = int(saved.get("count") or 0)
    counts = saved.get("actions")
    _ACTION_COUNTS = counts if isinstance(counts, dict) else {}
    _FOCUS_UNTIL = float(saved.get("focus_until") or 0)
    _FOCUS_NOTIFIED = bool(saved.get("focus_notified") or False)


def _write_state(ctx):
    _reset_day()
    payload = {
        "day": _DAY,
        "last_text": _LAST_TEXT,
        "last_action": _LAST_ACTION,
        "last_at": _LAST_AT,
        "last_conf": round(_LAST_CONF, 3),
        "count": _COMMAND_COUNT,
        "actions": dict(_ACTION_COUNTS),
        "focus_until": _FOCUS_UNTIL,
        "focus_notified": _FOCUS_NOTIFIED,
        "ready": bool(_READY),
        "error": _LAST_ERROR,
        "updated": time.time(),
    }
    ctx.kv_set("state", payload)


def _focus_remaining(now=None):
    remain = _FOCUS_UNTIL - (now or time.time())
    return max(0, int(remain // 60)) if remain > 0 else 0


def _notify(ctx, title, message):
    try:
        ctx.notify(title, message)
    except Exception:
        pass


def _write_kv(ctx):
    try:
        _write_state(ctx)
    except Exception:
        pass


def _record(ctx, text, action, confidence):
    global _LAST_TEXT, _LAST_ACTION, _LAST_AT, _LAST_CONF, _COMMAND_COUNT
    _LAST_TEXT = str(text or "")
    _LAST_ACTION = action or ""
    _LAST_AT = time.time()
    _LAST_CONF = float(confidence or 0)
    if action:
        _COMMAND_COUNT += 1
        _ACTION_COUNTS[action] = int(_ACTION_COUNTS.get(action, 0)) + 1
    _write_kv(ctx)


def _execute(ctx, action):
    global _FOCUS_UNTIL, _FOCUS_NOTIFIED, _LAST_ERROR
    if action == "pause":
        ctx.cfg.set("paused", True)
        try:
            ctx.app.collector.stop_current("voice-command")
        except Exception:
            pass
        _notify(ctx, "语音指令", "已暂停记录。说“恢复记录”继续。")
        return "已暂停记录"
    if action == "resume":
        ctx.cfg.set("paused", False)
        _notify(ctx, "语音指令", "已恢复记录。")
        return "已恢复记录"
    if action == "focus_start":
        _FOCUS_UNTIL = time.time() + FOCUS_MINUTES * 60
        _FOCUS_NOTIFIED = False
        _notify(ctx, "语音指令", f"专注 {FOCUS_MINUTES} 分钟开始，先只做眼前这一件事。")
        return f"开始 {FOCUS_MINUTES} 分钟专注"
    if action == "focus_end":
        _FOCUS_UNTIL = 0.0
        _FOCUS_NOTIFIED = False
        _notify(ctx, "语音指令", "专注已结束，起来活动一下。")
        return "已结束专注"
    if action == "digest":
        threading.Thread(target=_run_digest, args=(ctx,), name="voice-digest", daemon=True).start()
        _notify(ctx, "语音指令", "正在生成今天的复盘…")
        return "正在生成复盘"
    if action == "open":
        try:
            webbrowser.open(ctx.app.url())
            _notify(ctx, "语音指令", "已在浏览器打开时迹面板。")
            return "已打开面板"
        except Exception as exc:
            _LAST_ERROR = f"打开面板失败：{exc}"
            return "打开面板失败"
    if action == "disable":
        ctx.kv_set("enabled", False)
        _notify(ctx, "语音指令", "语音监听已关闭。")
        threading.Thread(target=_stop_worker, name="voice-stop", daemon=True).start()
        return "已关闭语音"
    return ""


def _run_digest(ctx):
    if not _DIGEST_LOCK.acquire(blocking=False):
        _notify(ctx, "语音指令", "复盘正在生成，稍等一下。")
        return
    try:
        result = ctx.app.digest.generate(trigger="voice", notify=False)
        if result.get("ok"):
            try:
                line = result["digest"]["one_liner"]
            except Exception:
                line = "今日复盘已生成。"
            _notify(ctx, "语音指令", "今日复盘已生成：" + line)
        else:
            _notify(ctx, "语音指令", result.get("reason") or "今天的数据还太少，暂时写不出复盘。")
    except Exception as exc:
        _notify(ctx, "语音指令", f"生成复盘失败：{exc}")
    finally:
        _DIGEST_LOCK.release()


def _handle_result(ctx, text, confidence):
    _reset_day()
    action = _canonical(text)
    if action is None:
        _record(ctx, text, "", confidence)
        ctx.log(f"识别到未匹配文本：{text}（{confidence:.2f}）")
        return
    if confidence and float(confidence) < 0.35:
        _record(ctx, text, "", confidence)
        ctx.log(f"置信度过低，不执行：{text}（{confidence:.2f}）")
        return
    _record(ctx, text, action, confidence)
    message = _execute(ctx, action)
    _write_kv(ctx)
    ctx.log(f"语音指令：{text} → {action}：{message}")


def _reader_loop(ctx, proc, stop_event):
    global _READY, _LAST_ERROR, _PROC, _NEXT_RETRY
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            if stop_event.is_set():
                break
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except Exception:
                ctx.log(f"语音进程输出：{line[:200]}")
                continue
            kind = payload.get("type")
            if kind == "ready":
                _READY = True
                _LAST_ERROR = ""
                ctx.log("Windows 语音识别已就绪（zh-CN，固定命令）")
            elif kind == "result":
                _READY = True
                _handle_result(ctx, payload.get("text") or "", payload.get("confidence") or 0)
            elif kind == "error":
                _READY = False
                _LAST_ERROR = str(payload.get("message") or "语音识别进程异常")[:300]
                _NEXT_RETRY = time.time() + OPEN_RETRY_SECONDS
                ctx.log(f"语音识别进程错误：{_LAST_ERROR}")
            elif kind == "listen":
                # 静音超时属于正常状态，不当作错误
                if not _READY:
                    _LAST_ERROR = ""
    except Exception as exc:
        _LAST_ERROR = f"读取语音进程失败：{exc}"
    finally:
        _READY = False
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        with _LOCK:
            if _PROC is proc:
                _PROC = None
                delay = OPEN_RETRY_SECONDS if _LAST_ERROR else 5.0
                _NEXT_RETRY = time.time() + delay


def _ensure_worker(ctx):
    global _PROC, _READER, _STOP, _NEXT_RETRY, _READY, _LAST_ERROR
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None:
            return True, ""
    if time.time() < _NEXT_RETRY:
        return False, "上次启动语音识别失败，稍后自动重试。"
    script = _script_path()
    if not script.exists():
        return False, f"缺少语音脚本：{script}"
    stop_event = threading.Event()
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.Popen(
            [_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            cwd=str(script.parent.parent), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=flags,
        )
    except Exception as exc:
        _LAST_ERROR = f"无法启动 Windows 语音识别：{exc}"
        _NEXT_RETRY = time.time() + OPEN_RETRY_SECONDS
        return False, _LAST_ERROR
    with _LOCK:
        _PROC = proc
        _STOP = stop_event
        _READY = False
        _LAST_ERROR = ""
        _NEXT_RETRY = 0.0
        reader = threading.Thread(target=_reader_loop, args=(ctx, proc, stop_event),
                                  name="voice-command-reader", daemon=True)
        _READER = reader
    reader.start()
    return True, ""


def _stop_worker():
    global _PROC, _READER, _STOP, _READY
    with _LOCK:
        proc = _PROC
        reader = _READER
        stop_event = _STOP
        _PROC = None
        _READER = None
        _STOP = None
        _READY = False
    if stop_event is not None:
        stop_event.set()
    if proc is not None:
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    if reader is not None and reader.is_alive() and reader is not threading.current_thread():
        reader.join(timeout=1.5)


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _button(label, value, primary=False):
    style = ("background:rgba(110,168,254,.18);border-color:rgba(110,168,254,.45);color:#dbe8ff"
             if primary else "background:rgba(255,255,255,.04);border-color:rgba(255,255,255,.1);color:#aeb9cc")
    return (f"<button data-vc=\"{value}\" style=\"padding:5px 10px;border-radius:9px;border:1px solid;"
            f"font-size:11px;cursor:pointer;{style}\">{label}</button>")


def _card(status, detail, color, enabled, extra, buttons):
    last = ""
    if _LAST_TEXT:
        when = time.strftime("%H:%M", time.localtime(_LAST_AT)) if _LAST_AT else ""
        action_label = ACTIONS.get(_LAST_ACTION, "未执行")
        last = (f"<div style='font-size:11px;color:#8b96ad;line-height:1.8;margin-top:8px'>"
                f"刚听到 <b style='color:#c6cede'>「{_esc(_LAST_TEXT)}」</b>"
                f" · {_esc(action_label)}"
                f"{' · ' + when if when else ''}</div>")
    if not last:
        last = ("<div style='font-size:11px;color:#8b96ad;line-height:1.7;margin-top:8px'>"
                "说“开始专注 / 暂停记录 / 恢复记录 / 生成复盘 / 打开面板”。</div>")
    focus = ""
    remain = _focus_remaining()
    if _FOCUS_UNTIL and remain > 0:
        focus = (f"<div style='margin-top:8px;padding:7px 9px;border-radius:8px;"
                 "background:rgba(94,224,192,.08);color:#5EE0C0;font-size:11px'>"
                 f"专注进行中 · 还剩 {remain} 分钟</div>")
    return (
        "<div style='display:flex;align-items:center;justify-content:space-between;gap:10px'>"
        f"<div><div style='font-size:20px;color:{color}'>{_esc(status)}</div>"
        f"<div style='font-size:11px;color:#8b96ad;margin-top:3px'>{_esc(detail)}</div></div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>LOCAL ASR</div></div>"
        + last + focus +
        f"<div style='font-size:11px;color:#8b96ad;line-height:1.7;margin-top:6px'>{extra}</div>"
        "<div style='font-size:10px;color:#6f7b91;line-height:1.6;margin-top:6px'>"
        "使用 Windows 本机中文识别器；只处理固定短命令，不保存音频、不转写长句、不上传。</div>"
        "<div style='display:flex;gap:6px;flex-wrap:wrap;margin-top:10px'>" + buttons + "</div>"
    )


def widget(ctx):
    demo = getattr(ctx.app, "demo_active", lambda: False)()
    if demo:
        _stop_worker()
        html = _card("演示模式 · 不访问麦克风", "演示数据不会启动语音识别。",
                     "#8b96ad", False,
                     "示例命令：开始专注 · 暂停记录 · 生成复盘 · 打开面板", "")
        return {"title": "语音指令", "html": html}
    enabled = bool(ctx.kv_get("enabled", False))
    remain = _focus_remaining()
    if not enabled:
        buttons = _button("开启语音指令", "toggle", True)
        status, detail, color = "语音指令未开启", "开启后说短命令，本机识别。", "#8b96ad"
    elif _LAST_ERROR:
        buttons = _button("重新开启", "toggle", True) + _button("关闭", "toggle")
        status, detail, color = "语音指令不可用", _LAST_ERROR[:120], "#FF7FA3"
    elif not _READY:
        buttons = _button("关闭", "toggle")
        status, detail, color = "正在启动语音识别…", "加载 Windows zh-CN 识别器。", "#FFC978"
    else:
        buttons = _button("关闭语音", "toggle", True)
        if remain > 0:
            buttons += _button("结束专注", "focus_end")
        else:
            buttons += _button(f"开始专注 {FOCUS_MINUTES} 分", "focus_start")
        status, detail, color = "正在听", "固定命令识别，音频不落盘。", "#5EE0C0"
    extra = f"今天已识别 {_COMMAND_COUNT} 条命令。"
    html = _card(status, detail, color, enabled, extra, buttons)
    js = """
    const callVC = async (cmd) => {
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'voice_command', command: cmd}});
        toast(r.message || '已执行', r.ok ? 'ok' : 'err');
        setTimeout(() => location.reload(), 800);
      } catch (e) { toast(e.message, 'err'); }
    };
    container.querySelectorAll('[data-vc]').forEach((btn) => {
      btn.addEventListener('click', () => callVC(btn.getAttribute('data-vc')));
    });
    """
    return {"title": "语音指令", "html": html, "js": js}


def commands(ctx):
    return [
        {"id": "toggle", "label": "开启 / 关闭"},
        {"id": "focus_start", "label": "开始专注"},
        {"id": "focus_end", "label": "结束专注"},
        {"id": "status", "label": "查看语音状态"},
        {"id": "help", "label": "能说什么"},
    ]


def _reset_memory():
    global _NEXT_RETRY, _READY, _LAST_TEXT, _LAST_ACTION, _LAST_AT, _LAST_CONF
    global _LAST_ERROR, _COMMAND_COUNT, _ACTION_COUNTS, _FOCUS_UNTIL, _FOCUS_NOTIFIED, _DAY
    _stop_worker()
    with _LOCK:
        _NEXT_RETRY = 0.0
        _READY = False
        _LAST_TEXT = ""
        _LAST_ACTION = ""
        _LAST_AT = 0.0
        _LAST_CONF = 0.0
        _LAST_ERROR = ""
        _COMMAND_COUNT = 0
        _ACTION_COUNTS = {}
        _FOCUS_UNTIL = 0.0
        _FOCUS_NOTIFIED = False
        _DAY = _today()


def run_command(ctx, cmd):
    global _NEXT_RETRY
    if cmd == "reset_data":
        _reset_memory()
        ctx.kv_set("enabled", False)
        return {"ok": True, "message": "语音指令已停止并清空内存记录。"}
    if cmd == "toggle":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不访问麦克风。"}
        enabled = bool(ctx.kv_get("enabled", False))
        if enabled:
            ctx.kv_set("enabled", False)
            _stop_worker()
            _write_kv(ctx)
            return {"ok": True, "message": "语音指令已关闭，麦克风已释放。"}
        ok, error = _ensure_worker(ctx)
        if not ok:
            return {"ok": False, "message": error}
        ctx.kv_set("enabled", True)
        _write_kv(ctx)
        return {"ok": True, "message": "语音指令已开启，正在加载本机中文识别器…"}
    if cmd == "focus_start":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不执行真实专注计时。"}
        message = _execute(ctx, "focus_start")
        _write_kv(ctx)
        return {"ok": True, "message": message}
    if cmd == "focus_end":
        message = _execute(ctx, "focus_end")
        _write_kv(ctx)
        return {"ok": True, "message": message}
    if cmd == "status":
        enabled = bool(ctx.kv_get("enabled", False))
        state = "开启" if enabled else "关闭"
        ready = "已就绪" if _READY else "未就绪"
        last = f"最近「{_LAST_TEXT}」" if _LAST_TEXT else "还没有识别到命令"
        remain = _focus_remaining()
        focus = f" · 专注还剩 {remain} 分钟" if remain > 0 else ""
        return {"ok": True, "message": f"语音指令{state} · {ready} · 今天 {_COMMAND_COUNT} 条 · {last}{focus}。"}
    if cmd == "help":
        return {"ok": True, "message": (
            "可以说：开始专注（25 分钟）、结束专注、暂停记录、恢复记录、"
            "生成复盘、打开面板、关闭语音。只支持这些固定短命令。")}
    return {"ok": False, "message": "未知命令"}


def on_load(ctx):
    _stop_worker()
    _reset_day()
    _load_state(ctx)
    ctx.log("语音指令已加载；默认关闭，开启后才会访问麦克风。")


def on_unload(ctx):
    try:
        _write_kv(ctx)
    except Exception:
        pass
    _stop_worker()
    ctx.log("语音指令已卸载，麦克风已释放。")


def on_tick(ctx):
    global _FOCUS_UNTIL, _FOCUS_NOTIFIED
    now = time.time()
    _reset_day(now)
    if _FOCUS_UNTIL and not _FOCUS_NOTIFIED and now >= _FOCUS_UNTIL:
        _FOCUS_UNTIL = 0.0
        _FOCUS_NOTIFIED = True
        _notify(ctx, "语音指令", "专注结束。站起来喝口水，再决定下一步。")
        _write_kv(ctx)
    if getattr(ctx.app, "demo_active", lambda: False)():
        _stop_worker()
        return
    if not bool(ctx.kv_get("enabled", False)):
        if _PROC is not None:
            _stop_worker()
        if _COMMAND_COUNT or _LAST_TEXT or _FOCUS_UNTIL:
            _write_kv(ctx)
        return
    ok, error = _ensure_worker(ctx)
    if not ok:
        _LAST_ERROR = error
    _write_kv(ctx)


def on_digest(ctx, stats):
    _reset_day()
    day = stats.get("date") or _today()
    if day != _DAY or not _COMMAND_COUNT:
        return None
    if not _ACTION_COUNTS:
        return None
    top = max(_ACTION_COUNTS.items(), key=lambda kv: kv[1])
    label = ACTIONS.get(top[0], top[0])
    return f"语音指令：今天用语音触发了 {_COMMAND_COUNT} 次操作，最常用的是「{label}」。"