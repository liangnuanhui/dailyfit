"""日历的基本形状：轮流、休息、改主课视频、加练、时长统计。

P6 之前 `base_store()` 是一份 v1 的轨道 store。P6 删了轨道，它换成两个跟练中的片单；
v1 那份形状只剩迁移要用，搬到了 `tests/test_decoupled_days.py`。
"""

from app.migrations import STORE_VERSION
from app.schedule import build_schedule
from tests.legacy_days import as_v9


def _video(vid, title, duration, day, source, keywords=()):
    return {"id": vid, "title": title, "url": f"https://youtu.be/{vid.split(':', 1)[1]}",
            "durationSec": duration, "keywords": list(keywords), "dayLabel": day,
            "sourceName": source}


def base_store():
    """A / B 两个跟练中的片单，各两节，排列 `[B, A]`，开练日 2026-07-24。"""
    return {
        "version": STORE_VERSION,
        "settings": {"startDate": "2026-07-24", "playlistOrder": ["yt:PLB", "yt:PLA"]},
        "library": {
            "videos": {
                "yt:b1": _video("yt:b1", "B1", 600, 1, "B", ["hiit"]),
                "yt:b2": _video("yt:b2", "B2", 700, 2, "B"),
                "yt:a1": _video("yt:a1", "A1", 800, 1, "A", ["力量"]),
                "yt:a2": _video("yt:a2", "A2", 900, 2, "A"),
                "yt:x1": _video("yt:x1", "Override", 300, None, ""),
            },
            "playlists": {
                "yt:PLA": {"id": "yt:PLA", "title": "A", "url": "", "videoIds": ["yt:a1", "yt:a2"],
                           "following": True, "excluded": []},
                "yt:PLB": {"id": "yt:PLB", "title": "B", "url": "", "videoIds": ["yt:b1", "yt:b2"],
                           "following": True, "excluded": []},
            },
        },
        "days": {},
    }


def test_alternate_b_then_a_and_go_round_again():
    store = base_store()
    sched = build_schedule(store)[:6]
    assert [r["kind"] for r in sched] == ["workout"] * 6
    assert [r["playlistId"] for r in sched] == ["yt:PLB", "yt:PLA"] * 3
    assert [r["main"]["id"] for r in sched] == ["yt:b1", "yt:a1", "yt:b2", "yt:a2",
                                                "yt:b1", "yt:a1"]


def test_rest_takes_nothing_and_the_plan_moves_on_a_day():
    store = base_store()
    for ds in ("2026-07-25", "2026-07-26"):
        store["days"][ds] = {"date": ds, "status": "rest", "restReason": "外出",
                             "mainOverrideVideoId": None, "extras": [], "completed": False,
                             "completedAt": None, "note": ""}
    as_v9(store)
    sched = build_schedule(store)
    assert sched[0]["date"] == "2026-07-24" and sched[0]["main"]["id"] == "yt:b1"
    assert sched[1]["kind"] == "rest" and sched[1]["restReason"] == "外出"
    assert sched[2]["kind"] == "rest" and sched[2]["turns"] == 0
    assert sched[3]["date"] == "2026-07-27" and sched[3]["main"]["id"] == "yt:a1"
    assert sched[3]["playlistId"] == "yt:PLA"


def test_override_does_not_take_a_turn():
    """改主课视频不占轮转；练过的视频照样算练过（P5-A3）。"""
    from app.schedule import practiced_counts

    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24", "status": "completed", "mainOverrideVideoId": "yt:x1",
        "extras": [], "completed": True, "completedAt": "2026-07-24T12:00:00", "note": "",
    }
    as_v9(store)
    sched = build_schedule(store)
    assert sched[0]["main"]["id"] == "yt:x1"
    assert sched[0]["kind"] == "custom"
    assert sched[0]["playlistId"] is None and sched[0]["turns"] == 0
    assert sched[0]["displayLabel"] == "Override"
    assert sched[1]["main"]["id"] == "yt:b1"
    assert sched[1]["playlistId"] == "yt:PLB"
    assert practiced_counts(sched[:1]) == {"yt:x1": 1}


def test_override_keeps_video_keywords_and_source():
    store = base_store()
    store["library"]["videos"]["yt:x2"] = {
        "id": "yt:x2",
        "title": "40 Min TOASTY Lower Body | FORGE - Day 3",
        "url": "https://youtu.be/x2",
        "durationSec": 2400,
        "keywords": ["下肢", "负重", "力量"],
        "dayLabel": 3,
        "sourceName": "FORGE | 8 Week Strength Training Program",
    }
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "status": "planned",
                                   "mainOverrideVideoId": "yt:x2", "extras": [],
                                   "completed": False, "completedAt": None, "note": ""}
    as_v9(store)
    row = build_schedule(store)[0]
    assert row["overridden"] is True
    assert row["kind"] == "custom"
    assert row["main"]["keywords"] == ["下肢", "负重", "力量"]
    # P6-B：`sourceName` 是这个视频导入时那个片单的标题，片库里没有同名片单就照
    # 原样截断显示。从前这里是「FORGE」——写死的映射表，见 `schedule.short_name`。
    assert row["displayLabel"] == "FORGE | 8 Week Strength Train… Day3"
    assert row["playlistId"] is None


def test_extras_do_not_take_a_course():
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "status": "planned",
                                   "mainOverrideVideoId": None,
                                   "extras": [{"title": "core", "durationSec": 600}],
                                   "completed": False, "completedAt": None, "note": ""}
    sched = build_schedule(store)
    assert len(sched[0]["extras"]) == 1
    assert [r["main"]["id"] for r in sched if r["kind"] == "workout"][:4] == [
        "yt:b1", "yt:a1", "yt:b2", "yt:a2"]


def _complete(store, date_str, extras=None):
    store["days"][date_str] = {
        "date": date_str,
        "status": "completed",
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


def test_video_missing_from_library_still_renders():
    """
    A playlist or day id with no library row must not blow up the calendar.

    The real store once had history pointing at videos that were later removed
    from the library; ``video_view`` falls back to a synthesized row, and that
    branch is the only place it needs the provider registry.
    """
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24", "mainOverrideVideoId": "yt:gone", "completed": True,
    }
    store["library"]["playlists"]["yt:PLA"]["videoIds"] = ["bili:BV1MB4y1r7fu", "yt:a2"]
    as_v9(store)
    sched = build_schedule(store)

    gone = sched[0]
    assert gone["date"] == "2026-07-24"
    assert gone["main"]["title"] == "yt:gone"
    assert gone["main"]["url"] == "https://www.youtube.com/watch?v=gone"

    # 片库里没有的视频没有 Day 数字，排在 A 的最后（P6 spec §4.1）
    a_row = next(r for r in sched if r.get("playlistId") == "yt:PLA"
                 and r["main"]["id"].startswith("bili:"))
    assert a_row["main"]["id"] == "bili:BV1MB4y1r7fu"
    assert a_row["main"]["url"] == "https://www.bilibili.com/video/BV1MB4y1r7fu"
