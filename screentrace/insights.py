from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from collections import Counter

from .util import fmt_hm, fmt_secs, fmt_short, today_str

log = logging.getLogger("insights")


def _top_text(stats, limit=3):
    apps = stats.get("apps") or []
    parts = [f"{a['label']} {fmt_short(a['secs'])}" for a in apps[:limit]]
    return "、".join(parts) if parts else "没有记录到具体的应用"


def one_liner(stats: dict) -> str:
    is_today = stats.get("date") == today_str()
    lead = "今天" if is_today else "那天"
    if not stats.get("has_data"):
        return f"{lead}还没有留下痕迹。等屏幕亮起来，我会替你记住它。"
    parts = []
    top_app = stats.get("apps") or []
    if top_app:
        parts.append(f"{lead}你把{fmt_secs(top_app[0]['secs'])}留给了「{top_app[0]['label']}」")
    longest = stats.get("longest_block_min") or 0
    if longest >= 20:
        parts.append(f"最长一口气专注了 {int(round(longest))} 分钟")
    switches = stats.get("switches") or 0
    if switches:
        parts.append(f"在应用之间切换了 {switches} 次")
    sentence = "，".join(parts) + "。" if parts else ""
    late = stats.get("late_minutes") or 0
    enough = (stats.get("active_sec") or 0) >= 3600
    if enough and late >= 10 and stats.get("late_start_ts"):
        sentence += f"夜里 {fmt_hm(stats['late_start_ts'])} 之后，屏幕还亮着。"
    score = (stats.get("score") or {}).get("total") or 0
    if enough and score >= 85:
        sentence += "这一天，很稳。" if is_today else "那一天，很稳。"
    elif enough and score and score < 55 and late < 10:
        sentence += "明天，试着让节奏慢一点。" if is_today else "之后，试着让节奏慢一点。"
    return sentence or f"{lead}还没有留下痕迹。"


def build_summary(stats: dict) -> str:
    is_today = stats.get("date") == today_str()
    if not stats.get("has_data"):
        lead = "今天" if is_today else "这一天"
        return f"{lead}还没有足够的数据。等时迹记录满几分钟，这里会生成一份只属于你的复盘。"
    active = stats["active_sec"]
    score = stats.get("score") or {}
    grade = stats.get("grade") or ""
    prev = stats.get("prev") or {}
    lines = []

    delta_txt = ""
    if prev.get("has_data") and prev.get("delta_pct") is not None:
        d = prev["delta_pct"]
        if abs(d) >= 5:
            delta_txt = f"，{'比昨天多了 ' if d > 0 else '比昨天少了 '}{abs(d):.0f}%"
    prefix = f"今天是 {stats['date']}" if is_today else f"{stats['date']} 这一天"
    lines.append(
        f"{prefix}，屏幕总共亮着 {fmt_secs(active)}{delta_txt}。"
        f"健康分 {int(round(score.get('total', 0) or 0))}（{grade}），其中专注块贡献了 {fmt_short(stats.get('deep_minutes', 0) * 60)}。"
    )

    apps = stats.get("apps") or []
    if apps:
        cat_line = "、".join(
            f"「{c['category']}」{fmt_short(c['secs'])}" for c in (stats.get("cats") or [])[:3]
        )
        lines.append(f"你主要待在 {_top_text(stats)}；从分类上看，{cat_line}。")

    rhythm = []
    rhythm.append(f"共 {stats.get('session_count', 0)} 段使用记录，平均每段 {stats.get('avg_session_min', 0):.1f} 分钟")
    if stats.get("longest_block_min"):
        rhythm.append(f"最长的一次专注是 {int(stats['longest_block_min'])} 分钟")
    if stats.get("switches"):
        per_switch = (stats.get("switch_tax_min", 0) / stats["switches"]) if stats.get("switch_tax_min") else 2
        rhythm.append(
            f"应用切换 {stats['switches']} 次（约每小时 {stats.get('switches_per_hour', 0):.1f} 次），"
            f"按每次 {per_switch:.0f} 分钟估算，切换税大约 {fmt_secs(stats.get('switch_tax_min', 0) * 60)}"
        )
    lines.append("；".join(rhythm) + "。")

    extra = []
    if stats.get("late_minutes", 0) >= 5:
        extra.append(f"深夜（23 点后与 6 点前）累计 {fmt_secs(stats['late_minutes'] * 60)}")
    over = [b for b in (stats.get("budgets") or []) if b["over"]]
    if over:
        extra.append("、".join(f"{b['category']}超预算 {int(b['used_min'] - b['budget_min'])} 分钟" for b in over))
    shots = stats.get("shots") or {}
    if shots.get("count"):
        kw = "、".join((shots.get("keywords") or [])[:6])
        line = f"截图 {shots['count']} 张"
        if kw:
            line += f"，屏幕里出现较多的词是：{kw}"
        extra.append(line)
    if extra:
        lines.append("；".join(extra) + "。")

    if stats.get("demo"):
        lines.append("（本次复盘基于演示数据，清除演示数据后会以你的真实记录为准。）")
    return "\n\n".join(lines)


