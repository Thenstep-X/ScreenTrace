import importlib.util
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from screentrace.util import today_str

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


def load_plugin(name):
    spec = importlib.util.spec_from_file_location(f"test_media_plugin_{name}", str(PLUGINS / f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeApp:
    def __init__(self, demo=False):
        self._demo = demo
        self.stop_event = threading.Event()

    def demo_active(self):
        return self._demo


class FakeCtx:
    def __init__(self, demo=False):
        self.app = FakeApp(demo)
        self.plugin_id = "test"
        self._kv = {}
        self.logs = []

    def kv_get(self, key, default=None):
        return self._kv.get(key, default)

    def kv_set(self, key, value):
        self._kv[key] = value

    def log(self, *args, **kwargs):
        self.logs.append(args)

    def notify(self, *args, **kwargs):
        pass


def reset_state(mod):
    mod._stop_worker()
    state = mod._blank_state()
    mod._STATE.clear()
    mod._STATE.update(state)
    mod._NEXT_RETRY = 0.0


class CameraPresenceTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin("camera_presence")
        reset_state(self.mod)
        self.ctx = FakeCtx()

    def tearDown(self):
        self.mod._stop_worker()

    def test_presence_and_away_with_grace_period(self):
        now = time.time()
        self.mod._ingest(now, 1, 0, 0.0, 90)
        self.mod._ingest(now + 8, 1, 0, 0.0, 90)
        self.assertAlmostEqual(self.mod._STATE["seen_sec"], 8.0, delta=0.5)
        self.assertEqual(self.mod._STATE["last_status"], "seen")

        self.mod._ingest(now + 16, 0, 0, 0.0, 90)
        self.assertEqual(self.mod._STATE["last_status"], "seen")
        self.mod._ingest(now + 24, 0, 0, 0.0, 90)
        self.assertEqual(self.mod._STATE["last_status"], "away")
        self.assertGreaterEqual(self.mod._STATE["away_count"], 1)

        self.mod._ingest(now + 32, 0, 0, 8.0, 90)
        self.assertEqual(self.mod._STATE["last_status"], "motion")

    def test_dark_frame_is_unknown_not_away(self):
        now = time.time()
        self.mod._ingest(now, 1, 0, 0.0, 90)
        self.mod._ingest(now + 8, 0, 0, 0.0, 0.5)
        self.assertEqual(self.mod._STATE["last_status"], "dark")
        self.assertEqual(self.mod._STATE["away_count"], 0)

    def test_widget_disabled_and_demo(self):
        html = self.mod.widget(self.ctx)["html"]
        self.assertIn("摄像头未开启", html)
        self.assertIn("data-cam", html)
        demo = FakeCtx(demo=True)
        html = self.mod.widget(demo)["html"]
        self.assertIn("演示模式", html)
        self.assertNotIn("data-cam", html)

    def test_digest_uses_saved_aggregate(self):
        day = today_str()
        self.ctx.kv_set("stats", {
            "day": day, "samples": 20, "seen_sec": 3600, "motion_sec": 600,
            "away_sec": 300, "away_count": 3, "longest_seen": 1200,
            "last_status": "seen", "last_error": "",
        })
        text = self.mod.on_digest(self.ctx, {"date": day})
        self.assertIn("镜头前", text)
        self.assertIn("离开 3 次", text)
        self.assertIn("最长连续在镜头前", text)

    def test_toggle_without_touching_hardware(self):
        with patch.object(self.mod, "_ensure_worker", return_value=(True, "")), \
                patch.object(self.mod, "_write_stats"), patch.object(self.mod, "_stop_worker"):
            result = self.mod.run_command(self.ctx, "toggle")
            self.assertTrue(result["ok"])
            self.assertTrue(self.ctx.kv_get("enabled"))
            result = self.mod.run_command(self.ctx, "toggle")
            self.assertTrue(result["ok"])
            self.assertFalse(self.ctx.kv_get("enabled"))

    def test_demo_blocks_camera_commands(self):
        demo = FakeCtx(demo=True)
        result = self.mod.run_command(demo, "probe")
        self.assertFalse(result["ok"])
        result = self.mod.run_command(demo, "toggle")
        self.assertFalse(result["ok"])

    def test_commands_hook(self):
        ids = [c["id"] for c in self.mod.commands(self.ctx)]
        self.assertEqual(ids, ["toggle", "probe", "status"])


class VoiceAmbienceTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin("voice_ambience")
        reset_state(self.mod)
        self.ctx = FakeCtx()

    def tearDown(self):
        self.mod._stop_worker()

    def test_speech_events_and_hangover(self):
        now = time.time()
        for i in range(6):
            self.mod._fold(now + i * 0.1, -65.0, 0.1, 0.1)
        self.assertFalse(self.mod._STATE["is_speech"])
        for i in range(5):
            self.mod._fold(now + 0.6 + i * 0.1, -20.0, 0.1, 0.8)
        self.assertTrue(self.mod._STATE["is_speech"])
        self.assertEqual(self.mod._STATE["voice_events"], 1)
        self.assertGreater(self.mod._STATE["speech_sec"], 0)
        for i in range(6):
            self.mod._fold(now + 1.2 + i * 0.1, -65.0, 0.1, 0.1)
        self.assertFalse(self.mod._STATE["is_speech"])
        for i in range(5):
            self.mod._fold(now + 2.0 + i * 0.1, -20.0, 0.1, 0.8)
        self.assertEqual(self.mod._STATE["voice_events"], 2)

    def test_widget_disabled_and_demo(self):
        html = self.mod.widget(self.ctx)["html"]
        self.assertIn("麦克风未开启", html)
        self.assertIn("data-voice", html)
        demo = FakeCtx(demo=True)
        html = self.mod.widget(demo)["html"]
        self.assertIn("演示模式", html)
        self.assertNotIn("data-voice", html)

    def test_digest_uses_saved_aggregate(self):
        day = today_str()
        hourly = [0.0] * 24
        hourly[14] = 420.0
        self.ctx.kv_set("stats", {
            "day": day, "samples": 100, "speech_sec": 600, "voice_events": 4,
            "noise_avg": 42.0, "hourly": hourly, "last_error": "",
        })
        text = self.mod.on_digest(self.ctx, {"date": day})
        self.assertIn("人声活动", text)
        self.assertIn("14:00", text)
        self.assertIn("42 dB", text)

    def test_calibrate_requires_enabled(self):
        result = self.mod.run_command(self.ctx, "calibrate")
        self.assertFalse(result["ok"])

    def test_toggle_without_touching_hardware(self):
        with patch.object(self.mod, "_ensure_worker", return_value=(True, "")), \
                patch.object(self.mod, "_write_stats"), patch.object(self.mod, "_stop_worker"):
            result = self.mod.run_command(self.ctx, "toggle")
            self.assertTrue(result["ok"])
            self.assertTrue(self.ctx.kv_get("enabled"))
            result = self.mod.run_command(self.ctx, "toggle")
            self.assertTrue(result["ok"])
            self.assertFalse(self.ctx.kv_get("enabled"))

    def test_demo_blocks_microphone_commands(self):
        demo = FakeCtx(demo=True)
        result = self.mod.run_command(demo, "probe")
        self.assertFalse(result["ok"])
        result = self.mod.run_command(demo, "toggle")
        self.assertFalse(result["ok"])

    def test_commands_hook(self):
        ids = [c["id"] for c in self.mod.commands(self.ctx)]
        self.assertEqual(ids, ["toggle", "probe", "calibrate", "status"])


if __name__ == "__main__":
    unittest.main()