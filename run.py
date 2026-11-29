#!/usr/bin/env python
"""时迹 ScreenTrace 启动器。

  python run.py             启动桌面窗口（后台无进程时一并启动后台）
  python run.py --window    同上，显式指定桌面窗口
  python run.py --browser   用系统浏览器打开面板
  python run.py --daemon    仅后台运行（开机自启用）
  python run.py --open      确保运行并唤起窗口
  python run.py --stop      停止后台
  python run.py --status    查看状态
  python run.py --digest    立即生成今日思考
  python run.py --install-autostart / --uninstall-autostart
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from screentrace import autostart  # noqa: E402
from screentrace.config import Config  # noqa: E402
from screentrace.desktop import enable_dpi_awareness  # noqa: E402

_TOKEN_PATH: Path | None = None


def _auth_headers() -> dict:
    if _TOKEN_PATH is None:
        return {}
    try:
        token = _TOKEN_PATH.read_text("ascii").strip()
    except Exception:
        return {}
    return {"X-ST-Token": token} if token else {}


def _say(text: str):
    try:
        print(text)
    except Exception:
        pass


def _pythonw() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        candidate = exe.with_name("pythonw.exe")
        if candidate.exists():
            return candidate
    return exe


def _get(port: int, path: str, timeout: float = 2.0):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=_auth_headers())
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post(port: int, path: str, payload: dict | None = None, timeout: float = 90.0):
    data = json.dumps(payload or {}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    headers.update(_auth_headers())
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers=headers, method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _health(port: int) -> bool:
    try:
        _get(port, "/api/health", timeout=0.8)
        return True
    except Exception:
        return False


def _spawn_daemon():
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_GROUP | NO_WINDOW
    subprocess.Popen(
        [str(_pythonw()), str(ROOT / "run.py"), "--daemon"],
        cwd=str(ROOT), close_fds=True, creationflags=flags,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _ensure_running(port: int, wait: float = 30.0) -> bool:
    if _health(port):
        return True
    _spawn_daemon()
    deadline = time.time() + wait
    while time.time() < deadline:
        if _health(port):
            return True
        time.sleep(0.25)
    return False


def _open_existing(port: int, url: str, browser: bool = False) -> int:
    if browser:
        webbrowser.open(url)
        return 0
    try:
        status = _get(port, "/api/status", timeout=2.0)
        if status.get("ui"):
            result = _post(port, "/api/ui/show", timeout=5.0)
            if result.get("ok"):
                _say("窗口已唤起。")
                return 0
    except Exception:
        pass
    try:
        from screentrace.desktop import run_window

        return run_window(url + "?app=1", owner=None, port=port)
    except Exception as exc:
        _say(f"桌面窗口不可用（{exc}），改用浏览器打开。")
        webbrowser.open(url)
        return 0


def _run_daemon() -> int:
    from screentrace.app import App

    app = App(open_browser=False)
    app.start()
    app.wait()
    return 0


def _run_app(mode: str = "window"):
    from screentrace.app import App

    cfg = Config()
    port = int(cfg.get("port") or 8787)
    url = f"http://127.0.0.1:{port}/"
    if _health(port):
        _say(f"时迹已在运行：{url}")
        return _open_existing(port, url, browser=(mode == "browser"))

    app = App(open_browser=False)
    app.start()
    if mode == "browser":
        webbrowser.open(app.url())
        app.wait()
        return 0

    try:
        from screentrace.desktop import run_window
    except Exception as exc:
        _say(f"桌面窗口不可用（{exc}），改用浏览器打开。")
        webbrowser.open(app.url())
        app.wait()
        return 0

    try:
        run_window(app.url() + "?app=1", owner=app, port=port)
    except Exception:
        _say("桌面窗口启动失败，已回退到浏览器；详见 data/logs/screentrace.log")
        webbrowser.open(app.url())
        app.wait()
    finally:
        app.request_stop()
    return 0


def main() -> int:
    global _TOKEN_PATH
    enable_dpi_awareness()
    args = [a.lower() for a in sys.argv[1:]]
    cfg = Config()
    _TOKEN_PATH = cfg.data_dir / "api_token"
    port = int(cfg.get("port") or 8787)
    url = f"http://127.0.0.1:{port}/"

    if "--install-autostart" in args:
        cmd = autostart.enable()
        _say(f"已设置开机自启：{cmd}")
        _say("正在启动时迹…" if _ensure_running(port) else "启动超时，请查看 data/logs/screentrace.log")
        return 0

    if "--uninstall-autostart" in args:
        autostart.disable()
        _say("已移除开机自启（当前进程不会被关闭）。")
        return 0

    if "--stop" in args:
        try:
            _post(port, "/api/shutdown", timeout=10)
            _say("已发送退出指令。")
        except Exception:
            _say("时迹似乎没有在运行。")
        return 0

    if "--status" in args:
        try:
            status = _get(port, "/api/status")
            _say(json.dumps(status, ensure_ascii=False, indent=2))
        except Exception:
            _say("时迹未运行。")
        return 0

    if "--digest" in args:
        if not _ensure_running(port):
            _say("无法启动时迹，请查看 data/logs/screentrace.log")
            return 1
        try:
            result = _post(port, "/api/digest/generate", {"trigger": "manual", "notify": True})
            if result.get("ok"):
                _say(result["digest"]["one_liner"])
                _say("完整复盘：" + url)
                return 0
            _say(result.get("reason") or result.get("error") or "生成失败")
            return 1
        except Exception as exc:
            _say(f"生成失败：{exc}")
            return 1

    if "--open" in args:
        if _health(port):
            return _open_existing(port, url)
        return _run_app("window")

    if "--daemon" in args:
        return _run_daemon()

    if "--browser" in args:
        return _run_app("browser")

    return _run_app("window")


if __name__ == "__main__":
    raise SystemExit(main())