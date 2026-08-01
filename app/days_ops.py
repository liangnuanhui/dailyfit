"""Day-level operations: swap calendar days."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.models import ensure_day
from app.schedule import build_schedule, find_day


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


def snapshot_day(
    store: dict[str, Any],
    date_str: str,
    schedule: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Capture what the user sees on a date (for swap)."""
    schedule = schedule if schedule is not None else build_schedule(store)
    row = find_day(schedule, date_str)
    rec = store.get("days", {}).get(date_str) or _default_rec(date_str)

    if not row:
        return {
            "kind": "empty",
            "extras": list(rec.get("extras") or []),
            "note": rec.get("note") or "",
            "completed": bool(rec.get("completed")),
            "completedAt": rec.get("completedAt"),
            "restReason": "",
            "videoId": None,
            "status": rec.get("status") or "planned",
            "consumeTrack": rec.get("consumeTrack"),
        }

    if row.get("kind") == "rest":
        shift = row.get("shiftSchedule", True)
        if shift is None:
            shift = True
        return {
            "kind": "rest",
            "extras": list(row.get("extras") or []),
            "note": row.get("note") or "",
            "completed": False,
            "completedAt": None,
            "restReason": row.get("restReason") or rec.get("restReason") or "休息",
            "videoId": None,
            "status": "rest",
            # Skip-rest consumes a track slot; defer-rest does not
            "consumeTrack": shift is False,
            "shiftSchedule": shift is not False,
        }

    main = row.get("main") or {}
    # Preserve freestyle vs track-slot when swapping
    consumes = row.get("consumesTrack")
    if consumes is None:
        consumes = row.get("kind") != "custom"
    return {
        "kind": "workout" if consumes else "custom",
        "extras": list(row.get("extras") or []),
        "note": row.get("note") or "",
        "completed": bool(row.get("completed")),
        "completedAt": row.get("completedAt"),
        "restReason": "",
        "videoId": main.get("id") or row.get("scheduledVideoId"),
        "status": "completed" if row.get("completed") else "planned",
        "consumeTrack": bool(consumes),
    }


def apply_snapshot(store: dict[str, Any], date_str: str, snap: dict[str, Any]) -> None:
    day = ensure_day(store, date_str)
    day["extras"] = deepcopy(snap.get("extras") or [])
    day["note"] = snap.get("note") or ""
    day["shiftSchedule"] = True

    kind = snap.get("kind") or "empty"
    if kind == "rest":
        day["status"] = "rest"
        day["restReason"] = snap.get("restReason") or "休息"
        day["mainOverrideVideoId"] = None
        day["consumeTrack"] = False
        # Prefer explicit shiftSchedule; fall back to consumeTrack (skip = no shift)
        if "shiftSchedule" in snap and snap["shiftSchedule"] is not None:
            day["shiftSchedule"] = bool(snap["shiftSchedule"])
        elif snap.get("consumeTrack") is True:
            day["shiftSchedule"] = False
        else:
            day["shiftSchedule"] = True
        day["completed"] = False
        day["completedAt"] = None
        return

    if kind == "empty":
        day["status"] = "planned"
        day["restReason"] = ""
        day["mainOverrideVideoId"] = None
        day["consumeTrack"] = None
        day["completed"] = bool(snap.get("completed"))
        day["completedAt"] = snap.get("completedAt")
        return

    # workout / custom — pin video so swap survives reflow
    day["status"] = "completed" if snap.get("completed") else "planned"
    day["restReason"] = ""
    day["mainOverrideVideoId"] = snap.get("videoId")
    # Default True for normal track workouts; freestyle snaps pass consumeTrack=False
    if "consumeTrack" in snap and snap["consumeTrack"] is not None:
        day["consumeTrack"] = bool(snap["consumeTrack"])
    else:
        day["consumeTrack"] = kind != "custom"
    day["completed"] = bool(snap.get("completed"))
    day["completedAt"] = snap.get("completedAt") if snap.get("completed") else None


def swap_days(store: dict[str, Any], date_a: str, date_b: str) -> dict[str, Any]:
    if date_a == date_b:
        raise ValueError("不能与自己交换")
    # One simulation for both sides (swap is view-based)
    schedule = build_schedule(store)
    snap_a = snapshot_day(store, date_a, schedule)
    snap_b = snapshot_day(store, date_b, schedule)
    apply_snapshot(store, date_a, snap_b)
    apply_snapshot(store, date_b, snap_a)
    return store
