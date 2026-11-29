"""专注银行：把真正沉下去的专注存进一个本地小银行。

余额只认连续、足够长的专注块；存单只是承诺，不会预支。
只读本机会话表，不读截图、OCR 或窗口标题。
"""
from __future__ import annotations

import datetime
import html
import time

PLUGIN = {
    "id": "focus_bank",
    "name": "专注银行",
    "version": "1.0",
    "author": "时迹",
    "description": "把每天真正沉下去的专注存进银行：14 天余额、连存天数，以及一张可兑现的今日存单。只读会话表。",
}

FOCUS = {"开发", "阅读", "办公"}
LOOKBACK = 14
MIN_ACTIVE_SEC = 300
DEFAULT_TARGET = 45


def _esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def _shift(day: str, n: int) -> str:
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _threshold(ctx) -> int:
    try:
        value = float(ctx.setting("deep_block_minutes", 20) or 20)
        return max(5, int(value))
    except Exception:
        return 20


def _fmt(minutes: float) -> str:
    minutes = max(0, int(round(minutes or 0)))
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} 小时 {m} 分"
    if h:
        return f"{h} 小时"
    return f"{m} 分钟"


def _fmt_short(minutes: float) -> str:
    minutes = max(0, int(round(minutes or 0)))
    h, m = divmod(minutes, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m"


def _rows(ctx, day: str) -> list[dict]:
    rows = ctx.db.q(
        "SELECT app, category, start_ts, end_ts, closed FROM sessions "
        "WHERE day = ? ORDER BY start_ts ASC",
        (day,),
    )
    now = time.time()
    out = []
    for row in rows:
        try:
            start = float(row["start_ts"] or 0)
            end = float(row["end_ts"] or 0)
        except Exception:
            continue
        if not row["closed"]:
            end = max(end, now)
        if end <= start:
            continue
        out.append({"app": row["app"], "category": row["category"] or "其他",
                    "start": start, "end": end, "secs": end - start})
    return out


def _blocks(rows: list[dict], threshold_min: int) -> list[dict]:
    blocks = []
    cur = None

    def close():
        nonlocal cur
        if cur is None:
            return
        minutes = (cur["end"] - cur["start"]) / 60
        if minutes >= threshold_min:
            blocks.append({"start": cur["start"], "end": cur["end"], "minutes": minutes})
        cur = None

    for row in rows:
        if row["secs"] < 2:
            continue
        is_focus = row["category"] in FOCUS
        if cur is not None:
            gap = row["start"] - cur["end"]
            if gap > 300:
                close()
            elif not is_focus and row["secs"] >= 60:
                close()
        if is_focus:
            if cur is None:
                cur = {"start": row["start"], "end": row["end"]}
            else:
                cur["end"] = max(cur["end"], row["end"])
    close()
    return blocks


def _day_data(ctx, day: str) -> dict:
    rows = _rows(ctx, day)
    blocks = _blocks(rows, _threshold(ctx))
    active = sum(row["secs"] for row in rows) / 60
    deep = sum(block["minutes"] for block in blocks)
    return {
        "day": day,
        "active": active,
        "deep": deep,
        "blocks": blocks,
        "has_data": active * 60 >= MIN_ACTIVE_SEC,
    }


def _history(ctx, days: int = LOOKBACK) -> list[dict]:
    today = _today()
    return [_day_data(ctx, _shift(today, -offset)) for offset in range(days - 1, -1, -1)]


def _streak(history: list[dict]) -> tuple[int, bool]:
    """返回（连存天数，今天是否已存）。今天还没存时，从昨天开始数。"""
    if not history:
        return 0, False
    today_deposit = history[-1]["deep"] > 0
    index = len(history) - 1 if today_deposit else len(history) - 2
    count = 0
    while index >= 0 and history[index]["deep"] > 0:
        count += 1
        index -= 1
    return count, today_deposit


def _suggest(history: list[dict]) -> int:
    prior = [item["deep"] for item in history[:-1] if item["has_data"]]
    if not prior:
        return DEFAULT_TARGET
    avg = sum(prior) / len(prior)
    if avg <= 0:
        return DEFAULT_TARGET
    return max(25, min(90, int(round(avg * 1.1 / 5) * 5)))


def _goal(ctx, history: list[dict]) -> dict:
    today = _today()
    saved = ctx.kv_get("goal") or {}
    if isinstance(saved, dict) and saved.get("date") == today:
        try:
            return {"date": today, "min": max(5, int(saved.get("min") or 0)), "saved": True}
        except Exception:
            pass
    return {"date": today, "min": _suggest(history), "saved": False}


def _summary(ctx) -> dict:
    history = _history(ctx)
    today = history[-1]
    goal = _goal(ctx, history)
    streak, today_deposit = _streak(history)
    active_days = [item for item in history if item["has_data"]]
    avg = sum(item["deep"] for item in active_days) / len(active_days) if active_days else 0
    return {
        "history": history,
        "today": today,
        "goal": goal,
        "streak": streak,
        "today_deposit": today_deposit,
        "balance": sum(item["deep"] for item in history),
        "avg": avg,
        "best": max(history, key=lambda item: item["deep"]),
        "threshold": _threshold(ctx),
    }


def _spark(history: list[dict], threshold: int) -> str:
    peak = max([item["deep"] for item in history] + [threshold]) or 1
    bars = []
    for item in history:
        pct = max(3, int(item["deep"] / peak * 100))
        active = item["deep"] > 0
        color = "#F5C97A" if active else "rgba(255,255,255,.08)"
        tip = f"{item['day']} · {_fmt(item['deep'])}"
        bars.append(
            f"<span class='fb-col' style='height:{pct}%;background:{color}' title='{_esc(tip)}'></span>"
        )
    return "".join(bars)


def _bank_html(ctx) -> str:
    data = _summary(ctx)
    today = data["today"]
    goal = data["goal"]
    goal_min = goal["min"]
    reached = today["deep"] >= goal_min
    remaining = max(0, goal_min - today["deep"])
    status = "已兑现" if reached else (f"还差 {_fmt(remaining)}" if today["deep"] > 0 else "待存入")
    if data["streak"] and not data["today_deposit"]:
        streak_text = f"连存 {data['streak']} 天"
        streak_note = "今天还没存"
    elif data["streak"]:
        streak_text = f"连存 {data['streak']} 天"
        streak_note = "今天已存"
    else:
        streak_text = "还没连存"
        streak_note = "从今天开始"
    progress = min(100, int(today["deep"] / max(goal_min, 1) * 100))
    goal_label = "今日存单" if goal["saved"] else "建议存单"
    saved_note = "已开单" if goal["saved"] else "点右侧开单"
    return f"""
<style>
.fb-card{{font-family:var(--sans, "Segoe UI", "Microsoft YaHei", sans-serif);}}
.fb-sheet{{position:relative;overflow:hidden;border-radius:14px;padding:16px 16px 13px;
  background:
    radial-gradient(120% 150% at 100% 0%, rgba(245,201,122,.17), transparent 58%),
    radial-gradient(100% 150% at 0% 100%, rgba(94,224,192,.12), transparent 55%),
    #0d1320;border:1px solid rgba(245,201,122,.18);}}
.fb-head{{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}}
.fb-kicker{{font-size:9.5px;letter-spacing:2.2px;color:#93866d;text-transform:uppercase}}
.fb-title{{margin-top:3px;font-family:var(--serif, Georgia), "Noto Serif SC", serif;
  font-size:18px;color:#f4ead8;letter-spacing:.5px}}
.fb-mark{{color:#F5C97A;font-size:10px;border:1px solid rgba(245,201,122,.35);
  border-radius:999px;padding:3px 8px;letter-spacing:1px;white-space:nowrap}}
.fb-balance{{margin-top:12px;display:flex;align-items:baseline;gap:7px;color:#f4ead8}}
.fb-balance b{{font-family:var(--serif, Georgia), "Noto Serif SC", serif;font-size:28px;font-weight:600;white-space:nowrap}}
.fb-balance span{{font-size:10.5px;color:#9d927f}}
.fb-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:7px;margin-top:12px}}
.fb-cell{{padding:8px 9px;border-radius:9px;background:rgba(255,255,255,.035);
  border:1px solid rgba(255,255,255,.055)}}
.fb-cell small{{display:block;font-size:9.5px;color:#8d8373;letter-spacing:.6px}}
.fb-cell b{{display:block;font-size:13px;color:#e9e0d0;margin-top:4px;font-weight:600}}
.fb-cell b em{{font-style:normal;font-size:9.5px;color:#9d927f;font-weight:400}}
.fb-goal{{margin-top:12px;padding:10px 11px;border-radius:10px;
  background:rgba(245,201,122,.065);border:1px solid rgba(245,201,122,.14)}}
.fb-goal-row{{display:flex;justify-content:space-between;gap:10px;font-size:10.5px;color:#b8ab95}}
.fb-goal-row b{{color:#f4ead8;font-weight:600}}
.fb-track{{height:6px;border-radius:6px;background:rgba(255,255,255,.07);overflow:hidden;margin-top:8px}}
.fb-fill{{height:6px;border-radius:6px;background:linear-gradient(90deg,#F5C97A,#5EE0C0)}}
.fb-spark{{display:flex;align-items:flex-end;gap:3px;height:34px;margin-top:12px}}
.fb-col{{flex:1;min-width:3px;border-radius:2px 2px 0 0;opacity:.9}}
.fb-actions{{display:flex;gap:7px;margin-top:12px}}
.fb-btn{{padding:6px 11px;border-radius:8px;border:1px solid rgba(245,201,122,.32);
  background:rgba(245,201,122,.09);color:#f4ead8;font-size:10.5px;cursor:pointer}}
.fb-btn:hover{{background:rgba(245,201,122,.17)}}
.fb-btn.alt{{border-color:rgba(94,224,192,.28);background:rgba(94,224,192,.07);color:#d8fff5}}
.fb-note{{margin-top:9px;font-size:9.5px;color:#6f786f;line-height:1.7}}
</style>
<div class="fb-card">
  <div class="fb-sheet">
    <div class="fb-head">
      <div>
        <div class="fb-kicker">FOCUS BANK · 本机存折</div>
        <div class="fb-title">专注银行</div>
      </div>
      <div class="fb-mark">{_esc(streak_text)}</div>
    </div>
    <div class="fb-balance"><b>{_fmt_short(data['balance'])}</b><span>近 {LOOKBACK} 天深度专注</span></div>
    <div class="fb-grid">
      <div class="fb-cell"><small>今日存入</small><b>{_fmt(today['deep'])}</b></div>
      <div class="fb-cell"><small>日均存款</small><b>{_fmt(data['avg'])}</b></div>
      <div class="fb-cell"><small>最佳一天</small><b>{_fmt(data['best']['deep'])}<em> · {_esc(data['best']['day'][5:])}</em></b></div>
    </div>
    <div class="fb-goal">
      <div class="fb-goal-row">
        <span>{goal_label} · <b>{goal_min} 分钟</b> · {_esc(saved_note)}</span>
        <span style="color:{'#5EE0C0' if reached else '#F5C97A'}">{_esc(status)}</span>
      </div>
      <div class="fb-track"><div class="fb-fill" style="width:{progress}%"></div></div>
    </div>
    <div class="fb-spark">{_spark(data['history'], data['threshold'])}</div>
    <div class="fb-actions">
      <button class="fb-btn" data-fb-goal>开今日存单</button>
      <button class="fb-btn alt" data-fb-statement>看流水</button>
    </div>
    <div class="fb-note">余额只认连续 ≥ {data['threshold']} 分钟的专注块；存单是承诺，不预支。{_esc(streak_note)}。只读本机会话表。</div>
  </div>
</div>
"""


def _js() -> str:
    return """
    const goalBtn = container.querySelector('[data-fb-goal]');
    if (goalBtn) goalBtn.addEventListener('click', async () => {
      goalBtn.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'focus_bank', command: 'goal'}});
        toast(r.message || '存单已开', r.ok ? 'ok' : 'err');
        if (r.ok) setTimeout(() => location.reload(), 450);
      } catch (e) { toast(e.message, 'err'); }
      finally { goalBtn.disabled = false; }
    });
    const stmtBtn = container.querySelector('[data-fb-statement]');
    if (stmtBtn) stmtBtn.addEventListener('click', async () => {
      stmtBtn.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'focus_bank', command: 'statement'}});
        if (!r.ok) { toast(r.message || '暂时没有流水', 'err'); return; }
        if (r.message && r.message.length > 90 && typeof openModal === 'function') {
          openModal({title: '专注银行 · 近 7 天流水', sub: '时迹 · 本机生成', narrow: true,
            body: `<div class="code-box" style="white-space:pre-wrap;line-height:1.9">${esc(r.message)}</div>`});
        } else {
          toast(r.message || '还没有流水', 'ok');
        }
      } catch (e) { toast(e.message, 'err'); }
      finally { stmtBtn.disabled = false; }
    });
    """


def widget(ctx):
    return {"title": "专注银行", "html": _bank_html(ctx), "js": _js()}


def commands(ctx):
    return [
        {"id": "goal", "label": "开今日存单"},
        {"id": "statement", "label": "看近 7 天流水"},
        {"id": "explain", "label": "统计口径"},
    ]


def _statement(ctx) -> str:
    history = _history(ctx, 7)
    lines = ["近 7 天专注流水："]
    for item in history:
        mark = "已存" if item["deep"] > 0 else "未存"
        lines.append(f"{item['day'][5:]} · {_fmt(item['deep'])} · {mark}")
    total = sum(item["deep"] for item in history)
    lines.append(f"合计：{_fmt(total)}；只统计连续 ≥ {_threshold(ctx)} 分钟的专注块。")
    return "\n".join(lines)


def run_command(ctx, cmd):
    if cmd == "goal":
        data = _summary(ctx)
        goal = data["goal"]["min"]
        ctx.kv_set("goal", {"date": _today(), "min": goal, "set_at": time.time()})
        ctx.notify("专注银行", f"今日存单已开：存入 {goal} 分钟深度专注。余额只认真实专注块。")
        return {"ok": True, "message": f"今日存单已开：{goal} 分钟深度专注。做到了会自动兑现，不预支。"}
    if cmd == "statement":
        return {"ok": True, "message": _statement(ctx)}
    if cmd == "explain":
        return {"ok": True, "message": (
            f"专注银行只统计连续 ≥ {_threshold(ctx)} 分钟的专注块（开发/阅读/办公），"
            "中断超过 5 分钟或切换到非专注应用满 1 分钟即结算。"
            "余额是近 14 天的累计分钟，不是货币；存单是当天目标，不会提前计入余额。"
            "连存天数以每天至少有一个专注块为准；今天还没存时，从昨天开始数。"
        )}
    return {"ok": False, "message": f"未知命令：{cmd}"}


def on_tick(ctx):
    now = time.time()
    last = float(ctx.kv_get("last_check", 0) or 0)
    if now - last < 300:
        return
    ctx.kv_set("last_check", now)
    today = _today()
    goal = ctx.kv_get("goal") or {}
    if not isinstance(goal, dict) or goal.get("date") != today:
        return
    try:
        target = max(5, int(goal.get("min") or 0))
    except Exception:
        return
    paid = ctx.kv_get("paid") or {}
    if isinstance(paid, dict) and paid.get("date") == today and paid.get("min") == target:
        return
    try:
        stats = ctx.day_stats(today)
        deep = float(stats.get("deep_minutes") or 0)
    except Exception:
        return
    if deep >= target:
        ctx.kv_set("paid", {"date": today, "min": target})
        ctx.notify("专注银行", f"今日存单已兑现：存入 {target} 分钟深度专注。")


def on_digest(ctx, stats):
    deep = float(stats.get("deep_minutes") or 0)
    if deep <= 0:
        return None
    history = _history(ctx)
    streak, _ = _streak(history)
    balance = sum(item["deep"] for item in history)
    return (f"专注银行：今天存入 {_fmt(deep)}，连存 {streak} 天，"
            f"近 {LOOKBACK} 天余额 {_fmt(balance)}。")
