from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

MUSCLE_IDS: tuple[str, ...] = (
    "chest",
    "back",
    "shoulders",
    "arms",
    "core",
    "glutes",
    "quads",
    "hamstrings",
    "calves",
    "cardio",
)

MUSCLE_LABELS: dict[str, str] = {
    "chest": "胸部",
    "back": "背部",
    "shoulders": "肩部",
    "arms": "手臂",
    "core": "核心",
    "glutes": "臀部",
    "quads": "股四头",
    "hamstrings": "腘绳肌",
    "calves": "小腿",
    "cardio": "心肺",
}

_MUSCLE_ORDER: dict[str, int] = {m: idx for idx, m in enumerate(MUSCLE_IDS)}

_STRENGTH_MUSCLES: tuple[str, ...] = (
    "chest",
    "back",
    "shoulders",
    "arms",
    "core",
    "glutes",
    "quads",
    "hamstrings",
    "calves",
)

# Exact normalized keyword -> muscle weights.
_EXACT_KEYWORD_MAP: dict[str, dict[str, float]] = {
    # Single-muscle tags (1.0)
    "胸部": {"chest": 1.0},
    "胸": {"chest": 1.0},
    "胸肌": {"chest": 1.0},
    "chest": {"chest": 1.0},
    "pec": {"chest": 1.0},
    "pecs": {"chest": 1.0},
    "背": {"back": 1.0},
    "背部": {"back": 1.0},
    "背肌": {"back": 1.0},
    "斜方肌": {"back": 1.0},
    "背阔肌": {"back": 1.0},
    "back": {"back": 1.0},
    "lats": {"back": 1.0},
    "traps": {"back": 1.0},
    "肩膀": {"shoulders": 1.0},
    "肩": {"shoulders": 1.0},
    "肩部": {"shoulders": 1.0},
    "三角肌": {"shoulders": 1.0},
    "shoulder": {"shoulders": 1.0},
    "shoulders": {"shoulders": 1.0},
    "delt": {"shoulders": 1.0},
    "delts": {"shoulders": 1.0},
    "手臂": {"arms": 1.0},
    "胳膊": {"arms": 1.0},
    "二头": {"arms": 1.0},
    "二头肌": {"arms": 1.0},
    "三头": {"arms": 1.0},
    "三头肌": {"arms": 1.0},
    "前臂": {"arms": 1.0},
    "拜拜肉": {"arms": 1.0},
    "arm": {"arms": 1.0},
    "arms": {"arms": 1.0},
    "bicep": {"arms": 1.0},
    "biceps": {"arms": 1.0},
    "tricep": {"arms": 1.0},
    "triceps": {"arms": 1.0},
    "核心": {"core": 1.0},
    "深层核心": {"core": 1.0},
    "腹肌": {"core": 1.0},
    "腹": {"core": 1.0},
    "腹部": {"core": 1.0},
    "马甲线": {"core": 1.0},
    "侧腹": {"core": 1.0},
    "core": {"core": 1.0},
    "ab": {"core": 1.0},
    "abs": {"core": 1.0},
    "obliques": {"core": 1.0},
    "臀": {"glutes": 1.0},
    "臀部": {"glutes": 1.0},
    "翘臀": {"glutes": 1.0},
    "蜜桃臀": {"glutes": 1.0},
    "glute": {"glutes": 1.0},
    "glutes": {"glutes": 1.0},
    "butt": {"glutes": 1.0},
    "booty": {"glutes": 1.0},
    "股四头": {"quads": 1.0},
    "股四头肌": {"quads": 1.0},
    "quad": {"quads": 1.0},
    "quads": {"quads": 1.0},
    "quadriceps": {"quads": 1.0},
    "腘绳肌": {"hamstrings": 1.0},
    "大腿后侧": {"hamstrings": 1.0},
    "后链": {"hamstrings": 1.0},
    "hamstring": {"hamstrings": 1.0},
    "hamstrings": {"hamstrings": 1.0},
    "小腿": {"calves": 1.0},
    "calf": {"calves": 1.0},
    "calves": {"calves": 1.0},
    "有氧": {"cardio": 1.0},
    "心肺": {"cardio": 1.0},
    "燃脂": {"cardio": 1.0},
    "hiit": {"cardio": 1.0},
    "hyrox": {"cardio": 1.0},
    "tabata": {"cardio": 1.0},
    "cardio": {"cardio": 1.0},
    "aerobic": {"cardio": 1.0},
    "conditioning": {"cardio": 1.0},
    "fat burn": {"cardio": 1.0},
    "fatburn": {"cardio": 1.0},
    # Compound regions
    "下肢": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "腿": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "腿部": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "练腿": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "lower": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "lower body": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "leg": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "legs": {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3},
    "大腿": {"quads": 0.6, "hamstrings": 0.6},
    "thigh": {"quads": 0.6, "hamstrings": 0.6},
    "thighs": {"quads": 0.6, "hamstrings": 0.6},
    "臀腿": {"glutes": 0.7, "quads": 0.5, "hamstrings": 0.5},
    "上肢": {"chest": 0.5, "back": 0.5, "shoulders": 0.5, "arms": 0.5},
    "upper": {"chest": 0.5, "back": 0.5, "shoulders": 0.5, "arms": 0.5},
    "upper body": {"chest": 0.5, "back": 0.5, "shoulders": 0.5, "arms": 0.5},
    "推类": {"chest": 0.6, "shoulders": 0.5, "arms": 0.4},
    "push": {"chest": 0.6, "shoulders": 0.5, "arms": 0.4},
    "拉类": {"back": 0.7, "arms": 0.5},
    "pull": {"back": 0.7, "arms": 0.5},
    # Full body: evenly distributed 0.4 across the 9 anatomical muscle groups
    "全身": {m: 0.4 for m in _STRENGTH_MUSCLES},
    "full body": {m: 0.4 for m in _STRENGTH_MUSCLES},
    "fullbody": {m: 0.4 for m in _STRENGTH_MUSCLES},
    "total body": {m: 0.4 for m in _STRENGTH_MUSCLES},
}

