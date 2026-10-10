"""休息日加练（rest day with extras）counts as training — "加了就算"."""

from datetime import date

from app.schedule import (
    build_schedule,
    completed_duration_by_day,
    duration_in_range,
    find_day,
    review_weeks,
)

from tests.legacy_days import as_v9
from tests.test_schedule import base_store

EXTRA = {"title": "30 Min Low Impact", "durationSec": 1800}


def _rest(store, date_str, extras=None):
    # 休息日：v9 之后就是一行 `kind: rest` 的手动 plan（P9 spec §3.4）。
    store["days"][date_str] = {
        "date": date_str,
        "plan": {"kind": "rest", "slots": [], "turns": 0, "restReason": "休息", "manual": True},
        "extras": extras or [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }


def test_rest_day_with_extra_counts_as_training():
    store = base_store()
    _rest(store, "2026-07-25", [dict(EXTRA)])
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-25")
    assert row["kind"] == "rest"
    assert row["extrasOnly"] is True
    assert row["completed"] is True
    assert row["completedAt"] is None
    by_day = completed_duration_by_day(sched)["2026-07-25"]
    assert by_day["sessions"] == 1
    assert by_day["mainSessions"] == 0
    assert by_day["durationSec"] == 1800
    # store record untouched: derived at schedule-build time only
    assert store["days"]["2026-07-25"]["completed"] is False


def test_rest_day_with_extra_does_not_take_a_course():
    """The most important regression guard: 休息 must still move the plan on a day."""
    plain = base_store()
    _rest(plain, "2026-07-25")
    with_extra = base_store()
    _rest(with_extra, "2026-07-25", [dict(EXTRA)])

    a = build_schedule(plain)
    b = build_schedule(with_extra)
    assert [r["date"] for r in a] == [r["date"] for r in b]
    assert [(r["kind"], r.get("playlistId"), (r.get("main") or {}).get("id")) for r in a] == [
        (r["kind"], r.get("playlistId"), (r.get("main") or {}).get("id")) for r in b
    ]
    # explicit: the day after the rest still holds the deferred a1
    nxt = find_day(b, "2026-07-26")
    assert nxt["kind"] == "workout"
    assert nxt["main"]["id"] == "yt:a1"
    assert nxt["playlistId"] == "yt:PLA"
    assert find_day(b, "2026-07-25")["turns"] == 0


def test_rest_day_without_extras_is_not_extras_only():
    store = base_store()
    _rest(store, "2026-07-25")
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-25")
    assert row["extrasOnly"] is False
    assert row["completed"] is False
    assert "2026-07-25" not in completed_duration_by_day(sched)


def test_extras_only_is_always_present_and_false_elsewhere():
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "completed",
        "mainOverrideVideoId": "yt:x1",
        "extras": [dict(EXTRA)],
        "completed": True,
        "completedAt": "2026-07-24T12:00:00",
        "note": "",
    }
    as_v9(store)
    _rest(store, "2026-07-25", [dict(EXTRA)])
    sched = build_schedule(store)
    assert all("extrasOnly" in r for r in sched)
    kinds = {r["date"]: (r["kind"], r["extrasOnly"]) for r in sched}
    assert kinds["2026-07-24"] == ("custom", False)  # custom row with extras
    assert kinds["2026-07-25"] == ("rest", True)
    assert kinds["2026-07-26"] == ("workout", False)


def test_completed_workout_with_two_extras_unchanged():
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "completed",
        "mainOverrideVideoId": None,
        "extras": [
            {"title": "core", "durationSec": 600},
            {"title": "stretch", "durationSec": 300},
        ],
        "completed": True,
        "completedAt": "2026-07-24T20:00:00",
        "note": "",
    }
    sched = build_schedule(store)
    by_day = completed_duration_by_day(sched)["2026-07-24"]
    assert by_day["sessions"] == 3
    assert by_day["mainSessions"] == 1
    assert by_day["durationSec"] == 600 + 600 + 300


def test_review_weeks_picks_up_rest_day_extra_duration():
    store = base_store()
    _rest(store, "2026-07-25", [dict(EXTRA)])
    weeks = review_weeks(store, 12, today=date(2026, 7, 25))
    week = next(w for w in weeks if w["weekStart"] <= "2026-07-25" <= w["weekEnd"])
    assert week["sessions"] == 1
    assert week["mainSessions"] == 0
    assert week["durationSec"] == 1800
    rng = duration_in_range(store, date(2026, 7, 25), date(2026, 7, 25))
    assert rng["sessions"] == 1
    assert rng["durationSec"] == 1800


def test_rest_day_with_extra_keeps_existing_completed_at():
    store = base_store()
    _rest(store, "2026-07-25", [dict(EXTRA)])
    store["days"]["2026-07-25"]["completedAt"] = "2026-07-25T19:30:00"
    row = find_day(build_schedule(store), "2026-07-25")
    assert row["completed"] is True
    assert row["completedAt"] == "2026-07-25T19:30:00"
