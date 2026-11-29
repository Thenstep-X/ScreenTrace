"""开工配方：从自己的会话记录里，提炼“进入深度工作前反复出现的三步路径”。

只读应用、分类、时间；不读窗口标题、截图、OCR，不联网。
配方是相关路径，不是因果承诺。
"""
from __future__ import annotations

import datetime
import html
import time
from collections import Counter

PLUGIN = {
    "id": "flow_recipe",
    "name": "开工配方",
    "version": "1.0",
    "author": "时迹",
    "description": "从过去三周的应用路径里，找出一套真正把你送进深度工作的开工配方；只读应用与时间。",
}

FOCUS = {"开发", "阅读", "办公"}
LOOKBACK = 21
MIN_SECS = 20
MAX_GAP_SEC = 600
MIN_SUPPORT = 2
MAX_RECIPES = 6


def _esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def _short(value, limit=12) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _shift(day: str, n: int) -> str:
    return (datetime.date.fromisoformat(day) + datetime.timedelta(days=n)).isoformat()


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _threshold(ctx) -> int:
    try:
        return max(5, int(float(ctx.setting("deep_block_minutes", 20) or 20)))
    except Exception:
        return 20


def _label(app) -> str:
    try:
        from screentrace.util import app_label
        return app_label(app or "")
    except Exception:
        return (str(app or "").replace(".exe", "") or "未知应用")


def _rows(ctx, start: str, end: str) -> list[dict]:
    rows = ctx.db.q(
        "SELECT day, app, category, start_ts, end_ts, closed FROM sessions "
        "WHERE day >= ? AND day <= ? ORDER BY day ASC, start_ts ASC",
        (start, end),
    )
    now = time.time()
    out = []
    for row in rows:
        try:
            start_ts = float(row["start_ts"] or 0)
            end_ts = float(row["end_ts"] or 0)
        except Exception:
            continue
        if end_ts <= start_ts:
            continue
        category = str(row["category"] or "其他")
        if category == "系统":
            continue
        label = _label(row["app"])
        if not label or label == "未知应用":
            continue
        out.append({
            "day": str(row["day"]),
            "app": str(row["app"] or ""),
            "label": label,
            "category": category,
            "start": start_ts,
            "end": max(end_ts, now) if not row["closed"] else end_ts,
            "secs": max(end_ts, now) - start_ts if not row["closed"] else end_ts - start_ts,
        })
    return out


def _days(rows: list[dict]) -> dict[str, list[dict]]:
    days = {}
    for row in rows:
        items = days.setdefault(row["day"], [])
        if items and items[-1]["label"] == row["label"]:
            items[-1]["end"] = max(items[-1]["end"], row["end"])
            items[-1]["secs"] = items[-1]["end"] - items[-1]["start"]
            continue
        if items:
            gap = row["start"] - items[-1]["end"]
        else:
            gap = 0
        items.append({**row, "gap": max(0.0, gap)})
    return days


def _deep_after(items: list[dict], index: int, threshold_min: int) -> dict | None:
    last = items[index]
    if last["category"] in FOCUS and last["secs"] >= threshold_min * 60:
        return {"minutes": last["secs"] / 60, "app": last["label"], "start": last["start"]}
    for nxt in items[index + 1:]:
        gap = nxt["start"] - last["end"]
        if gap > 300:
            break
        if nxt["category"] in FOCUS:
            if nxt["secs"] >= threshold_min * 60:
                return {"minutes": nxt["secs"] / 60, "app": nxt["label"], "start": nxt["start"]}
            break
        last = nxt
    return None


def _mine(days: dict[str, list[dict]], width: int, threshold_min: int) -> list[dict]:
    groups = {}
    for day, items in days.items():
        for i in range(0, len(items) - width + 1):
            seq = items[i:i + width]
            if any(item["secs"] < MIN_SECS for item in seq):
                continue
            if any(item["gap"] > MAX_GAP_SEC for item in seq[1:]):
                continue
            labels = tuple(item["label"] for item in seq)
            if len(set(labels)) < width:
                continue
            if all(item["category"] in ("系统", "其他") for item in seq):
                continue
            key = labels
            group = groups.setdefault(key, {
                "labels": list(labels), "attempts": 0, "successes": 0,
                "minutes": [], "hours": Counter(), "days": set(), "last": 0.0,
            })
            group["attempts"] += 1
            group["last"] = max(group["last"], seq[-1]["start"])
            hit = _deep_after(items, i + width - 1, threshold_min)
            if hit:
                group["successes"] += 1
                group["minutes"].append(hit["minutes"])
                group["hours"][time.localtime(seq[0]["start"]).tm_hour] += 1
                group["days"].add(day)
    out = []
    for group in groups.values():
        if group["attempts"] < MIN_SUPPORT or group["successes"] < 1:
            continue
        rate = group["successes"] / group["attempts"]
        hours = group["hours"].most_common(1)
        out.append({
            "labels": group["labels"],
            "attempts": group["attempts"],
            "successes": group["successes"],
            "rate": rate,
            "avg_min": sum(group["minutes"]) / len(group["minutes"]) if group["minutes"] else 0,
            "hour": hours[0][0] if hours else None,
            "days": len(group["days"]),
            "last": group["last"],
            "width": width,
        })
    out.sort(key=lambda item: (round(item["rate"], 3), item["successes"],
                               item["attempts"], item["last"]), reverse=True)
    return out


