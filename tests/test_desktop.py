from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from screentrace.desktop import fit_geometry, load_state, save_state


class DesktopStateTests(unittest.TestCase):
    def test_state_roundtrip_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ui.json"
            save_state(path, {"width": 1200, "height": 760, "x": 10, "y": 20, "maximized": True})
            self.assertEqual(load_state(path)["width"], 1200)
            self.assertTrue(load_state(path)["maximized"])
            path.write_text("not json", "utf-8")
            self.assertEqual(load_state(path), {})

    def test_fit_geometry_keeps_window_usable(self):
        geom = fit_geometry({"width": 100, "height": 9000})
        self.assertGreaterEqual(geom["width"], 980)
        self.assertGreaterEqual(geom["height"], 640)
        self.assertLessEqual(geom["height"], 2400)
        self.assertIsInstance(geom["x"], int)
        self.assertIsInstance(geom["y"], int)

    def test_fit_geometry_recovers_offscreen_position(self):
        geom = fit_geometry({"width": 1200, "height": 760, "x": 99999, "y": 99999})
        self.assertLess(geom["x"], 99999)
        self.assertLess(geom["y"], 99999)


if __name__ == "__main__":
    unittest.main()
