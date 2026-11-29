import unittest

from screentrace.util import (
    app_label,
    day_end_ts,
    day_start_ts,
    fmt_secs,
    normalize_app,
    shift_day,
)


class UtilTests(unittest.TestCase):
    def test_normalize_app_merges_aliases(self):
        self.assertEqual(normalize_app("Weixin.EXE"), "wechat.exe")
        self.assertEqual(normalize_app("WeChat.exe"), "wechat.exe")
        self.assertEqual(normalize_app("code - Insiders.exe"), "code.exe")
        self.assertEqual(normalize_app("Qoder CN.exe"), "qoder.exe")
        self.assertEqual(normalize_app("chrome.exe"), "chrome.exe")
        self.assertEqual(normalize_app(""), "")

    def test_app_labels(self):
        self.assertEqual(app_label("wechat.exe"), "微信")
        self.assertEqual(app_label("chrome.exe"), "Chrome")
        self.assertEqual(app_label("unknown-tool.exe"), "unknown-tool")

    def test_fmt_secs(self):
        self.assertEqual(fmt_secs(0), "0 秒")
        self.assertEqual(fmt_secs(59), "59 秒")
        self.assertEqual(fmt_secs(60), "1 分钟")
        self.assertEqual(fmt_secs(3600), "1 小时")
        self.assertEqual(fmt_secs(3660), "1 小时 1 分")

    def test_shift_day_and_bounds(self):
        day = "2026-11-27"
        self.assertEqual(shift_day(day, -1), "2026-11-26")
        self.assertEqual(shift_day("2026-12-01", 1), "2026-12-02")
        self.assertLess(day_start_ts(day), day_end_ts(day))
        self.assertAlmostEqual(day_end_ts(day) - day_start_ts(day), 86400, delta=1)


if __name__ == "__main__":
    unittest.main()