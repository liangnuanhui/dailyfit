"""v2 → v3: bare ids become namespaced, and the calendar must not move.

The migration only respells ids. If a single reference is missed — a queue
entry, a day override, an extra — that video silently vanishes from the board,
so these tests compare the whole rendered schedule, not just the ids.

P6 删了轨道：这里验的是 v3 这一步，按 v3 的规则读日历（冻结的旧引擎
`app/legacy_tracks.py`），迁移只走到 v6（`run_migrations(stop_at=6)`）。
"""

from copy import deepcopy

from app.legacy_tracks import build_forward_schedule as build_schedule, track_queue
from app.migrations import run_migrations


def bare_store():
    """A v2 store, exactly as it was written before namespacing existed."""
    return {
        "version": 2,
        "settings": {"startDate": "2026-07-24", "trackOrder": ["B", "A"]},
        "library": {
            "videos": {
                "b1": {"id": "b1", "title": "B1", "url": "https://youtu.be/b1",
                       "durationSec": 600, "keywords": [], "dayLabel": 1,
                       "sourceName": "B", "playlistId": "PLb"},
                "a1": {"id": "a1", "title": "A1", "url": "https://youtu.be/a1",
                       "durationSec": 800, "keywords": [], "dayLabel": 1,
                       "sourceName": "A", "playlistId": "PLa"},
                "a2": {"id": "a2", "title": "A2", "url": "https://youtu.be/a2",
                       "durationSec": 900, "keywords": [], "dayLabel": 2,
                       "sourceName": "A", "playlistId": "PLa"},
                "x1": {"id": "x1", "title": "Freestyle", "url": "https://youtu.be/x1",
                       "durationSec": 300, "keywords": [], "dayLabel": None,
                       "sourceName": ""},
                "e1": {"id": "e1", "title": "Core", "url": "https://youtu.be/e1",
                       "durationSec": 420, "keywords": [], "dayLabel": None,
                       "sourceName": ""},
            },
            "playlists": {
                "PLa": {"id": "PLa", "title": "A list", "url": "u", "videoIds": ["a1", "a2"]},
                "PLb": {"id": "PLb", "title": "B list", "url": "u", "videoIds": ["b1"]},
            },
        },
        "tracks": {
            "A": {"id": "A", "name": "A", "queue": ["a1", "a2"], "cursor": 0},
            "B": {"id": "B", "name": "B", "queue": ["b1"], "cursor": 0},
        },
        "days": {
            "2026-07-25": {
                "date": "2026-07-25", "status": "completed", "shiftSchedule": True,
                "mainOverrideVideoId": "x1", "consumeTrack": False,
                "extras": [{"id": "e1", "videoId": "e1", "title": "Core", "durationSec": 420}],
                "completed": True, "completedAt": "2026-07-25T20:00:00", "note": "",
            }
        },
    }


def _rendered(store):
    """What the board actually shows — titles, not ids."""
    out = []
    for row in build_schedule(store):
        mains = row.get("mains") or ([row["main"]] if row.get("main") else [])
        out.append((
            row.get("date"),
            row.get("kind"),
            tuple((m.get("video") or {}).get("title") for m in mains),
            tuple(e.get("title") for e in row.get("extras") or []),
        ))
    return out


def test_every_reference_is_namespaced():
    store = bare_store()
    stats = run_migrations(store, stop_at=6)["namespaceIds"]

    assert sorted(store["library"]["videos"]) == ["yt:a1", "yt:a2", "yt:b1", "yt:e1", "yt:x1"]
    assert store["library"]["videos"]["yt:a1"]["id"] == "yt:a1"
    assert store["library"]["videos"]["yt:a1"]["provider"] == "yt"
    assert store["library"]["videos"]["yt:a1"]["nativeId"] == "a1"
    assert store["library"]["videos"]["yt:a1"]["playlistId"] == "yt:PLa"
    assert sorted(store["library"]["playlists"]) == ["yt:PLa", "yt:PLb"]
    assert store["library"]["playlists"]["yt:PLa"]["videoIds"] == ["yt:a1", "yt:a2"]
    assert track_queue(store["tracks"]["A"]) == ["yt:a1", "yt:a2"]
    day = store["days"]["2026-07-25"]
    assert day["mainOverrideVideoId"] == "yt:x1"
    assert day["extras"][0]["id"] == "yt:e1"
    assert day["extras"][0]["videoId"] == "yt:e1"
    assert stats == {"videos": 5, "playlists": 2, "queued": 3, "overrides": 1, "extras": 2}


def test_nothing_dangles():
    """Every id still points at a library entry — a missed rename shows up here."""
    store = bare_store()
    run_migrations(store, stop_at=6)
    library = store["library"]["videos"]
    for track in store["tracks"].values():
        for vid in track_queue(track):
            assert vid in library, vid
    for rec in store["days"].values():
        assert rec["mainOverrideVideoId"] in library
        for extra in rec["extras"]:
            assert extra["videoId"] in library


def test_calendar_is_unchanged():
    store = bare_store()
    before = _rendered(store)
    run_migrations(store, stop_at=6)
    assert _rendered(store) == before
    assert len(before) > 1


def test_is_idempotent():
    store = bare_store()
    run_migrations(store, stop_at=6)
    once = deepcopy(store)
    assert run_migrations(store, stop_at=6) is None
    assert store == once
    assert store["version"] == 6


def test_already_namespaced_ids_are_left_alone():
    """Someone re-running a partially migrated store must not get yt:yt:a1."""
    store = bare_store()
    store["tracks"]["A"]["queue"] = ["yt:a1", "a2"]
    store["version"] = 2
    run_migrations(store, stop_at=6)
    assert track_queue(store["tracks"]["A"]) == ["yt:a1", "yt:a2"]
