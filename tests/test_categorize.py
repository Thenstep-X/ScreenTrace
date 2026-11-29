import unittest

from tests.support import TempEnv


class CategorizeTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)

    def test_default_rules(self):
        r = self.env.rules
        self.assertEqual(r.categorize("chrome.exe", "GitHub · Where software is built"), "阅读")
        self.assertEqual(r.categorize("chrome.exe", "哔哩哔哩 (゜-゜)つロ 干杯~"), "娱乐")
        self.assertEqual(r.categorize("wechat.exe", "微信"), "沟通")
        self.assertEqual(r.categorize("code.exe", "server.py - 能力测试项目 - Visual Studio Code"), "开发")
        self.assertEqual(r.categorize("unknown-tool.exe", "某个窗口"), "其他")

    def test_app_and_title_are_both_matched(self):
        self.assertEqual(self.env.rules.categorize("chrome.exe", "arxiv.org 论文"), "阅读")
        self.assertEqual(self.env.rules.categorize("mpc-hc64.exe", "电影"), "娱乐")

    def test_custom_rule_priority(self):
        self.env.db.ex(
            "INSERT INTO rules(pattern, category, priority, enabled) VALUES ('zoom.us','沟通',80,1)"
        )
        self.env.rules.reload()
        self.assertEqual(self.env.rules.categorize("chrome.exe", "zoom.us meeting"), "沟通")


if __name__ == "__main__":
    unittest.main()