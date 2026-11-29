from __future__ import annotations

import ast
import importlib.util
import json
import logging
import re
import threading
import time
import traceback
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .audit import AuditDB, PluginAccessLog

log = logging.getLogger("plugins")

HOOK_NAMES = ["on_load", "on_unload", "on_tick", "on_session", "on_shot", "on_digest", "widget", "commands", "run_command"]
ID_RE = re.compile(r"^[a-z][a-z0-9_\-]{1,31}$")
HOOK_TIMEOUTS = {"on_load": 5.0, "on_unload": 3.0, "widget": 3.0,
                 "commands": 2.0, "run_command": 8.0, "on_digest": 4.0}
DEFAULT_HOOK_TIMEOUT = 2.5

_CAP_GROUPS = [
    ("网络", {"socket", "requests", "httpx", "urllib", "http", "aiohttp", "websockets"}),
    ("系统", {"subprocess", "ctypes", "winreg", "win32api", "win32com"}),
    ("文件", {"os", "shutil", "pathlib", "glob", "tempfile"}),
    ("图像", {"cv2", "PIL", "imageio", "mss", "numpy"}),
    ("音频", {"sounddevice", "pyaudio", "wave", "speech_recognition"}),
    ("数据库", {"sqlite3"}),
]


def _scan_capabilities(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text("utf-8"))
    except Exception:
        return []
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return [name for name, modules in _CAP_GROUPS if roots & modules]


@dataclass
class PluginEntry:
    plugin_id: str
    path: Path | None
    name: str = ""
    version: str = "1.0"
    author: str = ""
    description: str = ""
    module: object = None
    mtime: float = 0.0
    enabled: bool = True
    error: str = ""
    loaded_at: float = 0.0
    hooks: list = field(default_factory=list)
    capabilities: list = field(default_factory=list)
    timeouts: int = 0


class PluginContext:
    def __init__(self, manager: "PluginManager", entry: PluginEntry):
        self._manager = manager
        self.entry = entry
        self.plugin_id = entry.plugin_id
        self.app = manager.app
        self.db = manager.db_for(entry.plugin_id)
        self.cfg = manager.app.cfg

    def log(self, message, level=logging.INFO):
        self._manager.plugin_log(self.plugin_id, str(message), level)

    def notify(self, title: str, message: str):
        if getattr(self.app, "demo_active", lambda: False)():
            self.log(f"演示模式，跳过系统通知：{title} {message}")
            return
        self.app.notifier.toast(title, message)

    def kv_get(self, key: str, default=None):
        row = self.db.q1(
            "SELECT value FROM plugin_kv WHERE plugin = ? AND key = ?", (self.plugin_id, key)
        )
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def kv_set(self, key: str, value):
        self.db.ex(
            "INSERT INTO plugin_kv(plugin, key, value) VALUES (?,?,?) "
            "ON CONFLICT(plugin, key) DO UPDATE SET value = excluded.value",
            (self.plugin_id, key, json.dumps(value, ensure_ascii=False)),
        )

    def kv_all(self) -> dict:
        rows = self.db.q("SELECT key, value FROM plugin_kv WHERE plugin = ?", (self.plugin_id,))
        out = {}
        for row in rows:
            try:
                out[row["key"]] = json.loads(row["value"])
            except Exception:
                out[row["key"]] = row["value"]
        return out

    def today(self) -> dict:
        return self.app.metrics.live_summary()

    def day_stats(self, day: str | None = None) -> dict:
        from .util import today_str
        return self.app.metrics.compute_day(day or today_str())

    def snapshot(self) -> dict:
        return self.app.collector.snapshot()

    def setting(self, key: str, default=None):
        return self.cfg.get(key, default)


