"""并课：a date can take several courses, the mirror of 休息 taking none."""

from datetime import date

from app.schedule import (
    build_schedule,
    completed_duration_by_day,
    duration_in_range,
    find_day,
    practiced_counts,
)

from tests.test_schedule import base_store


def shown(store, date_str):
    row = find_day(build_schedule(store), date_str)
    return (row.get("main") or {}).get("id") if row else None


def kinds(store):
    return {r["date"]: r["kind"] for r in build_schedule(store)}


def rest(store, date_str):
    store["days"][date_str] = {"date": date_str, "status": "rest", "restReason": "休息",
                               "mainOverrideVideoId": None, "extras": [], "completed": False,
                               "completedAt": None, "note": ""}


def merge(store, date_str, count):
    store["days"].setdefault(
        date_str,
        {
            "date": date_str,
            "status": "planned",
            "restReason": "",
            "mainOverrideVideoId": None,
            "extras": [],
            "completed": False,
            "completedAt": None,
            "note": "",
        },
    )
    store["days"][date_str]["courseCount"] = count


def full_sequence(store, n=12):
    """The first `n` courses in calendar order — a 并课 day contributes more than one.

    P6 起排课不会收工（一遍练完自动下一遍），所以只比前 `n` 节。"""
    return [
        m["video"]["id"]
        for r in build_schedule(store)
        if r["kind"] == "workout"
        for m in r["mains"]
    ][:n]


def test_a_normal_day_holds_exactly_one_course():
    store = base_store()
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["turns"] == 1
    assert len(row["mains"]) == 1
    # the singular fields still mirror the first course
    assert row["main"]["id"] == row["mains"][0]["video"]["id"]
    assert row["playlistId"] == row["mains"][0]["playlistId"]
    assert row["displayLabel"] == row["mains"][0]["label"]


def test_merging_pulls_the_next_course_and_moves_the_plan_earlier():
    store = base_store()
    before = full_sequence(store)
    day2, day3 = shown(store, "2026-07-25"), shown(store, "2026-07-26")

    merge(store, "2026-07-25", 2)

    row = find_day(build_schedule(store), "2026-07-25")
    assert row["turns"] == 2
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


def test_each_merged_course_counts_as_practised():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed", completed=True, completedAt="2026-07-24T20:00:00"
    )
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-24")
    # the two courses come off different playlists (the calendar alternates)
    assert {m["playlistId"] for m in row["mains"]} == {"yt:PLA", "yt:PLB"}

    # 并课那天两节课各算练过一次，不是一天算一节（P5-A3：进度按视频数，
    # 算进哪个片单看视频在哪个片单里，不看它从哪条课表里排出来）。
    counts = practiced_counts(sched)
    assert all(counts[m["video"]["id"]] == 1 for m in row["mains"])
    assert sum(counts.values()) == 2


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
    assert row["turns"] == 3
    assert len({m["video"]["id"] for m in row["mains"]}) == 3


def test_merging_more_courses_than_a_round_holds_starts_the_next_round():
    """P6 之前这里钉的是「并课要的比剩下的多，就停在课表末尾」。一遍练完自动下一遍，
    没有末尾了：多出来的那几节就是下一遍的开头。"""
    store = base_store()
    merge(store, "2026-07-24", 6)
    row = find_day(build_schedule(store), "2026-07-24")
    assert [m["video"]["id"] for m in row["mains"]] == [
        "yt:b1", "yt:a1", "yt:b2", "yt:a2", "yt:b1", "yt:a1"]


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
        "mainOverrideVideoId": "yt:x1",
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    sched = build_schedule(store)
    assert find_day(sched, "2026-07-25")["mains"] == []
    custom = find_day(sched, "2026-07-24")
    assert len(custom["mains"]) == 1
    assert custom["mains"][0]["playlistId"] is None
    assert all("mains" in r for r in sched)
