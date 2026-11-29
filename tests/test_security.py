import os
import unittest

from screentrace import server
from tests.support import TempEnv


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)

    def test_llm_key_not_returned_in_settings_view(self):
        self.env.cfg.set("llm_api_key", "sk-test-secret")
        view, has_key = server._settings_view(self.env.cfg)
        self.assertTrue(has_key)
        self.assertEqual(view["llm_api_key"], "")

    def test_remote_http_llm_endpoint_rejected(self):
        with self.assertRaises(server.ApiError):
            server._sanitize_settings({"llm_base_url": "http://example.com/v1"})

    def test_https_and_local_http_llm_endpoints_allowed(self):
        self.assertEqual(
            server._sanitize_settings({"llm_base_url": "https://api.example.com/v1"})["llm_base_url"],
            "https://api.example.com/v1",
        )
        self.assertEqual(
            server._sanitize_settings({"llm_base_url": "http://127.0.0.1:11434/v1"})["llm_base_url"],
            "http://127.0.0.1:11434/v1",
        )

    def test_retention_and_scope_are_clamped(self):
        result = server._sanitize_settings({
            "ocr_retention_days": 999,
            "title_retention_days": 0,
            "shot_scope": "active_window",
        })
        self.assertEqual(result["ocr_retention_days"], 90)
        self.assertEqual(result["title_retention_days"], 1)
        self.assertEqual(result["shot_scope"], "active_window")
        self.assertNotIn("shot_scope", server._sanitize_settings({"shot_scope": "everything"}))

    def test_empty_key_does_not_overwrite_saved_key(self):
        self.env.cfg.set("llm_api_key", "sk-saved")
        server._sanitize_settings({"llm_api_key": ""})
        self.assertEqual(self.env.cfg.get("llm_api_key"), "sk-saved")

    def test_api_token_is_persisted_and_reused(self):
        token = server._load_api_token(self.env.cfg)
        self.assertGreaterEqual(len(token), 32)
        self.assertEqual(server._load_api_token(self.env.cfg), token)

    @unittest.skipUnless(os.name == "nt", "DPAPI 仅在 Windows 可用")
    def test_llm_key_encrypted_at_rest(self):
        self.env.cfg.set("llm_api_key", "sk-plain-text")
        raw = self.env.cfg.config_path.read_text("utf-8")
        self.assertNotIn("sk-plain-text", raw)
        self.assertIn("dpapi:", raw)
        self.assertEqual(self.env.cfg.get("llm_api_key"), "sk-plain-text")
