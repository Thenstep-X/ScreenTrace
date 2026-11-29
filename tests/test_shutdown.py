import os
import time
import unittest

from screentrace.shutdown import (
    PBT_APMSUSPEND,
    WM_POWERBROADCAST,
    WM_QUERYENDSESSION,
    ShutdownWatcher,
)


def _wait_for(flag, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if flag():
            return True
        time.sleep(0.03)
    return False


@unittest.skipUnless(os.name == "nt", "Windows only")
class ShutdownWatcherTests(unittest.TestCase):
    def test_shutdown_and_suspend_messages(self):
        events = []
        watcher = ShutdownWatcher(lambda: events.append("shutdown"),
                                  lambda: events.append("suspend"))
        watcher.start()
        self.assertTrue(watcher.ready.wait(5), "关机监听窗口未就绪")
        self.assertIsNotNone(watcher._hwnd)

        user32 = __import__("ctypes").windll.user32
        user32.PostMessageW(watcher._hwnd, WM_QUERYENDSESSION, 0, 0)
        self.assertTrue(_wait_for(lambda: "shutdown" in events))

        user32.PostMessageW(watcher._hwnd, WM_POWERBROADCAST, PBT_APMSUSPEND, 0)
        self.assertTrue(_wait_for(lambda: "suspend" in events))
        self.assertEqual(events, ["shutdown", "suspend"])


if __name__ == "__main__":
    unittest.main()