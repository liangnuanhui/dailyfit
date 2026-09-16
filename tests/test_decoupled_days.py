"""天是天、视频是视频：a course lives in a track queue, never pinned to a date."""

from copy import deepcopy

from app.days_ops import set_day_course, swap_days
from app.migrations import STORE_VERSION, consuming_slots, run_migrations
from app.schedule import build_schedule, find_day, track_queue

from tests.test_schedule import base_store


def shown(store, date_str):
    row = find_day(build_schedule(store), date_str)
    return (row.get("main") or {}).get("id") if row else None


def kinds(store):
    return {r["date"]: r["kind"] for r in build_schedule(store)}


def course_sequence(store):
    return [
        (r.get("main") or {}).get("id")
        for r in build_schedule(store)
        if r["kind"] == "workout"
    ]


def rest(store, date_str, *, shift=True):
    store["days"][date_str] = {
        "date": date_str,
        "status": "rest",
        "restReason": "休息",
        "shiftSchedule": shift,
        "mainOverrideVideoId": None,
        "consumeTrack": None,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }


def test_swap_reorders_the_queue_and_pins_nothing():
    store = base_store()
    assert (shown(store, "2026-07-24"), shown(store, "2026-07-25")) == ("yt:b1", "yt:a1")

    swap_days(store, "2026-07-24", "2026-07-25")

    assert (shown(store, "2026-07-24"), shown(store, "2026-07-25")) == ("yt:a1", "yt:b1")
    # the swap lives in the queues, not on the dates
    assert track_queue(store["tracks"]["B"])[0] == "yt:a1"
    assert track_queue(store["tracks"]["A"])[0] == "yt:b1"
    for rec in store["days"].values():
        assert rec.get("mainOverrideVideoId") is None


def test_rest_after_swap_defers_the_swapped_course():
    """The bug this model exists to kill: a swapped day could not be deferred."""
    store = base_store()
    swap_days(store, "2026-07-25", "2026-07-26")
    before = course_sequence(store)
    swapped_in = shown(store, "2026-07-25")

    rest(store, "2026-07-25")

    assert kinds(store)["2026-07-25"] == "rest"
    # the course that sat on the 25th moved to the 26th — not dropped, not duplicated
    assert shown(store, "2026-07-26") == swapped_in
    assert course_sequence(store) == before
    assert len(set(before)) == len(before)


def test_swap_after_rest_still_swaps_the_right_two_days():
    store = base_store()
    rest(store, "2026-07-25")
    a, b = shown(store, "2026-07-26"), shown(store, "2026-07-27")

    swap_days(store, "2026-07-26", "2026-07-27")

    assert shown(store, "2026-07-26") == b
    assert shown(store, "2026-07-27") == a
    assert kinds(store)["2026-07-25"] == "rest"


def test_swapping_a_workout_with_a_rest_moves_only_those_two_days():
    store = base_store()
    rest(store, "2026-07-27")
    before = {d: shown(store, d) for d in ("2026-07-24", "2026-07-25", "2026-07-26")}

    swap_days(store, "2026-07-24", "2026-07-27")

    k = kinds(store)
    assert k["2026-07-24"] == "rest"
    assert k["2026-07-27"] == "workout"
    # the course from the 24th lands on the 27th
    assert shown(store, "2026-07-27") == before["2026-07-24"]
    # the days in between keep exactly the course they already had
    assert shown(store, "2026-07-25") == before["2026-07-25"]
    assert shown(store, "2026-07-26") == before["2026-07-26"]


def test_swap_is_reversible():
    store = base_store()
    before = course_sequence(store)
    swap_days(store, "2026-07-24", "2026-07-27")
    swap_days(store, "2026-07-24", "2026-07-27")
    assert course_sequence(store) == before


def test_set_day_course_edits_the_queue_slot():
    store = base_store()
    store["library"]["videos"]["yt:x9"] = {
        "id": "yt:x9",
        "title": "X9",
        "url": "https://youtu.be/x9",
        "durationSec": 900,
        "keywords": [],
        "dayLabel": None,
        "sourceName": "",
    }
    assert set_day_course(store, "2026-07-25", "yt:x9") is True
    assert track_queue(store["tracks"]["A"])[0] == "yt:x9"
    assert shown(store, "2026-07-25") == "yt:x9"

    rest(store, "2026-07-25")
    assert set_day_course(store, "2026-07-25", "yt:x9") is False