def build_suggestions(stats: dict) -> list[dict]:
    if not stats.get("has_data"):
        return [
            {"tag": "开始", "text": "让时迹在后台待一天，今晚我会给你一份具体的复盘。"},
            {"tag": "试试", "text": "给“娱乐”设一个预算，超出时我会轻声提醒你。"},
            {"tag": "试试", "text": "打开一次截图分析（设置里可以随时暂停），我能更懂你在忙什么。"},
        ]
    score = int(round((stats.get("score") or {}).get("total") or 0))
    active_min = stats.get("active_sec", 0) / 60
    late = stats.get("late_minutes") or 0
    longest = stats.get("longest_block_min") or 0
    deep = stats.get("deep_minutes") or 0
    sph = stats.get("switches_per_hour") or 0
    avg_session = stats.get("avg_session_min") or 0
    budgets = stats.get("budgets") or []
    over = [b for b in budgets if b["over"]]
    cats = {c["category"]: c["secs"] for c in (stats.get("cats") or [])}
    leisure = (cats.get("娱乐", 0) + cats.get("游戏", 0)) / 60
    shots = stats.get("shots") or {}

    candidates = []
    if late >= 20:
        candidates.append((100, "睡眠", f"今天有 {int(late)} 分钟留在了 23 点之后。明晚试着 23:00 前把屏幕交还给睡眠，深夜的产出通常最贵。"))
    elif stats.get("late_start_ts") and late > 0:
        candidates.append((55, "睡眠", f"深夜使用不算多（{int(late)} 分钟），保持这个收尾节奏。"))

    if longest >= 100:
        candidates.append((90, "节奏", f"你有一段 {int(longest)} 分钟的连续工作，中间几乎没有停顿。明天把它切成两段，中间起身 10 分钟——后半段往往更值钱。"))
    if over:
        names = "、".join(f"{b['category']}（超出 {int(b['used_min'] - b['budget_min'])} 分钟）" for b in over[:2])
        candidates.append((85, "平衡", f"{names}越过了今天给自己划的线。明天给这段时间设一个明确的截止点，而不是靠临场意志力。"))
    if sph >= 12 and active_min >= 90:
        tax = stats.get("switch_tax_min") or 0
        candidates.append((80, "专注", f"平均每小时切换 {sph:.0f} 次，切换税约 {fmt_secs(tax * 60)}。明天上午先关掉消息通知，做一个 45 分钟不被打断的块。"))
    if deep < 60 and active_min >= 180:
        candidates.append((75, "专注", f"今天的深度块只有 {fmt_short(deep * 60)}。把明天第一件事改成 25 分钟的单任务，先让第一个块立起来。"))
    if avg_session < 3 and active_min >= 120:
        candidates.append((65, "碎片", f"平均每段只有 {avg_session:.1f} 分钟，注意力被切得很碎。试试把常用工具收进一个窗口，减少桌面上的来回。"))
    if leisure == 0 and active_min >= 300:
        candidates.append((60, "平衡", "今天几乎全是工作/学习，没有留娱乐时间。适度休息不是浪费，是让明天可持续的一部分。"))
    if shots.get("count") and late >= 20:
        night_kw = "、".join((shots.get("keywords") or [])[:3])
        if night_kw:
            candidates.append((58, "观察", f"深夜的屏幕里出现过：{night_kw}。如果它们在挤占睡眠，考虑把它们挪到白天。"))
    if score >= 85:
        candidates.append((50, "保持", "今天节奏、专注和收尾都在线。明天不需要加码，保持同样的作息就是最好的策略。"))
    elif 70 <= score < 85:
        candidates.append((45, "保持", f"健康分 {score}，整体不错。把 22:30 的收尾守住，比再多坐一小时更划算。"))
    top_app = (stats.get("apps") or [{}])[0] if stats.get("apps") else {}
    if top_app.get("secs", 0) >= 2 * 3600:
        candidates.append((52, "专注", f"{top_app['label']}今天占了 {fmt_secs(top_app['secs'])}。明天给它划一个 25 分钟的消息/查资料窗口，其余时间先关掉。"))
    work_share = sum(v for k, v in cats.items() if k in ("开发", "阅读", "办公")) / max(stats.get("active_sec", 1), 1)
    leisure_share = (cats.get("娱乐", 0) + cats.get("游戏", 0)) / max(stats.get("active_sec", 1), 1)
    if work_share >= 0.55 and leisure_share < 0.12 and active_min >= 240:
        candidates.append((57, "平衡", f"今天 {work_share:.0%} 的屏幕时间都在工作/学习，几乎没有留白。明天给自己 30 分钟无屏幕的散步。"))
    if active_min < 300:
        candidates.append((40, "鼓励", f"今天屏幕只亮了 {fmt_short(stats.get('active_sec', 0))}，把时间留给了屏幕之外——这同样值得记录。"))

    candidates.sort(key=lambda x: x[0], reverse=True)
    picked = []
    used_tags = set()
    for _, tag, text in candidates:
        if len(picked) >= 3:
            break
        if tag in used_tags:
            continue
        picked.append({"tag": tag, "text": text})
        used_tags.add(tag)

    fallbacks = [
        ("节奏", "把明天最重要的一件事放到第一个 45 分钟，先让它发生。"),
        ("平衡", "给娱乐设一个明确的截止时间，而不是靠临场意志力。"),
        ("观察", "留意下午的精力低谷，把机械性任务安排在那段时间。"),
        ("尝试", "明天试一次 25 分钟的单任务冲刺，看看那段的效率。"),
    ]
    for tag, text in fallbacks:
        if len(picked) >= 3:
            break
        if tag in used_tags:
            continue
        picked.append({"tag": tag, "text": text})
        used_tags.add(tag)
    while len(picked) < 3:
        picked.append({"tag": "观察", "text": "多记录几天，我能把节律和建议画得更准。"})
    return picked[:3]


