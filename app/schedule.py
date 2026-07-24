"""Derive calendar from tracks + day overrides."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any


def parse_date(s: str) -> date:
    return date.fromisoformat(s)


def fmt_date_cn(d: date) -> str:
    wd = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return f"{d.month}月{d.day}日（{wd[d.weekday()]}）"


def video_view(store: dict[str, Any], video_id: str | None) -> dict[str, Any] | None:
    if not video_id:
        return None
    v = store.get("library", {}).get("videos", {}).get(video_id)
    if not v:
        return {
            "id": video_id,
            "title": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "durationSec": None,
            "keywords": [],
            "dayLabel": None,
            "sourceName": "",
        }
    return v


def day_record(store: dict[str, Any], d: date) -> dict[str, Any]:
    return store.get("days", {}).get(d.isoformat(), {})


def is_rest(rec: dict[str, Any]) -> bool:
    return rec.get("status") == "rest"


def is_completed(rec: dict[str, Any]) -> bool:
    return bool(rec.get("completed"))


def build_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = 400,
    until: date | None = None,
) -> list[dict[str, Any]]:
    """
    Simulate calendar from startDate.
    Rest days with shiftSchedule (default True) do not consume track queues.
    Work days pull next item from alternating tracks in settings.trackOrder.
    """
    settings = store.get("settings", {})
    start = parse_date(settings.get("startDate", "2026-07-24"))
    order: list[str] = list(settings.get("trackOrder", ["B", "A"]))
    tracks = store.get("tracks", {})

    # working cursors (index into queue)
    cursors = {tid: int(tracks.get(tid, {}).get("cursor", 0)) for tid in order}
    queues = {tid: list(tracks.get(tid, {}).get("queue", [])) for tid in order}

    out: list[dict[str, Any]] = []
    d = start
    workout_i = 0
    end_limit = until or (start + timedelta(days=horizon_days))
    safety = 0

    def tracks_exhausted() -> bool:
        return all(cursors.get(tid, 0) >= len(queues.get(tid, [])) for tid in order)

    while d <= end_limit and safety < horizon_days + 50:
        safety += 1
        rec = day_record(store, d)
        date_str = d.isoformat()

        if is_rest(rec):
            out.append(
                {
                    "date": date_str,
                    "dateLabel": fmt_date_cn(d),
                    "kind": "rest",
                    "status": "rest",
                    "restReason": rec.get("restReason") or "休息",
                    "trackId": None,
                    "trackName": None,
                    "main": None,
                    "extras": list(rec.get("extras") or []),
                    "completed": is_completed(rec),
                    "completedAt": rec.get("completedAt"),
                    "note": rec.get("note") or "",
                    "shiftSchedule": rec.get("shiftSchedule", True),
                }
            )
            d += timedelta(days=1)
            continue

        # if all tracks done, stop unless there are future day records with overrides/extras
        if tracks_exhausted():
            if rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"):
                main = video_view(store, rec.get("mainOverrideVideoId"))
                out.append(
                    {
                        "date": date_str,
                        "dateLabel": fmt_date_cn(d),
                        "kind": "custom",
                        "status": rec.get("status") or "planned",
                        "restReason": "",
                        "trackId": None,
                        "trackName": None,
                        "main": main,
                        "extras": list(rec.get("extras") or []),
                        "completed": is_completed(rec),
                        "completedAt": rec.get("completedAt"),
                        "note": rec.get("note") or "",
                        "shiftSchedule": True,
                    }
                )
                d += timedelta(days=1)
                continue
            break

        # pick track with remaining items, alternating preferred order
        chosen = None
        # try preferred slot from workout_i
        preferred = order[workout_i % len(order)]
        candidates = [preferred] + [t for t in order if t != preferred]
        for tid in candidates:
            q = queues.get(tid, [])
            c = cursors.get(tid, 0)
            if c < len(q):
                chosen = tid
                break

        if chosen is None:
            break

        vid = queues[chosen][cursors[chosen]]
        cursors[chosen] = cursors[chosen] + 1
        workout_i += 1

        override = rec.get("mainOverrideVideoId")
        main_id = override or vid
        main = video_view(store, main_id)
        track_name = tracks.get(chosen, {}).get("name", chosen)

        status = "completed" if is_completed(rec) else (rec.get("status") or "planned")
        out.append(
            {
                "date": date_str,
                "dateLabel": fmt_date_cn(d),
                "kind": "workout",
                "status": status,
                "restReason": "",
                "trackId": chosen,
                "trackName": track_name,
                "scheduledVideoId": vid,
                "main": main,
                "extras": list(rec.get("extras") or []),
                "completed": is_completed(rec),
                "completedAt": rec.get("completedAt"),
                "note": rec.get("note") or "",
                "shiftSchedule": True,
            }
        )
        d += timedelta(days=1)

    return out


def track_progress(store: dict[str, Any], schedule: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compute remaining items and next video per track based on completed workouts."""
    schedule = schedule if schedule is not None else build_schedule(store)
    order = store.get("settings", {}).get("trackOrder", ["B", "A"])
    tracks = store.get("tracks", {})
    # count how many workout slots consumed per track up to last completed / all past?
    # Progress for "next" = first non-completed workout for that track in schedule
    result = {}
    for tid in tracks:
        q = tracks[tid].get("queue", [])
        name = tracks[tid].get("name", tid)
        # count completed workouts assigned to this track
        done = sum(
            1
            for row in schedule
            if row.get("trackId") == tid and row.get("completed")
        )
        # also count planned past? only completed advances "done" for display remaining
        # For preview remaining: use simulation cursor = number of workout rows for track that are completed OR before today?
        # Simpler: remaining = len(q) - number of workout rows already placed for track that are completed
        # Actually placed rows for track = min(len(q), count of non-rest consuming)
        placed = sum(1 for row in schedule if row.get("trackId") == tid)
        # next uncompleted
        next_row = next(
            (
                row
                for row in schedule
                if row.get("trackId") == tid and not row.get("completed")
            ),
            None,
        )
        result[tid] = {
            "id": tid,
            "name": name,
            "queueLen": len(q),
            "completedCount": done,
            "placedCount": placed,
            "remaining": max(0, len(q) - done),
            "next": next_row,
            "percent": round(100 * done / len(q), 1) if q else 0,
        }
    # preserve order
    ordered = {tid: result[tid] for tid in order if tid in result}
    for tid in result:
        if tid not in ordered:
            ordered[tid] = result[tid]
    return ordered