class PluginManager(threading.Thread):
    def __init__(self, app):
        super().__init__(name="plugins", daemon=True)
        self.app = app
        self.cfg = app.cfg
        self.db = app.db
        self.dir = Path(app.cfg.plugins_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.registry: dict[str, PluginEntry] = {}
        self._lock = threading.RLock()
        self.access_log = PluginAccessLog()
        self._audit_dbs: dict[str, AuditDB] = {}
        self.stop_event = threading.Event()
        self._tick_at: dict[str, float] = {}
        self._log_path = Path(app.cfg.logs_dir) / "plugins.log"
        self._logger = logging.getLogger("plugins.file")
        if not self._logger.handlers:
            handler = RotatingFileHandler(self._log_path, maxBytes=1_000_000,
                                          backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(message)s"))
            self._logger.addHandler(handler)
            self._logger.setLevel(logging.INFO)
            self._logger.propagate = False
        self.last_scan_error = ""

    # ---------------- lifecycle ----------------
    def boot(self):
        self.scan()

    def stop(self):
        self.stop_event.set()

    def run(self):
        log.info("插件系统启动，目录 %s", self.dir)
        last_tick = 0.0
        while not self.stop_event.is_set():
            try:
                self.scan()
                now = time.time()
                if now - last_tick >= 15:
                    last_tick = now
                    self._tick_plugins()
            except Exception:
                self.last_scan_error = traceback.format_exc(limit=3)
                log.exception("插件循环异常")
            self.stop_event.wait(3)

    # ---------------- scanning / loading ----------------
    def scan(self):
        if not self.dir.exists():
            return
        seen = set()
        for path in sorted(self.dir.glob("*.py")):
            if path.name.startswith("_") or path.name == "__init__.py":
                continue
            pid = path.stem
            seen.add(pid)
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            with self._lock:
                entry = self.registry.get(pid)
            if entry is not None and entry.mtime == mtime:
                continue
            if entry is not None and not entry.enabled:
                entry.mtime = mtime
                continue
            self.load(pid, path, mtime)
        with self._lock:
            for pid in list(self.registry.keys()):
                entry = self.registry[pid]
                if pid not in seen and entry.path is not None and entry.path.parent == self.dir:
                    self._unload_entry(entry)
                    self.registry.pop(pid, None)

    def load(self, pid: str, path: Path, mtime: float | None = None):
        mtime = mtime if mtime is not None else path.stat().st_mtime
        state = self.db.q1("SELECT enabled FROM plugin_state WHERE plugin = ?", (pid,))
        if state is None:
            self.db.ex("INSERT OR IGNORE INTO plugin_state(plugin, enabled, updated) VALUES (?,?,?)",
                       (pid, 1, time.time()))
            enabled = True
        else:
            enabled = bool(state["enabled"])
        entry = PluginEntry(plugin_id=pid, path=path, mtime=mtime, enabled=enabled)
        try:
            module_name = f"st_plugin_{pid}_{int(mtime * 1000)}"
            spec = importlib.util.spec_from_file_location(module_name, str(path))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            meta = getattr(module, "PLUGIN", {}) or {}
            if not isinstance(meta, dict):
                meta = {}
            entry.module = module
            entry.name = meta.get("name") or pid
            entry.version = str(meta.get("version") or "1.0")
            entry.author = meta.get("author") or ""
            entry.description = meta.get("description") or ""
            entry.hooks = [h for h in HOOK_NAMES if callable(getattr(module, h, None))]
            entry.capabilities = _scan_capabilities(path)
            entry.loaded_at = time.time()
            entry.error = ""
            with self._lock:
                old = self.registry.get(pid)
                self.registry[pid] = entry
            if old and old.module:
                self._call(old, "on_unload")
            self._call(entry, "on_load")
            self.plugin_log(pid, f"已加载 v{entry.version}（{('启用' if enabled else '停用')}）")
        except Exception:
            entry.error = traceback.format_exc(limit=4)[-1500:]
            entry.module = None
            with self._lock:
                self.registry[pid] = entry
            self._record_error(pid, entry.error)
            self.plugin_log(pid, f"加载失败：{entry.error.splitlines()[-1] if entry.error else ''}")

    def reload(self, pid: str | None = None):
        if pid:
            if not ID_RE.match(pid):
                return False
            with self._lock:
                entry = self.registry.get(pid)
            path = entry.path if entry and entry.path else self.dir / f"{pid}.py"
            if path.exists():
                self.load(pid, path)
                return True
            return False
        for path in sorted(self.dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            self.load(path.stem, path)
        return True

    def _unload_entry(self, entry: PluginEntry):
        if entry.module:
            self._call(entry, "on_unload")
            self.db.ex("UPDATE plugin_state SET updated = ? WHERE plugin = ?", (time.time(), entry.plugin_id))
            self.plugin_log(entry.plugin_id, "已卸载")

    def _tick_plugins(self):
        if getattr(self.app, "demo_active", lambda: False)():
            if not getattr(self, "_demo_skip_logged", False):
                self._demo_skip_logged = True
                log.info("演示模式：插件 tick 已暂停，避免写入假状态")
            return
        self._demo_skip_logged = False
        with self._lock:
            entries = list(self.registry.values())
        now = time.time()
        for entry in entries:
            if not entry.enabled or not entry.module or entry.error:
                continue
            if now - self._tick_at.get(entry.plugin_id, 0) < 15:
                continue
            self._tick_at[entry.plugin_id] = now
            self._call(entry, "on_tick")

    # ---------------- hook dispatch ----------------
    def _call(self, entry: PluginEntry, hook: str, *args, default=None):
        if not entry.module:
            return default
        func = getattr(entry.module, hook, None)
        if not callable(func):
            return default
        box: dict = {}
        timeout = HOOK_TIMEOUTS.get(hook, DEFAULT_HOOK_TIMEOUT)

        def runner():
            try:
                box["value"] = func(PluginContext(self, entry), *args)
            except BaseException:
                box["error"] = traceback.format_exc(limit=4)[-1500:]
            finally:
                self.db.close_thread()

        worker = threading.Thread(target=runner, name=f"plugin-{entry.plugin_id}-{hook}", daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            entry.timeouts += 1
            err = f"钩子 {hook} 超时（>{timeout:g}s），已跳过后续调用；修好后请重载插件"
            entry.error = err
            self._record_error(entry.plugin_id, err)
            self.plugin_log(entry.plugin_id, err, logging.WARNING)
            return default
        if "error" in box:
            err = box["error"]
            entry.error = err
            self._record_error(entry.plugin_id, err)
            self.plugin_log(entry.plugin_id, f"钩子 {hook} 出错：{err.splitlines()[-1] if err else ''}")
            return default
        if entry.error:
            entry.error = ""
            self.plugin_log(entry.plugin_id, "恢复正常")
        return box.get("value")

    def _record_error(self, pid: str, error: str):
        try:
            self.db.ex(
                "INSERT INTO plugin_state(plugin, enabled, last_error, updated) VALUES (?,1,?,?) "
                "ON CONFLICT(plugin) DO UPDATE SET last_error = excluded.last_error, updated = excluded.updated",
                (pid, error[-1500:], time.time()),
            )
        except Exception:
            pass

    def on_session(self, session: dict):
        with self._lock:
            entries = [e for e in self.registry.values() if e.enabled and e.module and not e.error]
        for entry in entries:
            self._call(entry, "on_session", session)

    def on_shot(self, shot: dict):
        with self._lock:
            entries = [e for e in self.registry.values() if e.enabled and e.module and not e.error]
        for entry in entries:
            self._call(entry, "on_shot", shot)

    def digest_sections(self, stats: dict) -> list[str]:
        out = []
        with self._lock:
            entries = [e for e in self.registry.values() if e.enabled and e.module and not e.error]
        for entry in entries:
            result = self._call(entry, "on_digest", stats)
            if isinstance(result, str) and result.strip():
                out.append(result.strip())
            elif isinstance(result, (list, tuple)):
                out.extend(str(x) for x in result if str(x).strip())
        return out

    def widgets(self) -> list[dict]:
        out = []
        with self._lock:
            entries = [e for e in self.registry.values() if e.enabled and e.module and not e.error]
        for entry in entries:
            result = self._call(entry, "widget")
            if not result:
                continue
            if isinstance(result, str):
                result = {"html": result}
            if not isinstance(result, dict):
                continue
            out.append({
                "plugin": entry.plugin_id,
                "name": entry.name,
                "title": result.get("title") or entry.name,
                "html": result.get("html") or "",
                "js": result.get("js") or "",
            })
        return out

    def commands(self) -> list[dict]:
        out = []
        with self._lock:
            entries = [e for e in self.registry.values() if e.enabled and e.module and not e.error]
        for entry in entries:
            result = self._call(entry, "commands")
            if not isinstance(result, (list, tuple)):
                continue
            for cmd in result:
                if isinstance(cmd, dict) and cmd.get("id") and cmd.get("label"):
                    out.append({"plugin": entry.plugin_id, "plugin_name": entry.name,
                                "id": cmd["id"], "label": cmd["label"]})
        return out

    def run_command(self, pid: str, command_id: str) -> dict:
        with self._lock:
            entry = self.registry.get(pid)
        if not entry or not entry.enabled:
            return {"ok": False, "message": "插件不存在或已停用"}
        if entry.error:
            return {"ok": False, "message": "插件处于错误状态，请先重载或修复"}
        result = self._call(entry, "run_command", command_id)
        if isinstance(result, dict):
            return result
        return {"ok": True, "message": "已执行"}

    # ---------------- audit / management ----------------
    def db_for(self, plugin_id: str):
        with self._lock:
            proxy = self._audit_dbs.get(plugin_id)
            if proxy is None:
                proxy = AuditDB(self.db, plugin_id, self.access_log)
                self._audit_dbs[plugin_id] = proxy
            return proxy

    def access_snapshot(self, plugin_id: str | None = None) -> list[dict]:
        return self.access_log.snapshot(plugin_id)

    def list_plugins(self) -> list[dict]:
        with self._lock:
            entries = list(self.registry.values())
        out = []
        for entry in entries:
            if entry.module is None and entry.error:
                status = "error"
            elif not entry.enabled:
                status = "disabled"
            elif entry.error:
                status = "error"
            else:
                status = "running"
            out.append({
                "id": entry.plugin_id,
                "name": entry.name or entry.plugin_id,
                "version": entry.version,
                "author": entry.author,
                "description": entry.description,
                "hooks": entry.hooks,
                "capabilities": entry.capabilities,
                "timeouts": entry.timeouts,
                "status": status,
                "enabled": entry.enabled,
                "error": entry.error,
                "path": str(entry.path) if entry.path else "",
                "mtime": entry.mtime,
                "loaded_at": entry.loaded_at,
            })
        out.sort(key=lambda x: x["id"])
        return out

    def set_enabled(self, pid: str, enabled: bool):
        if not ID_RE.match(pid or ""):
            return False
        with self._lock:
            entry = self.registry.get(pid)
        self.db.ex(
            "INSERT INTO plugin_state(plugin, enabled, updated) VALUES (?,?,?) "
            "ON CONFLICT(plugin) DO UPDATE SET enabled = excluded.enabled, updated = excluded.updated",
            (pid, 1 if enabled else 0, time.time()),
        )
        if entry:
            entry.enabled = enabled
            if enabled and entry.path and entry.path.exists():
                self.load(pid, entry.path)
            elif not enabled:
                self._call(entry, "on_unload")
                self.plugin_log(pid, "已停用")
        return True

    def create_plugin(self, pid: str, name: str, description: str = "") -> dict:
        pid = (pid or "").strip().lower()
        if not ID_RE.match(pid):
            return {"ok": False, "message": "插件 id 需为 2-32 位小写字母/数字/下划线，且以字母开头"}
        path = self.dir / f"{pid}.py"
        if path.exists():
            return {"ok": False, "message": "同名插件已存在"}
        template = self.dir / "_template.py"
        if template.exists():
            text = template.read_text("utf-8")
        else:
            text = DEFAULT_TEMPLATE
        safe_name = str(name or pid).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
        safe_desc = str(description or "我的自定义插件").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
        text = (text.replace("{{ID}}", pid)
                    .replace("{{NAME}}", safe_name)
                    .replace("{{DESCRIPTION}}", safe_desc))
        try:
            compile(text, str(path), "exec")
        except SyntaxError as exc:
            return {"ok": False, "message": "模板语法错误，未创建", "error": str(exc)}
        path.write_text(text, "utf-8")
        self.load(pid, path)
        entry = self.registry.get(pid)
        if entry and entry.error:
            try:
                path.unlink()
            except Exception:
                pass
            with self._lock:
                self.registry.pop(pid, None)
            return {"ok": False, "message": "插件加载失败，已移除", "error": entry.error}
        return {"ok": True, "message": "插件已创建", "id": pid}

    def get_code(self, pid: str) -> str | None:
        if not ID_RE.match(pid or ""):
            return None
        with self._lock:
            entry = self.registry.get(pid)
        path = entry.path if entry and entry.path else self.dir / f"{pid}.py"
        if path and path.exists() and path.parent == self.dir:
            return path.read_text("utf-8")
        return None

    def save_code(self, pid: str, code: str) -> dict:
        if not ID_RE.match(pid or ""):
            return {"ok": False, "message": "插件 id 不合法"}
        path = self.dir / f"{pid}.py"
        if not path.exists():
            return {"ok": False, "message": "插件文件不存在"}
        try:
            compile(code, str(path), "exec")
        except SyntaxError as exc:
            return {"ok": False, "message": "语法错误，未保存", "error": str(exc)}
        backup = path.with_suffix(".py.bak")
        try:
            backup.write_text(path.read_text("utf-8"), "utf-8")
        except Exception:
            pass
        path.write_text(code, "utf-8")
        self.load(pid, path)
        entry = self.registry.get(pid)
        if entry and entry.error:
            err = entry.error
            try:
                if backup.exists():
                    path.write_text(backup.read_text("utf-8"), "utf-8")
                    self.load(pid, path)
            except Exception:
                log.exception("插件回滚失败：%s", pid)
            return {"ok": False, "message": "加载失败，已恢复上一版", "error": err}
        return {"ok": True, "message": "已保存并热重载"}

    def plugin_log(self, pid: str, message: str, level=logging.INFO):
        self._logger.log(level, "[%s] %s", pid, message)

    def read_logs(self, lines: int = 200) -> str:
        try:
            lines = max(1, min(int(lines or 200), 2000))
            with open(self._log_path, "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - 128 * 1024))
                data = fh.read().decode("utf-8", "replace")
            return "\n".join(data.splitlines()[-lines:])
        except Exception:
            return ""


DEFAULT_TEMPLATE = '''"""{{NAME}} —— 由时迹插件工坊创建。"""

import time

PLUGIN = {
    "id": "{{ID}}",
    "name": "{{NAME}}",
    "version": "1.0",
    "author": "我",
    "description": "{{DESCRIPTION}}",
}


def on_load(ctx):
    ctx.log("插件已加载")


def on_tick(ctx):
    """大约每 15 秒调用一次。"""
    pass


def on_session(ctx, session):
    """一段应用会话结束时调用。session = {app,title,category,secs,start_ts,end_ts}"""
    pass


def on_shot(ctx, shot):
    """截图分析完成后调用。shot = {id,app,title,category,keywords,ocr_text}"""
    pass


def on_digest(ctx, stats):
    """生成每日思考时调用，返回一段文字会追加到复盘里。"""
    return None


def widget(ctx):
    """返回仪表盘组件：{"title": "...", "html": "<div>...</div>", "js": "..."} 或 None"""
    return None


def commands(ctx):
    """返回操作按钮：[{"id": "hello", "label": "打个招呼"}]"""
    return [{"id": "hello", "label": "打个招呼"}]


def run_command(ctx, command_id):
    if command_id == "hello":
        ctx.notify("{{NAME}}", "你好，插件已经开始工作了。")
        return {"ok": True, "message": "已发送问候"}
    return {"ok": False, "message": "未知命令"}
'''