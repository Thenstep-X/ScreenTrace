import unittest

from screentrace.report import build_report
from screentrace.util import shift_day, today_str


def stat(active_hours=8, deep=200, switch_tax=40, late=10, score=80,
         dev=20000, ent=5000):
    return {
        "has_data": True,
        "active_sec": active_hours * 3600,
        "deep_minutes": deep,
        "switch_tax_min": switch_tax,
        "switches": int(switch_tax / 2),
        "late_minutes": late,
        "score": {"total": score},
        "cats": [
            {"category": "开发", "secs": dev},
            {"category": "娱乐", "secs": ent},
        ],
    }


class FakeMetrics:
    def __init__(self, data):
        self.data = data

    def compute_day(self, day, with_prev=True):
        return self.data.get(day, {"has_data": False, "active_sec": 0, "score": {"total": 0},
                                   "cats": [], "deep_minutes": 0, "switch_tax_min": 0,
                                   "switches": 0, "late_minutes": 0})


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.end = "2026-11-27"
        data = {}
        for i in range(7):
            data[shift_day(self.end, -i)] = stat(dev=22000, ent=4000)
        for i in range(7, 14):
            data[shift_day(self.end, -i)] = stat(deep=260, switch_tax=20, late=30, score=86,
                                                 dev=23000, ent=3000)
        self.metrics = FakeMetrics(data)

    def test_week_report_has_comparison_and_drivers(self):
        report = build_report(self.metrics, "week", self.end)
        self.assertTrue(report["has_data"])
        self.assertEqual(report["days"], 7)
        self.assertEqual(report["current"]["data_days"], 7)
        self.assertEqual(report["previous"]["data_days"], 7)
        self.assertLess(report["delta"]["deep_minutes"], 0)
        self.assertGreater(report["delta"]["switch_tax_min"], 0)
        self.assertTrue(report["drivers"])
        self.assertIn("深度工作", report["headline"] + " ".join(d["text"] for d in report["drivers"]))
        self.assertTrue(report["suggestions"])

    def test_month_report_uses_only_available_days(self):
        report = build_report(self.metrics, "month", self.end)
        self.assertEqual(report["days"], 30)
        self.assertEqual(report["current"]["data_days"], 14)
        self.assertEqual(report["previous"]["data_days"], 0)
        self.assertTrue(report["has_data"])
        self.assertFalse(report["has_previous"])
        self.assertFalse(report["comparison_available"])
        self.assertEqual(report["drivers"], [])
        self.assertIn("不做对比", report["headline"])

    def test_no_data(self):
        report = build_report(FakeMetrics({}), "week", self.end)
        self.assertFalse(report["has_data"])
        self.assertEqual(report["current"]["data_days"], 0)
        self.assertIn("还没有足够", report["headline"])


if __name__ == "__main__":
    unittest.main()