def review_weeks(store: dict[str, Any], n: int = 12) -> list[dict[str, Any]]:
    """Aggregate completed sessions and duration for last n ISO weeks (Mon-start)."""
    schedule = build_schedule(store)
    today = date.today()
    # map date -> duration
    by_day: dict[str, dict[str, int]] = {}
    for row in schedule:
        if not row.get("completed"):
            continue
        secs = 0
        main = row.get("main") or {}
        if main.get("durationSec"):
            secs += int(main["durationSec"])
        for ex in row.get("extras") or []:
            if ex.get("durationSec"):
                secs += int(ex["durationSec"])
        by_day[row["date"]] = {
            "sessions": 1 + len(row.get("extras") or []),
            "mainSessions": 1,
            "durationSec": secs,
        }

    # build n weeks ending this week
    # Monday of current week
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for i in range(n - 1, -1, -1):
        start = monday - timedelta(days=7 * i)
        end = start + timedelta(days=6)
        sessions = 0
        main_sessions = 0
        duration = 0
        d = start
        while d <= end:
            key = d.isoformat()
            if key in by_day:
                sessions += by_day[key]["sessions"]
                main_sessions += by_day[key]["mainSessions"]
                duration += by_day[key]["durationSec"]
            d += timedelta(days=1)
        weeks.append(
            {
                "weekStart": start.isoformat(),
                "weekEnd": end.isoformat(),
                "label": f"W{n - i}" if i else "今",
                "sessions": sessions,
                "mainSessions": main_sessions,
                "durationSec": duration,
            }
        )
    # fix labels: last is 今, others W1.. from oldest
    for i, w in enumerate(weeks):
        w["label"] = "今" if i == len(weeks) - 1 else f"W{i + 1}"
    return weeks


def find_day(schedule: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    return next((r for r in schedule if r["date"] == date_str), None)
