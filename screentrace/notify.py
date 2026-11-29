from __future__ import annotations

import base64
import html
import logging
import subprocess

log = logging.getLogger("notify")


def _toast_script(title: str, message: str) -> str:
    t = html.escape(title, quote=False)
    m = html.escape(message, quote=False)
    return f"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>{t}</text><text>{m}</text></binding></visual></toast>')
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$appid = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appid).Show($toast)
"""


class Notifier:
    def __init__(self):
        self.tray_icon = None
        self.last_error = ""

    def set_tray(self, icon):
        self.tray_icon = icon

    def toast(self, title: str, message: str) -> bool:
        message = (message or "").strip()
        if len(message) > 200:
            message = message[:197] + "…"
        if self.tray_icon is not None:
            try:
                self.tray_icon.notify(message, title)
                return True
            except Exception:
                log.debug("托盘通知失败，回退 PowerShell", exc_info=True)
        try:
            script = _toast_script(title, message)
            encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            flags = 0x08000000
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                capture_output=True, timeout=15, creationflags=flags,
            )
            if proc.returncode != 0:
                self.last_error = proc.stderr.decode("utf-8", "replace")[:500]
                log.warning("PowerShell 通知失败: %s", self.last_error)
                return False
            return True
        except Exception as exc:
            self.last_error = repr(exc)
            log.warning("通知发送失败: %r", exc)
            return False