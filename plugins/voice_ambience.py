"""声场：只在本机测人声活动与环境音量，不录音、不转写、不上传。"""

from __future__ import annotations

import math
import threading
import time

PLUGIN = {
    "id": "voice_ambience",
    "name": "声场",
    "version": "1.0",
    "author": "时迹内置",
    "description": "默认关闭。开启后只分析麦克风的音量与人声活动，统计发声时长和安静程度；不保存音频、不转写内容、不上传。",
}

SPEECH_HITS = 3
SILENCE_HITS = 5
OPEN_RETRY_SECONDS = 60.0
HOURLY = 24

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None

_LOCK = threading.RLock()
_WORKER = None
_WORKER_STOP = None
_NEXT_RETRY = 0.0
_STATE = {}


def _today():
    return time.strftime("%Y-%m-%d")


def _blank_state(day=None):
    return {
        "day": day or _today(),
        "speech_sec": 0.0,
        "voice_events": 0,
        "speech_run": 0.0,
        "longest_speech": 0.0,
        "noise_sum": 0.0,
        "noise_secs": 0.0,
        "peak_db": -120.0,
        "last_db": -120.0,
        "floor_db": -58.0,
        "ratio": 0.0,
        "is_speech": False,
        "speech_hits": 0,
        "quiet_hits": 0,
        "samples": 0,
        "last_status": "idle",
        "last_error": "",
        "last_ts": 0.0,
        "last_voice": 0.0,
        "started_at": 0.0,
        "hourly": [0.0] * HOURLY,
    }


_STATE.update(_blank_state())


def _roll(day=None):
    day = day or _today()
    if _STATE.get("day") != day:
        _STATE.clear()
        _STATE.update(_blank_state(day))


def _db(block):
    if np is None:
        return -120.0
    x = np.asarray(block, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(x), dtype=np.float64)))
    return 20.0 * math.log10(max(rms, 1e-9))


def _voice_band_ratio(block, samplerate):
    if np is None or samplerate <= 0:
        return 0.0
    x = np.asarray(block, dtype=np.float32).reshape(-1)
    if x.size < 256:
        return 0.0
    window = np.hanning(x.size)
    spectrum = np.abs(np.fft.rfft(x * window))
    freqs = np.fft.rfftfreq(x.size, 1.0 / float(samplerate))
    total = float(np.sum(spectrum[(freqs >= 100) & (freqs <= 6000)])) + 1e-9
    band = float(np.sum(spectrum[(freqs >= 300) & (freqs <= 3400)]))
    return band / total


def _fold(now, db, dt, ratio):
    with _LOCK:
        _roll()
        state = _STATE
        state["samples"] += 1
        state["last_db"] = float(db)
        state["ratio"] = float(ratio)
        state["peak_db"] = max(state["peak_db"], float(db))
        state["started_at"] = state["started_at"] or now
        state["last_ts"] = now
        dt = max(0.0, min(0.5, float(dt)))

        threshold = max(state["floor_db"] + 8.0, -52.0)
        raw = db > threshold and db > -55.0 and ratio >= 0.25
        was_speech = state["is_speech"]
        if raw:
            state["speech_hits"] += 1
            state["quiet_hits"] = 0
            if state["speech_hits"] >= SPEECH_HITS:
                state["is_speech"] = True
        else:
            state["quiet_hits"] += 1
            state["speech_hits"] = 0
            if state["quiet_hits"] >= SILENCE_HITS:
                state["is_speech"] = False

        if state["is_speech"]:
            if not was_speech:
                state["voice_events"] += 1
            state["speech_sec"] += dt
            state["speech_run"] += dt
            state["longest_speech"] = max(state["longest_speech"], state["speech_run"])
            state["hourly"][time.localtime(now).tm_hour] += dt
            state["last_voice"] = now
            state["last_status"] = "speech"
        else:
            state["speech_run"] = 0.0
            state["last_status"] = "quiet"
            if not raw and db > -80.0:
                state["noise_sum"] += float(db) * dt
                state["noise_secs"] += dt
                if db < state["floor_db"]:
                    state["floor_db"] = state["floor_db"] * 0.95 + float(db) * 0.05
                elif db < state["floor_db"] + 6.0:
                    state["floor_db"] = state["floor_db"] * 0.98 + float(db) * 0.02
                state["floor_db"] = max(-75.0, min(-25.0, state["floor_db"]))


