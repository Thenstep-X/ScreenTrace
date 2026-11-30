from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

log = logging.getLogger("tray")
ROOT = Path(__file__).resolve().parent.parent
_last_spawn = 0.0


def _pythonw() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        candidate = exe.with_name("pythonw.exe")
        if candidate.exists():
            return candidate
    return exe


def _spawn_client() -> bool:
    global _last_spawn
    now = time.time()
    if now - _last_spawn < 5:
        return True
    _last_spawn = now
    flags = 0x00000008 | 0x00000200 | 0x08000000 if os.name == "nt" else 0
    try:
        subprocess.Popen(
            [str(_pythonw()), str(ROOT / "run.py"), "--open"],
            cwd=str(ROOT), close_fds=True, creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        log.exception("启动桌面窗口失败")
        return False


def _icon_image():
    from PIL import Image, ImageDraw

    for path in (ROOT / "assets" / "screentrace.png", ROOT / "assets" / "screentrace.ico"):
        try:
            with Image.open(path) as source:
                return source.convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:
            continue

    # 资源缺失时的兜底图形，保持托盘仍可用。
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2, 2, size - 2, size - 2), radius=16, fill="#0e1424", outline="#22304a", width=2)
    draw.arc((12, 12, 52, 52), start=-90, end=120, fill="#6EA8FE", width=5)
    draw.arc((12, 12, 52, 52), start=120, end=210, fill="#5EE0C0", width=5)
    draw.arc((12, 12, 52, 52), start=210, end=270, fill="#B79CFF", width=5)
    draw.line((32, 32, 32, 20), fill="#e8edf7", width=3)
    draw.line((32, 32, 41, 37), fill="#e8edf7", width=3)
    draw.ellipse((29, 29, 35, 35), fill="#e8edf7")
    return img


def start_tray(app):
    try:
        import pystray
    except Exception as exc:
        log.warning("托盘不可用（pystray 未安装）：%r", exc)
        return None

    def on_open(icon=None, item=None):
        if callable(getattr(app, "show_ui", None)):
            try:
                if app.show_ui():
                    return
            except Exception:
                log.exception("唤起应用窗口失败")
        if _spawn_client():
            return
        webbrowser.open(app.url())

    def on_quick(icon=None, item=None):
        live = app.metrics.live_summary()
        current = app.collector.snapshot().get("current")
        text = f"今日已记录 {int(live['active_sec'] // 60)} 分钟 · 健康分 {live['score']}"
        if current:
            text = f"正在用 {current['app']} · " + text
        app.notifier.toast("时迹 · 今日速览", text)

    def on_pause(icon=None, item=None):
        paused = not bool(app.cfg.get("paused"))
        app.cfg.set("paused", paused)
        if paused:
            app.collector.stop_current("paused")
        if icon is not None:
            icon.title = "时迹 · 已暂停" if paused else "时迹 · ScreenTrace"

    def on_panic(icon=None, item=None):
        app.cfg.set("paused", True)
        app.collector.stop_current("privacy")
        app.notifier.toast("时迹 · 隐私急救", "记录已暂停，窗口已收起。从托盘可恢复记录。")
        if callable(getattr(app, "ui_hide", None)):
            try:
                app.ui_hide()
            except Exception:
                log.exception("隐私急救隐藏窗口失败")
        if icon is not None:
            icon.title = "时迹 · 已暂停"

    def on_digest(icon=None, item=None):
        threading.Thread(
            target=lambda: app.digest.generate(trigger="manual", allow_llm=True, notify=True),
            daemon=True,
        ).start()

    def on_reload(icon=None, item=None):
        app.plugins.reload()
        app.notifier.toast("时迹", "插件已全部热重载")

    def on_data(icon=None, item=None):
        import os
        try:
            os.startfile(str(app.cfg.data_dir))
        except Exception:
            log.exception("打开数据目录失败")

    def on_quit(icon=None, item=None):
        app.request_stop()

    menu = pystray.Menu(
        pystray.MenuItem("打开时迹面板", on_open, default=True),
        pystray.MenuItem("今日速览", on_quick),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(lambda item: "恢复记录" if app.cfg.get("paused") else "暂停记录", on_pause),
        pystray.MenuItem("隐私急救（暂停并隐藏）", on_panic),
        pystray.MenuItem("生成今日思考", on_digest),
        pystray.MenuItem("重载插件", on_reload),
        pystray.MenuItem("打开数据目录", on_data),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出时迹", on_quit),
    )
    icon = pystray.Icon("ScreenTrace", _icon_image(), "时迹 · ScreenTrace", menu)
    app.notifier.set_tray(icon)
    thread = threading.Thread(target=icon.run, name="tray", daemon=True)
    thread.start()
    log.info("系统托盘已启动")
    return icon