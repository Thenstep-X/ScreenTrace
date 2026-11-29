from __future__ import annotations

import tempfile
from pathlib import Path

from screentrace.categorize import Rules
from screentrace.config import Config
from screentrace.db import DB
from screentrace.metrics import Metrics
from screentrace.util import day_start_ts


class TempEnv:
    """为测试准备一个完全独立的临时数据目录。"""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="screentrace-test-")
        self.root = Path(self._tmp.name)
        self.cfg = Config(root=self.root)
        self.db = DB(self.cfg.db_path)
        self.db.init()
        self.rules = Rules(self.db)
        self.metrics = Metrics(self.db, self.cfg)

    def close(self):
        try:
            self.db.conn().close()
        except Exception:
            pass
        self._tmp.cleanup()

    def session(self, day, app, start_min, dur_min, category="开发", title="", demo=False):
        start = day_start_ts(day) + start_min * 60
        end = start + dur_min * 60
        return self.db.ex(
            "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, closed, is_demo) "
            "VALUES (?,?,?,?,?,?,?,1,?)",
            (day, app, title, category, start, end, end - start, 1 if demo else 0),
        )