def _noise_avg(state):
    secs = float(state.get("noise_secs", 0) or 0)
    if secs <= 0:
        return None
    return float(state.get("noise_sum", 0) or 0) / secs


def _public_state():
    with _LOCK:
        state = dict(_STATE)
        state["hourly"] = [round(float(x), 1) for x in state.get("hourly", [])]
        state["noise_avg"] = _noise_avg(state)
    for key in ("speech_sec", "speech_run", "longest_speech", "noise_sum", "noise_secs",
                "peak_db", "last_db", "floor_db", "ratio"):
        state[key] = round(float(state.get(key, 0.0)), 2)
    if state["noise_avg"] is not None:
        state["noise_avg"] = round(state["noise_avg"], 1)
    return state


def _stats(ctx):
    today = _today()
    with _LOCK:
        live = dict(_STATE)
        live["hourly"] = list(live.get("hourly", []))
        live["noise_avg"] = _noise_avg(live)
    if live.get("day") == today and live.get("samples", 0) > 0:
        return live
    saved = ctx.kv_get("stats") or {}
    if isinstance(saved, dict) and saved.get("day") == today:
        return saved
    return _blank_state(today)


def _write_stats(ctx):
    state = _public_state()
    if state["samples"] > 0 or state["last_error"]:
        ctx.kv_set("stats", state)


def _fmt_min(secs):
    minutes = max(0, int(float(secs or 0) / 60))
    if minutes >= 60:
        return f"{minutes // 60} 小时 {minutes % 60} 分"
    return f"{minutes} 分钟"


def _ensure_worker(ctx):
    global _WORKER, _WORKER_STOP, _NEXT_RETRY
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return True, ""
    if sd is None or np is None:
        return False, "缺少 sounddevice/numpy，请运行 pip install -r requirements.txt"
    if time.time() < _NEXT_RETRY:
        return False, "上次打开麦克风失败，稍后会自动重试。"
    stop_event = threading.Event()
    worker = threading.Thread(target=_audio_loop, args=(ctx.app, stop_event),
                              name="voice-ambience", daemon=True)
    with _LOCK:
        _WORKER = worker
        _WORKER_STOP = stop_event
        _STATE["is_speech"] = False
        _STATE["speech_hits"] = 0
        _STATE["quiet_hits"] = 0
        _STATE["speech_run"] = 0.0
    worker.start()
    with _LOCK:
        _STATE["last_error"] = ""
    return True, ""


def _stop_worker():
    global _WORKER, _WORKER_STOP
    with _LOCK:
        stop_event = _WORKER_STOP
        worker = _WORKER
        _WORKER = None
        _WORKER_STOP = None
    if stop_event is not None:
        stop_event.set()
    if worker is not None and worker.is_alive() and worker is not threading.current_thread():
        worker.join(timeout=3.0)


def _callback(indata, frames, time_info, status, samplerate):
    try:
        block = indata[:, 0] if getattr(indata, "ndim", 1) > 1 else indata
        db = _db(block)
        ratio = _voice_band_ratio(block, samplerate)
        _fold(time.time(), db, frames / float(samplerate), ratio)
        if status:
            with _LOCK:
                _STATE["last_error"] = str(status)
    except Exception as exc:
        with _LOCK:
            _STATE["last_error"] = f"音频回调失败：{exc}"


def _pick_rate():
    try:
        info = sd.query_devices(kind="input")
        base = int(float(info.get("default_samplerate") or 44100))
    except Exception:
        base = 44100
    rates = []
    for rate in (base, 44100, 48000, 16000):
        if rate and rate not in rates:
            rates.append(rate)
    return rates


