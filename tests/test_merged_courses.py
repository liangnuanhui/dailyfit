"""并课：a date can pull several courses, the mirror of 休息 pulling none."""

from datetime import date

from app.days_ops import swap_days
from app.export_md import export_markdown
from app.migrations import consuming_slots
from app.schedule import (
    build_schedule,
    completed_duration_by_day,
    duration_in_range,
    find_day,
    track_progress,
)

from tests.test_decoupled_days import kinds, rest, shown
from tests.test_schedule import base_store


def merge(store, date_str, count):
    store["days"].setdefault(
        date_str,
        {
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
        },
    )
    store["days"][date_str]["courseCount"] = count


def full_sequence(store):
    """Every course in calendar order — a 并课 day contributes more than one."""
    return [
        m["video"]["id"]
        for r in build_schedule(store)
        if r["kind"] == "workout"
        for m in r["mains"]
    ]


def labels(store, date_str):
    row = find_day(build_schedule(store), date_str)
    return [m["label"] for m in row["mains"]]


def test_a_normal_day_holds_exactly_one_course():
    store = base_store()
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["coursesConsumed"] == 1
    assert len(row["mains"]) == 1
    # the singular fields still mirror the first course
    assert row["main"]["id"] == row["mains"][0]["video"]["id"]
    assert row["trackId"] == row["mains"][0]["trackId"]
    assert row["scheduledVideoId"] == row["mains"][0]["scheduledVideoId"]
    assert row["displayLabel"] == row["mains"][0]["label"]


def test_merging_pulls_the_next_course_and_moves_the_plan_earlier():
    store = base_store()
    before = full_sequence(store)
    day2, day3 = shown(store, "2026-07-25"), shown(store, "2026-07-26")

    merge(store, "2026-07-25", 2)

    row = find_day(build_schedule(store), "2026-07-25")
    assert row["coursesConsumed"] == 2
    assert [m["video"]["id"] for m in row["mains"]] == [day2, day3]
    # everything after moves one day earlier; the order itself is untouched
    assert full_sequence(store) == before
    assert shown(store, "2026-07-26") != day3


def test_merged_day_counts_both_courses_and_their_duration():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed", completed=True, completedAt="2026-07-24T20:00:00"
    )
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-24")
    total = sum(m["video"]["durationSec"] for m in row["mains"])

    by_day = completed_duration_by_day(sched)["2026-07-24"]
    assert by_day["mainSessions"] == 2
    assert by_day["sessions"] == 2
    assert by_day["durationSec"] == total

    rng = duration_in_range(store, date(2026, 7, 24), date(2026, 7, 24), sched)
    assert rng["sessions"] == 2 and rng["durationSec"] == total


def test_merged_day_with_extras_counts_all_of_them():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed",
        completed=True,
        completedAt="2026-07-24T20:00:00",
        extras=[{"title": "stretch", "durationSec": 300}],
    )
    sched = build_schedule(store)
    by_day = completed_duration_by_day(sched)["2026-07-24"]
    assert by_day["mainSessions"] == 2
    assert by_day["sessions"] == 3


def test_each_merged_course_counts_toward_its_own_track():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed", completed=True, completedAt="2026-07-24T20:00:00"
    )
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-24")
    # the two courses come off different tracks (the calendar alternates)
    assert {m["trackId"] for m in row["mains"]} == {"A", "B"}

    prog = track_progress(store, sched)
    assert prog["A"]["completedCount"] == 1
    assert prog["B"]["completedCount"] == 1
    assert prog["A"]["remaining"] == len(store["tracks"]["A"]["queue"]) - 1
    assert prog["B"]["remaining"] == len(store["tracks"]["B"]["queue"]) - 1


def test_merging_is_reversible():
    store = base_store()
    before = [(r["date"], (r.get("main") or {}).get("id")) for r in build_schedule(store)]
    merge(store, "2026-07-25", 2)
    merge(store, "2026-07-25", 1)
    assert [
        (r["date"], (r.get("main") or {}).get("id")) for r in build_schedule(store)
    ] == before


def test_merging_more_than_two_has_no_cap():
    store = base_store()
    merge(store, "2026-07-24", 3)
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["coursesConsumed"] == 3
    assert len({m["video"]["id"] for m in row["mains"]}) == 3


def test_merging_stops_gracefully_at_the_end_of_the_program():
    """Asking for more courses than remain must not crash or invent rows."""
    store = base_store()
    total = len(store["tracks"]["A"]["queue"]) + len(store["tracks"]["B"]["queue"])
    merge(store, "2026-07-24", total + 5)
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-24")
    assert row["coursesConsumed"] == total
    assert len([r for r in sched if r["kind"] == "workout"]) == 1


def test_merge_composes_with_rest():
    """休息 pulls none, 并课 pulls two — they cancel out over the pair."""
    store = base_store()
    before = full_sequence(store)
    rest(store, "2026-07-24")
    merge(store, "2026-07-25", 2)
    assert kinds(store)["2026-07-24"] == "rest"
    # the day after the rest swallows two, so the plan lands back where it started
    assert shown(store, "2026-07-26") == before[2]
    assert full_sequence(store) == before


def test_merged_day_occupies_two_queue_slots():
    store = base_store()
    merge(store, "2026-07-24", 2)
    slots = consuming_slots(build_schedule(store))
    on_day = [s for s in slots if s[0] == "2026-07-24"]
    assert len(on_day) == 2
    # each track still indexes its own queue from 0 upward
    per_track = {}
    for _d, tid, idx in slots:
        assert idx == per_track.get(tid, 0)
        per_track[tid] = idx + 1


def test_swapping_a_merged_day_is_refused_with_a_clear_message():
    store = base_store()
    merge(store, "2026-07-25", 2)
    try:
        swap_days(store, "2026-07-25", "2026-07-27")
    except ValueError as e:
        assert "并了课" in str(e)
    else:
        raise AssertionError("expected swap to be refused")


def test_rest_and_custom_rows_carry_an_empty_or_single_mains_list():
    store = base_store()
    rest(store, "2026-07-25")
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
    sched = build_schedule(store)
    assert find_day(sched, "2026-07-25")["mains"] == []
    custom = find_day(sched, "2026-07-24")
    assert len(custom["mains"]) == 1
    assert custom["mains"][0]["trackId"] is None
    assert all("mains" in r for r in sched)


def test_export_lists_both_courses_of_a_merged_day():
    import tempfile
    from pathlib import Path

    store = base_store()
    merge(store, "2026-07-24", 2)
    both = labels(store, "2026-07-24")
    with tempfile.TemporaryDirectory() as td:
        text = export_markdown(store, Path(td) / "out.md")
    assert " + ".join(both) in text
