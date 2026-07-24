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


def test_override_video():
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "planned",
        "shiftSchedule": True,
        "mainOverrideVideoId": "x1",
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    sched = build_schedule(store)
    assert sched[0]["main"]["id"] == "x1"
    assert sched[0]["scheduledVideoId"] == "b1"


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