def llm_refine(cfg, stats: dict, summary: str, suggestions: list[dict]) -> dict | None:
    if not (cfg.get("llm_enabled") and cfg.get("llm_base_url") and cfg.get("llm_api_key") and cfg.get("llm_model")):
        return None
    base = str(cfg.get("llm_base_url")).rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme != "https" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        log.warning("拒绝非 HTTPS 的 LLM 地址：%s", base)
        return None
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"

    data = {
        "date": stats.get("date"),
        "active_minutes": round(stats.get("active_sec", 0) / 60),
        "score": (stats.get("score") or {}).get("total"),
        "categories_minutes": {c["category"]: round(c["secs"] / 60) for c in (stats.get("cats") or [])},
        "top_apps": [{"name": a["label"], "minutes": round(a["secs"] / 60)} for a in (stats.get("apps") or [])[:5]],
        "deep_minutes": round(stats.get("deep_minutes", 0)),
        "longest_focus_minutes": round(stats.get("longest_block_min", 0)),
        "switches": stats.get("switches"),
        "late_minutes": round(stats.get("late_minutes", 0)),
        "avg_session_minutes": stats.get("avg_session_min"),
    }
    if cfg.get("llm_share_keywords"):
        data["screenshot_keywords"] = (stats.get("shots") or {}).get("keywords", [])[:8]
    prompt = (
        "下面是一天屏幕使用数据的摘要，以及本地规则引擎写的草稿。请用克制、具体、不说教的中文改写。\n"
        "要求：1) one_liner 一句话，不超过 60 字，有画面感；2) summary 不超过 260 字，保留具体数字，"
        "不要编造数据里没有的信息；3) suggestions 给出 3 条，每条一句，可执行、贴近数据；"
        "4) 只输出 JSON，格式：{\"one_liner\":\"...\",\"summary\":\"...\",\"suggestions\":[{\"tag\":\"睡眠\",\"text\":\"...\"}]}。\n"
        f"数据：{json.dumps(data, ensure_ascii=False)}\n草稿：{summary}\n本地方案：{json.dumps(suggestions, ensure_ascii=False)}"
    )
    payload = {
        "model": cfg.get("llm_model"),
        "messages": [
            {"role": "system", "content": "你是一位温和、诚实、具体的时间教练，擅长用少量文字帮助人看清自己的一天。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.6,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.get('llm_api_key')}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        content = body["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.startswith("json"):
                content = content[4:]
        parsed = json.loads(content)
        if not (parsed.get("one_liner") and parsed.get("summary") and parsed.get("suggestions")):
            return None
        parsed["suggestions"] = [
            {"tag": s.get("tag", "建议"), "text": s.get("text", "")}
            for s in parsed["suggestions"][:3]
        ]
        log.info("LLM 复盘生成成功")
        return parsed
    except Exception as exc:
        log.warning("LLM 复盘失败：%r", exc)
        return None


def keywords_summary(stats: dict) -> str:
    shots = stats.get("shots") or {}
    words = shots.get("keywords") or []
    return "、".join(words[:6])