from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from screentrace import shortcut


@unittest.skipUnless(os.name == "nt", "Windows shortcut test")
class ShortcutTests(unittest.TestCase):
    def test_enable_and_disable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = shortcut.enable(Path(tmp))
            self.assertTrue(path.is_file())
            self.assertTrue(shortcut.is_enabled(Path(tmp)))
            self.assertTrue(shortcut.disable(Path(tmp)))
            self.assertFalse(shortcut.is_enabled(Path(tmp)))
            self.assertFalse(shortcut.disable(Path(tmp)))

    def test_sync_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(shortcut.sync(True, Path(tmp)))
            self.assertTrue(shortcut.is_enabled(Path(tmp)))
            self.assertFalse(shortcut.sync(False, Path(tmp)))
            self.assertFalse(shortcut.is_enabled(Path(tmp)))
