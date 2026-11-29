import importlib.util
from pathlib import Path
from unittest import TestCase

from screentrace.util import shift_day, today_str
from tests.support import TempEnv

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "focus_bank.py"
SPEC = importlib.util.spec_from_file_location("focus_bank_test_module", PLUGIN_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeCtx:
    def __init__(self, db):
        self.db = db
        self.kv = {}
        self.notifications = []
        self.stats = {"deep_minutes": 0}

    def kv_get(self, key, default=None):
        return self.kv.get(key, default)

    def kv_set(self, key, value):
        self.kv[key] = value

    def setting(self, key, default=None):
        return 20 if key == "deep_block_minutes" else default

    def notify(self, title, message):
        self.notifications.append((title, message))

    def log(self, *args, **kwargs):
        pass

    def day_stats(self, day=None):
        return self.stats


class FocusBankTests(TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.ctx = FakeCtx(self.env.db)
        self.today = today_str()
        for offset in (2, 1, 0):
            self.env.session(shift_day(self.today, -offset), "code.exe", 9 * 60, 25, "开发", "x")

    def test_balance_and_streak(self):
        widget = MODULE.widget(self.ctx)
        self.assertEqual(widget["title"], "专注银行")
        self.assertIn("专注银行", widget["html"])
        self.assertIn("连存 3 天", widget["html"])
        self.assertIn("1h15m", widget["html"])
        self.assertIn("data-fb-goal", widget["html"])
        self.assertIn("/api/plugins/command", widget["js"])

    def test_goal_and_statement(self):
        result = MODULE.run_command(self.ctx, "goal")
        self.assertTrue(result["ok"])
        self.assertEqual(self.ctx.kv["goal"]["date"], self.today)
        self.assertIn("今日存单", result["message"])
        statement = MODULE.run_command(self.ctx, "statement")
        self.assertTrue(statement["ok"])
        self.assertIn("近 7 天", statement["message"])
        self.assertIn("25 分钟", statement["message"])
        self.assertTrue(MODULE.run_command(self.ctx, "explain")["ok"])

    def test_tick_pays_once(self):
        self.ctx.kv["goal"] = {"date": self.today, "min": 20}
        self.ctx.stats = {"deep_minutes": 25}
        MODULE.on_tick(self.ctx)
        self.assertEqual(len(self.ctx.notifications), 1)
        self.assertIn("兑现", self.ctx.notifications[0][1])
        self.ctx.kv["last_check"] = 0
        MODULE.on_tick(self.ctx)
        self.assertEqual(len(self.ctx.notifications), 1)

    def test_empty_is_safe(self):
        empty = TempEnv()
        self.addCleanup(empty.close)
        ctx = FakeCtx(empty.db)
        widget = MODULE.widget(ctx)
        self.assertIn("专注银行", widget["html"])
        self.assertIn("待存入", widget["html"])
        self.assertIn("0 分钟", widget["html"])

    def test_digest_line(self):
        line = MODULE.on_digest(self.ctx, {"deep_minutes": 25})
        self.assertIn("专注银行", line)
        self.assertIn("连存 3 天", line)
