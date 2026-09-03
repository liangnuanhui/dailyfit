"""Store migrations.

Each migration bumps ``store["version"]``. ``load_store`` runs pending ones and
persists the result, so a migration must be idempotent and must never change
what the calendar shows.
"""

from __future__ import annotations

from typing import Any

STORE_VERSION = 3


def consuming_slots(schedule: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    """
    ``(date, trackId, index)`` for every course pulled off a track queue.

    ``index`` is the position inside that track's queue: the Nth course drawn from a
    track is ``queue[N]``. A 并课 date appears once per course it pulls; history rows
    never consume.
    """
    from app.schedule import row_mains

    counters: dict[str, int] = {}
    out: list[tuple[str, str, int]] = []
    for row in schedule:
        if row.get("fromHistory") or not row.get("consumesTrack", True):
            continue
        # A 并课 day consumes several slots, so it appears here more than once.
        for entry in row_mains(row):
            tid = entry.get("trackId")
            if not tid:
                continue
            idx = counters.get(tid, 0)
            counters[tid] = idx + 1
            out.append((row["date"], tid, idx))
    return out


def migrate_date_pins_to_queue(store: dict[str, Any]) -> dict[str, int]:
    """
    v1 → v2: stop pinning swapped videos to dates; bake them into the queues.

    v1 recorded a 交换 (and 改主课 · 推进 Track) as ``days[D].mainOverrideVideoId``
    with ``consumeTrack: true`` — the video anchored to a *date* while the queue
    slot it displaced stayed wherever the simulation put it. 休息/顺延 shifts the
    *queue*, so resting a pinned day dropped its video and slid the counterpart
    slot forward, showing it twice.

    Writing the currently displayed video into the slot that day consumes makes
    the queue itself the single source of order, so the pins can go. Freestyle
    days (``consumeTrack: false``) keep their override — a custom main genuinely
    belongs to a date and consumes no slot.

    The calendar is identical before and after; only the representation changes.
    """
    from app.schedule import build_forward_schedule

    days = store.get("days") or {}
    tracks = store.get("tracks", {})

    # Which slot each date consumed never depended on the pins: a pinned day still
    # ate its slot. So the current simulation gives the same mapping v1 used, and
    # the video v1 *showed* is simply the pin, falling back to the slot.
    slots = consuming_slots(build_forward_schedule(store))
    slots_written = 0
    for date_str, tid, idx in slots:
        rec = days.get(date_str) or {}
        if rec.get("consumeTrack") is not True:
            continue
        pinned = rec.get("mainOverrideVideoId")
        queue = tracks.get(tid, {}).get("queue") or []
        if not pinned or idx >= len(queue) or queue[idx] == pinned:
            continue
        queue[idx] = pinned
        slots_written += 1

    pins_dropped = 0
    for rec in days.values():
        if rec.get("consumeTrack") is True and rec.get("mainOverrideVideoId"):
            rec["mainOverrideVideoId"] = None
            rec["consumeTrack"] = None
            pins_dropped += 1

    return {"slotsWritten": slots_written, "pinsDropped": pins_dropped}


def migrate_namespace_video_ids(store: dict[str, Any]) -> dict[str, int]:
    """
    v2 → v3: prefix every video and playlist id with the provider that owns it.

    A bare id could only ever mean YouTube. Once the library also holds bilibili,
    the key has to say where the video came from — you cannot tell an 11-char
    YouTube id from a ``BV`` id by shape in any way worth betting the calendar on,
    and 分P ids (``BV1x?p=2``) have no YouTube analogue at all.

    Only the spelling of the ids changes. Queue order, day overrides and extras
    all keep pointing at the same videos, so the calendar is identical.
    """
    from app.providers.base import DEFAULT_PROVIDER, SEP, make_id

    def ns(value: Any) -> Any:
        if not isinstance(value, str) or not value or SEP in value:
            return value
        return make_id(DEFAULT_PROVIDER, value)

    stats = {"videos": 0, "playlists": 0, "queued": 0, "overrides": 0, "extras": 0}

    library = store.setdefault("library", {})
    videos = library.get("videos") or {}
    renamed: dict[str, dict[str, Any]] = {}
    for old_id, video in videos.items():
        new_id = ns(old_id)
        rec = {**video, "id": new_id}
        provider, native = (new_id.split(SEP, 1) + [""])[:2] if SEP in new_id else (DEFAULT_PROVIDER, new_id)
        rec["provider"] = provider
        rec["nativeId"] = native
        rec["playlistId"] = ns(rec.get("playlistId"))
        renamed[new_id] = rec
        if new_id != old_id:
            stats["videos"] += 1
    library["videos"] = renamed

    playlists = library.get("playlists") or {}
    library["playlists"] = {}
    for old_pid, pl in playlists.items():
        new_pid = ns(old_pid)
        library["playlists"][new_pid] = {
            **pl,
            "id": new_pid,
            "videoIds": [ns(v) for v in (pl.get("videoIds") or [])],
        }
        if new_pid != old_pid:
            stats["playlists"] += 1

    for track in (store.get("tracks") or {}).values():
        queue = track.get("queue") or []
        for i, vid in enumerate(queue):
            new = ns(vid)
            if new != vid:
                queue[i] = new
                stats["queued"] += 1

    for day in (store.get("days") or {}).values():
        override = day.get("mainOverrideVideoId")
        if override:
            new = ns(override)
            if new != override:
                day["mainOverrideVideoId"] = new
                stats["overrides"] += 1
        for extra in day.get("extras") or []:
            for key in ("id", "videoId"):
                val = extra.get(key)
                if val:
                    new = ns(val)
                    if new != val:
                        extra[key] = new
                        stats["extras"] += 1

    return stats


def run_migrations(store: dict[str, Any]) -> dict[str, Any] | None:
    """Apply pending migrations in order. Returns stats, or None if up to date."""
    version = int(store.get("version") or 1)
    if version >= STORE_VERSION:
        return None
    stats: dict[str, Any] = {"from": version, "to": STORE_VERSION}
    if version < 2:
        stats["dropDatePins"] = migrate_date_pins_to_queue(store)
    if version < 3:
        stats["namespaceIds"] = migrate_namespace_video_ids(store)
    store["version"] = STORE_VERSION
    return stats
