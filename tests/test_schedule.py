from copy import deepcopy

from app.schedule import build_schedule


def base_store():
    return {
        "version": 1,
        "settings": {"startDate": "2026-07-24", "trackOrder": ["B", "A"]},
        "library": {
            "videos": {
                "b1": {
                    "id": "b1",
                    "title": "B1",
                    "url": "https://youtu.be/b1",
                    "durationSec": 600,
                    "keywords": ["hiit"],
                    "dayLabel": 1,
                    "sourceName": "B",
                },
                "b2": {
                    "id": "b2",
                    "title": "B2",
                    "url": "https://youtu.be/b2",
                    "durationSec": 700,
                    "keywords": [],
                    "dayLabel": 2,
                    "sourceName": "B",
                },
                "a1": {
                    "id": "a1",
                    "title": "A1",
                    "url": "https://youtu.be/a1",
                    "durationSec": 800,
                    "keywords": ["力量"],
                    "dayLabel": 1,
                    "sourceName": "A",
                },
                "a2": {
                    "id": "a2",
                    "title": "A2",
                    "url": "https://youtu.be/a2",
                    "durationSec": 900,
                    "keywords": [],
                    "dayLabel": 2,
                    "sourceName": "A",
                },
                "x1": {
                    "id": "x1",
                    "title": "Override",
                    "url": "https://youtu.be/x1",
                    "durationSec": 300,
                    "keywords": [],
                    "dayLabel": None,
                    "sourceName": "",
                },
            },
            "playlists": {},
        },
        "tracks": {
            "A": {"id": "A", "name": "A", "queue": ["a1", "a2"], "cursor": 0},
            "B": {"id": "B", "name": "B", "queue": ["b1", "b2"], "cursor": 0},
        },
        "days": {},
    }


def test_alternate_b_then_a():
    store = base_store()
    sched = build_schedule(store)
    kinds = [r["kind"] for r in sched]
    assert kinds == ["workout", "workout", "workout", "workout"]
    assert [r["trackId"] for r in sched] == ["B", "A", "B", "A"]
    assert [r["main"]["id"] for r in sched] == ["b1", "a1", "b2", "a2"]