def _audio_loop(app, stop_event):
    global _NEXT_RETRY
    stream = None
    samplerate = 0
    last_error = ""
    for rate in _pick_rate():
        try:
            callback = lambda indata, frames, t, status, sr=rate: _callback(
                indata, frames, t, status, sr)
            stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32",
                                    blocksize=max(256, int(rate * 0.1)), callback=callback)
            stream.start()
            samplerate = rate
            break
        except Exception as exc:
            last_error = f"无法打开麦克风：{exc}"
            stream = None
    if stream is None:
        with _LOCK:
            _STATE["last_error"] = last_error or "无法打开麦克风。"
        _NEXT_RETRY = time.time() + OPEN_RETRY_SECONDS
        return

    started = time.time()
    try:
        while not stop_event.is_set() and not app.stop_event.is_set():
            stop_event.wait(2.0)
            with _LOCK:
                samples = _STATE["samples"]
            if samples == 0 and time.time() - started > 8.0:
                with _LOCK:
                    _STATE["last_error"] = "麦克风没有送回数据（可能被 Windows 隐私设置禁用）。"
                _NEXT_RETRY = time.time() + OPEN_RETRY_SECONDS
                break
            if not getattr(stream, "active", True):
                with _LOCK:
                    _STATE["last_error"] = "麦克风数据流已停止。"
                break
    finally:
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass


def _probe():
    if sd is None or np is None:
        return {"ok": False, "message": "缺少 sounddevice/numpy，请先安装依赖。"}
    try:
        info = sd.query_devices(kind="input")
        rate = int(float(info.get("default_samplerate") or 44100))
        rec = sd.rec(int(rate * 1.2), samplerate=rate, channels=1, dtype="float32")
        sd.wait()
        db = _db(rec)
        if db < -75:
            return {"ok": True, "message": f"麦克风可用，但当前几乎无声（{db:.0f} dBFS）。"}
        return {"ok": True, "message": f"麦克风可用，当前约 {db:.0f} dBFS；只测音量，不保存声音。"}
    except Exception as exc:
        return {"ok": False, "message": f"无法使用麦克风：{exc}"}


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _button(label, value, primary=False):
    style = ("background:rgba(110,168,254,.18);border-color:rgba(110,168,254,.45);color:#dbe8ff"
             if primary else "background:rgba(255,255,255,.04);border-color:rgba(255,255,255,.1);color:#aeb9cc")
    return (f"<button data-voice=\"{value}\" style=\"padding:5px 10px;border-radius:9px;border:1px solid;"
            f"font-size:11px;cursor:pointer;{style}\">{label}</button>")


def _bars(state):
    hourly = state.get("hourly") or [0.0] * HOURLY
    if len(hourly) < HOURLY:
        hourly = list(hourly) + [0.0] * (HOURLY - len(hourly))
    now_hour = time.localtime().tm_hour
    hours = [(now_hour - 11 + i) % HOURLY for i in range(12)]
    values = [float(hourly[h] or 0) for h in hours]
    peak = max(values) if values else 0.0
    cells = []
    for value in values:
        height = 3 if peak <= 0 else max(3, int(round(value / peak * 26)))
        color = "#6EA8FE" if value > 0 else "rgba(255,255,255,.10)"
        cells.append(f"<div style='flex:1;display:flex;align-items:flex-end;height:28px'>"
                     f"<div style='width:100%;height:{height}px;border-radius:3px;background:{color}'"
                     f" title='{int(value // 60)} 分钟'></div></div>")
    labels = (f"<div style='display:flex;justify-content:space-between;font-size:9px;"
              f"color:#5e6a80;margin-top:2px'><span>{hours[0]:02d}:00</span><span>现在</span></div>")
    return ("<div style='display:flex;align-items:flex-end;gap:3px;margin-top:10px'>"
            + "".join(cells) + "</div>" + labels)


