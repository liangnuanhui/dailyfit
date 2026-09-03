from copy import deepcopy

from app.days_ops import swap_days
from app.schedule import build_schedule


def store_fixture():
    return {
        "version": 1,
        "settings": {"startDate": "2026-07-24", "trackOrder": ["B", "A"]},
        "library": {
            "videos": {
                "yt:b1": {
                    "id": "yt:b1",
                    "title": "B1",
                    "url": "https://youtu.be/b1",
                    "durationSec": 600,
                    "keywords": [],
                    "dayLabel": 1,
                    "sourceName": "B",
                },
                "yt:a1": {
                    "id": "yt:a1",
                    "title": "A1",
                    "url": "https://youtu.be/a1",
                    "durationSec": 800,
                    "keywords": [],
                    "dayLabel": 1,
                    "sourceName": "A",
                },
            },
            "playlists": {},
        },
        "tracks": {
            "A": {"id": "A", "name": "A", "queue": ["yt:a1"], "cursor": 0},
            "B": {"id": "B", "name": "B", "queue": ["yt:b1"], "cursor": 0},
        },
        "days": {},
    }


def test_swap_two_workouts():
    store = store_fixture()
    before = build_schedule(store)
    assert before[0]["main"]["id"] == "yt:b1"
    assert before[1]["main"]["id"] == "yt:a1"
    swap_days(store, "2026-07-24", "2026-07-25")
    after = build_schedule(store)
    # pinned overrides: 24 shows a1, 25 shows b1
    assert after[0]["date"] == "2026-07-24"
    assert after[0]["main"]["id"] == "yt:a1"
    assert after[1]["date"] == "2026-07-25"
    assert after[1]["main"]["id"] == "yt:b1"


def test_swap_with_rest():
    store = store_fixture()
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
    swap_days(store, "2026-07-24", "2026-07-25")
    after = build_schedule(store)
    assert after[0]["kind"] == "rest"
    assert after[0]["date"] == "2026-07-24"
    # original B workout moved to 25
    assert after[1]["kind"] == "workout"
    assert after[1]["main"]["id"] == "yt:b1"
