from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

from . import categorize
from .util import normalize_app

log = logging.getLogger("db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT NOT NULL,
  app TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT '其他',
  start_ts REAL NOT NULL,
  end_ts REAL NOT NULL,
  secs REAL NOT NULL DEFAULT 0,
  closed INTEGER NOT NULL DEFAULT 1,
  is_demo INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_day ON sessions(day, start_ts);

CREATE TABLE IF NOT EXISTS shots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  day TEXT NOT NULL,
  app TEXT DEFAULT '',
  title TEXT DEFAULT '',
  category TEXT DEFAULT '其他',
  path TEXT NOT NULL,
  thumb TEXT DEFAULT '',
  ocr_text TEXT DEFAULT '',
  keywords TEXT DEFAULT '[]',
  w INTEGER DEFAULT 0,
  h INTEGER DEFAULT 0,
  is_demo INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_shots_day ON shots(day, ts);

CREATE TABLE IF NOT EXISTS digests (
  day TEXT PRIMARY KEY,
  ts REAL NOT NULL,
  trigger TEXT DEFAULT 'manual',
  one_liner TEXT DEFAULT '',
  summary TEXT DEFAULT '',
  suggestions TEXT DEFAULT '[]',
  stats TEXT DEFAULT '{}',
  is_demo INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pattern TEXT NOT NULL,
  category TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 100,
  enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS budgets (
  category TEXT PRIMARY KEY,
  minutes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plugin_kv (
  plugin TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT DEFAULT '',
  PRIMARY KEY (plugin, key)
);

CREATE TABLE IF NOT EXISTS plugin_state (
  plugin TEXT PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 1,
  last_error TEXT DEFAULT '',
  updated REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  kind TEXT NOT NULL,
  msg TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT DEFAULT ''
);
"""

DEFAULT_BUDGETS = {"娱乐": 90, "游戏": 60, "沟通": 60}


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()

    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=8)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=6000")
            self._local.conn = conn
        return conn

    def close_thread(self):
        """关闭当前线程持有的连接；插件钩子线程用完即还，避免锁住数据库文件。"""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None

    def init(self):
        conn = self.conn()
        conn.executescript(SCHEMA)
        conn.commit()
        conn.execute("UPDATE sessions SET closed = 1 WHERE closed = 0")
        conn.commit()
        for table in ("sessions", "shots"):
            for row in conn.execute(f"SELECT DISTINCT app FROM {table}").fetchall():
                old = row[0] or ""
                new = normalize_app(old)
                if new != old:
                    conn.execute(f"UPDATE {table} SET app = ? WHERE app = ?", (new, old))
        conn.commit()
        if not conn.execute("SELECT 1 FROM rules LIMIT 1").fetchone():
            conn.executemany(
                "INSERT INTO rules(pattern, category, priority, enabled) VALUES (?,?,?,1)",
                categorize.DEFAULT_RULES,
            )
            conn.commit()
        if not conn.execute("SELECT 1 FROM budgets LIMIT 1").fetchone():
            conn.executemany(
                "INSERT INTO budgets(category, minutes) VALUES (?,?)",
                list(DEFAULT_BUDGETS.items()),
            )
            conn.commit()

    def q(self, sql: str, args=()):
        return self.conn().execute(sql, args).fetchall()

    def q1(self, sql: str, args=()):
        return self.conn().execute(sql, args).fetchone()

    def ex(self, sql: str, args=()):
        conn = self.conn()
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.lastrowid

    def many(self, sql: str, rows):
        conn = self.conn()
        conn.executemany(sql, rows)
        conn.commit()

    def meta_get(self, key: str, default: str = "") -> str:
        row = self.q1("SELECT value FROM meta WHERE key = ?", (key,))
        return row["value"] if row else default

    def meta_set(self, key: str, value: str):
        self.ex(
            "INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    def event(self, kind: str, msg: str = ""):
        try:
            self.ex("INSERT INTO events(ts, kind, msg) VALUES (?,?,?)", (time.time(), kind, msg[:1000]))
        except Exception:
            pass

    def has_demo(self) -> bool:
        return self.q1("SELECT 1 FROM sessions WHERE is_demo = 1 LIMIT 1") is not None