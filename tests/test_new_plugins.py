import importlib.util
import time
import unittest
from pathlib import Path

from screentrace.util import day_start_ts, shift_day, today_str
from tests.support import TempEnv

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


def load_plugin(name):
    spec = importlib.util.spec_from_file_location(f"test_plugin_{name}", str(PLUGINS / f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeCtx:
    def __init__(self, db, snapshot=None):
        self.db = db
        self.plugin_id = "test"
        self._kv = {}
        self._snapshot = snapshot or {"current": None, "idle": False}

    def kv_get(self, key, default=None):
        return self._kv.get(key, default)

    def kv_set(self, key, value):
        self._kv[key] = value

    def snapshot(self):
        return self._snapshot

    def log(self, *args, **kwargs):
        pass

    def notify(self, *args, **kwargs):
        pass


class DistractionRadarTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.mod = load_plugin("distraction_radar")
        self.day = today_str()
        seq = [
            ("chrome.exe", 9 * 60, 60, "开发", "GitHub"),
            ("wechat.exe", 10 * 60, 5, "沟通", "微信"),
            ("chrome.exe", 10 * 60 + 15, 45, "开发", "GitHub"),
            ("bilibili.exe", 11 * 60, 10, "娱乐", "哔哩哔哩"),
            ("chrome.exe", 11 * 60 + 20, 40, "开发", "GitHub"),
            ("wechat.exe", 12 * 60, 4, "沟通", "微信"),
            ("chrome.exe", 12 * 60 + 10, 20, "开发", "GitHub"),
        ]
        for app, start, dur, cat, title in seq:
            self.env.session(self.day, app, start, dur, cat, title)
        self.ctx = FakeCtx(self.env.db)

    def test_events_and_summary(self):
        events = self.mod._analyze(self.mod._sessions(self.ctx, self.day))
        self.assertEqual(len(events), 3)
        data = self.mod._summary(events)
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["top"][0]["label"], "微信")
        self.assertGreater(data["detour"], 0)
        self.assertGreater(data["avg_back"], 0)

    def test_widget_and_digest(self):
        widget = self.mod.widget(self.ctx)
        self.assertEqual(widget["title"], "分心入口雷达")
        self.assertIn("次被打断", widget["html"])
        self.assertIn("微信", widget["html"])
        text = self.mod.on_digest(self.ctx, {"date": self.day})
        self.assertIn("分心雷达", text)
        self.assertIn("微信", text)

    def test_report_command(self):
        result = self.mod.run_command(self.ctx, "report")
        self.assertTrue(result["ok"])
        self.assertIn("近 7 天", result["message"])
        self.assertIn("微信", result["message"])
        self.assertTrue(self.mod.run_command(self.ctx, "explain")["ok"])

    def test_commands_hook(self):
        ids = [c["id"] for c in self.mod.commands(self.ctx)]
        self.assertEqual(ids, ["report", "explain"])


class FocusFastTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.mod = load_plugin("focus_fast")
        self.day = today_str()
        self.env.session(self.day, "code.exe", 9 * 60 + 30, 30, "开发")
        self.env.session(self.day, "wechat.exe", 10 * 60, 6, "沟通", "微信")
        self.env.session(self.day, "code.exe", 10 * 60 + 6, 54, "开发")
        self.ctx = FakeCtx(self.env.db)

    def test_violation_detected(self):
        data = self.mod._day_data(self.ctx, self.day, "09:30", "11:30")
        self.assertAlmostEqual(data["distract"], 360, delta=1)
        self.assertAlmostEqual(data["active"], 90 * 60, delta=1)
        apps = dict(data["by_app"])
        self.assertAlmostEqual(apps["微信"], 360, delta=1)

    def test_widget_and_digest(self):
        widget = self.mod.widget(self.ctx)
        self.assertEqual(widget["title"], "专注斋戒")
        self.assertIn("破戒", widget["html"])
        self.assertIn("微信", widget["html"])
        self.assertIn("data-ff-toggle", widget["html"])
        self.assertIn("data-ff-preset", widget["html"])
        self.assertIn("focus_fast", widget["js"])
        text = self.mod.on_digest(self.ctx, {"date": self.day})
        self.assertIn("专注斋戒", text)
        self.assertIn("6 分钟", text)

    def test_commands_toggle_and_preset(self):
        self.assertTrue(self.ctx.kv_get("enabled", True))
        result = self.mod.run_command(self.ctx, "toggle")
        self.assertTrue(result["ok"])
        self.assertFalse(self.ctx.kv_get("enabled"))
        result = self.mod.run_command(self.ctx, "afternoon")
        self.assertTrue(result["ok"])
        self.assertEqual(self.ctx.kv_get("start"), "14:00")
        self.assertEqual(self.ctx.kv_get("end"), "16:00")
        status = self.mod.run_command(self.ctx, "status")
        self.assertIn("14:00–16:00", status["message"])

    def test_commands_hook(self):
        ids = [c["id"] for c in self.mod.commands(self.ctx)]
        self.assertIn("toggle", ids)
        self.assertIn("afternoon", ids)


class TimeCapsuleTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.mod = load_plugin("time_capsule")
        self.today = today_str()
        self.three_days = shift_day(self.today, -3)
        now = time.time()
        lt = time.localtime(now)
        seconds = lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec
        start_min = max(0.0, (seconds - 600) / 60)
        self.env.session(self.three_days, "chrome.exe", start_min, 30, "阅读", "GitHub - Pull requests")
        self.now_ts = now
        self.snapshot = {"current": {
            "app": "wechat.exe", "title": "微信", "category": "沟通",
            "start_ts": self.now_ts - 120, "secs": 120,
        }, "idle": False}
        self.ctx = FakeCtx(self.env.db, snapshot=self.snapshot)

    def test_echo_finds_three_days_ago(self):
        echo = self.mod._echo_at(self.ctx, self.now_ts)
        self.assertIsNotNone(echo)
        self.assertEqual(echo["offset"], 3)
        self.assertEqual(echo["label"], "Chrome")
        self.assertIn("3 天前", self.mod._echo_text(echo))

    def test_capture_and_widget(self):
        result = self.mod.run_command(self.ctx, "capture")
        self.assertTrue(result["ok"])
        self.assertIn("微信", result["message"])
        self.assertEqual(len(self.ctx.kv_get("capsules")), 1)
        widget = self.mod.widget(self.ctx)
        self.assertEqual(widget["title"], "时间胶囊")
        self.assertIn("封存此刻", widget["html"])
        self.assertIn("3 天前的这个时刻", widget["html"])
        recent = self.mod.run_command(self.ctx, "recent")
        self.assertIn("微信", recent["message"])

    def test_digest_and_commands_hook(self):
        text = self.mod.on_digest(self.ctx, {"date": self.today})
        self.assertIn("时间胶囊", text)
        self.assertIn("3 天前", text)
        self.mod.run_command(self.ctx, "capture")
        text = self.mod.on_digest(self.ctx, {"date": self.today})
        self.assertIn("封存了 1 个时刻", text)
        ids = [c["id"] for c in self.mod.commands(self.ctx)]
        self.assertEqual(ids, ["capture", "recent", "echo"])


if __name__ == "__main__":
    unittest.main()