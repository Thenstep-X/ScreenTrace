from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_LABELS = {
    "code.exe": "VS Code", "code - insiders.exe": "VS Code", "cursor.exe": "Cursor",
    "devenv.exe": "Visual Studio", "idea64.exe": "IntelliJ IDEA", "pycharm64.exe": "PyCharm",
    "webstorm64.exe": "WebStorm", "goland64.exe": "GoLand", "clion64.exe": "CLion",
    "rider64.exe": "Rider", "qoder cn.exe": "Qoder", "qoder.exe": "Qoder",
    "windowsterminal.exe": "Windows Terminal", "wt.exe": "Windows Terminal",
    "powershell.exe": "PowerShell", "pwsh.exe": "PowerShell", "cmd.exe": "命令提示符",
    "git-bash.exe": "Git Bash", "bash.exe": "Bash", "mintty.exe": "Mintty",
    "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox",
    "brave.exe": "Brave", "opera.exe": "Opera", "360se.exe": "360 浏览器",
    "wechat.exe": "微信", "weixin.exe": "微信", "qq.exe": "QQ", "dingtalk.exe": "钉钉",
    "feishu.exe": "飞书", "lark.exe": "飞书", "telegram.exe": "Telegram",
    "discord.exe": "Discord", "slack.exe": "Slack", "teams.exe": "Teams",
    "wps.exe": "WPS", "winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint",
    "acrobat.exe": "Acrobat", "acrord32.exe": "Acrobat", "sumatrapdf.exe": "SumatraPDF",
    "notepad.exe": "记事本", "notepad++.exe": "Notepad++", "typora.exe": "Typora",
    "obsidian.exe": "Obsidian", "onenote.exe": "OneNote", "notion.exe": "Notion",
    "explorer.exe": "资源管理器", "taskmgr.exe": "任务管理器",
    "systemsettings.exe": "设置", "control.exe": "控制面板", "diskmgr.exe": "磁盘管理",
    "everything.exe": "Everything", "steam.exe": "Steam", "steamwebhelper.exe": "Steam",
    "bilibili.exe": "哔哩哔哩", "spotify.exe": "Spotify", "cloudmusic.exe": "网易云音乐",
    "qqmusic.exe": "QQ音乐", "vlc.exe": "VLC", "potplayermini64.exe": "PotPlayer",
    "mpc-hc64.exe": "MPC-HC", "mspaint.exe": "画图", "photos.exe": "照片",
    "snipaste.exe": "Snipaste", "mstsc.exe": "远程桌面", "lockapp.exe": "锁屏",
}

CATEGORY_ORDER = ["开发", "阅读", "办公", "沟通", "浏览", "娱乐", "游戏", "系统", "其他"]
CATEGORY_COLORS = {
    "开发": "#6EA8FE",
    "阅读": "#5EE0C0",
    "办公": "#F5B45E",
    "沟通": "#B79CFF",
    "浏览": "#67C7F5",
    "娱乐": "#FF7FA3",
    "游戏": "#FF8A5C",
    "系统": "#8B96AD",
    "其他": "#64748B",
}


APP_ALIASES = {
    "weixin.exe": "wechat.exe",
    "wechat.exe": "wechat.exe",
    "code - insiders.exe": "code.exe",
    "steamwebhelper.exe": "steam.exe",
    "wt.exe": "windowsterminal.exe",
    "pwsh.exe": "powershell.exe",
    "acrord32.exe": "acrobat.exe",
    "potplayermini64.exe": "potplayer.exe",
    "mpc-hc64.exe": "mpc-hc64.exe",
    "qoder cn.exe": "qoder.exe",
}


def normalize_app(app: str) -> str:
    low = (app or "").strip().lower()
    return APP_ALIASES.get(low, low)


def app_label(app: str) -> str:
    key = (app or "").lower().strip()
    if key in APP_LABELS:
        return APP_LABELS[key]
    name = key[:-4] if key.endswith(".exe") else key
    return name or "未知应用"


def fmt_secs(sec: float) -> str:
    sec = int(max(0, sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h and m:
        return f"{h} 小时 {m} 分"
    if h:
        return f"{h} 小时"
    if m:
        return f"{m} 分钟"
    return f"{s} 秒"


def fmt_short(sec: float) -> str:
    sec = int(max(0, sec or 0))
    h, rem = divmod(sec, 3600)
    m = rem // 60
    if h:
        return f"{h}h{m:02d}m" if m else f"{h}h"
    if m:
        return f"{m}m"
    return f"{sec}s"


def fmt_hm(ts: float | None) -> str:
    if not ts:
        return "--:--"
    return time.strftime("%H:%M", time.localtime(ts))


def fmt_hms(ts: float | None) -> str:
    if not ts:
        return "--:--:--"
    return time.strftime("%H:%M:%S", time.localtime(ts))


def today_str() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


def day_str(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts if ts is not None else time.time()))


def parse_day(day: str) -> datetime:
    return datetime.strptime(day, "%Y-%m-%d")


def day_start_ts(day: str) -> float:
    dt = parse_day(day)
    return dt.timestamp()


def day_end_ts(day: str) -> float:
    return (parse_day(day) + timedelta(days=1)).timestamp()


def shift_day(day: str, delta: int) -> str:
    return (parse_day(day) + timedelta(days=delta)).strftime("%Y-%m-%d")


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def tail_file(path: Path, lines: int = 200) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 128 * 1024))
            data = fh.read().decode("utf-8", "replace")
        return "\n".join(data.splitlines()[-lines:])
    except Exception:
        return ""


_LOG_CONFIGURED = False


def setup_logging(logs_dir: Path, level=logging.INFO):
    global _LOG_CONFIGURED
    if _LOG_CONFIGURED:
        return
    _LOG_CONFIGURED = True
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        logs_dir / "screentrace.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    stream = sys.stdout
    if stream is not None:
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        console = logging.StreamHandler(stream)
        console.setFormatter(formatter)
        root.addHandler(console)


def atomic_write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, "utf-8")
    os.replace(tmp, path)


def write_json(path: Path, obj):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text("utf-8"))
    except Exception:
        return default