"""v1 → v2：交换不再钉在日期上，写进课表（`migrate_date_pins_to_queue`）。

P6 之前这个文件还钉着轨道模型下的交换、改课表里这一节。P6 删了轨道：交换改成两天各写
一次改主课视频（`tests/test_swap.py`、`tests/test_follow_playlists.py`），「改课表里这一节」
没有了。剩下的是 v1 → v2 这一步迁移本身——它仍在迁移链上，按 v1 / v2 的规则读日历
（冻结的旧引擎 `app/legacy_tracks.py`），只迁到 v6。
"""

from copy import deepcopy

from app.legacy_tracks import build_forward_schedule, consuming_slots, track_queue
from app.migrations import STORE_VERSION, run_migrations
from app.schedule import find_day


def v1_store():
    def video(vid, title, duration, day, source):
        return {"id": vid, "title": title, "url": f"https://youtu.be/{vid[3:]}",
                "durationSec": duration, "keywords": [], "dayLabel": day, "sourceName": source}

    return {
        "version": 1,
        "settings": {"startDate": "2026-07-24", "trackOrder": ["B", "A"]},
        "library": {
            "videos": {
                "yt:b1": video("yt:b1", "B1", 600, 1, "B"),
                "yt:b2": video("yt:b2", "B2", 700, 2, "B"),
                "yt:a1": video("yt:a1", "A1", 800, 1, "A"),
                "yt:a2": video("yt:a2", "A2", 900, 2, "A"),
            },
            "playlists": {},
        },
        "tracks": {
            "A": {"id": "A", "name": "A", "queue": ["yt:a1", "yt:a2"], "cursor": 0},
            "B": {"id": "B", "name": "B", "queue": ["yt:b1", "yt:b2"], "cursor": 0},
        },
        "days": {},
    }


def shown(store, date_str):
    row = find_day(build_forward_schedule(store), date_str)
    return (row.get("main") or {}).get("id") if row else None


def course_sequence(store):
    return [(r.get("main") or {}).get("id")
            for r in build_forward_schedule(store) if r["kind"] == "workout"]


def rest(store, date_str):
    store["days"][date_str] = {
        "date": date_str, "status": "rest", "restReason": "休息", "shiftSchedule": True,
        "mainOverrideVideoId": None, "consumeTrack": None, "extras": [],
        "completed": False, "completedAt": None, "note": "",
    }


def pinned_store():
    """A v1 store where 7/24 and 7/25 were swapped the old way: pinned to dates."""
    store = v1_store()
    for date_str, vid in (("2026-07-24", "yt:a1"), ("2026-07-25", "yt:b1")):
        store["days"][date_str] = {
            "date": date_str, "status": "planned", "restReason": "", "shiftSchedule": True,
            "mainOverrideVideoId": vid, "consumeTrack": True, "extras": [],
            "completed": False, "completedAt": None, "note": "",
        }
    return store


def test_migration_shows_what_v1_showed():
    """The invariant: every date keeps the video it displayed under v1."""
    store = pinned_store()
    pinned = {
        d: rec["mainOverrideVideoId"]
        for d, rec in store["days"].items()
        if rec.get("consumeTrack") is True and rec.get("mainOverrideVideoId")
    }
    assert pinned

    stats = run_migrations(store, stop_at=6)

    assert stats["from"] == 1 and stats["to"] == 6
    for date_str, vid in pinned.items():
        assert shown(store, date_str) == vid


def test_migration_drops_pins_and_bakes_them_into_the_queues():
    store = pinned_store()
    run_migrations(store, stop_at=6)

    for rec in store["days"].values():
        assert rec["mainOverrideVideoId"] is None
        assert rec["consumeTrack"] is None
    assert track_queue(store["tracks"]["B"])[0] == "yt:a1"
    assert track_queue(store["tracks"]["A"])[0] == "yt:b1"


def test_migration_makes_a_previously_pinned_day_deferrable():
    """Before v2, resting a pinned day dropped its course and duplicated another."""
    store = pinned_store()
    run_migrations(store, stop_at=6)
    parked = shown(store, "2026-07-25")

    rest(store, "2026-07-25")

    assert shown(store, "2026-07-26") == parked
    seq = course_sequence(store)
    assert len(set(seq)) == len(seq)


def test_migration_is_idempotent():
    store = pinned_store()
    run_migrations(store, stop_at=6)
    once = deepcopy(store)
    assert run_migrations(store, stop_at=6) is None
    assert store == once


def test_freestyle_days_keep_their_date_bound_video():
    """自定义主课 consumes no slot, so it genuinely belongs to the date."""
    store = v1_store()
    store["library"]["videos"]["yt:x1"] = {
        "id": "yt:x1", "title": "X1", "url": "https://youtu.be/x1", "durationSec": 500,
        "keywords": [], "dayLabel": None, "sourceName": "",
    }
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24", "status": "planned", "restReason": "", "shiftSchedule": True,
        "mainOverrideVideoId": "yt:x1", "consumeTrack": False, "extras": [],
        "completed": False, "completedAt": None, "note": "",
    }
    run_migrations(store, stop_at=6)

    assert store["days"]["2026-07-24"]["mainOverrideVideoId"] == "yt:x1"
    assert store["days"]["2026-07-24"]["consumeTrack"] is False
    row = find_day(build_forward_schedule(store), "2026-07-24")
    assert row["kind"] == "custom"
    assert row["consumesTrack"] is False


def test_a_v1_store_goes_all_the_way_to_followed_playlists():
    """整条链走到 v7：两条轨道没有来源片单（v1 的库里没有片单），不猜，记进统计。"""
    store = pinned_store()
    stats = run_migrations(store)
    assert store["version"] == STORE_VERSION and "tracks" not in store
    assert store["settings"]["playlistOrder"] == []
    assert {t["id"] for t in stats["tracksIntoPlaylists"]["unlinkedTracks"]} == {"A", "B"}


def test_consuming_slots_index_each_track_in_order():
    store = v1_store()
    slots = consuming_slots(build_forward_schedule(store))
    per_track = {}
    for _date, tid, idx in slots:
        assert idx == per_track.get(tid, 0)
        per_track[tid] = idx + 1
    rest(store, "2026-07-25")
    dates = [d for d, _t, _i in consuming_slots(build_forward_schedule(store))]
    assert "2026-07-25" not in dates