def _recipes(ctx) -> list[dict]:
    today = _today()
    rows = _rows(ctx, _shift(today, -LOOKBACK + 1), today)
    days = _days(rows)
    threshold = _threshold(ctx)
    recipes = _mine(days, 3, threshold)
    if not recipes:
        recipes = _mine(days, 2, threshold)
    return recipes[:MAX_RECIPES]


def _selected(ctx, recipes: list[dict]) -> tuple[dict | None, bool]:
    if not recipes:
        return None, False
    today = _today()
    pinned = ctx.kv_get("pinned") or {}
    if isinstance(pinned, dict) and pinned.get("date") == today:
        labels = tuple(pinned.get("labels") or [])
        for item in recipes:
            if tuple(item["labels"]) == labels:
                return item, True
    variant = int(ctx.kv_get("variant", 0) or 0)
    return recipes[variant % len(recipes)], False


def _steps(labels: list[str]) -> str:
    verbs = ["打开", "经过", "落座"]
    rows = []
    for i, label in enumerate(labels):
        verb = verbs[i] if i < len(verbs) else "再到"
        rows.append(
            f"<div class='fr-step'><span class='fr-num'>{i + 1:02d}</span>"
            f"<span class='fr-verb'>{verb}</span><b>{_esc(_short(label, 18))}</b></div>"
        )
    return "".join(rows)


