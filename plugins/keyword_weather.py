"""关键词天气：把截图关键词的密度和变化，借天气的比喻呈现出来。"""

import json
import re
import time
from collections import Counter

PLUGIN = {
    "id": "keyword_weather",
    "name": "关键词天气",
    "version": "1.0",
    "author": "时迹内置",
    "description": "只读本地截图关键词，展示今天最常出现的词、升温词与退潮词，并用天气做隐喻；不读取 OCR 全文。",
}

DAYS = 7
TOP_N = 6


def _shift(day, n):
    import datetime
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _short(text, limit=12):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _parse_keywords(raw):
    if raw is None or raw == "":
        return []
    value = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except Exception:
            value = raw
    if isinstance(value, str):
        value = re.split(r"[,，、;；\s]+", value)
    if not isinstance(value, (list, tuple, set)):
        return []
    out = []
    for item in value:
        word = str(item or "").strip()
        if len(word) < 2 or word.isdigit() or word.startswith("_"):
            continue
        if word not in out:
            out.append(word)
    return out


def _rows(ctx, end_day, days=DAYS):
    start = _shift(end_day, -(days - 1))
    rows = ctx.db.q(
        "SELECT day, keywords FROM shots WHERE day >= ? AND day <= ? ORDER BY ts ASC",
        (start, end_day),
    )
    return [dict(r) for r in rows]


def _by_day(rows):
    data = {}
    for row in rows:
        day = str(row.get("day") or "")
        if not day:
            continue
        bucket = data.setdefault(day, Counter())
        for word in _parse_keywords(row.get("keywords")):
            bucket[word] += 1
    return data


def _weather(today):
    if not today:
        return "静音"
    total = sum(today.values())
    unique = len(today)
    top = max(today.values()) if today else 0
    if top >= 5 and top / max(1, total) >= 0.38:
        return "晴"
    if unique >= 12:
        return "多云"
    return "薄云"


def _trend(today, history):
    baseline = Counter()
    for words in history.values():
        baseline.update(words)
    rising = []
    for word, count in today.most_common():
        old = baseline.get(word, 0)
        avg = old / max(1, len(history))
        if word not in baseline and count >= 2:
            rising.append((word, "新出现"))
        elif old and count >= max(2, avg * 1.8):
            rising.append((word, "升温"))
    fading = []
    for word, count in baseline.most_common():
        if word not in today and count >= 3:
            fading.append((word, count))
    return rising[:3], fading[:3]


def _series(by_day, end_day, days=DAYS):
    out = []
    for i in range(days - 1, -1, -1):
        day = _shift(end_day, -i)
        words = by_day.get(day) or Counter()
        out.append({"day": day, "count": sum(words.values()), "unique": len(words)})
    return out


def _summary(ctx, day):
    rows = _rows(ctx, day)
    by_day = _by_day(rows)
    today = by_day.get(day, Counter())
    history = {d: c for d, c in by_day.items() if d != day}
    rising, fading = _trend(today, history)
    return {
        "day": day,
        "today": today,
        "history": history,
        "weather": _weather(today),
        "rising": rising,
        "fading": fading,
        "series": _series(by_day, day),
        "shot_days": len(by_day),
        "total_words": sum(sum(c.values()) for c in by_day.values()),
    }


def _chips(counter, limit=TOP_N):
    return "".join(
        f"<span style='display:inline-block;margin:4px 6px 0 0;padding:4px 9px;border-radius:999px;"
        f"background:rgba(110,168,254,.1);color:#cfe2ff;font-size:10.5px'>"
        f"{_esc(_short(word, 10))} <b style='color:#8b96ad;font-weight:500'>{count}</b></span>"
        for word, count in counter.most_common(limit)
    )


