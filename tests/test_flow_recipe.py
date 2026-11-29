import importlib.util
from pathlib import Path
from unittest import TestCase

from screentrace.util import shift_day, today_str
from tests.support import TempEnv

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "flow_recipe.py"
SPEC = importlib.util.spec_from_file_location("flow_recipe_test_module", PLUGIN_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeCtx:
    def __init__(self, db):
        self.db = db
        self.kv = {}
        self.notifications = []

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


class FlowRecipeTests(TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.ctx = FakeCtx(self.env.db)
        self.today = today_str()
        for offset in (4, 3, 2, 1, 0):
            day = shift_day(self.today, -offset)
            self.env.session(day, "chrome.exe", 9 * 60, 3, "浏览")
            self.env.session(day, "wechat.exe", 9 * 60 + 5, 3, "沟通")
            duration = 25 if offset else 5
            self.env.session(day, "code.exe", 9 * 60 + 10, duration, "开发")

    def test_recipe_widget_and_rate(self):
        recipes = MODULE._recipes(self.ctx)
        self.assertTrue(recipes)
        top = recipes[0]
        self.assertEqual(top["labels"], ["Chrome", "微信", "VS Code"])
        self.assertEqual(top["attempts"], 5)
        self.assertEqual(top["successes"], 4)
        self.assertAlmostEqual(top["rate"], 0.8)
        widget = MODULE.widget(self.ctx)
        self.assertEqual(widget["title"], "开工配方")
        self.assertIn("Chrome", widget["html"])
        self.assertIn("成功率", widget["html"])
        self.assertIn("data-fr-use", widget["html"])
        self.assertIn("/api/plugins/command", widget["js"])

    def test_commands_pin_and_recast(self):
        ids = [item["id"] for item in MODULE.commands(self.ctx)]
        self.assertEqual(ids, ["use", "recast", "explain"])
        used = MODULE.run_command(self.ctx, "use")
        self.assertTrue(used["ok"])
        self.assertEqual(self.ctx.kv["pinned"]["labels"], ["Chrome", "微信", "VS Code"])
        self.assertIn("开工配方", used["message"])
        recast = MODULE.run_command(self.ctx, "recast")
        self.assertTrue(recast["ok"])
        self.assertEqual(self.ctx.kv["variant"], 1)
        self.assertTrue(MODULE.run_command(self.ctx, "explain")["ok"])

    def test_escaping(self):
        recipe = {
            "labels": ["<img src=x>", "微信", "VS Code"], "attempts": 2, "successes": 2,
            "rate": 1.0, "avg_min": 25, "hour": 9, "days": 2, "last": 0, "width": 3,
        }
        html = MODULE._recipe_html(self.ctx, [recipe], recipe, False)
        self.assertNotIn("<img src=x>", html)
        self.assertIn("&lt;img", html)

    def test_empty_and_digest(self):
        empty = TempEnv()
        self.addCleanup(empty.close)
        ctx = FakeCtx(empty.db)
        widget = MODULE.widget(ctx)
        self.assertIn("开工配方正在收集", widget["html"])
        self.assertFalse(MODULE.run_command(ctx, "use")["ok"])
        self.assertIsNone(MODULE.on_digest(ctx, {}))
        line = MODULE.on_digest(self.ctx, {})
        self.assertIn("开工配方", line)
        self.assertIn("Chrome", line)
