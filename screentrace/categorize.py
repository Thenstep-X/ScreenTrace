from __future__ import annotations

import logging
import re
import threading

log = logging.getLogger("categorize")

# (pattern, category, priority) —— priority 越大越先匹配。
# pattern 同时作用于 "exe 文件名 + 窗口标题" 的小写拼接文本。
DEFAULT_RULES = [
    (r"(bilibili|哔哩哔哩|youtube|douyin|抖音|tiktok|iqiyi|爱奇艺|腾讯视频|优酷|netflix|twitch|斗鱼|虎牙|西瓜视频)", "娱乐", 62),
    (r"(steam|epic ?games|wegame|原神|genshin|崩坏|绝区零|minecraft|我的世界|league of legends|valorant|counter-strike|dota|永劫无间|黑神话)", "游戏", 62),
    (r"(github|stack ?overflow|leetcode|牛客|coursera|udemy|arxiv|readthedocs|developer\.mozilla|docs\.python|官方文档|知识库|维基百科|wikipedia)", "阅读", 55),
    (r"(mail|gmail|outlook|邮箱|foxmail|thunderbird)", "沟通", 52),
    (r"(微信|wechat|qq\.exe|钉钉|dingtalk|飞书|feishu|lark|slack|discord|telegram|teams)", "沟通", 50),
    (r"(\.pdf|\.docx?|\.pptx?|\.xlsx?|\.md\b|文档|论文|合同|简历)", "办公", 42),
    (r"(vscode|code\.exe|code - insiders|cursor\.exe|devenv\.exe|idea64\.exe|pycharm64\.exe|webstorm64\.exe|goland64\.exe|clion64\.exe|rider64\.exe|qoder)", "开发", 34),
    (r"(windowsterminal\.exe|wt\.exe|powershell\.exe|pwsh\.exe|cmd\.exe|git-bash\.exe|mintty\.exe|alacritty\.exe|wezterm\.exe)", "开发", 32),
    (r"(lockapp\.exe|logonui\.exe|shellexperiencehost\.exe|searchapp\.exe|searchhost\.exe|startmenuexperiencehost\.exe|textinputhost\.exe|inputmethod)", "系统", 31),
    (r"(wechat\.exe|weixin\.exe|qq\.exe|dingtalk\.exe|feishu\.exe|lark\.exe|telegram\.exe|discord\.exe|slack\.exe|teams\.exe)", "沟通", 26),
    (r"(wps\.exe|winword\.exe|excel\.exe|powerpnt\.exe|acrobat\.exe|acrord32\.exe|sumatrapdf\.exe|foxitreader\.exe|notepad\+\+\.exe|typora\.exe|obsidian\.exe|onenote\.exe|notion\.exe)", "办公", 24),
    (r"(mpc-hc|potplayer|vlc\.exe|spotify\.exe|cloudmusic\.exe|qqmusic\.exe|foobar2000|网易云音乐|qq音乐)", "娱乐", 22),
    (r"(chrome\.exe|msedge\.exe|firefox\.exe|brave\.exe|opera\.exe|360se\.exe|qqbrowser\.exe|safari\.exe)", "浏览", 10),
    (r"(explorer\.exe|taskmgr\.exe|systemsettings\.exe|control\.exe|diskmgr\.exe|everything\.exe|powertoys)", "系统", 12),
    (r"(photo|photos|mspaint|截图|snipaste)", "其他", 15),
]

CATEGORIES = ["开发", "阅读", "办公", "沟通", "浏览", "娱乐", "游戏", "系统", "其他"]

COLORS = {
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


class Rules:
    def __init__(self, db):
        self.db = db
        self._lock = threading.RLock()
        self._compiled = []
        self.reload()

    def reload(self):
        rows = self.db.q(
            "SELECT pattern, category, priority, enabled FROM rules ORDER BY priority DESC, id ASC"
        )
        compiled = []
        for row in rows:
            if not row["enabled"]:
                continue
            pattern = (row["pattern"] or "").strip()
            if not pattern:
                continue
            try:
                compiled.append((re.compile(pattern, re.I), row["category"], row["priority"]))
            except re.error:
                compiled.append((None, row["category"], row["priority"], pattern.lower()))
        with self._lock:
            self._compiled = compiled

    def categorize(self, app: str, title: str, extra: str = "") -> str:
        text = f"{app or ''} {title or ''} {extra or ''}".lower()
        with self._lock:
            rules = list(self._compiled)
        for rule in rules:
            if rule[0] is not None:
                if rule[0].search(text):
                    return rule[1]
            elif rule[3] in text:
                return rule[1]
        return "其他"