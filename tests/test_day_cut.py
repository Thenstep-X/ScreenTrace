import importlib.util
from pathlib import Path
from unittest import TestCase

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "day_cut.py"
SPEC = importlib.util.spec_from_file_location("day_cut_test_module", PLUGIN_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeCtx:
    def __init__(self, stats=None):
        self.kv = {}
        self.stats = stats or {
            "date": "2026-11-30",
            "active_sec": 7200,
            "deep_minutes": 80,
            "switches": 42,
            "late_minutes": 35,
            "score": {"total": 72},
            "session_count": 30,
            "longest_block_min": 52,
            "switch_tax_min": 84,
            "apps": [{"label": "<img src=x onerror=alert(1)>"}, {"label": "微信"}],
            "cats": [{"category": "开发", "secs": 3600}, {"category": "娱乐", "secs": 1800}],
            "timeline": [
                {"start": 0, "end": 20, "label": "Qoder", "category": "开发"},
                {"start": 25, "end": 50, "label": "微信", "category": "沟通"},
            ],
        }

    def kv_get(self, key, default=None):
        return self.kv.get(key, default)

    def kv_set(self, key, value):
        self.kv[key] = value

    def day_stats(self):
        return self.stats


class DayCutTests(TestCase):
    def test_widget_escapes_app_labels(self):
        ctx = FakeCtx()
        widget = MODULE.widget(ctx)
        self.assertEqual(widget["title"], "今日片单")
        self.assertIn("NOW SHOWING", widget["html"])
        self.assertNotIn("<img src=x", widget["html"])
        self.assertIn("&lt;img", widget["html"])
        self.assertIn("data-dc-recut", widget["html"])
        self.assertIn("/api/plugins/command", widget["js"])

    def test_commands_and_variant(self):
        ctx = FakeCtx()
        ids = [c["id"] for c in MODULE.commands(ctx)]
        self.assertEqual(ids, ["premiere", "recut"])
        first = MODULE.run_command(ctx, "premiere")
        self.assertTrue(first["ok"])
        self.assertIn("片尾字幕", first["message"])
        recut = MODULE.run_command(ctx, "recut")
        self.assertTrue(recut["ok"])
        self.assertEqual(ctx.kv["variant"], 1)

    def test_no_data_is_safe(self):
        ctx = FakeCtx({
            "date": "2026-11-30", "active_sec": 0, "deep_minutes": 0, "switches": 0,
            "late_minutes": 0, "score": {"total": 0}, "session_count": 0,
            "longest_block_min": 0, "switch_tax_min": 0, "apps": [], "cats": [], "timeline": [],
        })
        widget = MODULE.widget(ctx)
        self.assertIn("片头留白", widget["html"])
        review = MODULE.run_command(ctx, "premiere")["message"]
        self.assertIn("片头留白", review)
        self.assertIn("尚未开机", review)

    def test_digest_line(self):
        ctx = FakeCtx()
        line = MODULE.on_digest(ctx, ctx.day_stats())
        self.assertTrue(line.startswith("今日片单：《"))
        self.assertIn("黑色电影", line)
