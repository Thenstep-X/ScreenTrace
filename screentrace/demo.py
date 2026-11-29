from __future__ import annotations

import logging
import random

from .util import day_start_ts, shift_day, today_str, normalize_app

log = logging.getLogger("demo")

PROJECTS = ["能力测试项目", "homefit", "timeline-web", "blog-src", "screen-ledger"]
DEV_FILES = ["data.py", "server.js", "App.tsx", "pipeline.py", "index.html", "api.go", "store.ts"]


def seed_if_needed(app) -> bool:
    db = app.db
    if db.meta_get("demo_seeded") == "1":
        return False
    if db.q1("SELECT 1 FROM sessions LIMIT 1"):
        db.meta_set("demo_seeded", "1")
        return False
    _seed(app)
    db.meta_set("demo_seeded", "1")
    return True


def _seed(app):
    rnd = random.Random(20261127)
    today = today_str()
    days = [shift_day(today, -i) for i in range(6, 0, -1)]
    total = 0
    for idx, day in enumerate(days):
        plan = _plan(rnd, idx, late=idx in (1, 3))
        base = day_start_ts(day)
        for start_min, dur_min, app_name, title in plan:
            start = base + start_min * 60 + rnd.randint(0, 90)
            end = start + dur_min * 60
            category = app.rules.categorize(app_name, title)
            app_name = normalize_app(app_name)
            app.db.ex(
                "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, closed, is_demo) "
                "VALUES (?,?,?,?,?,?,?,1,1)",
                (day, app_name, title, category, start, end, end - start),
            )
            total += 1

    # 今天：按真实作息铺到“现在之前一小时”，让首屏的河流有完整形状
    now_min = _now_minutes()
    if now_min >= 12 * 60:
        base = day_start_ts(today)
        cutoff = now_min - 60
        for start_min, dur_min, app_name, title in _plan(rnd, 2, late=False):
            if start_min + dur_min > cutoff:
                continue
            start = base + start_min * 60 + rnd.randint(0, 60)
            end = start + dur_min * 60
            category = app.rules.categorize(app_name, title)
            app_name = normalize_app(app_name)
            app.db.ex(
                "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, closed, is_demo) "
                "VALUES (?,?,?,?,?,?,?,1,1)",
                (today, app_name, title, category, start, end, end - start),
            )
            total += 1
    elif now_min >= 20:
        # 凌晨/上午首次启动：把两段演示压到当前时刻之前，避免首屏是空状态
        base = day_start_ts(today)
        limit = max(10, now_min - 5)
        dur_each = max(5, min(24, (limit - 3) // 2))
        for i, (_start, _dur, app_name, title) in enumerate(_plan(rnd, 2, late=False)[:2]):
            start_min = 1 + i * (dur_each + 2)
            if start_min + dur_each > limit:
                break
            start = base + start_min * 60
            end = start + dur_each * 60
            category = app.rules.categorize(app_name, title)
            app_name = normalize_app(app_name)
            app.db.ex(
                "INSERT INTO sessions(day, app, title, category, start_ts, end_ts, secs, closed, is_demo) "
                "VALUES (?,?,?,?,?,?,?,1,1)",
                (today, app_name, title, category, start, end, end - start),
            )
            total += 1

    log.info("已写入演示数据 %d 段（可用面板一键清除）", total)

    _seed_shots(app, rnd, days, today)
    try:
        import json as _json
        projects_by_day = {}
        for day in (today, days[-1], days[-3]):
            projects_by_day[day] = {
                "能力测试项目": rnd.randint(6800, 11000),
                "timeline-web": rnd.randint(2200, 4600),
                "homefit": rnd.randint(600, 1800),
            }
        app.db.ex(
            "INSERT INTO plugin_kv(plugin, key, value) VALUES ('git_context','projects',?) "
            "ON CONFLICT(plugin, key) DO UPDATE SET value = excluded.value",
            (_json.dumps(projects_by_day, ensure_ascii=False),),
        )
        app.db.meta_set("demo_plugin_kv", _json.dumps(["git_context:projects"], ensure_ascii=False))
    except Exception:
        log.exception("演示项目账本写入失败")

    for day in (days[-1], days[-3]):
        try:
            if not app.db.q1("SELECT 1 FROM digests WHERE day = ?", (day,)):
                app.digest.generate(day, trigger="demo", allow_llm=False, notify=False)
        except Exception:
            log.exception("生成演示复盘失败")


def _now_minutes():
    import time
    lt = time.localtime()
    return lt.tm_hour * 60 + lt.tm_min


def _plan(rnd, idx, late=False):
    plan = []
    t = 8 * 60 + rnd.randint(0, 50)

    def add(dur, app_name, title, gap=(60, 600)):
        nonlocal t
        plan.append((t, dur, app_name, title))
        t += dur + rnd.randint(*gap) / 60.0

    dev = lambda: (rnd.choice(DEV_FILES), rnd.choice(PROJECTS))
    add(rnd.randint(10, 25), "WeChat.exe", "微信", (20, 90))
    add(rnd.randint(45, 100), "Code.exe", f"{dev()[0]} - {dev()[1]} - Visual Studio Code", (30, 240))
    add(rnd.randint(2, 6), "chrome.exe", "GitHub - Pull requests", (20, 80))
    add(rnd.randint(15, 35), "WindowsTerminal.exe", f"PowerShell — {rnd.choice(PROJECTS)}", (30, 200))
    add(rnd.randint(10, 25), "chrome.exe", "Stack Overflow - Where Developers Learn", (20, 120))
    if rnd.random() < 0.7:
        add(rnd.randint(3, 8), "WeChat.exe", "微信", (20, 90))
    add(rnd.randint(25, 60), "chrome.exe", "GitHub - Pull requests", (60, 300))

    t = max(t, 12 * 60 + rnd.randint(0, 30))
    add(rnd.randint(20, 50), "chrome.exe", "哔哩哔哩 (゜-゜)つロ 干杯~-bilibili", (60, 240))
    if idx % 3 == 2:
        add(rnd.randint(25, 45), "Steam.exe", "Steam", (60, 200))
    add(rnd.randint(40, 90), "Code.exe", f"{dev()[0]} - {dev()[1]} - Visual Studio Code", (20, 150))
    add(rnd.randint(5, 12), "feishu.exe", "飞书", (20, 90))
    add(rnd.randint(25, 55), "chrome.exe", "Stack Overflow - Where Developers Learn", (40, 240))
    add(rnd.randint(15, 45), "WPS.exe",
        f"{rnd.choice(['课程论文', '周报', '需求文档'])}.pdf - WPS Office", (60, 300))
    if idx in (1, 4):
        add(rnd.randint(50, 100), "chrome.exe", "哔哩哔哩 (゜-゜)つロ 干杯~-bilibili", (30, 120))
        add(rnd.randint(30, 60), "Steam.exe", "Steam", (60, 240))
    if rnd.random() < 0.6:
        add(rnd.randint(15, 40), "chrome.exe", "腾讯文档 - 小组作业", (60, 300))

    t = max(t, 19 * 60 + rnd.randint(0, 45))
    if idx % 2 == 0:
        add(rnd.randint(30, 80), "Steam.exe", "Steam", (60, 300))
    add(rnd.randint(30, 90), "chrome.exe", "哔哩哔哩 (゜-゜)つロ 干杯~-bilibili", (60, 300))
    if late:
        start = 22 * 60 + rnd.randint(40, 45)
        dur = rnd.randint(55, 80)
        if t <= start and start + dur < 24 * 60:
            plan.append((start, dur, "Code.exe", f"{dev()[0]} - {dev()[1]} - Visual Studio Code"))
    return [p for p in plan if p[0] + p[1] < 24 * 60]


SHOT_SCENES = [
    {
        "app": "Code.exe",
        "title": "data.py - 能力测试项目 - Visual Studio Code",
        "lines": [
            "import sqlite3", "", "class Tracker:",
            "    def __init__(self, db):", "        self.db = db", "",
            "def focus_blocks(sessions, threshold=20):", "    blocks = []",
            "    for s in sessions:", "        ...", "", "print('sessions:', len(rows))",
        ],
    },
    {
        "app": "chrome.exe",
        "title": "GitHub - ScreenTrace: Pull requests",
        "lines": [
            "Pull requests   ·   3 Open", "", "feat: detect deep focus blocks",
            "fix: split sessions at midnight", "docs: plugin api reference",
            "chore: bump version to 1.0.0", "", "Review changes", "+128  −12",
        ],
    },
    {
        "app": "chrome.exe",
        "title": "哔哩哔哩 (゜-゜)つロ 干杯~-bilibili",
        "lines": [
            "【硬核】一小时读懂系统设计", "1.2 万播放 · 弹幕 356", "",
            "关注 · 稍后再看", "相关推荐", "后半段讲得很清楚",
        ],
    },
    {
        "app": "WeChat.exe",
        "title": "微信",
        "lines": [
            "项目群 (8)", "", "小林：明天上午对一下接口？", "我：好，10 点。",
            "文件：需求说明 v3.pdf", "",
        ],
    },
    {
        "app": "WPS.exe",
        "title": "课程论文.pdf - WPS Office",
        "lines": [
            "第 3 章 实验与分析", "3.1 数据集",
            "本文使用 35 天的本地记录……", "3.2 指标设计",
            "健康分由五个维度构成", "",
        ],
    },
    {
        "app": "WindowsTerminal.exe",
        "title": "PowerShell — 能力测试项目",
        "lines": [
            "> python run.py --status", "running: true", "port: 8787", "",
            "> python run.py --digest", "collecting…", "done",
        ],
    },
    {
        "app": "chrome.exe",
        "title": "Stack Overflow - Where Developers Learn",
        "lines": [
            "How to detect the foreground window on Windows?", "",
            "Asked 2 years ago · 12 answers",
            "Use GetForegroundWindow and GetWindowThreadProcessId",
            "Then resolve the executable name.", "", "Accept solution",
        ],
    },
    {
        "app": "Steam.exe",
        "title": "Steam",
        "lines": [
            "库", "最近游玩", "Baldur's Gate 3   12.4 小时",
            "Hades II   3.1 小时", "",
        ],
    },
]


def _seed_shots(app, rnd, days, today):
    try:
        import json
        import time
        from pathlib import Path

        from PIL import Image, ImageDraw, ImageFont

        from . import ocr
        from .categorize import COLORS
        from .util import day_start_ts
    except Exception:
        log.exception("演示截图依赖缺失")
        return
    try:
        font_title = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 24)
        font_body = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 19)
        font_mono = ImageFont.truetype(r"C:\Windows\Fonts\consola.ttf", 18)
        font_small = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 15)
    except Exception:
        log.warning("演示截图字体加载失败，跳过")
        return

    root = Path(app.cfg.shots_dir)
    slots = [9 * 60 + 20, 11 * 60 + 15, 14 * 60 + 20, 16 * 60 + 50, 19 * 60 + 40]
    now_min = _now_minutes()
    count = 0
    for day in days + [today]:
        base = day_start_ts(day)
        day_dir = root / day
        day_dir.mkdir(parents=True, exist_ok=True)
        picks = rnd.sample(SHOT_SCENES, 5)
        day_slots = slots
        if day == today and now_min < 12 * 60:
            if now_min < 20:
                continue
            day_slots = [max(3, now_min - 45), max(6, now_min - 30), max(9, now_min - 15)]
        for spec, slot in zip(picks, day_slots):
            ts = base + (slot + rnd.randint(-15, 15)) * 60
            if day == today and ts > time.time() - 900:
                continue
            app_name = spec["app"]
            title = spec["title"]
            lines = spec["lines"]
            text = title + "\n" + "\n".join(lines)
            category = app.rules.categorize(app_name, title, extra=text[:600])
            app_name = normalize_app(app_name)
            accent = COLORS.get(category, "#6EA8FE")

            img = Image.new("RGB", (1280, 800), "#0a0e17")
            draw = ImageDraw.Draw(img)
            draw.rectangle((0, 0, 1280, 58), fill="#111827")
            draw.text((26, 16), title, font=font_title, fill="#e9eef8")
            draw.rectangle((0, 58, 240, 800), fill="#0d1320")
            for j in range(8):
                draw.rounded_rectangle((18, 90 + j * 40, 200 - rnd.randint(0, 30), 118 + j * 40),
                                       radius=6, fill="#16203a")
            draw.rectangle((240, 58, 1280, 800), fill="#0b1020")
            y = 104
            for k, line in enumerate(lines):
                color = accent if k % 5 == 0 else ("#5EE0C0" if k % 7 == 0 else "#c6d0e2")
                font = font_mono if (k % 2 and line.isascii()) else font_body
                draw.text((280, y), line[:100], font=font, fill=color)
                y += 34
            draw.rounded_rectangle((1000, 690, 1240, 762), radius=10, fill="#101a2c")
            draw.text((1020, 705), "时迹 · 演示截图", font=font_body, fill="#8e9ab1")
            draw.text((1020, 736), "本地生成，无真实内容", font=font_small, fill="#5e6a80")

            stamp = time.strftime("%H%M%S", time.localtime(ts))
            name = f"demo_{stamp}_{rnd.randint(100, 999)}.jpg"
            path = day_dir / name
            thumb_path = day_dir / f"t_{name}"
            img.save(path, "JPEG", quality=78, optimize=True)
            thumb = img.copy()
            thumb.thumbnail((420, 420), Image.LANCZOS)
            thumb.save(thumb_path, "JPEG", quality=60, optimize=True)

            keywords = ocr.keywords_for(title, text, 10)
            app.db.ex(
                "INSERT INTO shots(ts, day, app, title, category, path, thumb, ocr_text, keywords, w, h, is_demo) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                (ts, day, app_name, title, category, str(path), str(thumb_path),
                 text, json.dumps(keywords, ensure_ascii=False), 1280, 800),
            )
            count += 1
    log.info("已生成演示截图 %d 张（本地绘制，非真实屏幕）", count)