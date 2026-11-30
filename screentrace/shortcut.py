"""当前用户桌面快捷方式：用 Windows 的 WScript.Shell 创建 .lnk。"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("shortcut")

ROOT = Path(__file__).resolve().parent.parent
SHORTCUT_NAME = "时迹 ScreenTrace.lnk"
CSIDL_DESKTOPDIRECTORY = 0x0010


def desktop_dir() -> Path:
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(260)
            code = ctypes.windll.shell32.SHGetFolderPathW(
                None, CSIDL_DESKTOPDIRECTORY, None, 0, buf
            )
            if code == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            log.debug("读取桌面目录失败", exc_info=True)
    return Path.home() / "Desktop"


def shortcut_path(directory: Path | None = None) -> Path:
    return Path(directory or desktop_dir()) / SHORTCUT_NAME


def is_enabled(directory: Path | None = None) -> bool:
    try:
        return shortcut_path(directory).is_file()
    except OSError:
        return False


def _pythonw() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        candidate = exe.with_name("pythonw.exe")
        if candidate.exists():
            return candidate
    return exe


def _icon_path() -> Path:
    asset = ROOT / "assets" / "screentrace.ico"
    if asset.is_file():
        return asset
    try:
        from .config import Config
        from .desktop import ensure_icon

        return ensure_icon(Config().data_dir) or asset
    except Exception:
        return asset


def enable(directory: Path | None = None) -> Path:
    path = shortcut_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    run_py = ROOT / "run.py"
    if not run_py.is_file():
        raise RuntimeError(f"找不到启动脚本：{run_py}")
    env = os.environ.copy()
    env.update({
        "ST_LNK": str(path),
        "ST_TARGET": str(_pythonw()),
        "ST_ARGS": f'"{run_py}" --open',
        "ST_CWD": str(ROOT),
        "ST_ICON": str(_icon_path()),
    })
    script = (
        "$ErrorActionPreference='Stop';"
        "$s=New-Object -ComObject WScript.Shell;"
        "$sc=$s.CreateShortcut($env:ST_LNK);"
        "$sc.TargetPath=$env:ST_TARGET;"
        "$sc.Arguments=$env:ST_ARGS;"
        "$sc.WorkingDirectory=$env:ST_CWD;"
        "$sc.IconLocation=\"$($env:ST_ICON),0\";"
        "$sc.Description='ScreenTrace - local screen time';"
        "$sc.WindowStyle=1;"
        "$sc.Save()"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
         "-Command", script],
        env=env, capture_output=True, text=True, timeout=20,
        creationflags=flags,
    )
    if result.returncode != 0 or not path.is_file():
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(detail[-500:] or "快捷方式创建失败")
    log.info("桌面快捷方式已创建：%s", path)
    return path


def disable(directory: Path | None = None) -> bool:
    path = shortcut_path(directory)
    try:
        path.unlink()
        log.info("桌面快捷方式已删除：%s", path)
        return True
    except FileNotFoundError:
        return False


def sync(enabled: bool, directory: Path | None = None) -> bool:
    if enabled:
        enable(directory)
    else:
        disable(directory)
    return is_enabled(directory)
