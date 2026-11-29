import unittest

from tests.support import TempEnv


class DbTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)

    def test_seeds_default_rules_and_budgets(self):
        self.assertTrue(self.env.db.q1("SELECT 1 FROM rules LIMIT 1"))
        self.assertTrue(self.env.db.q1("SELECT 1 FROM budgets LIMIT 1"))
        row = self.env.db.q1("SELECT minutes FROM budgets WHERE category = '娱乐'")
        self.assertEqual(row["minutes"], 90)

    def test_meta_roundtrip(self):
        self.assertEqual(self.env.db.meta_get("missing", "fallback"), "fallback")
        self.env.db.meta_set("demo_seeded", "1")
        self.assertEqual(self.env.db.meta_get("demo_seeded"), "1")
        self.assertTrue(self.env.db.has_demo() is False)
        self.env.db.ex(
            "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, is_demo) "
            "VALUES ('2026-11-27','chrome.exe','','浏览',0,60,60,1)"
        )
        self.assertTrue(self.env.db.has_demo())

    def test_startup_normalizes_app_names(self):
        self.env.db.ex(
            "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs) "
            "VALUES ('2026-11-27','Weixin.EXE','','沟通',0,60,60)"
        )
        self.env.db.ex(
            "INSERT INTO shots(ts, day, app, path, is_demo) VALUES (0,'2026-11-27','steamwebhelper.exe','x.jpg',0)"
        )
        self.env.db.init()
        s = self.env.db.q1("SELECT app FROM sessions")
        t = self.env.db.q1("SELECT app FROM shots")
        self.assertEqual(s["app"], "wechat.exe")
        self.assertEqual(t["app"], "steam.exe")

    def test_open_sessions_closed_on_startup(self):
        self.env.db.ex(
            "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, closed) "
            "VALUES ('2026-11-27','chrome.exe','','浏览',0,60,60,0)"
        )
        self.env.db.init()
        row = self.env.db.q1("SELECT closed FROM sessions")
        self.assertEqual(row["closed"], 1)


if __name__ == "__main__":
    unittest.main()