def _card(status, detail, color, state, buttons):
    speech = float(state.get("speech_sec", 0) or 0)
    events = int(state.get("voice_events", 0) or 0)
    noise = state.get("noise_avg")
    noise_text = f"{float(noise):.0f} dBFS" if noise is not None else "—"
    longest = float(state.get("longest_speech", 0) or 0)
    rows = (f"<div style='font-size:11px;color:#8b96ad;line-height:1.8;margin-top:8px'>"
            f"人声 <b style='color:#c6cede'>{_fmt_min(speech)}</b> · "
            f"发声 <b style='color:#c6cede'>{events}</b> 次 · 环境 {noise_text}<br>"
            f"最长一次 {_fmt_min(longest)}</div>")
    if float(state.get("samples", 0) or 0) <= 0:
        rows = "<div style='font-size:11px;color:#8b96ad;line-height:1.7;margin-top:8px'>还没有声音样本。</div>"
    else:
        rows += _bars(state)
    return (
        "<div style='display:flex;align-items:center;justify-content:space-between;gap:10px'>"
        f"<div><div style='font-size:20px;color:{color}'>{_esc(status)}</div>"
        f"<div style='font-size:11px;color:#8b96ad;margin-top:3px'>{_esc(detail)}</div></div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>LOCAL ONLY</div></div>"
        + rows +
        "<div style='font-size:10px;color:#6f7b91;line-height:1.6;margin-top:6px'>"
        "只分析音量与人声活动，不录音、不转写、不上传；关闭后立即释放麦克风。</div>"
        "<div style='display:flex;gap:6px;flex-wrap:wrap;margin-top:10px'>" + buttons + "</div>"
    )


def _demo_state():
    state = _blank_state()
    hourly = [0.0] * HOURLY
    for hour, value in ((10, 180.0), (11, 300.0), (12, 240.0), (14, 360.0),
                        (15, 300.0), (16, 240.0), (17, 180.0), (20, 120.0)):
        hourly[hour] = value
    state.update({
        "speech_sec": 24 * 60,
        "voice_events": 5,
        "longest_speech": 8 * 60,
        "noise_avg": 41.0,
        "samples": 300,
        "last_status": "speech",
        "hourly": hourly,
    })
    return state


def widget(ctx):
    demo = getattr(ctx.app, "demo_active", lambda: False)()
    if demo:
        _stop_worker()
        html = _card("演示模式 · 不访问麦克风", "以下为演示数值；开启后才会访问真实麦克风。",
                     "#8b96ad", _demo_state(), "")
        return {"title": "声场", "html": html}
    enabled = bool(ctx.kv_get("enabled", False))
    state = _stats(ctx)
    error = str(state.get("last_error") or "")
    if not enabled:
        status = "麦克风未开启"
        detail = "开启后只在本机判断有没有人声活动；不录音。"
        color = "#8b96ad"
        buttons = _button("开启麦克风", "toggle", True) + _button("测试麦克风", "probe")
    elif error and float(state.get("samples", 0) or 0) <= 0:
        status = "麦克风不可用"
        detail = error[:120]
        color = "#FF7FA3"
        buttons = _button("重新测试", "probe") + _button("关闭", "toggle")
    elif float(state.get("samples", 0) or 0) <= 0:
        status = "正在打开麦克风…"
        detail = "等待第一段声音。"
        color = "#FFC978"
        buttons = _button("关闭", "toggle")
    else:
        if state.get("last_status") == "speech":
            status, detail, color = "有人声活动", "最近 0.5 秒内检测到人声特征。", "#6EA8FE"
        else:
            status, detail, color = "环境安静", "没有检测到明显人声活动。", "#5EE0C0"
        buttons = _button("关闭麦克风", "toggle", True) + _button("校准安静基线", "calibrate")
    html = _card(status, detail, color, state, buttons)
    js = """
    const callVoice = async (cmd) => {
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'voice_ambience', command: cmd}});
        toast(r.message || '已执行', r.ok ? 'ok' : 'err');
        setTimeout(() => location.reload(), 750);
      } catch (e) { toast(e.message, 'err'); }
    };
    container.querySelectorAll('[data-voice]').forEach((btn) => {
      btn.addEventListener('click', () => callVoice(btn.getAttribute('data-voice')));
    });
    """
    return {"title": "声场", "html": html, "js": js}


def commands(ctx):
    return [
        {"id": "toggle", "label": "开启 / 关闭"},
        {"id": "probe", "label": "测试麦克风"},
        {"id": "calibrate", "label": "校准安静基线"},
        {"id": "status", "label": "查看今日声场"},
    ]


