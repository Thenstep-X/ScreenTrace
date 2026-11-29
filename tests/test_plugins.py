import os
import time
import unittest
from types import SimpleNamespace

from screentrace.plugins import PluginManager
from tests.support import TempEnv


class FakeNotifier:
    def __init__(self):
        self.messages = []

    def toast(self, title, message):
        self.messages.append((title, message))


class FakeMetrics:
    def compute_day(self, day=None):
        return {"active_sec": 0, "score": {"total": 0}, "apps": [], "cats": []}

    def live_summary(self):
        return {}


class FakeCollector:
    def snapshot(self):
        return {"current": None, "idle": False}


PLUGIN_V1 = '''
PLUGIN = {"id": "hello", "name": "Hi", "version": "1.0", "description": "test"}
def widget(ctx):
    return {"title": "Hello", "html": "<b>hi</b>"}
def commands(ctx):
    return [{"id": "ping", "label": "Ping"}]
def run_command(ctx, cmd):
    return {"ok": True, "message": "pong:" + cmd}
def on_digest(ctx, stats):
    return "hello digest"
def on_tick(ctx):
    ctx.kv_set("ticks", int(ctx.kv_get("ticks", 0) or 0) + 1)
'''


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.app = SimpleNamespace(
            cfg=self.env.cfg, db=self.env.db,
            notifier=FakeNotifier(), metrics=FakeMetrics(), collector=FakeCollector(),
        )
        self.mgr = PluginManager(self.app)
        self.addCleanup(self.mgr.stop)
        self.addCleanup(self._close_logger)
        self.path = self.env.cfg.plugins_dir / "hello.py"
        self.path.write_text(PLUGIN_V1, "utf-8")

    def _close_logger(self):
        for handler in list(self.mgr._logger.handlers):
            try:
                handler.close()
            finally:
                self.mgr._logger.removeHandler(handler)

    def test_load_and_hooks(self):
        self.mgr.boot()
        entry = self.mgr.registry["hello"]
        self.assertEqual(entry.name, "Hi")
        self.assertIn("widget", entry.hooks)
        self.assertEqual(self.mgr.widgets()[0]["title"], "Hello")
        self.assertEqual(self.mgr.commands()[0]["id"], "ping")
        res = self.mgr.run_command("hello", "ping")
        self.assertTrue(res["ok"])
        self.assertEqual(res["message"], "pong:ping")
        self.assertEqual(self.mgr.digest_sections({}), ["hello digest"])

    def test_hot_reload_on_mtime_change(self):
        self.mgr.boot()
        time.sleep(0.05)
        self.path.write_text(PLUGIN_V1.replace('"Hi"', '"Hi2"'), "utf-8")
        future = time.time() + 5
        os.utime(self.path, (future, future))
        self.mgr.scan()
        self.assertEqual(self.mgr.registry["hello"].name, "Hi2")

    def test_hot_unload_on_file_removal(self):
        self.mgr.boot()
        self.path.unlink()
        self.mgr.scan()
        self.assertNotIn("hello", self.mgr.registry)

    def test_broken_plugin_is_isolated(self):
        bad = self.env.cfg.plugins_dir / "broken.py"
        bad.write_text("raise RuntimeError('boom')\n", "utf-8")
        self.mgr.boot()
        status = {p["id"]: p["status"] for p in self.mgr.list_plugins()}
        self.assertEqual(status["broken"], "error")
        self.assertEqual(status["hello"], "running")

    def test_tick_hook_runs(self):
        self.mgr.boot()
        self.mgr._tick_plugins()
        row = self.env.db.q1(
            "SELECT value FROM plugin_kv WHERE plugin = 'hello' AND key = 'ticks'"
        )
        self.assertEqual(row["value"], "1")

    def test_tick_skipped_in_demo_mode(self):
        self.app.demo_active = lambda: True
        self.mgr.boot()
        self.mgr._tick_plugins()
        row = self.env.db.q1(
            "SELECT value FROM plugin_kv WHERE plugin = 'hello' AND key = 'ticks'"
        )
        self.assertIsNone(row)

    def test_notify_suppressed_in_demo_mode(self):
        path = self.env.cfg.plugins_dir / "notifier.py"
        path.write_text(
            "PLUGIN = {'id': 'notifier', 'name': 'N'}\n"
            "def run_command(ctx, cmd):\n"
            "    ctx.notify('测试', '演示模式不应弹窗')\n"
            "    return {'ok': True, 'message': 'done'}\n",
            "utf-8",
        )
        self.app.demo_active = lambda: True
        self.mgr.boot()
        self.mgr.run_command("notifier", "ping")
        self.assertEqual(self.app.notifier.messages, [])

    def test_path_traversal_rejected(self):
        self.mgr.boot()
        self.assertFalse(self.mgr.save_code("../evil", "print(1)")["ok"])
        self.assertIsNone(self.mgr.get_code("../evil"))
        self.assertFalse(self.mgr.reload("../evil"))
        self.assertFalse(self.mgr.set_enabled("../evil", False))
        self.assertEqual(self.mgr.registry["hello"].name, "Hi")

    def test_disable_and_enable(self):
        self.mgr.boot()
        self.mgr.set_enabled("hello", False)
        self.assertFalse(self.mgr.registry["hello"].enabled)
        self.assertEqual(self.mgr.digest_sections({}), [])
        self.mgr.set_enabled("hello", True)
        self.assertTrue(self.mgr.registry["hello"].enabled)
        self.assertEqual(self.mgr.digest_sections({}), ["hello digest"])

    def test_save_code_syntax_error_keeps_old_file(self):
        self.mgr.boot()
        result = self.mgr.save_code("hello", "def broken(")
        self.assertFalse(result["ok"])
        self.assertIn("语法", result["message"])
        self.assertEqual(self.path.read_text("utf-8"), PLUGIN_V1)

    def test_save_code_load_error_rolls_back(self):
        self.mgr.boot()
        result = self.mgr.save_code("hello", "PLUGIN = {'name': 'Bad'}\nraise RuntimeError('boom')\n")
        self.assertFalse(result["ok"])
        self.assertIn("恢复", result["message"])
        self.assertEqual(self.path.read_text("utf-8"), PLUGIN_V1)
        self.assertEqual(self.mgr.registry["hello"].name, "Hi")
        self.assertFalse(self.mgr.registry["hello"].error)

    def test_capabilities_are_detected(self):
        path = self.env.cfg.plugins_dir / "netplug.py"
        path.write_text(
            "import socket\nPLUGIN = {'id': 'netplug', 'name': 'Net'}\n"
            "def on_tick(ctx):\n    pass\n",
            "utf-8",
        )
        self.mgr.boot()
        item = next(p for p in self.mgr.list_plugins() if p["id"] == "netplug")
        self.assertIn("网络", item["capabilities"])

    def test_hook_timeout_marks_plugin_error(self):
        from screentrace import plugins as plugins_mod

        path = self.env.cfg.plugins_dir / "slow.py"
        path.write_text(
            "import time\nPLUGIN = {'id': 'slow', 'name': 'Slow'}\n"
            "def on_tick(ctx):\n    time.sleep(0.3)\n",
            "utf-8",
        )
        old = plugins_mod.HOOK_TIMEOUTS.get("on_tick")
        plugins_mod.HOOK_TIMEOUTS["on_tick"] = 0.05
        try:
            self.mgr.boot()
            self.mgr._tick_plugins()
        finally:
            if old is None:
                plugins_mod.HOOK_TIMEOUTS.pop("on_tick", None)
            else:
                plugins_mod.HOOK_TIMEOUTS["on_tick"] = old
        entry = self.mgr.registry["slow"]
        self.assertIn("超时", entry.error)
        self.assertFalse(self.mgr.run_command("slow", "x")["ok"])


if __name__ == "__main__":
    unittest.main()