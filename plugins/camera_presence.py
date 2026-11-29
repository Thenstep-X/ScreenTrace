"""在场镜头：本机判断镜头前是否有人、画面是否在动。画面不保存、不做身份识别。"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

PLUGIN = {
    "id": "camera_presence",
    "name": "在场镜头",
    "version": "1.0",
    "author": "时迹内置",
    "description": "默认关闭。开启后每 8 秒在本机判断一次镜头前是否有人脸/人形与画面活动；不保存画面、不识别身份、不上传。",
}

SAMPLE_SECONDS = 8.0
OPEN_RETRY_SECONDS = 60.0
DARK_MEAN = 4.0
MOTION_THRESHOLD = 3.2
MISS_LIMIT = 2
HOURLY = 24

try:
    import cv2
except Exception:  # pragma: no cover - 依赖缺失时在组件里提示
    cv2 = None

_LOCK = threading.RLock()
_WORKER = None
_WORKER_STOP = None
_NEXT_RETRY = 0.0
_DETECTORS = None
_DETECTOR_ERROR = ""
_HOG = None
_STATE = {}


def _today():
    return time.strftime("%Y-%m-%d")


def _blank_state(day=None):
    return {
        "day": day or _today(),
        "seen_sec": 0.0,
        "motion_sec": 0.0,
        "away_sec": 0.0,
        "unknown_sec": 0.0,
        "away_count": 0,
        "seen_run": 0.0,
        "longest_seen": 0.0,
        "miss_streak": 0,
        "samples": 0,
        "last_status": "idle",
        "last_error": "",
        "last_ts": 0.0,
        "last_seen": 0.0,
        "faces": 0,
        "bodies": 0,
        "motion": 0.0,
        "brightness": 0.0,
        "started_at": 0.0,
        "hourly": [0.0] * HOURLY,
    }


_STATE.update(_blank_state())


def _roll(day=None):
    day = day or _today()
    if _STATE.get("day") != day:
        _STATE.clear()
        _STATE.update(_blank_state(day))


def _cascade_paths(name):
    root = Path(__file__).resolve().parent.parent
    paths = [root / "assets" / "haarcascades" / name]
    if cv2 is not None:
        try:
            paths.append(Path(cv2.data.haarcascades) / name)
        except Exception:
            pass
    return paths


def _detectors():
    global _DETECTORS, _DETECTOR_ERROR
    if _DETECTORS is not None:
        return _DETECTORS
    if cv2 is None:
        _DETECTORS = []
        _DETECTOR_ERROR = "缺少 opencv-python-headless"
        return _DETECTORS
    out = []
    missing = []
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml",
                 "haarcascade_upperbody.xml"):
        loaded = None
        for path in _cascade_paths(name):
            try:
                if path.exists():
                    detector = cv2.CascadeClassifier(str(path))
                    if not detector.empty():
                        loaded = detector
                        break
            except Exception:
                continue
        if loaded is None:
            missing.append(name)
        else:
            out.append(loaded)
    _DETECTORS = out
    _DETECTOR_ERROR = ("缺少模型：" + "、".join(missing)) if missing else ""
    return _DETECTORS


def _hog():
    global _HOG
    if _HOG is not None:
        return _HOG
    if cv2 is None:
        return None
    try:
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        _HOG = hog
    except Exception:
        _HOG = None
    return _HOG


def _detect(frame, gray):
    face_counts = []
    for detector in _detectors():
        try:
            found = detector.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=4,
                                              minSize=(36, 36))
            face_counts.append(len(found))
        except Exception:
            continue
    faces = max(face_counts) if face_counts else 0
    bodies = 0
    if faces == 0:
        hog = _hog()
        if hog is not None:
            try:
                rects, weights = hog.detectMultiScale(frame, winStride=(8, 8),
                                                      padding=(8, 8), scale=1.06)
                bodies = sum(1 for w in weights if float(w) > 0.45)
            except Exception:
                bodies = 0
    return faces, bodies


def _open_camera(index):
    if cv2 is None:
        return None, "缺少 opencv-python-headless，无法读取摄像头。"
    backends = [cv2.CAP_DSHOW, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
    last = ""
    for backend in backends:
        cap = None
        try:
            cap = cv2.VideoCapture(int(index), backend)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                try:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                return cap, ""
        except Exception as exc:
            last = str(exc)
        if cap is not None:
            cap.release()
        if last:
            continue
    return None, ("无法打开摄像头（可能被 Windows 隐私设置禁用，或被其他应用占用）"
                  + (f"：{last}" if last else ""))


def _motion(prev, gray):
    if cv2 is None:
        return 0.0, prev
    small = cv2.resize(gray, (160, 120), interpolation=cv2.INTER_AREA)
    if prev is None:
        return 0.0, small
    return float(cv2.absdiff(small, prev).mean()), small


def _ingest(now, faces, bodies, motion_score, brightness):
    with _LOCK:
        _roll()
        state = _STATE
        dt = 0.0
        if state["last_ts"]:
            dt = max(0.0, min(30.0, now - state["last_ts"]))
        state["last_ts"] = now
        state["samples"] += 1
        state["faces"] = int(faces)
        state["bodies"] = int(bodies)
        state["motion"] = float(motion_score)
        state["brightness"] = float(brightness)
        state["started_at"] = state["started_at"] or now

        if brightness < DARK_MEAN:
            state["unknown_sec"] += dt
            state["miss_streak"] = 0
            state["last_status"] = "dark"
            return

        people = faces > 0 or bodies > 0
        moving = motion_score >= MOTION_THRESHOLD
        prev = state["last_status"]
        hour = time.localtime(now).tm_hour

        if people:
            state["seen_sec"] += dt
            state["seen_run"] += dt
            state["longest_seen"] = max(state["longest_seen"], state["seen_run"])
            state["hourly"][hour] += dt
            state["miss_streak"] = 0
            state["last_seen"] = now
            state["last_status"] = "seen"
        elif moving:
            state["motion_sec"] += dt
            state["seen_run"] = 0.0
            state["miss_streak"] = 0
            state["last_status"] = "motion"
        else:
            state["miss_streak"] += 1
            if state["miss_streak"] < MISS_LIMIT and prev in ("seen", "motion"):
                state["motion_sec"] += dt
                state["last_status"] = prev
            else:
                if prev in ("seen", "motion"):
                    state["away_count"] += 1
                state["away_sec"] += dt
                state["seen_run"] = 0.0
                state["last_status"] = "away"


def _public_state():
    with _LOCK:
        state = dict(_STATE)
        state["hourly"] = [round(float(x), 1) for x in state.get("hourly", [])]
    for key in ("seen_sec", "motion_sec", "away_sec", "unknown_sec", "seen_run",
                "longest_seen", "motion"):
        state[key] = round(float(state.get(key, 0.0)), 1)
    return state


def _stats(ctx):
    today = _today()
    with _LOCK:
        live = dict(_STATE)
        live["hourly"] = list(live.get("hourly", []))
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
    if cv2 is None:
        return False, "缺少 opencv-python-headless，请运行 pip install -r requirements.txt"
    if time.time() < _NEXT_RETRY:
        return False, "上次打开摄像头失败，稍后会自动重试。"
    index = int(ctx.kv_get("camera_index", 0) or 0)
    stop_event = threading.Event()
    worker = threading.Thread(target=_camera_loop, args=(ctx.app, stop_event, index),
                              name="camera-presence", daemon=True)
    with _LOCK:
        _WORKER = worker
        _WORKER_STOP = stop_event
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


def _camera_loop(app, stop_event, index):
    global _NEXT_RETRY
    cap = None
    prev = None
    last_error = ""
    while not stop_event.is_set() and not app.stop_event.is_set():
        if cap is None:
            cap, last_error = _open_camera(index)
            if cap is None:
                with _LOCK:
                    _STATE["last_error"] = last_error
                _NEXT_RETRY = time.time() + OPEN_RETRY_SECONDS
                stop_event.wait(5.0)
                continue
        try:
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError("摄像头没有返回画面")
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            brightness = float(gray.mean())
            faces, bodies = _detect(frame, gray)
            motion_score, prev = _motion(prev, gray)
            _ingest(time.time(), faces, bodies, motion_score, brightness)
            with _LOCK:
                _STATE["last_error"] = ""
            _NEXT_RETRY = 0.0
        except Exception as exc:
            last_error = f"读取摄像头失败：{exc}"
            with _LOCK:
                _STATE["last_error"] = last_error
            _NEXT_RETRY = time.time() + OPEN_RETRY_SECONDS
            try:
                cap.release()
            except Exception:
                pass
            cap = None
            prev = None
        stop_event.wait(SAMPLE_SECONDS)
    if cap is not None:
        try:
            cap.release()
        except Exception:
            pass


def _probe(ctx):
    cap, error = _open_camera(int(ctx.kv_get("camera_index", 0) or 0))
    if cap is None:
        return {"ok": False, "message": error}
    try:
        ok, frame = cap.read()
        if not ok or frame is None:
            return {"ok": False, "message": "摄像头已打开，但没有返回画面。"}
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        brightness = float(gray.mean())
        faces, bodies = _detect(frame, gray)
        if brightness < DARK_MEAN:
            return {"ok": True, "message": "摄像头可用，但画面全黑（可能被遮挡）。"}
        parts = [f"摄像头可用，画面亮度 {brightness:.0f}"]
        if faces:
            parts.append(f"检测到 {faces} 张人脸")
        elif bodies:
            parts.append("检测到人形轮廓")
        else:
            parts.append("暂未检测到人脸/人形")
        return {"ok": True, "message": "；".join(parts) + "。检测结果只在本机使用。"}
    finally:
        try:
            cap.release()
        except Exception:
            pass


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _button(label, value, primary=False):
    style = ("background:rgba(110,168,254,.18);border-color:rgba(110,168,254,.45);color:#dbe8ff"
             if primary else "background:rgba(255,255,255,.04);border-color:rgba(255,255,255,.1);color:#aeb9cc")
    return (f"<button data-cam=\"{value}\" style=\"padding:5px 10px;border-radius:9px;border:1px solid;"
            f"font-size:11px;cursor:pointer;{style}\">{label}</button>")


def _card(status, detail, color, state, buttons):
    seen = float(state.get("seen_sec", 0) or 0)
    motion = float(state.get("motion_sec", 0) or 0)
    away = int(state.get("away_count", 0) or 0)
    longest = float(state.get("longest_seen", 0) or 0)
    rows = (f"<div style='font-size:11px;color:#8b96ad;line-height:1.8;margin-top:8px'>"
            f"镜头前 <b style='color:#c6cede'>{_fmt_min(seen)}</b> · "
            f"画面活动 <b style='color:#c6cede'>{_fmt_min(motion)}</b><br>"
            f"离开 {away} 次 · 最长连续在镜头前 {_fmt_min(longest)}</div>")
    if float(state.get("samples", 0) or 0) <= 0:
        rows = "<div style='font-size:11px;color:#8b96ad;line-height:1.7;margin-top:8px'>还没有画面样本。</div>"
    return (
        "<div style='display:flex;align-items:center;justify-content:space-between;gap:10px'>"
        f"<div><div style='font-size:20px;color:{color}'>{_esc(status)}</div>"
        f"<div style='font-size:11px;color:#8b96ad;margin-top:3px'>{_esc(detail)}</div></div>"
        "<div style='font-size:10px;color:#8b96ad;letter-spacing:1px'>LOCAL ONLY</div></div>"
        + rows +
        "<div style='font-size:10px;color:#6f7b91;line-height:1.6;margin-top:6px'>"
        "画面只在内存里判断，不落盘、不识别身份、不上传。关闭后立即释放摄像头。</div>"
        "<div style='display:flex;gap:6px;flex-wrap:wrap;margin-top:10px'>" + buttons + "</div>"
    )


def _demo_state():
    state = _blank_state()
    state.update({
        "seen_sec": 2 * 3600 + 46 * 60,
        "motion_sec": 18 * 60,
        "away_count": 6,
        "longest_seen": 52 * 60,
        "samples": 200,
        "last_status": "seen",
        "faces": 1,
        "bodies": 0,
    })
    return state


def widget(ctx):
    demo = getattr(ctx.app, "demo_active", lambda: False)()
    if demo:
        _stop_worker()
        html = _card("演示模式 · 不访问摄像头", "以下为演示数值；开启后才会访问真实摄像头。",
                     "#8b96ad", _demo_state(), "")
        return {"title": "在场镜头", "html": html}
    enabled = bool(ctx.kv_get("enabled", False))
    state = _stats(ctx)
    error = str(state.get("last_error") or "")
    if not enabled:
        status = "摄像头未开启"
        detail = "开启后每 8 秒在本机判断一次；画面不保存。"
        color = "#8b96ad"
        buttons = _button("开启摄像头", "toggle", True) + _button("检测一次", "probe")
    elif error and float(state.get("samples", 0) or 0) <= 0:
        status = "摄像头不可用"
        detail = error[:120]
        color = "#FF7FA3"
        buttons = _button("重新检测", "probe") + _button("关闭", "toggle")
    elif float(state.get("samples", 0) or 0) <= 0:
        status = "正在打开摄像头…"
        detail = "每 8 秒采样一次。"
        color = "#FFC978"
        buttons = _button("关闭", "toggle")
    else:
        last = state.get("last_status")
        if last == "seen":
            if int(state.get("faces", 0) or 0) > 0:
                status, detail = "看到你", "镜头前检测到人脸。"
            elif int(state.get("bodies", 0) or 0) > 0:
                status, detail = "看到人形", "识别到人形轮廓，但没有正脸。"
            else:
                status, detail = "镜头前有人", "检测到人形信号。"
            color = "#5EE0C0"
        elif last == "motion":
            status, detail, color = "画面有动静", "暂未识别到人脸，但画面在变化。", "#6EA8FE"
        elif last == "dark":
            status, detail, color = "镜头被遮住", "画面几乎全黑，暂时无法判断。", "#FFC978"
        elif last == "away":
            status, detail, color = "暂时没看到你", "已经连续两帧没有检测到你。", "#FF7FA3"
        else:
            status, detail, color = "等待第一帧", "摄像头已开启。", "#8b96ad"
        buttons = _button("关闭摄像头", "toggle", True) + _button("检测一次", "probe")
    html = _card(status, detail, color, state, buttons)
    js = """
    const callCam = async (cmd) => {
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'camera_presence', command: cmd}});
        toast(r.message || '已执行', r.ok ? 'ok' : 'err');
        setTimeout(() => location.reload(), 750);
      } catch (e) { toast(e.message, 'err'); }
    };
    container.querySelectorAll('[data-cam]').forEach((btn) => {
      btn.addEventListener('click', () => callCam(btn.getAttribute('data-cam')));
    });
    """
    return {"title": "在场镜头", "html": html, "js": js}


def commands(ctx):
    return [
        {"id": "toggle", "label": "开启 / 关闭"},
        {"id": "probe", "label": "检测一次"},
        {"id": "status", "label": "查看今日镜头"},
    ]


def run_command(ctx, cmd):
    if cmd == "toggle":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不访问摄像头。"}
        enabled = bool(ctx.kv_get("enabled", False))
        if enabled:
            ctx.kv_set("enabled", False)
            _stop_worker()
            _write_stats(ctx)
            return {"ok": True, "message": "摄像头已关闭，画面缓冲已释放。"}
        ok, error = _ensure_worker(ctx)
        if not ok:
            return {"ok": False, "message": error}
        ctx.kv_set("enabled", True)
        _write_stats(ctx)
        return {"ok": True, "message": "摄像头已开启：只在本机判断，不保存画面。"}
    if cmd == "reset_data":
        _stop_worker()
        with _LOCK:
            _STATE.clear()
            _STATE.update(_blank_state())
        ctx.kv_set("enabled", False)
        return {"ok": True, "message": "在场镜头已停止并清空内存样本。"}
    if cmd == "probe":
        if getattr(ctx.app, "demo_active", lambda: False)():
            return {"ok": False, "message": "演示模式不访问摄像头。"}
        return _probe(ctx)
    if cmd == "status":
        enabled = bool(ctx.kv_get("enabled", False))
        state = _stats(ctx)
        if not enabled and float(state.get("samples", 0) or 0) <= 0:
            return {"ok": True, "message": "在场镜头未开启。"}
        last = {"seen": "看到你", "motion": "画面有动静", "away": "暂时没看到你",
                "dark": "镜头被遮住"}.get(state.get("last_status"), "等待第一帧")
        return {"ok": True, "message": (
            f"在场镜头{'开启' if enabled else '已关闭'} · {last} · "
            f"今天镜头前 {_fmt_min(state.get('seen_sec'))}，画面活动 {_fmt_min(state.get('motion_sec'))}，"
            f"离开 {int(state.get('away_count', 0) or 0)} 次。")}
    return {"ok": False, "message": "未知命令"}


def on_load(ctx):
    _stop_worker()
    _roll()
    ctx.log("在场镜头已加载；默认关闭，开启后才会访问摄像头。")


def on_unload(ctx):
    try:
        _write_stats(ctx)
    except Exception:
        pass
    _stop_worker()
    ctx.log("在场镜头已卸载，摄像头已释放。")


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
    samples = int(saved.get("samples", 0) or 0)
    if samples < 3:
        return None
    seen = _fmt_min(saved.get("seen_sec"))
    motion = _fmt_min(saved.get("motion_sec"))
    away = int(saved.get("away_count", 0) or 0)
    longest = _fmt_min(saved.get("longest_seen"))
    if float(saved.get("seen_sec", 0) or 0) <= 0 and float(saved.get("motion_sec", 0) or 0) <= 0:
        return f"在场镜头：今天开启了摄像头，但没有在镜头里看到人（离开 {away} 次）。"
    return (f"在场镜头：今天镜头前 {seen}，另外有 {motion} 画面活动；"
            f"离开 {away} 次，最长连续在镜头前 {longest}。")