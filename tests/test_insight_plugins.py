import importlib.util
import json
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

from screentrace.util import day_start_ts, today_str
from tests.support import TempEnv

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


def load_plugin(name):
    spec = importlib.util.spec_from_file_location(f"test_plugin_{name}", str(PLUGINS / f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeCtx:
    def __init__(self, db):
        self.db = db
        self.plugin_id = "test"
        self._kv = {}

    def kv_get(self, key, default=None):
        return self._kv.get(key, default)

    def kv_set(self, key, value):
        self._kv[key] = value

    def snapshot(self):
        return {"current": None, "idle": False}

    def log(self, *args, **kwargs):
        pass


class TransitMapTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.mod = load_plugin("transit_map")
        self.day = today_str()
        seq = [
            ("chrome.exe", 9 * 60, 30, "开发", "GitHub"),
            ("wechat.exe", 9 * 60 + 31, 5, "沟通", "微信"),
            ("chrome.exe", 9 * 60 + 40, 20, "开发", "GitHub"),
            ("code.exe", 10 * 60 + 5, 30, "开发", "VS Code"),
            ("chrome.exe", 10 * 60 + 40, 20, "浏览", "Chrome"),
        ]
        for app, start, dur, cat, title in seq:
            self.env.session(self.day, app, start, dur, cat, title)
        self.ctx = FakeCtx(self.env.db)

    def test_transitions_and_hubs(self):
        data = self.mod._analyze(self.ctx, self.day)
        self.assertEqual(data["count"], 4)
        self.assertEqual(data["route_count"], 4)
        self.assertEqual(data["hubs"][0]["label"], "Chrome")
        self.assertGreaterEqual(data["hubs"][0]["count"], 4)

    def test_widget_digest_and_report(self):
        widget = self.mod.widget(self.ctx)
        self.assertEqual(widget["title"], "换乘地图")
        self.assertIn("次换乘", widget["html"])
        self.assertIn("Chrome", widget["html"])
        text = self.mod.on_digest(self.ctx, {"date": self.day})
        self.assertIn("换乘地图", text)
        report = self.mod.run_command(self.ctx, "report")
        self.assertTrue(report["ok"])
        self.assertIn("近 7 天", report["message"])
        self.assertTrue(self.mod.run_command(self.ctx, "explain")["ok"])
        self.assertEqual([c["id"] for c in self.mod.commands(self.ctx)], ["report", "explain"])

    def test_empty_day_is_quiet(self):
        empty = TempEnv()
        self.addCleanup(empty.close)
        data = self.mod._analyze(FakeCtx(empty.db), "2000-01-01")
        self.assertEqual(data["count"], 0)
        widget = self.mod.widget(FakeCtx(empty.db))
        self.assertIn("还没有形成换乘", widget["html"])


class KeywordWeatherTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.mod = load_plugin("keyword_weather")
        self.day = today_str()
        self._shot(self.day, ["答辩", "设计", "答辩", "预算"], 0)
        self._shot(self.day, ["答辩", "测试"], 3)
        self._shot(self.mod._shift(self.day, -1), ["设计", "预算"], 1)
        self._shot(self.mod._shift(self.day, -2), ["设计", "评审"], 2)
        self.ctx = FakeCtx(self.env.db)

    def _shot(self, day, words, offset):
        ts = day_start_ts(day) + 10 * 3600 + offset * 60
        self.env.db.ex(
            "INSERT INTO shots(ts, day, app, title, category, path, thumb, ocr_text, keywords, w, h, is_demo) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
            (ts, day, "chrome.exe", "测试页", "浏览", "x.jpg", "t_x.jpg", "", json.dumps(words), 1280, 800),
        )

    def test_summary_and_widget(self):
        data = self.mod._summary(self.ctx, self.day)
        self.assertEqual(data["today"]["答辩"], 2)
        self.assertTrue(data["weather"])
        widget = self.mod.widget(self.ctx)
        self.assertEqual(widget["title"], "关键词天气")
        self.assertIn("答辩", widget["html"])
        self.assertIn("关键词天气", widget["html"])
        self.assertNotIn("OCR 全文显示", widget["html"])

    def test_digest_report_and_parse(self):
        text = self.mod.on_digest(self.ctx, {"date": self.day})
        self.assertIn("关键词天气", text)
        self.assertIn("答辩", text)
        result = self.mod.run_command(self.ctx, "report")
        self.assertTrue(result["ok"])
        self.assertIn("近 7 天", result["message"])
        self.assertTrue(self.mod.run_command(self.ctx, "explain")["ok"])
        self.assertEqual(self.mod._parse_keywords(json.dumps(["测试", "123", "x"])), ["测试"])

    def test_no_keywords_widget(self):
        empty = TempEnv()
        self.addCleanup(empty.close)
        widget = self.mod.widget(FakeCtx(empty.db))
        self.assertIn("还没有", widget["html"])


class TomorrowWindowsTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.mod = load_plugin("tomorrow_windows")
        self.today = today_str()
        self.tomorrow = self.mod._tomorrow(self.today)
        target = date.fromisoformat(self.tomorrow)
        for offset in (7, 14, 21):
            day = (target - timedelta(days=offset)).isoformat()
            self.env.session(day, "code.exe", 9 * 60, 120, "开发", "VS Code")
            self.env.session(day, "wechat.exe", 13 * 60, 20, "沟通", "微信")
        self.ctx = FakeCtx(self.env.db)

    def test_focus_and_quiet_windows(self):
        data = self.mod._summary(self.ctx, self.today)
        self.assertIsNotNone(data)
        self.assertEqual(data["focus_start"], 9)
        self.assertGreater(data["focus_minutes"], 100)
        self.assertEqual(data["quiet_start"], 11)
        self.assertEqual(data["quiet_active"], 0)
        self.assertTrue(data["used_weekday"])

    def test_widget_digest_and_commands(self):
        widget = self.mod.widget(self.ctx)
        self.assertEqual(widget["title"], "明日空档")
        self.assertIn("深度窗口", widget["html"])
        self.assertIn("09:00–11:00", widget["html"])
        text = self.mod.on_digest(self.ctx, {"date": self.today})
        self.assertIn("明日空档", text)
        self.assertIn("深度窗口", text)
        report = self.mod.run_command(self.ctx, "report")
        self.assertTrue(report["ok"])
        self.assertIn("明天", report["message"])
        self.assertTrue(self.mod.run_command(self.ctx, "explain")["ok"])

    def test_no_history(self):
        empty = TempEnv()
        self.addCleanup(empty.close)
        self.assertIsNone(self.mod._summary(FakeCtx(empty.db), self.today))
        self.assertIn("历史还不够", self.mod.widget(FakeCtx(empty.db))["html"])


if __name__ == "__main__":
    unittest.main()