# Pattern rules for free-text LLM tags and title fallback.
# Weights merge via max(), so specific 1.0 weights override lower compound weights.
_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], dict[str, float]], ...] = (
    # Full body
    (re.compile(r"全身|\bfull[\s-]?body\b|\btotal[\s-]?body\b", re.I), {m: 0.4 for m in _STRENGTH_MUSCLES}),
    # Compound regions
    (re.compile(r"臀腿", re.I), {"glutes": 0.7, "quads": 0.5, "hamstrings": 0.5}),
    (re.compile(r"下肢|练腿|腿部|\blower[\s-]?body\b|\blegs?\b", re.I), {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3}),
    (re.compile(r"大腿后侧|腘绳肌|后链|\bhamstrings?\b", re.I), {"hamstrings": 1.0}),
    (re.compile(r"股四头肌?|\bquad(?:s|riceps)?\b", re.I), {"quads": 1.0}),
    (re.compile(r"大腿(?!后侧)|\bthighs?\b", re.I), {"quads": 0.6, "hamstrings": 0.6}),
    (re.compile(r"上肢|\bupper[\s-]?body\b", re.I), {"chest": 0.5, "back": 0.5, "shoulders": 0.5, "arms": 0.5}),
    (re.compile(r"推类|\bpush\b", re.I), {"chest": 0.6, "shoulders": 0.5, "arms": 0.4}),
    (re.compile(r"拉类|\bpull\b", re.I), {"back": 0.7, "arms": 0.5}),
    # Single muscles
    (re.compile(r"胸部|胸肌|练胸|\bchest\b|\bpecs?\b", re.I), {"chest": 1.0}),
    (re.compile(r"背部|背肌|练背|斜方肌|背阔肌|\bback\b|\blats?\b|\btraps?\b", re.I), {"back": 1.0}),
    (re.compile(r"肩膀|肩部|练肩|三角肌|\bshoulders?\b|\bdelts?\b", re.I), {"shoulders": 1.0}),
    (re.compile(r"手臂|胳膊|二头肌?|三头肌?|前臂|拜拜肉|\barms?\b|\bbiceps?\b|\btriceps?\b", re.I), {"arms": 1.0}),
    (re.compile(r"深层核心|核心|腹肌|腹部|马甲线|侧腹|\bcore\b|\babs?\b|\bobliques?\b", re.I), {"core": 1.0}),
    (re.compile(r"臀部|翘臀|蜜桃臀|练臀|美臀|臀(?!腿)|\bglutes?\b|\bbooty\b|\bbutt\b", re.I), {"glutes": 1.0}),
    (re.compile(r"小腿|\bcalves\b|\bcalf\b", re.I), {"calves": 1.0}),
    (re.compile(r"有氧|心肺|燃脂|\bhiit\b|\bhyrox\b|\btabata\b|\bcardio\b|\baerobic\b|\bfat[\s-]?burn\b", re.I), {"cardio": 1.0}),
)