def test_swapped_in_course_keeps_its_own_series_on_the_label():
    store = base_store()
    swap_days(store, "2026-07-24", "2026-07-25")
    row = find_day(build_schedule(store), "2026-07-24")
    # a1 belongs to series A but now sits in a B-track slot — the label follows the
    # video, not the slot it was drawn from
    assert row["trackId"] == "B"
    assert row["main"]["id"] == "yt:a1"
    assert row["displayLabel"] == "A Day1"


# --- v1 → v2 migration -------------------------------------------------------


def pinned_store():
    """A v1 store where 7/24 and 7/25 were swapped the old way: pinned to dates."""
    store = base_store()
    store["version"] = 1
    for date_str, vid in (("2026-07-24", "yt:a1"), ("2026-07-25", "yt:b1")):
        store["days"][date_str] = {
            "date": date_str,
            "status": "planned",
            "restReason": "",
            "shiftSchedule": True,
            "mainOverrideVideoId": vid,
            "consumeTrack": True,
            "extras": [],
            "completed": False,
            "completedAt": None,
            "note": "",
        }
    return store


def test_migration_shows_what_v1_showed():
    """
    The invariant: every date keeps the video it displayed under v1.

    v1 rendered a pinned day as ``mainOverrideVideoId``; v2 has no pins, so the
    migration must have moved that video into the slot the date consumes.
    """
    store = pinned_store()
    pinned = {
        d: rec["mainOverrideVideoId"]
        for d, rec in store["days"].items()
        if rec.get("consumeTrack") is True and rec.get("mainOverrideVideoId")
    }
    assert pinned  # fixture really is pinned

    stats = run_migrations(store)

    assert stats["from"] == 1 and stats["to"] == STORE_VERSION
    for date_str, vid in pinned.items():
        assert shown(store, date_str) == vid


def test_migration_drops_pins_and_bakes_them_into_the_queues():
    store = pinned_store()
    run_migrations(store)

    assert store["version"] == STORE_VERSION
    for rec in store["days"].values():
        assert rec["mainOverrideVideoId"] is None
        assert rec["consumeTrack"] is None
    assert track_queue(store["tracks"]["B"])[0] == "yt:a1"
    assert track_queue(store["tracks"]["A"])[0] == "yt:b1"


def test_migration_makes_a_previously_pinned_day_deferrable():
    """Before v2, resting a pinned day dropped its course and duplicated another."""
    store = pinned_store()
    run_migrations(store)
    parked = shown(store, "2026-07-25")

    rest(store, "2026-07-25")

    assert shown(store, "2026-07-26") == parked
    seq = course_sequence(store)
    assert len(set(seq)) == len(seq)


def test_migration_is_idempotent():
    store = pinned_store()
    run_migrations(store)
    once = deepcopy(store)
    assert run_migrations(store) is None
    assert store == once


def test_freestyle_days_keep_their_date_bound_video():
    """自定义主课 consumes no slot, so it genuinely belongs to the date."""
    store = base_store()
    store["version"] = 1
    store["library"]["videos"]["yt:x1"] = {
        "id": "yt:x1",
        "title": "X1",
        "url": "https://youtu.be/x1",
        "durationSec": 500,
        "keywords": [],
        "dayLabel": None,
        "sourceName": "",
    }
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "planned",
        "restReason": "",
        "shiftSchedule": True,
        "mainOverrideVideoId": "yt:x1",
        "consumeTrack": False,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    run_migrations(store)

    assert store["days"]["2026-07-24"]["mainOverrideVideoId"] == "yt:x1"
    assert store["days"]["2026-07-24"]["consumeTrack"] is False
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["kind"] == "custom"
    assert row["consumesTrack"] is False


def test_consuming_slots_index_each_track_in_order():
    store = base_store()
    slots = consuming_slots(build_schedule(store))
    per_track = {}
    for _date, tid, idx in slots:
        assert idx == per_track.get(tid, 0)
        per_track[tid] = idx + 1
    # rest days consume nothing
    rest(store, "2026-07-25")
    dates = [d for d, _t, _i in consuming_slots(build_schedule(store))]
    assert "2026-07-25" not in dates
