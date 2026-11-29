import unittest

from screentrace.audit import AuditDB, PluginAccessLog
from tests.support import TempEnv
from screentrace.util import today_str


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.log = PluginAccessLog()
        self.db = AuditDB(self.env.db, "demo_plugin", self.log)

    def test_records_table_reads_and_writes(self):
        self.db.q("SELECT * FROM sessions WHERE day = ?", (today_str(),))
        self.db.q1("SELECT value FROM plugin_kv WHERE plugin = ?", ("demo_plugin",))
        self.db.ex("INSERT INTO plugin_kv(plugin, key, value) VALUES (?,?,?)",
                   ("demo_plugin", "x", "1"))
        snap = self.log.summary("demo_plugin")
        self.assertIsNotNone(snap)
        self.assertEqual(snap["plugin"], "demo_plugin")
        tables = {t["table"]: t for t in snap["tables"]}
        self.assertEqual(tables["sessions"]["read"], 1)
        self.assertEqual(tables["plugin_kv"]["read"], 1)
        self.assertEqual(tables["plugin_kv"]["write"], 1)
        self.assertGreaterEqual(snap["reads"], 2)
        self.assertEqual(snap["writes"], 1)

    def test_upsert_does_not_record_set_as_table(self):
        self.db.ex(
            "INSERT INTO plugin_kv(plugin, key, value) VALUES (?,?,?) "
            "ON CONFLICT(plugin, key) DO UPDATE SET value = excluded.value",
            ("demo_plugin", "x", "1"),
        )
        snap = self.log.summary("demo_plugin")
        tables = {t["table"] for t in snap["tables"]}
        self.assertEqual(tables, {"plugin_kv"})

    def test_ignores_sql_without_table(self):
        self.db.q("PRAGMA journal_mode")
        self.assertIsNone(self.log.summary("demo_plugin"))

    def test_reset(self):
        self.db.q("SELECT * FROM sessions")
        self.assertIsNotNone(self.log.summary("demo_plugin"))
        self.log.reset()
        self.assertIsNone(self.log.summary("demo_plugin"))


if __name__ == "__main__":
    unittest.main()