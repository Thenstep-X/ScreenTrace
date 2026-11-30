from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from screentrace.desktop import ensure_icon, fit_geometry, load_state, save_state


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

    def test_ensure_icon_syncs_bundled_asset(self):
        asset = Path(__file__).resolve().parent.parent / "assets" / "screentrace.ico"
        self.assertTrue(asset.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            path = ensure_icon(Path(tmp))
            self.assertIsNotNone(path)
            self.assertEqual(path.read_bytes(), asset.read_bytes())
            from PIL import Image
            with Image.open(path) as img:
                self.assertEqual(img.size, (256, 256))
                self.assertIn((32, 32), img.ico.sizes())


if __name__ == "__main__":
    unittest.main()
