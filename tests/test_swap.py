"""交换两天（P6 spec §4.5：保留，「两天的课互换」）。

更多情形（同一个片单隔几天、休息和训练日不相邻、交换之后没打卡）在
`tests/test_follow_playlists.py` 的第四节。
"""

from app.days_ops import swap_days
from app.schedule import build_schedule, find_day
from tests.test_schedule import base_store


def test_swap_two_workouts():
    store = base_store()
    before = build_schedule(store)
    assert before[0]["main"]["id"] == "yt:b1"
    assert before[1]["main"]["id"] == "yt:a1"
    swap_days(store, "2026-07-24", "2026-07-25")
    after = build_schedule(store)
    assert after[0]["date"] == "2026-07-24" and after[0]["main"]["id"] == "yt:a1"
    assert after[1]["date"] == "2026-07-25" and after[1]["main"]["id"] == "yt:b1"
    assert [r["main"]["id"] for r in after[2:6]] == [r["main"]["id"] for r in before[2:6]]


def test_swap_with_rest():
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "status": "rest", "restReason": "外出",
                                   "mainOverrideVideoId": None, "extras": [], "completed": False,
                                   "completedAt": None, "note": ""}
    swap_days(store, "2026-07-24", "2026-07-25")
    after = build_schedule(store)
    assert after[0]["kind"] == "rest" and after[0]["date"] == "2026-07-24"
    assert after[0]["restReason"] == "外出"
    assert after[1]["main"]["id"] == "yt:b1"


def test_the_swapped_course_keeps_its_own_series_on_the_label():
    store = base_store()
    swap_days(store, "2026-07-24", "2026-07-25")
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["main"]["id"] == "yt:a1"
    assert row["displayLabel"] == "A Day1"


def test_notes_and_extras_stay_on_their_date():
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "note": "留在 24 号",
                                   "extras": [{"title": "core", "durationSec": 60}]}
    swap_days(store, "2026-07-24", "2026-07-25")
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows["2026-07-24"]["note"] == "留在 24 号" and len(rows["2026-07-24"]["extras"]) == 1
    assert rows["2026-07-25"]["note"] == "" and rows["2026-07-25"]["extras"] == []


def test_swapping_a_merged_day_is_refused_with_a_clear_message():
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "courseCount": 2}
    try:
        swap_days(store, "2026-07-25", "2026-07-27")
    except ValueError as e:
        assert "并了课" in str(e)
    else:
        raise AssertionError("expected swap to be refused")


def test_swapping_a_day_with_itself_is_refused():
    try:
        swap_days(base_store(), "2026-07-25", "2026-07-25")
    except ValueError:
        return
    raise AssertionError("expected swap to be refused")
