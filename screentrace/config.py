from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_DPAPI_PREFIX = "dpapi:"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _protect_secret(text: str) -> str:
    """用 DPAPI 保护密钥；不可用时原样保存。"""
    if not text or os.name != "nt" or text.startswith(_DPAPI_PREFIX):
        return text
    try:
        raw = text.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DataBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob), wt.LPCWSTR, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = wt.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        description = ctypes.c_wchar_p("screentrace")
        if not crypt32.CryptProtectData(ctypes.byref(blob_in), description, None, None,
                                        None, 0x1, ctypes.byref(blob_out)):
            return text
        try:
            data = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return _DPAPI_PREFIX + base64.b64encode(data).decode("ascii")
        finally:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    except Exception:
        return text


def _unprotect_secret(text: str) -> str:
    if not text.startswith(_DPAPI_PREFIX) or os.name != "nt":
        return text
    try:
        raw = base64.b64decode(text[len(_DPAPI_PREFIX):])
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DataBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = wt.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None,
                                          None, 0x1, ctypes.byref(blob_out)):
            return ""
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
        finally:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    except Exception:
        return ""

DEFAULT_SETTINGS = {
    "port": 8787,
    "sample_interval": 1.0,
    "idle_seconds": 120,
    "screenshots_enabled": True,
    "screenshot_interval": 300,
    "screenshot_retention_days": 7,
    "screenshot_max_width": 1280,
    "screenshot_jpeg_quality": 72,
    "shot_scope": "active_screen",
    "ocr_retention_days": 7,
    "title_retention_days": 30,
    "exclude_keywords": [
        "keepass", "1password", "bitwarden", "lastpass", "密码", "password",
        "银行", "bank", "支付", "alipay", "网银", "wallet", "登录",
    ],
    "digest_time": "22:30",
    "digest_on_shutdown": True,
    "digest_on_long_idle": True,
    "long_idle_minutes": 20,
    "switch_tax_minutes": 2,
    "deep_block_minutes": 20,
    "open_browser_on_start": True,
    "plugins_trusted": True,
    "desktop_shortcut": False,
    "paused": False,
    "llm_enabled": False,
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_model": "",
    "llm_share_keywords": False,
}

EDITABLE_KEYS = set(DEFAULT_SETTINGS)


class Config:
    def __init__(self, root: Path | None = None):
        explicit = root is not None
        self.root = Path(root).resolve() if explicit else ROOT
        env_home = os.environ.get("SCREENTRACE_DATA")
        if explicit:
            self.data_dir = self.root / "data"
        else:
            self.data_dir = Path(env_home).resolve() if env_home else (self.root / "data")
        self.shots_dir = self.data_dir / "shots"
        self.logs_dir = self.data_dir / "logs"
        self.db_path = self.data_dir / "timetrace.db"
        self.config_path = self.data_dir / "config.json"
        self.web_dir = self.root / "web"
        self.plugins_dir = self.root / "plugins"
        self.process_dir = self.root / "process"
        for d in (self.data_dir, self.shots_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._data = dict(DEFAULT_SETTINGS)
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text("utf-8"))
                if isinstance(loaded, dict):
                    for key in DEFAULT_SETTINGS:
                        if key in loaded:
                            self._data[key] = loaded[key]
            except Exception:
                pass
        if self._data.get("llm_api_key"):
            self._data["llm_api_key"] = _unprotect_secret(str(self._data["llm_api_key"]))
        self.save()

    def get(self, key, default=None):
        with self._lock:
            return self._data.get(key, DEFAULT_SETTINGS.get(key, default))

    def set(self, key, value):
        with self._lock:
            self._data[key] = value
            self._save_locked()

    def update(self, mapping: dict):
        with self._lock:
            for key, value in mapping.items():
                if key in EDITABLE_KEYS:
                    self._data[key] = value
            self._save_locked()

    def all(self) -> dict:
        with self._lock:
            return dict(self._data)

    def save(self):
        with self._lock:
            self._save_locked()

    def _save_locked(self):
        payload = dict(self._data)
        if payload.get("llm_api_key"):
            payload["llm_api_key"] = _protect_secret(str(payload["llm_api_key"]))
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, self.config_path)