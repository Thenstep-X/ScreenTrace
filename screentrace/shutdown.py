from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes as wt

log = logging.getLogger("shutdown")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_CLOSE = 0x0010
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
HWND_MESSAGE = wt.HWND(-3)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT


class ShutdownWatcher(threading.Thread):
    """监听系统关机/睡眠消息，在用户合上电脑前留下最后一份复盘。"""

    def __init__(self, on_shutdown, on_suspend):
        super().__init__(name="shutdown-watcher", daemon=True)
        self.on_shutdown = on_shutdown
        self.on_suspend = on_suspend
        self._hwnd = None
        self._wndproc = WNDPROC(self._handle)
        self.ready = threading.Event()

    def run(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinst
            wc.lpszClassName = "ScreenTraceShutdownWnd"
            user32.RegisterClassW(ctypes.byref(wc))
            self._hwnd = user32.CreateWindowExW(
                0, "ScreenTraceShutdownWnd", "ScreenTrace", 0,
                0, 0, 0, 0, HWND_MESSAGE, None, hinst, None,
            )
            if not self._hwnd:
                log.warning("关机监听窗口创建失败，错误码 %s", ctypes.get_last_error())
                return
            self.ready.set()
            log.info("关机/睡眠监听已就绪")
            msg = wt.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            log.exception("关机监听线程异常")
        finally:
            self.ready.set()

    def _handle(self, hwnd, msg, wparam, lparam):
        if msg == WM_QUERYENDSESSION:
            log.info("收到关机查询，准备留下今日复盘")
            try:
                self.on_shutdown()
            except Exception:
                log.exception("关机处理失败")
            return 1
        if msg == WM_ENDSESSION:
            return 0
        if msg == WM_POWERBROADCAST and wparam == PBT_APMSUSPEND:
            log.info("系统即将睡眠")
            try:
                self.on_suspend()
            except Exception:
                log.exception("睡眠处理失败")
            return 1
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def stop(self):
        if self._hwnd:
            try:
                user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass