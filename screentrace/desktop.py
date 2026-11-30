"""桌面窗口宿主。

把本地面板装进一个无边框应用窗口：自绘标题栏负责拖动、最小化、最大化与关闭，
窗口尺寸/位置记在 data/ui.json，关闭按钮默认收进托盘继续记录。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import threading
import urllib.request
from pathlib import Path

log = logging.getLogger("desktop")

WM_SETICON = 0x0080
WM_SYSCOMMAND = 0x0112
SC_SIZE = 0xF000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
GWL_STYLE = -16
WS_THICKFRAME = 0x00040000
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
ICON_SMALL = 0
ICON_BIG = 1
GCLP_HICON = -14
GCLP_HICONSM = -34
SM_CXICON = 11
SM_CXSMICON = 49
APP_USER_MODEL_ID = "ScreenTrace.TimeTrace.1"

RESIZE_HITS = {
    "left": 10, "right": 11, "top": 12,
    "topleft": 13, "topright": 14, "bottom": 15,
    "bottomleft": 16, "bottomright": 17,
}

_user32 = ctypes.windll.user32 if os.name == "nt" else None
_dwmapi = ctypes.windll.dwmapi if os.name == "nt" else None


def set_app_user_model_id() -> None:
    """让 Windows 任务栏把进程当作“时迹”，而不是 pythonw.exe。"""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p(APP_USER_MODEL_ID)
        )
    except Exception:
        log.debug("AppUserModelID 设置失败", exc_info=True)


def enable_dpi_awareness() -> None:
    """必须在任何窗口（含托盘、WebView）创建之前调用，否则高 DPI 屏上会按 100% 渲染。"""
    set_app_user_model_id()
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

if os.name == "nt":
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SendMessageW.restype = ctypes.c_ssize_t
    _user32.SendMessageW.argtypes = [wt.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.SetClassLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetClassLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]


def _get_int(name: str, default: int = 0) -> int:
    try:
        return int(_user32.GetSystemMetrics(name))
    except Exception:
        return default


SPI_GETWORKAREA = 0x0030


def _work_area() -> tuple[int, int, int, int]:
    """返回主屏工作区（物理像素，不含任务栏）。"""
    try:
        rect = wt.RECT()
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 0 and h > 0:
                return rect.left, rect.top, w, h
    except Exception:
        pass
    return 0, 0, _get_int(0) or 1280, _get_int(1) or 720


def _is_zoomed(hwnd: int) -> bool:
    try:
        return bool(_user32.IsZoomed(hwnd))
    except Exception:
        return False


def _is_iconic(hwnd: int) -> bool:
    try:
        return bool(_user32.IsIconic(hwnd))
    except Exception:
        return False


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wt.UINT),
        ("flags", wt.UINT),
        ("showCmd", wt.UINT),
        ("ptMinPosition", wt.POINT),
        ("ptMaxPosition", wt.POINT),
        ("rcNormalPosition", wt.RECT),
    ]


def _normal_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """取窗口正常态的外框（最大化/最小化时也能拿到还原后的位置）。"""
    try:
        wp = _WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(wp)
        if _user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            r = wp.rcNormalPosition
            if r.right > r.left and r.bottom > r.top:
                return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)
    except Exception:
        pass
    return None


def _dpi_scale(hwnd: int) -> float:
    try:
        dpi = int(_user32.GetDpiForWindow(hwnd) or 96)
        return max(1.0, dpi / 96.0)
    except Exception:
        return 1.0


def focus_existing_window(pids) -> bool:
    """按进程号找到已打开的应用窗口并唤到前台。"""
    if os.name != "nt":
        return False
    wanted = {int(p) for p in (pids or ()) if p}
    if not wanted:
        return False
    found: list[tuple[int, int, int]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum(hwnd, _lparam):
        try:
            pid = wt.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in wanted and not _user32.GetWindow(hwnd, 4):
                visible = 1 if _user32.IsWindowVisible(hwnd) else 0
                titled = 1 if _user32.GetWindowTextLengthW(hwnd) > 0 else 0
                if visible or titled:
                    found.append((visible, titled, int(hwnd)))
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(_enum, 0)
    except Exception:
        return False
    if not found:
        return False
    found.sort(reverse=True)
    hwnd = found[0][2]
    try:
        if _is_iconic(hwnd):
            _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        _user32.ShowWindow(hwnd, 5)      # SW_SHOW
        _user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


# ---------------- 几何状态 ----------------

def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def fit_geometry(state: dict) -> dict:
    """把窗口几何夹到当前屏幕工作区内，返回可直接交给 pywebview 的参数。"""
    try:
        width = int(state.get("width") or 1280)
        height = int(state.get("height") or 820)
    except (TypeError, ValueError):
        width, height = 1280, 820
    try:
        dpi = int(_user32.GetDpiForSystem() or 96)
    except Exception:
        dpi = 96
    scale = dpi / 96.0
    wx, wy, ww, wh = _work_area()
    lw, lh = int(ww / scale), int(wh / scale)
    width = _clamp(width, 980, max(980, min(lw - 24, 3840)))
    height = _clamp(height, 640, max(640, min(lh - 24, 2400)))
    maximized = bool(state.get("maximized"))
    x = state.get("x")
    y = state.get("y")
    if x is None or y is None:
        # 主屏工作区居中
        x = int(wx / scale + (lw - width) / 2)
        y = int(wy / scale + (lh - height) / 2)
    else:
        try:
            x, y = int(x), int(y)
        except (TypeError, ValueError):
            x = y = None
    if x is not None and y is not None:
        # 至少要留出 120px 宽、60px 高的标题区可见，避免窗口落在屏幕外
        vx, vy = int(_get_int(76) / scale), int(_get_int(77) / scale)
        vw, vh = int(_get_int(78) / scale), int(_get_int(79) / scale)
        if not (vw and vh):
            vx, vy, vw, vh = 0, 0, lw, lh
        if x > vx + vw - 120 or x + width < vx + 120 or y > vy + vh - 60 or y + height < vy + 60:
            x = int(wx / scale + (lw - width) / 2)
            y = int(wy / scale + (lh - height) / 2)
    return {"width": width, "height": height, "x": x, "y": y, "maximized": maximized}


def load_state(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(path: Path, state: dict) -> None:
    try:
        path = Path(path)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, path)
    except Exception:
        log.debug("窗口状态保存失败", exc_info=True)


# ---------------- 图标 ----------------

def ensure_icon(data_dir: Path) -> Path | None:
    """把内置的多尺寸 ICO 同步到数据目录；旧数据目录也会自动升级。"""
    path = Path(data_dir) / "screentrace.ico"
    asset = Path(__file__).resolve().parent.parent / "assets" / "screentrace.ico"
    try:
        if asset.is_file():
            blob = asset.read_bytes()
            if not path.is_file() or path.read_bytes() != blob:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".ico.tmp")
                tmp.write_bytes(blob)
                os.replace(tmp, path)
            return path
    except Exception:
        log.debug("内置图标同步失败", exc_info=True)
        if path.is_file() and path.stat().st_size > 0:
            return path
    if path.is_file() and path.stat().st_size > 0:
        return path
    try:
        from PIL import Image

        from .tray import _icon_image

        img = _icon_image().resize((256, 256), Image.LANCZOS)
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="ICO",
                 sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        return path
    except Exception:
        log.debug("窗口图标生成失败", exc_info=True)
        return None


# ---------------- JS 接口 ----------------

class DesktopApi:
    """暴露给页面 JS 的窗口控制接口（只有公开方法会被 pywebview 挂到 window.pywebview.api）。"""

    def __init__(self) -> None:
        self._window = None
        self._owner = None
        self._port: int | None = None
        self._client = True
        self._token = ""
        self._quitting = False
        self._hwnd = 0
        self._state_path: Path | None = None
        self._state: dict = {}
        self._framed = False
        self._geometry_applied = False
        self._lock = threading.Lock()

    # ---- 绑定 ----
    def _hwnd_now(self) -> int:
        if self._hwnd:
            return self._hwnd
        try:
            native = getattr(self._window, "native", None)
            if native is not None:
                self._hwnd = int(native.Handle)
        except Exception:
            self._hwnd = 0
        if not self._hwnd:
            try:
                self._hwnd = int(_user32.FindWindowW(None, "时迹 · ScreenTrace") or 0)
            except Exception:
                self._hwnd = 0
        return self._hwnd

    # ---- 公开接口 ----
    def start_resize(self, edge: str) -> bool:
        hit = RESIZE_HITS.get(str(edge))
        hwnd = self._hwnd_now()
        if not (hit and hwnd):
            return False
        try:
            _user32.ReleaseCapture()
            _user32.SendMessageW(hwnd, WM_SYSCOMMAND, SC_SIZE | hit, 0)
            return True
        except Exception:
            log.debug("窗口缩放失败", exc_info=True)
            return False

    def minimize(self) -> bool:
        try:
            self._window.minimize()
            return True
        except Exception:
            return False

    def toggle_max(self) -> bool:
        hwnd = self._hwnd_now()
        try:
            if hwnd and _is_zoomed(hwnd):
                self._window.restore()
                return False
            self._window.maximize()
            return True
        except Exception:
            return False

    def is_max(self) -> bool:
        return _is_zoomed(self._hwnd_now())

    def close_window(self) -> bool:
        """标题栏关闭：有后台托盘时收进托盘，独立窗口则直接退出。"""
        if self._client:
            return self._destroy()
        self._save_state()
        threading.Timer(0.02, self._hide_now).start()
        return True

    def quit_app(self) -> bool:
        if self._quitting:
            return True
        self._quitting = True
        self._save_state()
        if self._owner is not None:
            threading.Thread(target=self._owner.request_stop, name="ui-quit", daemon=True).start()
            return True
        threading.Thread(target=self._shutdown_remote, name="ui-shutdown", daemon=True).start()
        threading.Timer(0.35, self._destroy).start()
        return True

    # ---- 主线程回调 ----
    def _on_shown(self) -> None:
        hwnd = self._hwnd_now()
        if hwnd and not self._framed:
            self._framed = True
            self._apply_frame(hwnd)

    def _on_loaded(self) -> None:
        hwnd = self._hwnd_now()
        if hwnd and not self._framed:
            self._framed = True
            self._apply_frame(hwnd)
        self._apply_geometry(hwnd)
        try:
            self._window.show()
        except Exception:
            log.debug("显示窗口失败", exc_info=True)
        if hwnd:
            self._apply_taskbar_icon(hwnd)
            refresh = threading.Timer(0.8, self._apply_taskbar_icon, args=(self._hwnd_now(),))
            refresh.daemon = True
            refresh.start()
        if self._state.get("maximized"):
            try:
                self._window.maximize()
            except Exception:
                pass
        if self._client:
            threading.Thread(target=self._report_ui, args=("attach",), daemon=True).start()
        self._sync_max_js()

    def _on_closing(self) -> bool:
        """True = 允许关闭；False = 取消关闭。"""
        if self._quitting:
            return True
        if self._client:
            self._save_state()
            return True
        self._save_state()
        threading.Timer(0.02, self._hide_now).start()
        return False

    def _on_max_changed(self, maximized: bool) -> None:
        self._sync_max_js()
        self._state["maximized"] = bool(maximized)
        self._save_state()

    # ---- 供托盘 / HTTP 调用 ----
    def hide_window(self) -> bool:
        """隐私急救：保存位置后把窗口收进托盘，记录状态由调用方决定。"""
        self._save_state()
        threading.Timer(0.02, self._hide_now).start()
        return True

    def show_window(self) -> bool:
        try:
            self._window.show()
            if _is_iconic(self._hwnd_now()):
                self._window.restore()
            try:
                self._window.evaluate_js("window.__stShown && window.__stShown()")
            except Exception:
                pass
            return True
        except Exception:
            log.exception("唤起窗口失败")
            return False

    def shutdown_window(self) -> None:
        self._quitting = True
        self._save_state()
        self._destroy()

    # ---- 内部 ----
    def _hide_now(self) -> None:
        try:
            self._window.hide()
        except Exception:
            log.debug("隐藏窗口失败", exc_info=True)

    def _destroy(self) -> bool:
        if self._client:
            self._report_ui("detach")
        try:
            self._window.destroy()
            return True
        except Exception:
            log.debug("销毁窗口失败", exc_info=True)
            return False

    def _report_ui(self, path: str) -> None:
        """客户端窗口向后台登记/注销自己的进程号，便于下次启动直接唤起。"""
        if not self._client or not self._port:
            return
        try:
            data = json.dumps({"pid": os.getpid()}).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if self._token:
                headers["X-ST-Token"] = self._token
            req = urllib.request.Request(
                f"http://127.0.0.1:{self._port}/api/ui/{path}", data=data,
                headers=headers, method="POST",
            )
            urllib.request.urlopen(req, timeout=2).read()
        except Exception:
            log.debug("窗口登记失败：%s", path, exc_info=True)

    def _apply_frame(self, hwnd: int) -> None:
        """补回可缩放边框并启用 Win11 圆角。"""
        try:
            style = _user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
            if not style & WS_THICKFRAME:
                _user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style | WS_THICKFRAME)
                _user32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                                     SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        except Exception:
            log.debug("窗口边框设置失败", exc_info=True)
        try:
            value = ctypes.c_int(DWMWCP_ROUND)
            _dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                          ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass
        self._apply_taskbar_icon(hwnd)

    def _apply_geometry(self, hwnd: int) -> None:
        """按保存的逻辑尺寸精确摆放窗口，避免 pywebview 初始化尺寸与 DPI 缩放产生漂移。"""
        if not hwnd or self._geometry_applied or self._state.get("maximized"):
            return
        self._geometry_applied = True
        try:
            state = self._state
            width = int(state.get("width") or 0)
            height = int(state.get("height") or 0)
            if width <= 0 or height <= 0:
                return
            scale = _dpi_scale(hwnd)
            _user32.SetWindowPos(
                hwnd, None,
                int(int(state.get("x") or 0) * scale),
                int(int(state.get("y") or 0) * scale),
                int(width * scale), int(height * scale),
                SWP_NOZORDER | SWP_NOACTIVATE,
            )
        except Exception:
            log.debug("窗口位置恢复失败", exc_info=True)

    def _apply_taskbar_icon(self, hwnd: int) -> None:
        try:
            from .config import Config

            ico = ensure_icon(Config().data_dir)
            if not ico:
                return
            small_px = max(16, _get_int(SM_CXSMICON, 16))
            big_px = max(32, _get_int(SM_CXICON, 32))
            small = _user32.LoadImageW(None, str(ico), IMAGE_ICON, small_px, small_px, LR_LOADFROMFILE)
            big = _user32.LoadImageW(None, str(ico), IMAGE_ICON, big_px, big_px, LR_LOADFROMFILE)
            if small:
                _user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
                _user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, small)
            if big:
                _user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
                _user32.SetClassLongPtrW(hwnd, GCLP_HICON, big)
        except Exception:
            log.debug("任务栏图标设置失败", exc_info=True)

    def _sync_max_js(self) -> None:
        try:
            zoomed = "true" if _is_zoomed(self._hwnd_now()) else "false"
            self._window.evaluate_js(f"window.__stMax && window.__stMax({zoomed})")
        except Exception:
            pass

    def _save_state(self) -> None:
        if not self._state_path or not self._window:
            return
        try:
            hwnd = self._hwnd_now()
            rect = _normal_rect(hwnd)
            if rect:
                scale = _dpi_scale(hwnd)
                left, top, width, height = rect
                with self._lock:
                    self._state["x"] = int(left / scale)
                    self._state["y"] = int(top / scale)
                    self._state["width"] = int(width / scale)
                    self._state["height"] = int(height / scale)
            self._state["maximized"] = bool(_is_zoomed(hwnd))
            save_state(self._state_path, self._state)
        except Exception:
            log.debug("窗口状态保存失败", exc_info=True)

    def _shutdown_remote(self) -> None:
        if not self._port:
            return
        try:
            data = b"{}"
            headers = {"Content-Type": "application/json"}
            if self._token:
                headers["X-ST-Token"] = self._token
            req = urllib.request.Request(
                f"http://127.0.0.1:{self._port}/api/shutdown", data=data,
                headers=headers, method="POST",
            )
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:
            log.debug("远程退出请求失败", exc_info=True)


# ---------------- 启动 ----------------

def run_window(url: str, owner=None, port: int | None = None) -> int:
    """在调用线程（必须是主线程）打开应用窗口，直到窗口关闭后返回。"""
    enable_dpi_awareness()
    import webview

    from .config import Config

    cfg = Config()
    marker = cfg.data_dir / ".clear_webview"
    if marker.exists():
        import shutil
        shutil.rmtree(cfg.data_dir / "webview", ignore_errors=True)
        try:
            marker.unlink()
        except Exception:
            pass
    set_app_user_model_id()
    state_path = cfg.data_dir / "ui.json"
    state = fit_geometry(load_state(state_path))
    api = DesktopApi()
    # 先挂状态，create_window 之后补上 window 引用
    api._state_path = state_path
    api._state = dict(state)
    api._port = port
    api._owner = owner
    api._client = owner is None
    try:
        api._token = (cfg.data_dir / "api_token").read_text("ascii").strip()
    except Exception:
        api._token = ""

    icon = ensure_icon(cfg.data_dir)
    window = webview.create_window(
        "时迹 · ScreenTrace",
        url,
        js_api=api,
        width=state["width"],
        height=state["height"],
        x=state["x"],
        y=state["y"],
        min_size=(980, 640),
        frameless=True,
        easy_drag=False,
        shadow=True,
        background_color="#07090f",
        hidden=True,
        text_select=True,
        zoomable=False,
    )
    if window is None:
        raise RuntimeError("无法创建桌面窗口")
    api._window = window

    window.events.shown += api._on_shown
    window.events.loaded += api._on_loaded
    window.events.closing += api._on_closing
    window.events.maximized += lambda: api._on_max_changed(True)
    window.events.restored += lambda: api._on_max_changed(False)

    if owner is not None:
        owner.ui_attached = True
        owner.ui_show = api.show_window
        owner.ui_hide = api.hide_window
        owner.ui_shutdown = api.shutdown_window

    log.info("桌面窗口启动：%s（%s）", url, "后台进程内" if owner is not None else "连接已有后台")
    try:
        webview.start(
            debug=False,
            private_mode=False,
            storage_path=str(cfg.data_dir / "webview"),
            icon=str(icon) if icon else None,
        )
    finally:
        if owner is not None:
            owner.ui_attached = False
            owner.ui_show = None
            owner.ui_hide = None
            owner.ui_shutdown = None
    return 0