def _recipe_html(ctx, recipes: list[dict], recipe: dict, pinned: bool) -> str:
    labels = recipe["labels"]
    rate = int(round(recipe["rate"] * 100))
    sample_note = "小样本" if recipe["attempts"] < 4 else "已有样本"
    pin_note = "今日已选" if pinned else f"候选 {recipes.index(recipe) + 1}/{len(recipes)}"
    hour = f"{recipe['hour']:02d}:00 前后" if recipe["hour"] is not None else "时间未定"
    chips = "".join(
        f"<span class='fr-chip'><i>{i + 1}</i>{_esc(_short(label, 14))}</span>"
        for i, label in enumerate(labels)
    )
    return f"""
<style>
.fr-card{{font-family:var(--sans, "Segoe UI", "Microsoft YaHei", sans-serif);}}
.fr-paper{{position:relative;overflow:hidden;border-radius:14px;padding:16px 16px 13px;
  background:
    linear-gradient(180deg, rgba(255,255,255,.055), transparent 42%),
    radial-gradient(120% 150% at 100% 0%, rgba(255,138,92,.14), transparent 55%),
    #12130f;border:1px solid rgba(245,201,122,.2);}}
.fr-paper:before{{content:"";position:absolute;left:0;right:0;top:0;height:3px;
  background:linear-gradient(90deg,#F5C97A,#FF8A5C,#5EE0C0);opacity:.8}}
.fr-kicker{{font-size:9.5px;letter-spacing:2.2px;color:#9d927f;text-transform:uppercase;
  display:flex;justify-content:space-between;gap:8px}}
.fr-kicker b{{color:#F5C97A;font-weight:600}}
.fr-title{{margin-top:5px;font-family:var(--serif, Georgia), "Noto Serif SC", serif;
  font-size:19px;color:#f4ead8;letter-spacing:.5px}}
.fr-name{{margin:9px 0 4px;font-size:13px;color:#e9e0d0;line-height:1.6}}
.fr-name b{{color:#ffcf9a;font-weight:600}}
.fr-stamp{{display:inline-block;margin-top:5px;padding:2px 7px;border:1px dashed rgba(245,201,122,.35);
  border-radius:999px;font-size:9px;color:#b8ab95;letter-spacing:1px}}
.fr-chips{{display:flex;flex-wrap:wrap;gap:5px;margin-top:10px}}
.fr-chip{{display:inline-flex;align-items:center;gap:5px;padding:3px 8px 3px 4px;border-radius:999px;
  background:rgba(245,201,122,.08);border:1px solid rgba(245,201,122,.16);color:#d9cdb8;font-size:10px}}
.fr-chip i{{font-style:normal;width:14px;height:14px;border-radius:50%;display:inline-flex;
  align-items:center;justify-content:center;background:rgba(245,201,122,.18);color:#F5C97A;font-size:8.5px}}
.fr-method{{margin-top:12px;padding:9px 10px;border-radius:10px;background:rgba(255,255,255,.03);
  border:1px solid rgba(255,255,255,.055)}}
.fr-step{{display:flex;align-items:baseline;gap:7px;font-size:10.5px;color:#a9a091;padding:3px 0}}
.fr-num{{font-family:var(--mono, Consolas), monospace;font-size:9px;color:#F5C97A;min-width:18px}}
.fr-verb{{color:#80796c;font-size:9.5px}}
.fr-step b{{color:#e9e0d0;font-weight:500}}
.fr-stats{{display:grid;grid-template-columns:repeat(2,1fr);gap:6px;margin-top:11px}}
.fr-stat{{padding:6px 7px;border-radius:8px;background:rgba(255,255,255,.032)}}
.fr-stat small{{display:block;font-size:8.5px;color:#817968;letter-spacing:.4px}}
.fr-stat b{{display:block;font-size:12px;color:#e9e0d0;margin-top:3px}}
.fr-track{{height:5px;border-radius:5px;background:rgba(255,255,255,.07);overflow:hidden;margin-top:10px}}
.fr-fill{{height:5px;border-radius:5px;background:linear-gradient(90deg,#F5C97A,#5EE0C0)}}
.fr-actions{{display:flex;gap:7px;margin-top:12px}}
.fr-btn{{padding:6px 11px;border-radius:8px;border:1px solid rgba(245,201,122,.3);
  background:rgba(245,201,122,.09);color:#f4ead8;font-size:10.5px;cursor:pointer}}
.fr-btn:hover{{background:rgba(245,201,122,.17)}}
.fr-btn.alt{{border-color:rgba(94,224,192,.26);background:rgba(94,224,192,.06);color:#d8fff5}}
.fr-note{{margin-top:9px;font-size:9.5px;color:#6f786f;line-height:1.7}}
</style>
<div class="fr-card">
  <div class="fr-paper">
    <div class="fr-kicker"><b>YOUR WORKFLOW RECIPE</b><span>{_esc(pin_note)}</span></div>
    <div class="fr-title">开工配方</div>
    <div class="fr-name"><b>{_esc(" → ".join(_short(x, 10) for x in labels))}</b></div>
    <div class="fr-stamp">相关路径 · 不是因果</div>
    <div class="fr-chips">{chips}</div>
    <div class="fr-method">{_steps(labels)}</div>
    <div class="fr-stats">
      <div class="fr-stat"><small>成功率</small><b>{rate}%</b></div>
      <div class="fr-stat"><small>样本</small><b>{recipe['successes']}/{recipe['attempts']}</b></div>
      <div class="fr-stat"><small>常用时段</small><b>{_esc(hour)}</b></div>
      <div class="fr-stat"><small>进入深度</small><b>{int(round(recipe['avg_min']))} 分</b></div>
    </div>
    <div class="fr-track"><div class="fr-fill" style="width:{rate}%"></div></div>
    <div class="fr-actions">
      <button class="fr-btn" data-fr-use>照这个开工</button>
      <button class="fr-btn alt" data-fr-recast>换一份</button>
    </div>
    <div class="fr-note">从近 {LOOKBACK} 天的应用路径里找重复；{_esc(sample_note)}，
      只读应用与时间，不读标题、截图或 OCR。</div>
  </div>
</div>
"""


def _empty_html() -> str:
    return (
        "<div style='border-radius:14px;padding:16px;background:#12130f;"
        "border:1px solid rgba(245,201,122,.16);font-family:var(--sans, \"Segoe UI\", sans-serif)'>"
        "<div style='font-size:9.5px;letter-spacing:2px;color:#9d927f'>YOUR WORKFLOW RECIPE</div>"
        "<div style='font-family:var(--serif, Georgia),serif;font-size:18px;color:#f4ead8;margin-top:5px'>"
        "开工配方正在收集</div>"
        "<div style='font-size:11px;color:#8d8373;line-height:1.9;margin-top:8px'>"
        "当同一组三步应用路径重复出现至少 2 次，并且其中至少一次真的进入 "
        "深度专注，这里就会写下一张配方。继续正常记录即可。</div>"
        "<div style='font-size:9.5px;color:#6f786f;line-height:1.7;margin-top:9px'>"
        "只读应用与时间，不读窗口标题、截图或 OCR。</div></div>"
    )


