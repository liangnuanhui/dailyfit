"""Phase 6 AI Coach weekly review (rule-based + optional LLM fallback)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.muscles import review_muscles

_LLM_TIMEOUT_SECONDS = 8
_DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
_DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _row_minutes(row: dict[str, Any]) -> int:
    total_sec = 0
    for slot in row.get("mains") or ():
        if isinstance(slot, dict):
            vid = slot.get("video")
            if isinstance(vid, dict) and isinstance(vid.get("durationSec"), (int, float)):
                total_sec += max(0, int(vid["durationSec"]))
    for ex in row.get("extras") or ():
        if isinstance(ex, dict) and isinstance(ex.get("durationSec"), (int, float)):
            total_sec += max(0, int(ex["durationSec"]))
    if total_sec > 0:
        return max(1, int(round(total_sec / 60)))
    for key in ("minutes", "durationMin"):
        v = _to_float(row.get(key))
        if v is not None and v >= 0:
            return int(round(v))
    return 0


def build_weekly_context(
    store: dict[str, Any],
    schedule: list[dict[str, Any]],
    today: date,
    body_metrics_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    window_start = today - timedelta(days=6)
    window_dates = [(window_start + timedelta(days=i)).isoformat() for i in range(7)]

    days_map = store.get("days") if isinstance(store, dict) else {}
    if not isinstance(days_map, dict):
        days_map = {}

    sched_by_date: dict[str, dict[str, Any]] = {}
    for row in schedule or ():
        if isinstance(row, dict) and isinstance(row.get("date"), str):
            sched_by_date[row["date"]] = row

    completed_sessions = 0
    total_minutes = 0
    rest_days = 0
    rpe_values: list[float] = []

    for d_str in window_dates:
        day_rec = days_map.get(d_str)
        if not isinstance(day_rec, dict):
            day_rec = {}
        row = sched_by_date.get(d_str, {})
        completed = bool(row.get("completed") or day_rec.get("completed"))
        is_rest = row.get("kind") == "rest" and not row.get("extrasOnly")

        if completed:
            completed_sessions += 1
            total_minutes += _row_minutes(row)
        elif is_rest:
            rest_days += 1

        raw_rpe = _to_float(day_rec.get("rpe"))
        if raw_rpe is not None and 1 <= raw_rpe <= 5:
            rpe_values.append(raw_rpe)

    avg_rpe = round(sum(rpe_values) / len(rpe_values), 2) if rpe_values else None
    muscle_data = review_muscles(store, schedule, today) or {}
    labels = muscle_data.get("labels") or {}
    vol7 = muscle_data.get("volume7d") or muscle_data.get("7d") or {}

    top_trained = [
        {"muscle": m, "label": str(labels.get(m, m)), "volume": round(float(v), 2)}
        for m, v in vol7.items()
        if isinstance(v, (int, float)) and v > 0
    ]
    top_trained.sort(key=lambda item: (-item["volume"], item["muscle"]))

    recovery = [
        {
            "muscle": m,
            "label": str(info.get("label") or labels.get(m, m)),
            "hoursAgo": info.get("hoursAgo", 0),
        }
        for m, info in (muscle_data.get("recovery") or {}).items()
        if isinstance(info, dict)
    ]
    recovery.sort(key=lambda item: (item["hoursAgo"], item["muscle"]))

    untrained = [
        {
            "muscle": item["muscle"],
            "label": str(item.get("label") or labels.get(item["muscle"], item["muscle"])),
            "daysSince": item.get("daysSince"),
        }
        for item in (muscle_data.get("untrained") or ())
        if isinstance(item, dict) and item.get("muscle")
    ]

    return {
        "window": {"start": window_start.isoformat(), "end": today.isoformat(), "days": 7},
        "completedSessions": completed_sessions,
        "totalMinutes": total_minutes,
        "restDays": rest_days,
        "avgRpe": avg_rpe,
        "rpeSamples": len(rpe_values),
        "topTrainedMuscles": top_trained[:5],
        "recoveryMuscles": recovery,
        "untrainedMuscles": untrained,
        "bodyMetrics": body_metrics_summary,
    }


def generate_rule_based_review(ctx: dict[str, Any]) -> dict[str, Any]:
    sessions = int(ctx.get("completedSessions") or 0)
    minutes = int(ctx.get("totalMinutes") or 0)
    rest_days = int(ctx.get("restDays") or 0)
    avg_rpe = ctx.get("avgRpe")
    top_muscles = ctx.get("topTrainedMuscles") or []
    recovery_muscles = ctx.get("recoveryMuscles") or []
    untrained_muscles = ctx.get("untrainedMuscles") or []
    bm = ctx.get("bodyMetrics")

    if sessions == 0:
        headline = "近 7 天暂无完成训练记录，建议从 1 节 15-20 分钟低门槛全身激活重新启动。"
    elif sessions <= 2:
        headline = f"近 7 天完成 {sessions} 次训练（共 {minutes} 分钟），保持节奏并逐步提升频次。"
    elif sessions <= 4:
        headline = f"近 7 天完成 {sessions} 次训练、累计 {minutes} 分钟，训练节奏稳健。"
    else:
        headline = f"近 7 天高频完成 {sessions} 次训练（共 {minutes} 分钟），注意安排充分恢复。"

    highlights: list[str] = [
        f"训练量：近 7 天完成 {sessions} 次训练，累计 {minutes} 分钟，休息 {rest_days} 天。"
    ]
    if avg_rpe is not None:
        highlights.append(
            f"体感强度：记录了 {ctx.get('rpeSamples', 0)} 次 RPE，平均 {avg_rpe:.1f}/5。"
        )
    if top_muscles:
        top_desc = "、".join(f"{m['label']}({m['volume']})" for m in top_muscles[:3])
        highlights.append(f"高频肌群：{top_desc}。")
    if isinstance(bm, dict) and bm.get("latestWeightKg") is not None:
        w = bm["latestWeightKg"]
        d7 = bm.get("delta7dWeightKg")
        if d7 is not None:
            highlights.append(f"体重趋势：最新 {w} kg（7 日变化 {d7:+} kg）。")
        else:
            highlights.append(f"体重趋势：最新记录 {w} kg。")

    suggestions: list[str] = []
    if sessions == 0:
        suggestions.append("先选 1 节无器械短课程完成打卡，优先找回连续训练习惯。")
    elif sessions >= 5 and rest_days == 0:
        suggestions.append("近 7 天连续训练且无休息日，建议在 48 小时内安排 1 天拉伸或完全休息。")

    if avg_rpe is not None:
        if avg_rpe >= 4.2:
            suggestions.append(
                f"平均 RPE 为 {avg_rpe:.1f}/5，负荷偏高；下周可适当穿插拉伸课或安排 1 天减量恢复。"
            )
        elif avg_rpe <= 2.3 and sessions >= 2:
            suggestions.append(
                f"平均 RPE 为 {avg_rpe:.1f}/5，体感仍有余力；可以尝试进阶哑铃片单或加练一节短课。"
            )
        else:
            suggestions.append(f"平均 RPE 为 {avg_rpe:.1f}/5，处于理想训练区间，保持当前节奏即可。")
    elif sessions > 0:
        suggestions.append("开启并记录每次训练的体感 RPE（1-5），方便后续更准确地评估疲劳度。")

    if recovery_muscles:
        rec_labels = "、".join(m["label"] for m in recovery_muscles[:4])
        suggestions.append(f"48 小时恢复窗口：{rec_labels}，短期内尽量避免连续高强度重复刺激。")

    if untrained_muscles:
        un_labels = "、".join(m["label"] for m in untrained_muscles[:4])
        suggestions.append(f"超过 10 天未覆盖肌群：{un_labels}，下周可穿插对应部位课程保持平衡。")

    target_sessions = 3 if sessions < 3 else min(sessions, 5)
    next_week_focus: list[str] = [
        f"频次目标：下周计划完成 {target_sessions} 次训练，预留 1-2 天恢复日。"
    ]
    if untrained_muscles:
        focus = "、".join(m["label"] for m in untrained_muscles[:3])
        next_week_focus.append(f"补弱重点：优先安排针对 {focus} 的跟练或加练课程。")
    if avg_rpe is not None and avg_rpe >= 4.2:
        next_week_focus.append("强度控制：以动作质量与恢复为主，将体感 RPE 控制在 3 左右。")
    else:
        next_week_focus.append("强度控制：保持 RPE 3-4 的有效刺激，坚持课前热身与课后拉伸。")

    return {
        "mode": "rule_based",
        "headline": headline,
        "highlights": highlights,
        "suggestions": suggestions,
        "nextWeekFocus": next_week_focus,
        "generatedAt": _utc_now_iso(),
        "context": ctx,
    }


def _call_openai_compatible_review(
    ctx: dict[str, Any],
    api_key: str,
    base_url: str,
    model: str,
) -> dict[str, Any] | None:
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    system_prompt = (
        "你是 DailyFit 的专业居家健身教练。请根据提供的 7 天训练数据输出简洁、务实、含具体数字的中文周复盘。"
        "必须仅返回一个 JSON 对象，包含字段：headline (string), highlights (string[]), "
        "suggestions (string[]), nextWeekFocus (string[])。禁止编造不存在的数据。"
    )
    payload = {
        "model": model,
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)},
        ],
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_LLM_TIMEOUT_SECONDS) as resp:
            outer = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(outer["choices"][0]["message"]["content"])
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None

    if not isinstance(parsed, dict):
        return None
    headline = parsed.get("headline")
    highlights = parsed.get("highlights")
    suggestions = parsed.get("suggestions")
    next_week_focus = parsed.get("nextWeekFocus")
    if not isinstance(headline, str) or not headline.strip():
        return None
    for field in (highlights, suggestions, next_week_focus):
        if not isinstance(field, list) or not field or not all(isinstance(x, str) and x.strip() for x in field):
            return None

    return {
        "mode": "llm",
        "headline": headline.strip(),
        "highlights": [x.strip() for x in highlights],
        "suggestions": [x.strip() for x in suggestions],
        "nextWeekFocus": [x.strip() for x in next_week_focus],
        "generatedAt": _utc_now_iso(),
        "context": ctx,
    }


def generate_weekly_review(
    store: dict[str, Any],
    schedule: list[dict[str, Any]],
    today: date,
    body_metrics_summary: dict[str, Any] | None = None,
    allow_llm: bool = False,
) -> dict[str, Any]:
    ctx = build_weekly_context(store, schedule, today, body_metrics_summary=body_metrics_summary)
    fallback = generate_rule_based_review(ctx)
    api_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not allow_llm or not api_key:
        return fallback
    base_url = (os.environ.get("OPENAI_BASE_URL") or _DEFAULT_OPENAI_BASE_URL).strip() or _DEFAULT_OPENAI_BASE_URL
    model = (os.environ.get("OPENAI_MODEL") or _DEFAULT_OPENAI_MODEL).strip() or _DEFAULT_OPENAI_MODEL
    llm_review = _call_openai_compatible_review(ctx, api_key=api_key, base_url=base_url, model=model)
    return llm_review if llm_review is not None else fallback