def _merge_max(target: dict[str, float], additions: dict[str, float]) -> None:
    for muscle, weight in additions.items():
        if muscle in _MUSCLE_ORDER and weight > 0:
            prev = target.get(muscle, 0.0)
            if weight > prev:
                target[muscle] = weight


def _scan_text(text: str, target: dict[str, float]) -> None:
    for pattern, weights in _TEXT_PATTERNS:
        if pattern.search(text):
            _merge_max(target, weights)


def keywords_to_muscles(keywords: list[str] | None, title: str = "") -> dict[str, float]:
    """Map video keywords (and fallback title when needed) to muscle weights in (0, 1]."""
    weights: dict[str, float] = {}
    for raw in keywords or ():
        if not isinstance(raw, str):
            continue
        norm = raw.strip().lower()
        if not norm:
            continue
        exact = _EXACT_KEYWORD_MAP.get(norm)
        if exact is not None:
            _merge_max(weights, exact)
        else:
            _scan_text(norm, weights)

    if not weights and isinstance(title, str) and title.strip():
        _scan_text(title.strip(), weights)

    return {
        m: round(weights[m], 2)
        for m in MUSCLE_IDS
        if m in weights and weights[m] > 0
    }


def _iter_row_videos(day_row: dict[str, Any], videos: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Collect video dicts from a schedule row's mains + extras without mutating the row."""
    result: list[dict[str, Any]] = []
    video_index = videos if isinstance(videos, dict) else {}

    for slot in day_row.get("mains") or ():
        if not isinstance(slot, dict):
            continue
        vid_obj = slot.get("video")
        if isinstance(vid_obj, dict):
            result.append(_resolve_video(vid_obj, video_index))

    for extra in day_row.get("extras") or ():
        if isinstance(extra, dict):
            result.append(_resolve_video(extra, video_index))

    return result


def _resolve_video(vid_obj: dict[str, Any], video_index: dict[str, Any]) -> dict[str, Any]:
    keywords = vid_obj.get("keywords")
    title = vid_obj.get("title") or ""
    if keywords:
        return {"keywords": keywords, "title": title}
    vid_id = vid_obj.get("id")
    if vid_id and vid_id in video_index and isinstance(video_index[vid_id], dict):
        fallback = video_index[vid_id]
        return {
            "keywords": fallback.get("keywords") or [],
            "title": title or fallback.get("title") or "",
        }
    return {"keywords": [], "title": title}


def _row_muscle_weights(day_row: dict[str, Any], videos: dict[str, Any] | None = None) -> dict[str, float]:
    totals: dict[str, float] = {}
    for vid in _iter_row_videos(day_row, videos):
        mapped = keywords_to_muscles(vid.get("keywords"), vid.get("title", ""))
        for muscle, weight in mapped.items():
            totals[muscle] = round(totals.get(muscle, 0.0) + weight, 2)
    return totals


def day_muscles(day_row: dict[str, Any], videos: dict[str, Any] | None = None) -> list[str]:
    """Return sorted target muscle IDs for a schedule row (mains + extras)."""
    if not isinstance(day_row, dict):
        return []
    totals = _row_muscle_weights(day_row, videos)
    return sorted(totals.keys(), key=lambda m: (-totals[m], _MUSCLE_ORDER[m]))


def attach_schedule_muscles(
    schedule: list[dict[str, Any]],
    videos: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Attach read-only display field `muscles` to every row in `schedule`."""
    for row in schedule:
        if isinstance(row, dict):
            row["muscles"] = day_muscles(row, videos)
    return schedule


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def review_muscles(
    store: dict[str, Any],
    schedule: list[dict[str, Any]],
    today: date,
) -> dict[str, Any]:
    """Compute 7d/30d muscle volumes, 48h recovery window, and >10d untrained muscles."""
    lib = store.get("library") if isinstance(store, dict) else None
    videos = (lib.get("videos") if isinstance(lib, dict) else None) or (
        store.get("videos") if isinstance(store, dict) else None
    )
    volume_7d: dict[str, float] = {m: 0.0 for m in MUSCLE_IDS}
    volume_30d: dict[str, float] = {m: 0.0 for m in MUSCLE_IDS}
    last_trained: dict[str, date | None] = {m: None for m in MUSCLE_IDS}

    for row in schedule or ():
        if not isinstance(row, dict) or not row.get("completed"):
            continue
        row_date = _parse_iso_date(row.get("date"))
        if row_date is None or row_date > today:
            continue

        weights = _row_muscle_weights(row, videos)
        if not weights:
            continue

        days_ago = (today - row_date).days
        for muscle, weight in weights.items():
            if days_ago < 7:
                volume_7d[muscle] = round(volume_7d[muscle] + weight, 2)
            if days_ago < 30:
                volume_30d[muscle] = round(volume_30d[muscle] + weight, 2)
            prev_last = last_trained[muscle]
            if prev_last is None or row_date > prev_last:
                last_trained[muscle] = row_date

    recovery: dict[str, dict[str, Any]] = {}
    untrained: list[dict[str, Any]] = []

    for muscle in MUSCLE_IDS:
        last_date = last_trained[muscle]
        if last_date is None:
            untrained.append(
                {
                    "muscle": muscle,
                    "label": MUSCLE_LABELS[muscle],
                    "lastDate": None,
                    "daysSince": None,
                }
            )
            continue

        days_ago = (today - last_date).days
        if days_ago <= 2:
            recovery[muscle] = {
                "muscle": muscle,
                "label": MUSCLE_LABELS[muscle],
                "lastDate": last_date.isoformat(),
                "daysAgo": days_ago,
                "hoursAgo": days_ago * 24,
            }
        elif days_ago > 10:
            untrained.append(
                {
                    "muscle": muscle,
                    "label": MUSCLE_LABELS[muscle],
                    "lastDate": last_date.isoformat(),
                    "daysSince": days_ago,
                }
            )

    untrained.sort(
        key=lambda item: (
            0 if item["daysSince"] is None else 1,
            -(item["daysSince"] or 0),
            _MUSCLE_ORDER[item["muscle"]],
        )
    )

    return {
        "7d": volume_7d,
        "30d": volume_30d,
        "volume7d": dict(volume_7d),
        "volume30d": dict(volume_30d),
        "recovery": recovery,
        "untrained": untrained,
        "labels": dict(MUSCLE_LABELS),
    }


def _row_duration_sec(row: dict[str, Any]) -> int:
    total = 0
    for slot in row.get("mains") or ():
        if not isinstance(slot, dict):
            continue
        vid = slot.get("video")
        if isinstance(vid, dict):
            sec = vid.get("durationSec")
            if isinstance(sec, (int, float)) and sec > 0:
                total += int(sec)
    for extra in row.get("extras") or ():
        if isinstance(extra, dict):
            sec = extra.get("durationSec")
            if isinstance(sec, (int, float)) and sec > 0:
                total += int(sec)
    return total


def _heatmap_level(completed: bool, minutes: int) -> int:
    if not completed:
        return 0
    if minutes <= 15:
        return 1
    if minutes <= 30:
        return 2
    if minutes <= 50:
        return 3
    return 4


def review_heatmap(
    store: dict[str, Any],
    schedule: list[dict[str, Any]],
    today: date,
    days: int = 365,
) -> list[dict[str, Any]]:
    """Build an ascending `days`-length daily heatmap ending on `today`."""
    if days <= 0:
        return []

    start_date = today - timedelta(days=days - 1)
    by_date: dict[str, dict[str, Any]] = {}
    for row in schedule or ():
        if not isinstance(row, dict):
            continue
        row_date = _parse_iso_date(row.get("date"))
        if row_date is None or row_date < start_date or row_date > today:
            continue
        by_date[row_date.isoformat()] = row

    cells: list[dict[str, Any]] = []
    for offset in range(days):
        cur = start_date + timedelta(days=offset)
        cur_iso = cur.isoformat()
        row = by_date.get(cur_iso)
        if row is None:
            cells.append(
                {
                    "date": cur_iso,
                    "minutes": 0,
                    "sessions": 0,
                    "rest": False,
                    "completed": False,
                    "level": 0,
                }
            )
            continue

        completed = bool(row.get("completed"))
        is_rest = row.get("kind") == "rest"
        if not completed:
            cells.append(
                {
                    "date": cur_iso,
                    "minutes": 0,
                    "sessions": 0,
                    "rest": is_rest,
                    "completed": False,
                    "level": 0,
                }
            )
            continue

        mains = row.get("mains") or []
        extras = row.get("extras") or []
        sessions = len(mains) + len(extras)
        if sessions == 0:
            sessions = 1
        total_sec = _row_duration_sec(row)
        minutes = max(1, int(round(total_sec / 60))) if total_sec > 0 else 0
        cells.append(
            {
                "date": cur_iso,
                "minutes": minutes,
                "sessions": sessions,
                "rest": is_rest,
                "completed": True,
                "level": _heatmap_level(True, minutes),
            }
        )

    return cells