def test_rest_does_not_consume_queue():
    store = base_store()
    store["days"]["2026-07-25"] = {
        "date": "2026-07-25",
        "status": "rest",
        "restReason": "外出",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    store["days"]["2026-07-26"] = {
        "date": "2026-07-26",
        "status": "rest",
        "restReason": "外出",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    sched = build_schedule(store)
    assert sched[0]["date"] == "2026-07-24" and sched[0]["main"]["id"] == "b1"
    assert sched[1]["kind"] == "rest" and sched[1]["date"] == "2026-07-25"
    assert sched[2]["kind"] == "rest"
    assert sched[3]["date"] == "2026-07-27" and sched[3]["main"]["id"] == "a1"
    assert sched[3]["trackId"] == "A"


def test_rest_without_shift_skips_queue_slot():
    """shiftSchedule=False: rest still burns one track slot so plan does not stretch."""
    store = base_store()
    store["days"]["2026-07-25"] = {
        "date": "2026-07-25",
        "status": "rest",
        "restReason": "跳过",
        "shiftSchedule": False,
        "mainOverrideVideoId": None,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    sched = build_schedule(store)
    assert sched[0]["date"] == "2026-07-24" and sched[0]["main"]["id"] == "b1"
    assert sched[1]["kind"] == "rest" and sched[1]["shiftSchedule"] is False
    # Without rest, 7/25 would take A/a1; skip burns that slot.
    # 7/26 preferred is B → b2 (plan does not stretch: a1 is gone, not deferred)
    assert sched[2]["date"] == "2026-07-26"
    assert sched[2]["main"]["id"] == "b2"
    assert sched[2]["trackId"] == "B"
    assert sched[3]["main"]["id"] == "a2"


def test_history_counts_toward_progress_and_calendar():
    from app.schedule import track_progress

    store = base_store()
    store["tracks"]["B"]["history"] = [
        {
            "date": "2026-07-20",
            "videoId": "b1",
            "completed": True,
        }
    ]
    # history reuses b1 id only as fixture; queue still has b1,b2 for forward
    store["library"]["videos"]["h1"] = {
        "id": "h1",
        "title": "DAY 1 HIIT",
        "url": "https://youtu.be/h1",
        "durationSec": 600,
        "keywords": ["hiit"],
        "dayLabel": 1,
        "sourceName": "Level Up 2.0",
    }
    store["tracks"]["B"]["history"] = [
        {"date": "2026-07-20", "videoId": "h1", "completed": True}
    ]
    sched = build_schedule(store)
    assert sched[0]["date"] == "2026-07-20"
    assert sched[0]["fromHistory"] is True
    assert sched[0]["completed"] is True
    assert sched[0]["displayLabel"] == "Level Up Day1"
    # forward plan still starts at startDate with full queue
    assert any(r["date"] == "2026-07-24" and r["main"]["id"] == "b1" for r in sched)
    prog = track_progress(store, sched)
    assert prog["B"]["historyCount"] == 1
    assert prog["B"]["completedCount"] == 1
    assert prog["B"]["remaining"] == 2
    assert prog["B"]["totalCount"] == 3


def test_override_freestyle_does_not_consume_track():
    """Pasted custom video default: no track pull, no track progress."""
    from app.schedule import track_progress

    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "completed",
        "shiftSchedule": True,
        "mainOverrideVideoId": "x1",
        "consumeTrack": False,
        "extras": [],
        "completed": True,
        "completedAt": "2026-07-24T12:00:00",
        "note": "",
    }
    sched = build_schedule(store)
    assert sched[0]["main"]["id"] == "x1"
    assert sched[0]["kind"] == "custom"
    assert sched[0]["trackId"] is None
    assert sched[0]["consumesTrack"] is False
    assert sched[0]["displayLabel"] == "Override"
    # B queue still starts with b1 on the next track day
    assert sched[1]["main"]["id"] == "b1"
    assert sched[1]["trackId"] == "B"
    prog = track_progress(store, sched)
    assert prog["B"]["completedCount"] == 0
    assert prog["B"]["remaining"] == 2


def test_override_consume_track_replaces_the_queue_item():
    """改主课 · 推进 Track edits the program itself — the date keeps no pin."""
    from app.days_ops import normalize_day_pin
    from app.schedule import track_progress

    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "completed",
        "shiftSchedule": True,
        "mainOverrideVideoId": "x1",
        "consumeTrack": True,
        "extras": [],
        "completed": True,
        "completedAt": "2026-07-24T12:00:00",
        "note": "",
    }
    normalize_day_pin(store, "2026-07-24")

    # The pin is gone; x1 now *is* the first item of the B queue.
    rec = store["days"]["2026-07-24"]
    assert rec["mainOverrideVideoId"] is None
    assert rec["consumeTrack"] is None
    assert store["tracks"]["B"]["queue"][0] == "x1"

    sched = build_schedule(store)
    assert sched[0]["main"]["id"] == "x1"
    assert sched[0]["scheduledVideoId"] == "x1"
    assert sched[0]["trackId"] == "B"
    assert sched[0]["consumesTrack"] is True
    prog = track_progress(store, sched)
    assert prog["B"]["completedCount"] == 1
    assert prog["B"]["remaining"] == 1
    # the replaced slot is used up; the next B day moves on to b2
    b_rows = [r for r in sched if r.get("trackId") == "B"]
    assert b_rows[1]["main"]["id"] == "b2"


def test_override_keeps_video_keywords_and_source():
    store = base_store()
    store["library"]["videos"]["x2"] = {
        "id": "x2",
        "title": "40 Min TOASTY Lower Body | FORGE - Day 3",
        "url": "https://youtu.be/x2",
        "durationSec": 2400,
        "keywords": ["下肢", "负重", "力量"],
        "dayLabel": 3,
        "sourceName": "FORGE | 8 Week Strength Training Program",
    }
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "planned",
        "shiftSchedule": True,
        "mainOverrideVideoId": "x2",
        "consumeTrack": False,
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    sched = build_schedule(store)
    row = sched[0]
    assert row["overridden"] is True
    assert row["kind"] == "custom"
    assert row["main"]["keywords"] == ["下肢", "负重", "力量"]
    assert row["displayLabel"] == "FORGE Day3"
    assert row["trackId"] is None


def test_extras_do_not_consume():
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "planned",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "extras": [{"title": "core", "durationSec": 600}],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    sched = build_schedule(store)
    assert len(sched[0]["extras"]) == 1
    assert [r["main"]["id"] for r in sched if r["kind"] == "workout"] == [
        "b1",
        "a1",
        "b2",
        "a2",
    ]


def _complete(store, date_str, extras=None):
    store["days"][date_str] = {
        "date": date_str,
        "status": "completed",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "extras": extras or [],
        "completed": True,
        "completedAt": f"{date_str}T20:00:00",
        "note": "",
    }


def test_duration_in_range_sums_completed_main_and_extras():
    from datetime import date

    from app.schedule import duration_in_range

    store = base_store()
    _complete(store, "2026-07-24", [{"title": "core", "durationSec": 600}])
    _complete(store, "2026-07-25")
    # 7/24 B1 600 + extra 600; 7/25 A1 800; later days unfinished
    one = duration_in_range(store, date(2026, 7, 24), date(2026, 7, 24))
    assert one["durationSec"] == 1200
    both = duration_in_range(store, date(2026, 7, 24), date(2026, 7, 25))
    assert both["durationSec"] == 2000
    empty = duration_in_range(store, date(2026, 7, 26), date(2026, 7, 27))
    assert empty["durationSec"] == 0


def test_review_months_groups_calendar_months():
    from datetime import date

    from app.schedule import review_months

    store = base_store()
    _complete(store, "2026-07-24", [{"title": "core", "durationSec": 600}])
    months = review_months(store, n=2, today=date(2026, 8, 17))
    assert [m["month"] for m in months] == [7, 8]
    assert months[0]["year"] == 2026
    assert months[0]["durationSec"] == 1200
    assert months[1]["durationSec"] == 0
    assert months[1]["label"] == "2026年8月"
