import copy
import unittest

from screentrace import insights
from screentrace.util import shift_day, today_str
from tests.support import TempEnv


class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        day = shift_day(today_str(), -6)
        self.env.session(day, "chrome.exe", 9 * 60, 120, "开发", "GitHub")
        self.env.session(day, "wechat.exe", 11 * 60, 40, "沟通", "微信")
        self.env.session(day, "bilibili.exe", 15 * 60, 90, "娱乐", "哔哩哔哩")
        self.env.session(day, "wechat.exe", 23 * 60 + 10, 30, "沟通", "微信")
        self.stats = self.env.metrics.compute_day(day)

    def test_one_liner_mentions_top_app(self):
        line = insights.one_liner(self.stats)
        self.assertTrue(line.startswith("那天你把"))
        self.assertIn("Chrome", line)
        self.assertIn("专注", line)

    def test_one_liner_uses_today_wording(self):
        stats = copy.deepcopy(self.stats)
        stats["date"] = today_str()
        line = insights.one_liner(stats)
        self.assertTrue(line.startswith("今天你把"))
        self.assertIn("Chrome", line)

    def test_summary_has_key_facts_and_rounded_score(self):
        stats = copy.deepcopy(self.stats)
        stats["score"]["total"] = 82.4
        text = insights.build_summary(stats)
        self.assertIn(stats["date"], text)
        self.assertIn("健康分 82", text)
        self.assertNotIn("82.4", text)
        self.assertIn("专注块", text)

    def test_suggestions_unique_and_actionable(self):
        sugg = insights.build_suggestions(self.stats)
        self.assertTrue(1 <= len(sugg) <= 3)
        tags = [s["tag"] for s in sugg]
        self.assertEqual(len(tags), len(set(tags)))
        for s in sugg:
            self.assertTrue(s["text"].strip())
            for bad in ("None", "nan", "{", "}"):
                self.assertNotIn(bad, s["text"])

    def test_empty_stats_suggestions(self):
        empty = {"has_data": False}
        sugg = insights.build_suggestions(empty)
        self.assertEqual(len(sugg), 3)
        self.assertTrue(all(s["tag"] for s in sugg))


if __name__ == "__main__":
    unittest.main()