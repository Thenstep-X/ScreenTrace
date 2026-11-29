import importlib.util
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from screentrace.util import today_str

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


def load_plugin():
    spec = importlib.util.spec_from_file_location("test_voice_command", str(PLUGINS / "voice_command.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeCfg:
    def __init__(self):
        self.data = {"paused": False}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


class FakeCollector:
    def __init__(self):
        self.stopped = 0

    def stop_current(self, reason="manual"):
        self.stopped += 1


class FakeDigest:
    def generate(self, *args, **kwargs):
        return {"ok": True, "digest": {"one_liner": "总结"}}

    def __init__(self):
        self.sent = 0


class FakeApp:
    def __init__(self, demo=False):
        self._demo = demo
        self.cfg = FakeCfg()
        self.collector = FakeCollector()
        self.digest = FakeDigest()
        self.stop_event = threading.Event()

    def demo_active(self):
        return self._demo

    def url(self):
        return "http://127.0.0.1:8787/"


class FakeCtx:
    def __init__(self, demo=False):
        self.app = FakeApp(demo=demo)
        self.cfg = self.app.cfg
        self.kv = {}
        self.notices = []

    def kv_get(self, key, default=None):
        return self.kv.get(key, default)

    def kv_set(self, key, value):
        self.kv[key] = value

    def notify(self, title, message):
        self.notices.append((title, message))

    def log(self, *args, **kwargs):
        pass


class VoiceCommandTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()
        self.mod._stop_worker()
        self.mod._FOCUS_UNTIL = 0.0
        self.mod._FOCUS_NOTIFIED = False
        self.mod._COMMAND_COUNT = 0
        self.mod._ACTION_COUNTS = {}
        self.mod._LAST_TEXT = ""
        self.mod._LAST_ACTION = ""
        self.mod._LAST_AT = 0.0
        self.mod._LAST_ERROR = ""
        self.mod._READY = False
        self.mod._DAY = today_str()
        self.ctx = FakeCtx()

    def tearDown(self):
        self.mod._stop_worker()

    def test_canonical_aliases(self):
        self.assertEqual(self.mod._canonical("开始专注。"), "focus_start")
        self.assertEqual(self.mod._canonical("请暂停"), "pause")
        self.assertEqual(self.mod._canonical("今天生成复盘"), "digest")
        self.assertEqual(self.mod._canonical("打开时迹"), "open")
        self.assertIsNone(self.mod._canonical("今天天气不错"))

    def test_pause_resume_and_focus(self):
        self.mod._execute(self.ctx, "pause")
        self.assertTrue(self.ctx.cfg.get("paused"))
        self.assertEqual(self.ctx.app.collector.stopped, 1)
        self.mod._execute(self.ctx, "resume")
        self.assertFalse(self.ctx.cfg.get("paused"))
        self.mod._execute(self.ctx, "focus_start")
        self.assertGreater(self.mod._focus_remaining(), 0)
        self.mod._execute(self.ctx, "focus_end")
        self.assertEqual(self.mod._focus_remaining(), 0)

    def test_widget_disabled_and_demo(self):
        html = self.mod.widget(self.ctx)["html"]
        self.assertIn("语音指令未开启", html)
        self.assertIn("data-vc", html)
        demo = FakeCtx(demo=True)
        html = self.mod.widget(demo)["html"]
        self.assertIn("演示模式", html)
        self.assertNotIn("data-vc", html)

    def test_commands_and_help(self):
        ids = [c["id"] for c in self.mod.commands(self.ctx)]
        self.assertIn("toggle", ids)
        self.assertIn("help", ids)
        res = self.mod.run_command(self.ctx, "help")
        self.assertTrue(res["ok"])
        self.assertIn("开始专注", res["message"])

    def test_toggle_uses_patched_worker(self):
        with patch.object(self.mod, "_ensure_worker", return_value=(True, "")), \
                patch.object(self.mod, "_stop_worker"), patch.object(self.mod, "_write_kv"):
            res = self.mod.run_command(self.ctx, "toggle")
            self.assertTrue(res["ok"])
            self.assertTrue(self.ctx.kv.get("enabled"))
            res = self.mod.run_command(self.ctx, "toggle")
            self.assertTrue(res["ok"])
            self.assertFalse(self.ctx.kv.get("enabled"))

    def test_digest_observation(self):
        self.mod._DAY = today_str()
        self.mod._COMMAND_COUNT = 2
        self.mod._ACTION_COUNTS = {"pause": 2}
        text = self.mod.on_digest(self.ctx, {"date": today_str()})
        self.assertIn("语音指令", text)
        self.assertIn("2 次", text)
        self.assertIn("暂停记录", text)

    def test_demo_blocks_commands(self):
        demo = FakeCtx(demo=True)
        self.assertFalse(self.mod.run_command(demo, "toggle")["ok"])
        self.assertFalse(self.mod.run_command(demo, "focus_start")["ok"])


if __name__ == "__main__":
    unittest.main()