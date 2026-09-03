"""休息日加练（rest day with extras）counts as training — "加了就算"."""

from datetime import date

from app.schedule import (
    build_schedule,
    completed_duration_by_day,
    duration_in_range,
    find_day,
    review_weeks,
)

from tests.test_schedule import base_store

EXTRA = {"title": "30 Min Low Impact", "durationSec": 1800}


def _rest(store, date_str, extras=None, *, shift=True):
    store["days"][date_str] = {
        "date": date_str,
        "status": "rest",
        "restReason": "休息",
        "shiftSchedule": shift,
        "mainOverrideVideoId": None,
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


def test_rest_day_with_extra_does_not_consume_track_queue():
    """The most important regression guard: 顺延 must still work."""
    plain = base_store()
    _rest(plain, "2026-07-25")
    with_extra = base_store()
    _rest(with_extra, "2026-07-25", [dict(EXTRA)])

    a = build_schedule(plain)
    b = build_schedule(with_extra)
    assert [r["date"] for r in a] == [r["date"] for r in b]
    assert [(r["kind"], r.get("trackId"), (r.get("main") or {}).get("id")) for r in a] == [
        (r["kind"], r.get("trackId"), (r.get("main") or {}).get("id")) for r in b
    ]
    # explicit: the day after the rest still holds the deferred a1
    nxt = find_day(b, "2026-07-26")
    assert nxt["kind"] == "workout"
    assert nxt["main"]["id"] == "yt:a1"
    assert nxt["trackId"] == "A"
    assert find_day(b, "2026-07-25")["consumesTrack"] is False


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
    store["tracks"]["B"]["history"] = [
        {"date": "2026-07-20", "videoId": "yt:b1", "completed": True}
    ]
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "completed",
        "shiftSchedule": True,
        "mainOverrideVideoId": "yt:x1",
        "consumeTrack": False,
        "extras": [dict(EXTRA)],
        "completed": True,
        "completedAt": "2026-07-24T12:00:00",
        "note": "",
    }
    _rest(store, "2026-07-25", [dict(EXTRA)])
    sched = build_schedule(store)
    assert all("extrasOnly" in r for r in sched)
    kinds = {r["date"]: (r["kind"], r["extrasOnly"]) for r in sched}
    assert kinds["2026-07-20"] == ("workout", False)  # history row
    assert kinds["2026-07-24"] == ("custom", False)  # custom row with extras
    assert kinds["2026-07-25"] == ("rest", True)
    assert kinds["2026-07-26"] == ("workout", False)


def test_completed_workout_with_two_extras_unchanged():
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "completed",
        "shiftSchedule": True,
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


def test_skip_rest_with_extra_still_burns_queue_slot():
    """shiftSchedule=False semantics must be untouched by extrasOnly."""
    store = base_store()
    _rest(store, "2026-07-25", [dict(EXTRA)], shift=False)
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-25")
    assert row["extrasOnly"] is True
    assert row["consumesTrack"] is True
    assert find_day(sched, "2026-07-26")["main"]["id"] == "yt:b2"


def test_export_markdown_labels_rest_day_with_extras(tmp_path=None):
    import tempfile
    from pathlib import Path

    from app.export_md import export_markdown

    store = base_store()
    _rest(store, "2026-07-25", [dict(EXTRA)])
    _rest(store, "2026-07-26")
    with tempfile.TemporaryDirectory() as td:
        text = export_markdown(store, Path(td) / "out.md")
    assert "加练日 · 主课顺延" in text
    assert "休息 · 休息" in text  # the extra-less rest day keeps its old label
    # 休息天数 excludes the extras-only day
    assert "休息 **1** 天" in text