def _js() -> str:
    return """
    const useBtn = container.querySelector('[data-fr-use]');
    if (useBtn) useBtn.addEventListener('click', async () => {
      useBtn.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'flow_recipe', command: 'use'}});
        if (!r.ok) { toast(r.message || '暂时没有配方', 'err'); return; }
        if (r.message && r.message.length > 90 && typeof openModal === 'function') {
          openModal({title: '开工配方 · 今日步骤', sub: '时迹 · 本机生成', narrow: true,
            body: `<div class="code-box" style="white-space:pre-wrap;line-height:1.9">${esc(r.message)}</div>`});
        } else {
          toast(r.message || '已放到今天', 'ok');
          setTimeout(() => location.reload(), 450);
        }
      } catch (e) { toast(e.message, 'err'); }
      finally { useBtn.disabled = false; }
    });
    const recastBtn = container.querySelector('[data-fr-recast]');
    if (recastBtn) recastBtn.addEventListener('click', async () => {
      recastBtn.disabled = true;
      try {
        const r = await api('/api/plugins/command', {method: 'POST', body: {plugin: 'flow_recipe', command: 'recast'}});
        toast(r.message || '换了一份', r.ok ? 'ok' : 'err');
        if (r.ok) setTimeout(() => location.reload(), 450);
      } catch (e) { toast(e.message, 'err'); }
      finally { recastBtn.disabled = false; }
    });
    """


def widget(ctx):
    recipes = _recipes(ctx)
    if not recipes:
        return {"title": "开工配方", "html": _empty_html()}
    recipe, pinned = _selected(ctx, recipes)
    return {"title": "开工配方", "html": _recipe_html(ctx, recipes, recipe, pinned), "js": _js()}


def commands(ctx):
    return [
        {"id": "use", "label": "照这个开工"},
        {"id": "recast", "label": "换一份配方"},
        {"id": "explain", "label": "统计口径"},
    ]


def _recipe_text(recipe: dict) -> str:
    steps = "\n".join(f"{i + 1}. {label}" for i, label in enumerate(recipe["labels"]))
    return "\n".join([
        f"开工配方：{' → '.join(recipe['labels'])}",
        steps,
        f"出现 {recipe['attempts']} 次，其中 {recipe['successes']} 次进入深度专注，"
        f"成功率 {int(round(recipe['rate'] * 100))}%。",
        f"常用时段：{recipe['hour']:02d}:00 前后；进入后平均 {int(round(recipe['avg_min']))} 分钟。"
        if recipe["hour"] is not None else f"进入后平均 {int(round(recipe['avg_min']))} 分钟。",
        "这是相关路径，不是因果承诺；真正有用的部分，是你愿意照着走一遍。",
    ])


def run_command(ctx, cmd):
    recipes = _recipes(ctx)
    if cmd == "use":
        if not recipes:
            return {"ok": False, "message": "还没有足够重复的开工路径，再记录几天。"}
        recipe, _ = _selected(ctx, recipes)
        ctx.kv_set("pinned", {"date": _today(), "labels": recipe["labels"]})
        ctx.notify("开工配方", f"今天先走：{' → '.join(recipe['labels'])}")
        return {"ok": True, "message": _recipe_text(recipe) + "\n已把这张配方放到今天。"}
    if cmd == "recast":
        if not recipes:
            return {"ok": False, "message": "还没有第二张配方。"}
        variant = int(ctx.kv_get("variant", 0) or 0)
        ctx.kv_set("variant", variant + 1)
        ctx.kv_set("pinned", {})
        recipe = recipes[(variant + 1) % len(recipes)]
        return {"ok": True, "message": f"换到：{' → '.join(recipe['labels'])}"}
    if cmd == "explain":
        return {"ok": True, "message": (
            "开工配方只读近 21 天的应用与分类、时间。把相邻、间隔 ≤ 10 分钟的 3 个不同应用"
            "组成一条路径；如果路径最后一步之后的 5 分钟内，开始了一个不短于 "
            f"{_threshold(ctx)} 分钟的专注块，就算一次成功。"
            "出现至少 2 次且成功至少 1 次的路径，才会成为配方。"
            "它只说明相关性，不证明因果；不读标题、截图或 OCR。"
        )}
    return {"ok": False, "message": f"未知命令：{cmd}"}


def on_digest(ctx, stats):
    recipes = _recipes(ctx)
    if not recipes:
        return None
    recipe, _ = _selected(ctx, recipes)
    hour = f"，常在 {recipe['hour']:02d}:00 前后" if recipe["hour"] is not None else ""
    return (f"开工配方：{' → '.join(recipe['labels'])}，"
            f"{recipe['attempts']} 次里 {recipe['successes']} 次进入深度专注{hour}。")
