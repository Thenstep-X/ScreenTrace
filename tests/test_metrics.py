import unittest

from screentrace.util import shift_day, today_str
from tests.support import TempEnv


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.day = shift_day(today_str(), -5)
        self.env.session(self.day, "chrome.exe", 9 * 60, 60, "开发", "GitHub")
        self.env.session(self.day, "wechat.exe", 10 * 60, 30, "沟通", "微信")
        self.env.session(self.day, "bilibili.exe", 10 * 60 + 30, 100, "娱乐", "哔哩哔哩")
        self.data = self.env.metrics.compute_day(self.day)

    def test_active_and_apps(self):
        d = self.data
        self.assertTrue(d["has_data"])
        self.assertEqual(round(d["active_sec"]), 190 * 60)
        self.assertEqual(d["session_count"], 3)
        self.assertEqual(d["apps"][0]["app"], "bilibili.exe")
        self.assertEqual(d["apps"][0]["label"], "哔哩哔哩")
        self.assertAlmostEqual(sum(a["secs"] for a in d["apps"]), d["active_sec"], delta=2)

    def test_categories_and_hours(self):
        d = self.data
        cats = {c["category"]: c["secs"] for c in d["cats"]}
        self.assertAlmostEqual(cats["开发"], 60 * 60, delta=1)
        self.assertAlmostEqual(cats["娱乐"], 100 * 60, delta=1)
        self.assertAlmostEqual(d["hourly"][9], 3600, delta=1)
        self.assertAlmostEqual(d["hourly"][10], 3600, delta=1)
        self.assertAlmostEqual(d["hourly"][11], 3600, delta=1)
        self.assertAlmostEqual(d["hourly"][12], 600, delta=1)

    def test_switches_and_focus(self):
        d = self.data
        self.assertEqual(d["switches"], 2)
        self.assertAlmostEqual(d["switch_tax_min"], 4.0, delta=0.1)
        self.assertAlmostEqual(d["longest_block_min"], 60.0, delta=0.5)
        self.assertGreaterEqual(d["deep_minutes"], 60)

    def test_budget_marks_overrun(self):
        budgets = {b["category"]: b for b in self.data["budgets"]}
        self.assertIn("娱乐", budgets)
        self.assertTrue(budgets["娱乐"]["over"])
        self.assertGreater(budgets["娱乐"]["ratio"], 1.0)

    def test_score_is_bounded(self):
        total = self.data["score"]["total"]
        self.assertGreaterEqual(total, 0)
        self.assertLessEqual(total, 100)
        self.assertIn(self.data["grade"], ("优秀", "良好", "一般", "需要调整"))

    def test_app_names_are_normalized(self):
        self.env.session(self.day, "Weixin.EXE", 11 * 60, 20, "沟通", "微信")
        self.env.metrics.invalidate(self.day)
        d = self.env.metrics.compute_day(self.day)
        wechat = [a for a in d["apps"] if a["app"] == "wechat.exe"]
        self.assertEqual(len(wechat), 1)
        self.assertAlmostEqual(wechat[0]["secs"], 50 * 60, delta=1)
        self.assertFalse(any(a["app"] == "weixin.exe" for a in d["apps"]))

    def test_heatmap_shape(self):
        h = self.env.metrics.heatmap(35)
        self.assertEqual(len(h["series"]), 35)
        self.assertEqual(len(h["grid"]), 7)
        self.assertTrue(all(len(row) == 24 for row in h["grid"]))
        self.assertEqual(len(h["hourly"]), 24)
        self.assertGreater(h["hourly"][9], 0)
        self.assertIn("best_day", h["insights"])

    def test_previous_day_delta(self):
        prev = shift_day(self.day, -1)
        self.env.session(prev, "chrome.exe", 9 * 60, 30, "开发")
        self.env.metrics.invalidate()
        d = self.env.metrics.compute_day(self.day)
        self.assertTrue(d["prev"]["has_data"])
        self.assertIsNotNone(d["prev"]["delta_pct"])


if __name__ == "__main__":
    unittest.main()