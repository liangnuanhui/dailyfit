"""P9-A：日历从 `plan` 读（spec §2）。"""

from app.models import ensure_day
from app.plan import (
    LEGACY_DAY_KEYS,
    is_manual,
    is_recorded,
    plan_from_row,
    plan_of,
    plan_slots,
    plan_turns,
)


def test_plan_of_ignores_a_missing_or_malformed_plan():
    assert plan_of(None) is None
    assert plan_of({"date": "2026-10-08"}) is None
    assert plan_of({"plan": "workout"}) is None


def test_recorded_and_manual_are_exclusive():
    recorded = {"plan": {"kind": "workout", "slots": [], "turns": 1, "settled": True, "manual": True}}
    manual = {"plan": {"kind": "workout", "slots": [], "turns": 1, "manual": True}}
    auto = {"date": "2026-10-08"}
    assert is_recorded(recorded) and not is_manual(recorded)
    assert is_manual(manual) and not is_recorded(manual)
    assert not is_manual(auto) and not is_recorded(auto)


def test_turns_fall_back_to_the_number_of_slots():
    plan = {"kind": "workout", "slots": [{"playlistId": "p", "videoId": "v"}, "junk"]}
    assert plan_slots(plan) == [{"playlistId": "p", "videoId": "v"}]
    assert plan_turns(plan) == 1
    assert plan_turns({**plan, "turns": 0}) == 0


def test_plan_from_row_keeps_kind_slots_turns_and_rest_reason():
    workout = {"kind": "workout", "turns": 2, "mains": [
        {"playlistId": "yt:PLA", "video": {"id": "yt:a1"}},
        {"playlistId": "yt:PLB", "video": {"id": "yt:b1"}},
    ]}
    assert plan_from_row(workout) == {"kind": "workout", "turns": 2, "slots": [
        {"playlistId": "yt:PLA", "videoId": "yt:a1"},
        {"playlistId": "yt:PLB", "videoId": "yt:b1"},
    ]}
    rest = {"kind": "rest", "turns": 0, "mains": [], "restReason": "外出"}
    assert plan_from_row(rest) == {"kind": "rest", "slots": [], "turns": 0, "restReason": "外出"}
    assert plan_from_row(None) == {"kind": "empty", "slots": [], "turns": 0}


def test_ensure_day_creates_no_legacy_key():
    store = {"days": {}}
    day = ensure_day(store, "2026-10-08")
    assert not set(day) & set(LEGACY_DAY_KEYS)
    assert day == {"date": "2026-10-08", "extras": [], "completed": False,
                   "completedAt": None, "note": ""}