def widget(ctx):
    day = time.strftime("%Y-%m-%d")
    data = _summary(ctx, day)
    if not data["today"]:
        hint = "还没有今天的关键词。"
        if not data["total_words"]:
            hint = "近 7 天还没有截图关键词；截图或 OCR 关闭时，这里会保持安静。"
        return {
            "title": "关键词天气",
            "html": (f"<div style='color:#8b96ad;font-size:12px;line-height:1.9'>{hint}<br>"
                     "关键词只来自本地 OCR，不会上传，也不会在这里显示 OCR 全文。</div>"),
        }
    top_words = data["today"].most_common()
    series = data["series"]
    max_count = max((item["count"] for item in series), default=0) or 1
    bars = []
    for item in series:
        height = 6 + int(item["count"] / max_count * 24)
        color = "#6EA8FE" if item["day"] == day else "#324463"
        bars.append(
            f"<div title='{item['day']} · {item['count']} 个关键词' "
            f"style='flex:1;display:flex;align-items:flex-end;justify-content:center;height:34px'>"
            f"<div style='width:60%;height:{height}px;border-radius:4px;background:{color}'></div></div>"
        )
    rising = "；".join(f"{_esc(w)} {tag}" for w, tag in data["rising"]) or "暂时没有明显升温的词"
    fading = "、".join(_esc(w) for w, _ in data["fading"]) or "暂时没有退潮的词"
    trend_color = "#5EE0C0" if data["rising"] else "#8b96ad"
    return {
        "title": "关键词天气",
        "html": (
            "<div style='display:flex;align-items:flex-end;justify-content:space-between;gap:12px'>"
            "<div>"
            f"<div style='font-size:10px;letter-spacing:2px;color:#8b96ad'>今天的关键词天气</div>"
            f"<div style='font-size:27px;color:#e8edf7;line-height:1.4'>{data['weather']}</div>"
            f"<div style='font-size:10.5px;color:#8b96ad'>最常出现：{_esc(top_words[0][0])} · "
            f"{data['today'].most_common(1)[0][1]} 次</div>"
            "</div>"
            f"<div style='display:flex;gap:2px;align-items:flex-end;min-width:120px'>{''.join(bars)}</div>"
            "</div>"
            f"<div style='margin-top:9px'>{_chips(data['today'])}</div>"
            "<div style='margin-top:10px;padding-top:9px;border-top:1px solid rgba(255,255,255,.06);"
            f"font-size:10.5px;color:{trend_color};line-height:1.8'>升温：{rising}</div>"
            f"<div style='font-size:10.5px;color:#8b96ad;line-height:1.8'>退潮：{fading}</div>"
            "<div style='color:#6f7b91;font-size:10px;margin-top:6px;line-height:1.7'>"
            "只读本地截图关键词，不显示 OCR 全文，也不新增采集。天气只是密度隐喻，不是情绪判断。</div>"
        ),
    }


def commands(ctx):
    return [
        {"id": "report", "label": "近 7 天关键词"},
        {"id": "explain", "label": "数据来源"},
    ]


def run_command(ctx, cmd):
    if cmd == "report":
        today = time.strftime("%Y-%m-%d")
        data = _summary(ctx, today)
        if not data["total_words"]:
            return {"ok": True, "message": "近 7 天还没有可用的截图关键词。"}
        overall = Counter()
        for words in list(data["history"].values()) + [data["today"]]:
            overall.update(words)
        tops = "、".join(f"{w} {c} 次" for w, c in overall.most_common(8))
        return {"ok": True, "message": (
            f"近 7 天共 {data['total_words']} 个关键词，覆盖 {data['shot_days']} 天。"
            f"高频词：{tops}。今天的词天气是「{data['weather']}」。"
        )}
    if cmd == "explain":
        return {"ok": True, "message": (
            "数据来自本地截图表的 keywords 字段：Windows OCR 识别文字后由 jieba 提取关键词，"
            "插件只读关键词，不读 OCR 全文、不读截图文件、不上传。"
            "同一天同一个词出现多次会累计；没有截图或关闭 OCR 时，这里会没有数据。"
        )}
    return {"ok": False, "message": "未知命令"}


def on_digest(ctx, stats):
    day = stats.get("date") or time.strftime("%Y-%m-%d")
    data = _summary(ctx, day)
    if not data["today"]:
        return None
    words = "、".join(f"「{w}」" for w, _ in data["today"].most_common(3))
    extra = ""
    if data["rising"]:
        extra = "；升温词：" + "、".join(f"「{w}」" for w, _ in data["rising"][:2])
    return f"关键词天气：这一天的高频词是 {words}{extra}。只使用本地截图关键词，没有读取 OCR 全文。"
