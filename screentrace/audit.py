from __future__ import annotations

import re
import threading
import time

_TABLE_RE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|DELETE\s+FROM)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)
_SKIP_TABLES = {
    "sqlite_master", "sqlite_sequence",
    # ON CONFLICT ... DO UPDATE SET 里的 SET 不是表名
    "set", "values", "select", "where",
}


def _tables(sql: str) -> list[str]:
    out = []
    for name in _TABLE_RE.findall(str(sql or "")):
        name = name.lower()
        if name.startswith("sqlite_") or name in _SKIP_TABLES or name in out:
            continue
        out.append(name)
    return out


class PluginAccessLog:
    """只记录本次运行中插件通过 ctx.db 访问了哪些表，不记录具体行内容。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._data = {}

    def record(self, plugin: str, kind: str, sql: str):
        tables = _tables(sql)
        if not tables:
            return
        now = time.time()
        with self._lock:
            entry = self._data.setdefault(plugin, {
                "plugin": plugin, "reads": 0, "writes": 0,
                "first_at": now, "last_at": now, "tables": {},
            })
            entry["last_at"] = now
            if kind == "write":
                entry["writes"] += 1
            else:
                entry["reads"] += 1
            for table in tables:
                item = entry["tables"].setdefault(table, {"read": 0, "write": 0, "last_at": now})
                if kind == "write":
                    item["write"] += 1
                else:
                    item["read"] += 1
                item["last_at"] = now

    def snapshot(self, plugin: str | None = None) -> list[dict]:
        with self._lock:
            entries = [self._data[k] for k in self._data if not plugin or k == plugin]
            out = []
            for entry in entries:
                tables = []
                for name, item in sorted(entry["tables"].items()):
                    tables.append({
                        "table": name,
                        "read": item["read"],
                        "write": item["write"],
                        "last_at": item["last_at"],
                    })
                out.append({
                    "plugin": entry["plugin"],
                    "reads": entry["reads"],
                    "writes": entry["writes"],
                    "first_at": entry["first_at"],
                    "last_at": entry["last_at"],
                    "tables": tables,
                })
        out.sort(key=lambda x: x["last_at"], reverse=True)
        return out

    def summary(self, plugin: str) -> dict | None:
        items = self.snapshot(plugin)
        return items[0] if items else None

    def reset(self):
        with self._lock:
            self._data.clear()


class AuditDB:
    """插件 ctx.db 的轻量代理：读写委托给真实 DB，同时把表名记入内存审计。"""

    def __init__(self, db, plugin: str, access_log: PluginAccessLog):
        self._db = db
        self._plugin = plugin
        self._log = access_log

    def q(self, sql: str, args=()):
        self._log.record(self._plugin, "read", sql)
        return self._db.q(sql, args)

    def q1(self, sql: str, args=()):
        self._log.record(self._plugin, "read", sql)
        return self._db.q1(sql, args)

    def ex(self, sql: str, args=()):
        self._log.record(self._plugin, "write", sql)
        return self._db.ex(sql, args)

    def many(self, sql: str, rows):
        self._log.record(self._plugin, "write", sql)
        return self._db.many(sql, rows)

    def meta_get(self, key: str, default: str = ""):
        self._log.record(self._plugin, "read", "SELECT value FROM meta")
        return self._db.meta_get(key, default)

    def meta_set(self, key: str, value: str):
        self._log.record(self._plugin, "write", "UPDATE meta")
        return self._db.meta_set(key, value)

    def event(self, kind: str, msg: str = ""):
        self._log.record(self._plugin, "write", "INSERT INTO events")
        return self._db.event(kind, msg)

    def has_demo(self) -> bool:
        self._log.record(self._plugin, "read", "SELECT 1 FROM sessions")
        return self._db.has_demo()

    def __getattr__(self, name):
        return getattr(self._db, name)