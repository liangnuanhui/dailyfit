"""交换两天（P6 spec §4.5：保留，「两天的课互换」）。

更多情形（同一个片单隔几天、休息和训练日不相邻、交换之后没打卡）在
`tests/test_follow_playlists.py` 的第四节。
"""

from app.days_ops import swap_days
from app.schedule import build_schedule, find_day
from tests.legacy_days import as_v9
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
    as_v9(store)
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
    as_v9(store)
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


def test_swapping_a_workout_with_a_rest_day_leaves_the_days_between_alone():
    """spec §2.3：24 号（b1）和 27 号的休息交换，25、26 号一格不动。"""
    store = base_store()
    store["days"]["2026-07-27"] = {"date": "2026-07-27", "plan": {
        "kind": "rest", "slots": [], "turns": 0, "restReason": "外出", "manual": True}}
    before = build_schedule(store)
    swap_days(store, "2026-07-24", "2026-07-27")
    after = build_schedule(store)
    assert after[0]["kind"] == "rest" and after[0]["restReason"] == "外出"
    assert after[3]["main"]["id"] == "yt:b1"
    assert [r["main"]["id"] for r in after[1:3]] == [r["main"]["id"] for r in before[1:3]]
    assert [r["main"]["id"] for r in after[4:8]] == [r["main"]["id"] for r in before[4:8]]


def test_swap_marks_both_days_manual_and_keeps_turns_on_the_dates():
    store = base_store()
    store["days"]["2026-07-27"] = {"date": "2026-07-27", "plan": {
        "kind": "rest", "slots": [], "turns": 0, "manual": True, "restReason": "休息"}}
    swap_days(store, "2026-07-24", "2026-07-27")
    a, b = store["days"]["2026-07-24"]["plan"], store["days"]["2026-07-27"]["plan"]
    assert a["manual"] and b["manual"]
    assert a["turns"] == 1 and b["turns"] == 0


def test_swap_writes_no_legacy_key():
    from app.plan import LEGACY_DAY_KEYS

    store = base_store()
    swap_days(store, "2026-07-24", "2026-07-26")
    for ds in ("2026-07-24", "2026-07-26"):
        assert not set(store["days"][ds]) & set(LEGACY_DAY_KEYS)


def test_swap_freezes_the_days_between_and_only_swaps_the_ends():
    """spec §3.1（P9 裁定 D2）：交换 a ↔ b 先把 a 到 b 之间每一天照此刻显示的写成手动行，
    再只换两端。24（b1）↔ 27（a2）：25、26 号冻结成 a1、b2，28 号起照旧自动排。"""
    store = base_store()
    swap_days(store, "2026-07-24", "2026-07-27")
    days = store["days"]
    for ds, vid in (("2026-07-25", "yt:a1"), ("2026-07-26", "yt:b2")):
        assert days[ds]["plan"]["manual"] is True, days[ds]
        assert [s["videoId"] for s in days[ds]["plan"]["slots"]] == [vid]
    assert "plan" not in days.get("2026-07-28", {})
    after = build_schedule(store)
    assert [r["main"]["id"] for r in after[:6]] == ["yt:a2", "yt:a1", "yt:b2", "yt:b1",
                                                  "yt:b1", "yt:a1"]


def test_swapping_with_a_day_the_calendar_does_not_reach_is_refused_and_changes_nothing():
    """200 天后不在日历上（推算窗口 120 天）：没有「此刻显示的内容」可换，拒绝（400），
    store 一个字不动——不许把中间 120 天冻结成手动行。"""
    from copy import deepcopy

    store = base_store()
    kept = deepcopy(store)
    try:
        swap_days(store, "2026-07-25", "2027-02-09")
    except ValueError as e:
        assert "日历" in str(e)
    else:
        raise AssertionError("expected swap to be refused")
    assert store == kept
    try:
        swap_days(store, "2026-07-20", "2026-07-25")      # 开练日之前
    except ValueError:
        pass
    else:
        raise AssertionError("expected swap to be refused")
    assert store == kept