def run_command(ctx, cmd):
    if cmd == "toggle":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不访问麦克风。"}
        enabled = bool(ctx.kv_get("enabled", False))
        if enabled:
            ctx.kv_set("enabled", False)
            _stop_worker()
            _write_stats(ctx)
            return {"ok": True, "message": "麦克风已关闭，声音缓冲已释放。"}
        ok, error = _ensure_worker(ctx)
        if not ok:
            return {"ok": False, "message": error}
        ctx.kv_set("enabled", True)
        _write_stats(ctx)
        return {"ok": True, "message": "麦克风已开启：只分析音量与人声活动，不录音。"}
    if cmd == "reset_data":
        _stop_worker()
        with _LOCK:
            _STATE.clear()
            _STATE.update(_blank_state())
        ctx.kv_set("enabled", False)
        return {"ok": True, "message": "声场已停止并清空内存样本。"}
    if cmd == "probe":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不访问麦克风。"}
        return _probe()
    if cmd == "calibrate":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不访问麦克风。"}
        if not bool(ctx.kv_get("enabled", False)):
            return {"ok": False, "message": "先开启麦克风，再做安静基线校准。"}
        with _LOCK:
            state = _STATE
            base = state.get("last_db")
            if base is None or float(base) < -75.0:
                base = -58.0
            state["floor_db"] = max(-75.0, min(-25.0, float(base) + 2.0))
            state["speech_hits"] = 0
            state["quiet_hits"] = 0
            floor = state["floor_db"]
        _write_stats(ctx)
        return {"ok": True, "message": f"已按当前环境校准安静基线：{floor:.0f} dBFS。"}
    if cmd == "status":
        enabled = bool(ctx.kv_get("enabled", False))
        state = _stats(ctx)
        if not enabled and float(state.get("samples", 0) or 0) <= 0:
            return {"ok": True, "message": "声场未开启。"}
        noise = state.get("noise_avg")
        noise_text = f"{float(noise):.0f} dBFS" if noise is not None else "未知"
        return {"ok": True, "message": (
            f"声场{'开启' if enabled else '已关闭'} · 今日人声 {_fmt_min(state.get('speech_sec'))}，"
            f"发声 {int(state.get('voice_events', 0) or 0)} 次，环境平均 {noise_text}。")}
    return {"ok": False, "message": "未知命令"}


def on_load(ctx):
    _stop_worker()
    _roll()
    ctx.log("声场已加载；默认关闭，开启后才会访问麦克风。")


def on_unload(ctx):
    try:
        _write_stats(ctx)
    except Exception:
        pass
    _stop_worker()
    ctx.log("声场已卸载，麦克风已释放。")


def on_tick(ctx):
    if getattr(ctx.app, "demo_active", lambda: False)():
        _stop_worker()
        return
    if not bool(ctx.kv_get("enabled", False)):
        if _WORKER is not None:
            _stop_worker()
        _write_stats(ctx)
        return
    ok, error = _ensure_worker(ctx)
    if not ok:
        with _LOCK:
            _STATE["last_error"] = error
    _write_stats(ctx)


def on_digest(ctx, stats):
    day = stats.get("date") or _today()
    saved = ctx.kv_get("stats") or {}
    if not isinstance(saved, dict) or saved.get("day") != day:
        return None
    if int(saved.get("samples", 0) or 0) < 20:
        return None
    noise = saved.get("noise_avg")
    noise_text = f"{float(noise):.0f} dBFS" if noise is not None else "未知"
    speech = float(saved.get("speech_sec", 0) or 0)
    if speech >= 60:
        hourly = saved.get("hourly") or []
        peak_hour = "—"
        if hourly:
            idx = max(range(len(hourly)), key=lambda i: float(hourly[i] or 0))
            if float(hourly[idx] or 0) > 0:
                peak_hour = f"{idx:02d}:00"
        return (f"声场：今天测到约 {_fmt_min(speech)}人声活动，"
                f"分 {int(saved.get('voice_events', 0) or 0)} 次；环境平均 {noise_text}，"
                f"最集中在 {peak_hour} 前后。")
    return f"声场：今天环境整体安静，平均 {noise_text}，没有明显人声活动。"