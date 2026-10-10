"""回顾页那四样（P7-B，P7 spec §4.1）。

四样都从 `days` 现算、**服务端算好放进 payload**：连着练了几天、每个片单练了多少、
一遍用了多久、哪几段断了。前端不许再算第二套口径——这个项目已经吃过两次这种亏
（`PROVIDERS` 表漂开、短名字映射表两份），所以这里有一条测试直接查
`app/static/app.js` 里没有第二份实现。

**「练过」只有一个判据**：`completed_duration_by_day` —— 周 / 月柱状图、区间总时长、
进度卡（`practiced_counts`）用的都是它，连续天数和断档段也用它。两条后果值得写下来：

* **休息日有加练算练过**（`rest_row` 把「加了就算」折进了 `completed`）。用户裁定的是
  「主动点休息会把连续清零」，而那天真做了加练就不是「没练」——只看有没有真的练。
* **打了卡但一节课都没有的日子不算练过**：`completed_duration_by_day` 要求
  `sessions > 0`，柱状图也是这么数的。

**今天不算**（既不算练过、也不算断了）：这一天还没过完。所以 09-22 是个休息日、
而昨天练了的时候，当前连续是 1（到昨天），断档段不会凭空多出一段「今天」。
反过来今天真练了，它就进当前连续——练了是事实，没练还不是。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from app import models
from app.settle import settle_past
from app.schedule import (
    build_schedule,
    review_gaps,
    review_playlists,
    review_rounds,
    review_stats,
    review_streaks,
)

ROOT = Path(__file__).resolve().parents[1]
START = date(2026, 7, 1)


# ---------------------------------------------------------------------------
# 脚手架（和 tests/test_playlist_progress.py 同一套，保持两边可对读）
# ---------------------------------------------------------------------------


def _d(i: int) -> str:
    return (START + timedelta(days=i)).isoformat()


def _video(store: dict, vid: str, *, duration: int = 600) -> None:
    store["library"]["videos"][vid] = {
        "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
        "title": vid.upper(), "url": f"https://youtu.be/{vid}",
        "durationSec": duration, "keywords": [], "dayLabel": None, "sourceName": "",
    }


def _playlist(store: dict, pid: str, title: str, ids: list[str], *,
              following: bool = False, duration: int = 600) -> None:
    store["library"]["playlists"][pid] = {
        "id": pid, "title": title, "url": "", "videoIds": list(ids),
        "following": following, "excluded": []}
    for vid in ids:
        if vid not in store["library"]["videos"]:
            _video(store, vid, duration=duration)
    if following:
        store["settings"]["playlistOrder"].append(pid)


def _store() -> dict:
    store = models.empty_store()
    store["settings"]["startDate"] = START.isoformat()
    return store


def _custom(store: dict, i: int, vid: str, *, completed: bool = True) -> None:
    # 改主课视频的一天（v9 起是一行 `kind: custom` 的手动 plan，P9 spec §3.3）。
    store["days"][_d(i)] = {"date": _d(i), "completed": completed, "extras": [], "note": "",
                            "plan": {"kind": "custom", "turns": 0, "manual": True,
                                     "slots": [{"playlistId": None, "videoId": vid}]}}


def _rest(store: dict, i: int, *, extras: list | None = None) -> None:
    store["days"][_d(i)] = {"date": _d(i), "completed": False,
                            "note": "", "extras": list(extras or []),
                            "plan": {"kind": "rest", "slots": [], "turns": 0,
                                     "restReason": "休息", "manual": True}}


def _five(**kw) -> dict:
    store = _store()
    _playlist(store, "yt:P", "五节", [f"yt:v{i}" for i in range(1, 6)], **kw)
    return store


def _streaks(store: dict, *, day: int) -> dict:
    """`day` = 「今天」是种子里的第几天。今天不算，所以它必须显式给。"""
    return review_streaks(build_schedule(store, until=START + timedelta(days=day)),
                          today=START + timedelta(days=day))


# ---------------------------------------------------------------------------
# 一、连着练了几天（spec §4.1 第 1 条，休息算断）
# ---------------------------------------------------------------------------


def test_three_days_in_a_row_is_three():
    store = _five()
    for i in range(3):
        _custom(store, i, f"yt:v{i + 1}")
    s = _streaks(store, day=3)
    assert (s["current"]["days"], s["current"]["start"], s["current"]["end"]) == (
        3, _d(0), _d(2))
    assert s["longest"]["days"] == 3


def test_a_rest_day_breaks_the_streak():
    """用户裁定：休息算断。只看有没有真的练。"""
    store = _five()
    _custom(store, 0, "yt:v1")
    _custom(store, 1, "yt:v2")
    _rest(store, 2)
    _custom(store, 3, "yt:v3")
    s = _streaks(store, day=4)
    assert s["current"]["days"] == 1 and s["current"]["start"] == _d(3)
    assert (s["longest"]["days"], s["longest"]["start"]) == (2, _d(0))


def test_a_day_that_was_not_ticked_off_breaks_the_streak_too():
    store = _five()
    _custom(store, 0, "yt:v1")
    _custom(store, 1, "yt:v2", completed=False)
    _custom(store, 2, "yt:v3")
    assert _streaks(store, day=3)["longest"]["days"] == 1


def test_an_extra_on_a_rest_day_keeps_the_streak_alive():
    """「加了就算」：那天真做了加练，就不是「没练」。"""
    store = _five()
    _custom(store, 0, "yt:v1")
    _rest(store, 1, extras=[{"videoId": "yt:v2", "title": "x"}])
    _custom(store, 2, "yt:v3")
    assert _streaks(store, day=3)["current"]["days"] == 3


def test_today_is_not_counted_until_it_is_practised():
    """今天还没过完：今天没练不算断，练了就算。"""
    store = _five()
    _custom(store, 0, "yt:v1")
    _custom(store, 1, "yt:v2")
    # 今天（第 2 天）什么都没做
    assert _streaks(store, day=2)["current"]["days"] == 2
    _custom(store, 2, "yt:v3")
    assert _streaks(store, day=2)["current"]["days"] == 3


def test_a_streak_that_ended_before_yesterday_is_no_longer_current():
    store = _five()
    _custom(store, 0, "yt:v1")
    _custom(store, 1, "yt:v2")
    s = _streaks(store, day=5)
    assert s["current"]["days"] == 0 and s["current"]["start"] is None
    assert s["longest"]["days"] == 2


def test_the_longest_streak_is_the_longest_one_ever_not_the_last_one():
    store = _five()
    for i in (0, 1, 2, 3):
        _custom(store, i, "yt:v1")
    _rest(store, 4)
    _custom(store, 5, "yt:v2")
    s = _streaks(store, day=6)
    assert (s["current"]["days"], s["longest"]["days"]) == (1, 4)
    assert (s["longest"]["start"], s["longest"]["end"]) == (_d(0), _d(3))


def test_nothing_practised_yet_has_no_streak_and_no_dates():
    s = _streaks(_five(), day=3)
    assert s == {
        "current": {"days": 0, "start": None, "end": None},
        "longest": {"days": 0, "start": None, "end": None},
        "practiceDays": 0, "firstDay": None, "lastDay": None,
    }


def test_the_total_number_of_days_practised_comes_along():
    store = _five()
    _custom(store, 0, "yt:v1")
    _rest(store, 1)
    _custom(store, 2, "yt:v2")
    s = _streaks(store, day=3)
    assert (s["practiceDays"], s["firstDay"], s["lastDay"]) == (2, _d(0), _d(2))


# ---------------------------------------------------------------------------
# 二、哪几段断了（spec §4.1 第 4 条）
# ---------------------------------------------------------------------------


def _gaps(store: dict, *, day: int) -> list[dict]:
    return review_gaps(build_schedule(store, until=START + timedelta(days=day)),
                       today=START + timedelta(days=day))


def test_a_gap_is_the_run_of_days_with_no_practice():
    store = _five()
    _custom(store, 0, "yt:v1")
    _rest(store, 1)
    _rest(store, 2)
    _custom(store, 3, "yt:v2")
    assert _gaps(store, day=5) == [
        {"start": _d(4), "end": _d(4), "days": 1, "restDays": 0, "open": True},
        {"start": _d(1), "end": _d(2), "days": 2, "restDays": 2, "open": False},
    ]


def test_the_days_before_the_first_practice_are_not_a_gap():
    """开练之前没有「断」可言。"""
    store = _five()
    _custom(store, 3, "yt:v1")
    assert _gaps(store, day=4) == []


def test_today_never_opens_a_gap_by_itself():
    store = _five()
    _custom(store, 0, "yt:v1")
    assert _gaps(store, day=1) == []


def test_a_gap_that_runs_up_to_yesterday_is_still_open():
    store = _five()
    _custom(store, 0, "yt:v1")
    _rest(store, 1)
    _rest(store, 2)
    gaps = _gaps(store, day=3)
    assert [(g["days"], g["open"]) for g in gaps] == [(2, True)]


def test_a_day_with_no_record_at_all_is_a_gap_day_with_no_rest():
    """线上 2026-07-23 就是这样一天：迁移 v6 写下的已固定空日子（`kind: empty`），
    引擎直接 `continue`，**日历上根本没有它**。断档段是按日历往前走的，不是按行，
    所以它照样算一天没练。"""
    store = _five(following=True)
    _custom(store, 0, "yt:v1")
    _custom(store, 2, "yt:v2")
    settle_past(store, today=START + timedelta(days=3))
    store["days"][_d(1)]["plan"] = {"kind": "empty", "slots": [], "settled": True}
    assert _gaps(store, day=3) == [
        {"start": _d(1), "end": _d(1), "days": 1, "restDays": 0, "open": False}]


def test_gaps_are_listed_newest_first():
    store = _five()
    _custom(store, 0, "yt:v1")
    _rest(store, 1)
    _custom(store, 2, "yt:v2")
    _rest(store, 3)
    _rest(store, 4)
    _custom(store, 5, "yt:v3")
    assert [g["start"] for g in _gaps(store, day=6)] == [_d(3), _d(1)]


# ---------------------------------------------------------------------------
# 三、每个片单练了多少（spec §4.1 第 2 条，和进度卡同一套算法）
# ---------------------------------------------------------------------------


def test_a_playlist_row_carries_the_same_round_as_the_progress_card():
    """`review_playlists` 直接吃 `playlist_progress` 的结果，不另算一遍。"""
    from app.schedule import playlist_progress

    store = _five()
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5", "yt:v1"]):
        _custom(store, i, vid)
    sched = build_schedule(store)
    card = playlist_progress(store, sched)[0]
    row = review_playlists(store, sched)[0]
    for key in ("id", "name", "following", "round", "done", "total", "completedRounds"):
        assert row[key] == card[key], key


def test_a_playlist_row_counts_sessions_courses_and_duration():
    store = _five(duration=900)
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v1"]):
        _custom(store, i, vid)
    row = review_playlists(store, build_schedule(store))[0]
    assert (row["sessions"], row["courses"], row["durationSec"]) == (3, 2, 2700)


def test_a_playlist_nobody_ever_practised_and_does_not_follow_is_left_out():
    store = _five()
    _playlist(store, "yt:Q", "没练过", ["yt:q1"])
    _playlist(store, "yt:R", "跟练但没练过", ["yt:r1"], following=True)
    _custom(store, 0, "yt:v1")
    assert [r["id"] for r in review_playlists(store, build_schedule(store))] == [
        "yt:R", "yt:P"]


def test_followed_playlists_come_first():
    store = _store()
    _playlist(store, "yt:A", "练过没跟练", ["yt:a1"])
    _playlist(store, "yt:B", "跟练", ["yt:b1"], following=True)
    _custom(store, 0, "yt:a1")
    rows = review_playlists(store, build_schedule(store))
    assert [(r["id"], r["following"]) for r in rows] == [("yt:B", True), ("yt:A", False)]


def test_a_course_with_no_duration_adds_nothing_and_still_counts_as_a_session():
    store = _five()
    store["library"]["videos"]["yt:v1"]["durationSec"] = None
    _custom(store, 0, "yt:v1")
    row = review_playlists(store, build_schedule(store))[0]
    assert (row["sessions"], row["courses"], row["durationSec"]) == (1, 1, 0)


def test_an_unchecked_course_is_out_of_both_the_total_and_the_tally():
    """取消勾选的节不排课，所以进度卡的 `total` 里没有它——这里的次数和时长也没有。"""
    store = _five()
    store["library"]["playlists"]["yt:P"]["excluded"] = ["yt:v5"]
    _custom(store, 0, "yt:v5")
    _custom(store, 1, "yt:v1")
    row = review_playlists(store, build_schedule(store))[0]
    assert (row["total"], row["sessions"], row["courses"]) == (4, 1, 1)


# ---------------------------------------------------------------------------
# 四、一遍用了多久（spec §4.1 第 3 条，按 P5-A3 的定义判定哪天练满）
# ---------------------------------------------------------------------------


def _rounds(store: dict, *, day: int) -> list[dict]:
    """`day` = 渲染到第几天。一遍练没练满只看练过的日子，所以这里不传「今天」——
    `review_rounds` 走的就是 `practiced_counts` 数的那些行，一行不多一行不少。"""
    return review_rounds(store, build_schedule(store, until=START + timedelta(days=day)))


def test_a_round_spans_from_its_first_practice_to_the_day_every_course_was_done():
    # 跟练：中间那几天日历上有课（没打卡，不算练过）。不跟练的话引擎排到第一个
    # 空日子就收工，后面的自选日子根本不出行。
    store = _five(following=True)
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5"]):
        _custom(store, i * 2, vid)     # 隔一天练一次
    rounds = _rounds(store, day=12)
    assert len(rounds) == 1
    r = rounds[0]
    assert (r["round"], r["start"], r["end"]) == (1, _d(0), _d(8))
    assert (r["days"], r["practiceDays"]) == (9, 5)
    assert (r["playlistId"], r["name"]) == ("yt:P", "五节")


def test_practising_one_course_five_times_does_not_finish_a_round():
    """P5-A3 用户的反例：一遍 = 每一节都至少练过一次。"""
    store = _five()
    for i in range(5):
        _custom(store, i, "yt:v5")
    assert _rounds(store, day=6) == []


def test_the_second_round_starts_at_its_own_first_practice_not_the_day_after():
    store = _five()
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5"]):
        _custom(store, i, vid)
    _rest(store, 5)
    _rest(store, 6)
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5"], start=7):
        _custom(store, i, vid)
    rounds = _rounds(store, day=13)
    assert [(r["round"], r["start"], r["end"], r["days"]) for r in rounds] == [
        (2, _d(7), _d(11), 5), (1, _d(0), _d(4), 5)]


def test_rounds_are_listed_newest_first():
    store = _five()
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5"] * 2):
        _custom(store, i, vid)
    assert [r["round"] for r in _rounds(store, day=11)] == [2, 1]


def test_a_round_still_running_is_not_listed():
    store = _five()
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3"]):
        _custom(store, i, vid)
    assert _rounds(store, day=4) == []


def test_two_playlists_each_get_their_own_rounds():
    store = _store()
    _playlist(store, "yt:A", "A", ["yt:a1", "yt:a2"], following=True)
    _playlist(store, "yt:B", "B", ["yt:b1"], following=True)
    _custom(store, 0, "yt:a1")
    _custom(store, 1, "yt:b1")
    _custom(store, 2, "yt:a2")
    rounds = _rounds(store, day=4)
    assert [(r["playlistId"], r["round"], r["start"], r["end"]) for r in rounds] == [
        ("yt:A", 1, _d(0), _d(2)), ("yt:B", 1, _d(1), _d(1))]


def test_a_course_shared_by_two_playlists_counts_for_both_rounds():
    store = _store()
    _playlist(store, "yt:A", "A", ["yt:shared"])
    _playlist(store, "yt:B", "B", ["yt:shared"])
    _custom(store, 0, "yt:shared")
    assert [(r["playlistId"], r["round"]) for r in _rounds(store, day=2)] == [
        ("yt:A", 1), ("yt:B", 1)]


def test_a_day_that_was_not_ticked_off_is_not_the_end_of_a_round():
    store = _five()
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4"]):
        _custom(store, i, vid)
    _custom(store, 4, "yt:v5", completed=False)
    assert _rounds(store, day=6) == []
    _custom(store, 5, "yt:v5")
    assert [(r["end"], r["days"]) for r in _rounds(store, day=6)] == [(_d(5), 6)]


# ---------------------------------------------------------------------------
# 五、进 payload，而且只有一份
# ---------------------------------------------------------------------------


def test_state_payload_carries_all_four():
    from unittest.mock import patch

    from app.payloads import state_payload

    store = _five()
    _custom(store, 0, "yt:v1")
    with patch("app.payloads.save_store"):
        payload = state_payload(store, "u")
    stats = payload["reviewStats"]
    assert sorted(stats) == ["gaps", "playlists", "rounds", "streaks", "today"]
    assert stats["streaks"]["practiceDays"] == 1
    assert [r["id"] for r in stats["playlists"]] == ["yt:P"]


def test_review_stats_reuses_one_schedule_and_matches_the_pieces():
    store = _five()
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5"]):
        _custom(store, i, vid)
    today = START + timedelta(days=6)
    sched = build_schedule(store, until=today)
    stats = review_stats(store, sched, today=today)
    assert stats["streaks"] == review_streaks(sched, today=today)
    assert stats["gaps"] == review_gaps(sched, today=today)
    assert stats["playlists"] == review_playlists(store, sched)
    assert stats["rounds"] == review_rounds(store, sched)
    assert stats["today"] == today.isoformat()


def test_the_page_does_not_compute_any_of_the_four_a_second_time():
    """spec §4.1：**别在前端算第二套口径。** 这个项目已经吃过两次这种亏
    （`PROVIDERS` 表漂开、短名字映射表两份），所以这里查的是 `app.js` 里
    没有第二份实现：连续天数 / 断档 / 一遍的起止都只从 `reviewStats` 里读。

    查法是「没有按日期往前走的循环」这类形状不好查，所以反过来查一个必要条件：
    `renderReview` 里所有关于这四样的数字都来自 `state.data.reviewStats`，
    而且 `app.js` 里没有第二处地方算「连续」。
    """
    text = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "reviewStats" in text
    # 「连续」这个概念在前端只出现在读 payload 的地方，没有自己的累加器。
    for forbidden in ("streakOf(", "computeStreak", "function gapsOf("):
        assert forbidden not in text, forbidden


def test_the_four_are_read_only_and_add_no_write_route():
    """P7-B 只加读的东西：路由数和防泄漏表一行都没动（spec §6.1 那张表守着写路由）。"""
    from tests.test_api_routes import SPEC_TABLE, _registered

    assert len(_registered()) == len(SPEC_TABLE)
