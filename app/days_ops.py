"""Day-level operations: swap calendar days."""

from __future__ import annotations

from typing import Any

from app.models import ensure_day
from app.keywords import refine_keywords
from app.settle import SettledDayError, is_settled
from app.schedule import (
    build_schedule,
    extra_video_id,
    fetch_and_fill_extra,
    find_day,
    hydrate_extra,
    ensure_extra_duration,
    track_slots,
)


class DuplicateExtra(ValueError):
    pass


def replace_day_extras(store: dict[str, Any], extras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Replace extras with library/title hydration only — never hit YouTube."""
    return [ensure_extra_duration(hydrate_extra(store, ex)) for ex in extras or []]


def add_day_extra(store: dict[str, Any], date_str: str, extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fetch metadata, reject the same video twice on one day, then append."""
    day = ensure_day(store, date_str)
    filled = fetch_and_fill_extra(store, extra)
    title = (filled.get("title") or "").strip()
    if title and not _looks_like_url_title(title) and not filled.get("keywords"):
        filled["keywords"] = refine_keywords(title)
    vid = extra_video_id(filled)
    if vid:
        for existing in day.get("extras") or []:
            if extra_video_id(existing) == vid:
                raise DuplicateExtra("该视频已加练")
    day.setdefault("extras", []).append(filled)
    if vid and filled.get("title") and not _looks_like_url_title(filled.get("title")):
        lib = store.setdefault("library", {}).setdefault("videos", {})
        prev = lib.get(vid, {})
        lib[vid] = {
            **prev,
            "id": vid,
            "title": filled.get("title") or prev.get("title"),
            "url": filled.get("url") or prev.get("url"),
            "durationSec": filled.get("durationSec")
            if filled.get("durationSec") is not None
            else prev.get("durationSec"),
            "keywords": filled.get("keywords") or prev.get("keywords") or [],
            "dayLabel": filled.get("dayLabel")
            if filled.get("dayLabel") is not None
            else prev.get("dayLabel"),
            "sourceName": filled.get("sourceName") or prev.get("sourceName") or "加练",
        }
    return filled


def _looks_like_url_title(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    t = value.strip().lower()
    from app.providers import looks_like_url

    return looks_like_url(value)


def _default_rec(date_str: str) -> dict[str, Any]:
    return {
        "date": date_str,
        "status": "planned",
        "restReason": "",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "consumeTrack": None,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }


def _consumes_slot(row: dict[str, Any] | None) -> bool:
    """True when this day pulls one item off a track queue."""
    if not row or row.get("fromHistory"):
        return False
    return bool(row.get("trackId")) and row.get("consumesTrack", True)


# Day-level facts. These belong to the *date* and never travel with a course.
_DAY_MARKS = (
    "status",
    "restReason",
    "shiftSchedule",
    "mainOverrideVideoId",
    "consumeTrack",
    "completed",
    "completedAt",
)


def _swap_day_marks(store: dict[str, Any], date_a: str, date_b: str) -> None:
    """Move 休息 / 跳过 / 自定义主课 / 完成 between two dates. Extras and notes stay."""
    a = ensure_day(store, date_a)
    b = ensure_day(store, date_b)
    blank = _default_rec("")
    for key in _DAY_MARKS:
        a[key], b[key] = b.get(key, blank[key]), a.get(key, blank[key])


def _slots(schedule: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    from app.migrations import consuming_slots

    return consuming_slots(schedule)


def _queue_slot(store: dict[str, Any], tid: str, idx: int) -> tuple[list[Any], int] | None:
    """第 ``idx`` 格课落在哪一遍的哪个位置：``(那一遍的 queue, 下标)``。

    ``idx`` 数的是**模拟吃掉的第几格**，而队列现在分了遍（store v4），所以这里要
    把它翻译成「某一遍的 queue 里的某个下标」。轨道只有一遍时，就是老的 ``queue[idx]``。
    """
    slots = track_slots((store.get("tracks", {}).get(tid) or {}))
    return slots[idx] if 0 <= idx < len(slots) else None


def _videos_in_range(
    store: dict[str, Any], schedule: list[dict[str, Any]], start: str, end: str
) -> list[str]:
    out = []
    for date_str, tid, idx in _slots(schedule):
        if start <= date_str <= end:
            slot = _queue_slot(store, tid, idx)
            if slot is not None:
                queue, pos = slot
                out.append(queue[pos])
    return out


def _write_videos_in_range(
    store: dict[str, Any],
    schedule: list[dict[str, Any]],
    start: str,
    end: str,
    videos: list[str],
) -> None:
    targets = [t for t in _slots(schedule) if start <= t[0] <= end]
    for (date_str, tid, idx), vid in zip(targets, videos):
        slot = _queue_slot(store, tid, idx)
        if slot is not None:
            queue, pos = slot
            queue[pos] = vid


def swap_days(store: dict[str, Any], date_a: str, date_b: str) -> dict[str, Any]:
    """
    Exchange what two dates show.

    A course lives in a track queue, not on a date, so swapping two training days
    swaps the two *queue entries*. Nothing is pinned to a date, which is what lets
    休息/顺延 keep working afterwards: it still just skips one slot and everything
    slides intact.

    When one side is a 休息 / 跳过 / 自定义主课 day, that day-level marker moves to
    the other date and the courses between the two dates rotate by one, so only the
    two chosen dates change and every course in between stays put. 加练 and notes
    belong to the date and never move.
    """
    if date_a == date_b:
        raise ValueError("不能与自己交换")
    # P5-A：已经过去的日子是记录，不是推导，交换就是回头改它（spec P5 §6）。
    settled = [d for d in sorted((date_a, date_b)) if is_settled(store, d)]
    if settled:
        raise SettledDayError(f"{'、'.join(settled)} 已经过去了，不能再和别的日子交换")

    early, late = sorted((date_a, date_b))
    schedule = build_schedule(store)
    row_early = find_day(schedule, early)
    row_late = find_day(schedule, late)
    # "swap 2 courses with 1" has no single sensible meaning — ask rather than guess.
    for row in (row_early, row_late):
        if (row or {}).get("coursesConsumed", 0) > 1:
            raise ValueError(f"{row['date']} 并了课，先拆开再交换")
    early_consumed = _consumes_slot(row_early)
    late_consumed = _consumes_slot(row_late)

    if early_consumed and late_consumed:
        slots = {d: (tid, idx) for d, tid, idx in _slots(schedule)}
        tid_a, idx_a = slots[early]
        tid_b, idx_b = slots[late]
        slot_a = _queue_slot(store, tid_a, idx_a)
        slot_b = _queue_slot(store, tid_b, idx_b)
        if slot_a is None or slot_b is None:
            raise ValueError("这一天的课不在队列里，无法交换")
        (qa, pos_a), (qb, pos_b) = slot_a, slot_b
        qa[pos_a], qb[pos_b] = qb[pos_b], qa[pos_a]
        return store

    before = _videos_in_range(store, schedule, early, late)
    _swap_day_marks(store, early, late)

    if early_consumed != late_consumed and before:
        # The rest marker moved across the window: rotate the courses to match, so
        # only the two chosen dates change and the days between keep their course.
        rotated = before[1:] + before[:1] if early_consumed else before[-1:] + before[:-1]
        _write_videos_in_range(store, build_schedule(store), early, late, rotated)

    return store


def set_day_course(store: dict[str, Any], date_str: str, video_id: str) -> bool:
    """
    Replace the course this date pulls off its track queue. False if it pulls none.

    On a 并课 day this targets the first course.

    已固定的日子不走这里（P5-A）：那一天的课记在它自己的 ``settled`` 上，改课表里的
    那一格改不到它，只会悄悄改掉一格已经发出去的课表。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，改它的课请改那一天的记录")
    schedule = build_schedule(store)
    row = find_day(schedule, date_str)
    if not _consumes_slot(row):
        return False
    for d, tid, idx in _slots(schedule):
        if d != date_str:
            continue
        slot = _queue_slot(store, tid, idx)
        if slot is None:
            return False
        queue, pos = slot
        queue[pos] = video_id
        return True
    return False


def normalize_day_pin(store: dict[str, Any], date_str: str) -> None:
    """
    Enforce the invariant: a date never pins a course that also eats a queue slot.

    Such a pin is what used to break 休息/顺延 — the queue slid but the pinned video
    stayed behind on its date and was dropped. 改主课 · 推进 Track now edits the
    program itself; only 自定义主课 (which consumes nothing) stays on the date.
    """
    day = (store.get("days") or {}).get(date_str) or {}
    if is_settled(store, date_str):
        return
    vid = day.get("mainOverrideVideoId")
    if day.get("consumeTrack") is not True or not vid:
        return
    day["mainOverrideVideoId"] = None
    day["consumeTrack"] = None
    set_day_course(store, date_str, vid)
