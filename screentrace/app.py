from __future__ import annotations

import logging
import threading
import time
import webbrowser

from . import VERSION, demo, shortcut
from .collector import Collector
from .config import Config
from .db import DB
from .digest import DigestManager
from .metrics import Metrics
from .notify import Notifier
from .plugins import PluginManager
from .shots import ShotService
from .shutdown import ShutdownWatcher
from .categorize import Rules
from .util import setup_logging

log = logging.getLogger("app")


class App:
    def __init__(self, open_browser: bool = False):
        self.cfg = Config()
        setup_logging(self.cfg.logs_dir)
        self.db = DB(self.cfg.db_path)
        self.db.init()
        self.rules = Rules(self.db)
        self.metrics = Metrics(self.db, self.cfg)
        self.notifier = Notifier()
        self.collector = Collector(self.cfg, self.rules, self.db)
        self.collector.demo_guard = self.demo_active
        self.plugins = PluginManager(self)
        self.collector.on_session_closed = self.plugins.on_session
        self.shots = ShotService(self)
        self.digest = DigestManager(self)
        self.shutdown_watcher = ShutdownWatcher(self.digest.on_system_shutdown, self.digest.on_suspend)
        self.server = None
        self.tray_icon = None
        # 桌面窗口接入点：窗口宿主会替换这几个钩子
        self.ui_attached = False
        self.ui_show = None
        self.ui_hide = None
        self.ui_shutdown = None
        self.ui_client_pids: set[int] = set()
        self.started_at = time.time()
        self.stop_event = threading.Event()
        self.open_browser = open_browser
        self._stopping = False
        self._demo_checked = 0.0
        self._demo_active = False

    def url(self) -> str:
        return f"http://127.0.0.1:{int(self.cfg.get('port') or 8787)}/"

    def show_ui(self) -> bool:
        """优先唤起本进程窗口，其次唤起已登记的独立客户端，最后交给调用方兜底。"""
        if callable(self.ui_show):
            try:
                return bool(self.ui_show())
            except Exception:
                log.debug("唤起本进程窗口失败", exc_info=True)
        pids = [int(p) for p in getattr(self, "ui_client_pids", ()) or () if p]
        if pids:
            try:
                from .desktop import focus_existing_window

                if focus_existing_window(pids):
                    return True
            except Exception:
                log.debug("唤起独立客户端失败", exc_info=True)
            self.ui_client_pids.clear()
        return False

    def demo_active(self) -> bool:
        now = time.time()
        if now - self._demo_checked < 3.0:
            return self._demo_active
        self._demo_checked = now
        try:
            self._demo_active = (
                self.db.meta_get("demo_seeded") == "1"
                and bool(self.db.q1("SELECT 1 FROM sessions WHERE is_demo = 1 LIMIT 1"))
            )
        except Exception:
            self._demo_active = False
        return self._demo_active

    def invalidate_demo(self):
        self._demo_checked = 0.0
        self._demo_active = False

    def start(self):
        from .server import Server
        from .tray import start_tray

        self.plugins.boot()
        try:
            demo.seed_if_needed(self)
        except Exception:
            log.exception("演示数据写入失败")
        self.invalidate_demo()
        # 预热演示状态，避免插件/采集线程在启动窗口读到旧缓存
        log.info("启动后演示状态：%s", self.demo_active())
        if self.cfg.get("desktop_shortcut"):
            try:
                shortcut.enable()
            except Exception:
                log.exception("桌面快捷方式创建失败")
        self.collector.start()
        self.shots.start()
        self.plugins.start()
        self.digest.start()
        self.shutdown_watcher.start()
        self.server = Server(self)
        self.server.start()
        self.tray_icon = start_tray(self)
        if self.open_browser and self.cfg.get("open_browser_on_start", True):
            threading.Timer(0.8, lambda: webbrowser.open(self.url())).start()
        self.db.event("app", "start " + VERSION)
        log.info("时迹运行中：%s", self.url())

    def wait(self):
        try:
            while not self.stop_event.wait(1.0):
                pass
        except KeyboardInterrupt:
            log.info("收到 Ctrl+C")
        finally:
            self.request_stop()

    def request_stop(self):
        if self._stopping:
            return
        self._stopping = True
        log.info("正在退出…")
        if callable(self.ui_shutdown):
            try:
                self.ui_shutdown()
            except Exception:
                log.exception("关闭桌面窗口失败")
        try:
            self.collector.stop_current("app-exit")
        except Exception:
            pass
        for thread in (self.collector, self.shots, self.digest, self.plugins, self.shutdown_watcher):
            try:
                thread.stop()
            except Exception:
                pass
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.notifier.set_tray(None)
        if self.server is not None:
            try:
                self.server.stop()
            except Exception:
                log.exception("HTTP 服务停止失败")
        for thread in (self.collector, self.shots, self.plugins, self.digest):
            try:
                thread.join(timeout=5)
            except Exception:
                pass
        try:
            self.db.event("app", "stop")
        except Exception:
            pass
        self.stop_event.set()
        log.info("时迹已退出")