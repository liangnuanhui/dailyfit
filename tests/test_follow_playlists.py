"""P6-A：去掉轨道，排课直接按片单（`docs/plans/2026-09-17-p6-follow-playlists.md`）。

这个文件钉的是 §4 的排课规则：片单顺序（§4.1）、下一节（§4.2）、多个片单之间（§4.3）、
日详情里的操作（§4.5），以及跟练开关和导入（§6.4、§8）。

所有日期相对今天现算。
"""

from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

from app import models
from app.days_ops import override_day_course, set_course_count, set_rest, swap_days
from app.schedule import (
    build_schedule,
    next_course,
    playlist_progress,
    playlist_sequence,
    set_following,
)
from app.settle import settle_past
from tests.boot import Boot
from tests.legacy_days import as_v9
from tests.playlist_store import (
    TODAY,
    add_playlist,
    courses,
    d,
    ids,
    new_store,
    rec,
    two_playlists,
    video,
)
from datetime import timedelta

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 一、§4.1 片单顺序：按标题里的 Day 数字，不按导入顺序
# ---------------------------------------------------------------------------


def test_a_playlist_imported_in_reverse_is_scheduled_day_1_first():
    """线上 FORGE 存的是 Day 24 → Day 1。用户：「每个片单中的子集都要按 DAY1→DAY2→DAY3 的顺序排」。"""
    store = new_store()
    vids = [f"yt:f{n}" for n in range(5, 0, -1)]            # 导入顺序 Day 5 … Day 1
    for n, vid in zip(range(5, 0, -1), vids):
        video(store, vid, day=n)
    add_playlist(store, "yt:PLF", vids)
    assert playlist_sequence(store, "yt:PLF") == ["yt:f1", "yt:f2", "yt:f3", "yt:f4", "yt:f5"]
    assert ids(store, 0, 5) == ["yt:f1", "yt:f2", "yt:f3", "yt:f4", "yt:f5"]


def test_videos_without_a_day_number_go_last_in_import_order():
    """HIIT IT HARD 第一个视频没有标题、没有 Day 数字：排在最后，不排在最前。"""
    store = new_store()
    video(store, "yt:blank", title="")
    video(store, "yt:intro", title="Intro")
    video(store, "yt:d2", day=2)
    video(store, "yt:d1", day=1)
    add_playlist(store, "yt:PL", ["yt:blank", "yt:d2", "yt:intro", "yt:d1"])
    assert playlist_sequence(store, "yt:PL") == ["yt:d1", "yt:d2", "yt:blank", "yt:intro"]


def test_a_playlist_without_any_day_number_keeps_its_import_order():
    """PROJECT ROX 一个 Day 数字都没有。"""
    store = new_store()
    add_playlist(store, "yt:PL", ["yt:z", "yt:y", "yt:x"])
    assert playlist_sequence(store, "yt:PL") == ["yt:z", "yt:y", "yt:x"]


def test_a_repeated_day_number_keeps_import_order_between_the_two():
    store = new_store()
    video(store, "yt:second", day=1)
    video(store, "yt:first", day=1)
    video(store, "yt:zero", day=0)
    add_playlist(store, "yt:PL", ["yt:second", "yt:first", "yt:zero"])
    assert playlist_sequence(store, "yt:PL") == ["yt:zero", "yt:second", "yt:first"]


def test_a_duplicate_id_is_one_course_and_an_unchecked_course_is_not_scheduled():
    store = new_store()
    add_playlist(store, "yt:PL", ["yt:a1", "yt:a2", "yt:a1", "yt:a3"], days=True)
    store["library"]["playlists"]["yt:PL"]["excluded"] = ["yt:a2"]
    assert playlist_sequence(store, "yt:PL") == ["yt:a1", "yt:a3"]
    assert ids(store, 0, 4) == ["yt:a1", "yt:a3", "yt:a1", "yt:a3"]


# ---------------------------------------------------------------------------
# 二、§4.2 下一节 = 这一遍还没练过的第一节
# ---------------------------------------------------------------------------


def test_next_course_is_the_first_one_this_round_has_not_practised():
    seq = ["d1", "d2", "d3", "d4"]
    assert next_course(seq, {}) == "d1"
    assert next_course(seq, {"d1": 1, "d3": 1}) == "d2"
    assert next_course(seq, {"d1": 1, "d2": 1, "d3": 1, "d4": 1}) == "d1"   # 第 2 遍从头
    assert next_course(seq, {"d1": 2, "d2": 1, "d3": 1, "d4": 1}) == "d2"
    assert next_course(seq, {"d1": 5, "d2": 1, "d3": 1}) == "d4"


def test_practice_from_anywhere_counts_and_the_plan_skips_it():
    """练过的记录不看是从哪里排出来的：加练、自选视频练过的节，排课时跳过。"""
    store = new_store(-3)
    add_playlist(store, "yt:PLA", [f"yt:a{i}" for i in range(1, 5)], days=True)
    rec(store, -3, mainOverrideVideoId="yt:a2", completed=True, status="completed")
    rec(store, -2, status="rest", restReason="休息",
        extras=[{"videoId": "yt:a3", "id": "yt:a3", "title": "A3"}])
    rec(store, -1, status="rest", restReason="休息")
    as_v9(store, today=TODAY)
    settle_past(store)
    assert ids(store, 0, 4) == ["yt:a1", "yt:a4", "yt:a1", "yt:a2"]


def test_a_round_rolls_over_to_day_1_on_its_own():
    """§9 第 3 条：一遍练完自动开始下一遍。"""
    store = new_store()
    add_playlist(store, "yt:PLA", ["yt:a1", "yt:a2", "yt:a3"], days=True)
    assert ids(store, 0, 7) == ["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a2", "yt:a3", "yt:a1"]


def test_an_unchecked_past_day_puts_its_course_back_on_the_next_day():
    """§4.2：「没打卡的课会自动再排回来」——不再有「错过」和「补回」。"""
    store = new_store(-2)
    add_playlist(store, "yt:PLA", [f"yt:a{i}" for i in range(1, 5)], days=True)
    rec(store, -2, completed=True, status="completed")          # a1 练了
    settle_past(store)                                           # -1：a2，没打卡
    assert ids(store, -2, 4) == ["yt:a1", "yt:a2", "yt:a2", "yt:a3"]


def test_today_unchecked_shows_its_course_and_tomorrow_the_next_one_until_today_passes():
    """报告里被问到的那种情况：今天还没打卡。

    今天排到 a1，推算里记它练过一次，所以明天是 a2——日历上看得到的是「照计划练」的样子。
    今天过去了还没打卡，固定记录里 a1 没练，明天重新推算，a1 回到明天。
    """
    store = new_store(0)
    add_playlist(store, "yt:PLA", [f"yt:a{i}" for i in range(1, 5)], days=True)
    settle_past(store)
    assert ids(store, 0, 3) == ["yt:a1", "yt:a2", "yt:a3"]

    tomorrow = deepcopy(store)
    settle_past(tomorrow, today=TODAY + timedelta(days=1))
    assert ids(tomorrow, 0, 3) == ["yt:a1", "yt:a1", "yt:a2"]


def test_today_checked_in_settles_and_tomorrow_is_the_next_course():
    store = new_store(0)
    add_playlist(store, "yt:PLA", [f"yt:a{i}" for i in range(1, 5)], days=True)
    rec(store, 0, completed=True, status="completed")
    as_v9(store, today=TODAY)
    settle_past(store)
    assert store["days"][d(0)]["plan"]["settled"] is True
    assert store["days"][d(0)]["plan"]["slots"] == [{"playlistId": "yt:PLA", "videoId": "yt:a1"}]
    tomorrow = deepcopy(store)
    settle_past(tomorrow, today=TODAY + timedelta(days=1))
    assert ids(tomorrow, 0, 3) == ["yt:a1", "yt:a2", "yt:a3"]


# ---------------------------------------------------------------------------
# 三、§4.3 多个片单之间
# ---------------------------------------------------------------------------


def test_two_playlists_take_turns_in_the_order_given():
    store = two_playlists()
    assert ids(store, 0, 6) == ["yt:a1", "yt:b1", "yt:a2", "yt:b2", "yt:a3", "yt:b3"]
    store["settings"]["playlistOrder"] = ["yt:PLB", "yt:PLA", "yt:PLA"]
    assert ids(store, 0, 6) == ["yt:b1", "yt:a1", "yt:a2", "yt:b2", "yt:a3", "yt:a4"]


def test_the_rotation_goes_on_from_the_settled_days():
    """已固定的日子占了几个轮转位置，未来就从那里接着轮：昨天是 A，今天就是 B。"""
    store = two_playlists(start=-3)
    settle_past(store)
    assert [r["playlistId"] for r in build_schedule(store)[:5]] == \
        ["yt:PLA", "yt:PLB", "yt:PLA", "yt:PLB", "yt:PLA"]
    assert all(r.get("settled") for r in build_schedule(store)[:3])


def test_a_playlist_that_is_not_followed_is_never_scheduled():
    store = two_playlists()
    store["library"]["playlists"]["yt:PLB"]["following"] = False     # 排列里还留着也不排
    assert ids(store, 0, 4) == ["yt:a1", "yt:a2", "yt:a3", "yt:a4"]


def test_nothing_followed_means_nothing_scheduled_but_day_content_still_shows():
    store = new_store()
    add_playlist(store, "yt:PLA", ["yt:a1"], following=False)
    assert build_schedule(store) == []
    rec(store, 0, note="只有备注")
    rows = build_schedule(store)
    assert [r["date"] for r in rows] == [d(0)] and rows[0]["kind"] == "custom"


def test_sequential_finishes_the_round_it_started_then_moves_on():
    """一个练完再练下一个：先练当前这一遍最小的片单；一样小，先练已经开了头的；再按排列。"""
    store = two_playlists(a=3, b=2)
    store["settings"]["scheduleMode"] = "sequential"
    assert ids(store, 0, 10) == ["yt:a1", "yt:a2", "yt:a3", "yt:b1", "yt:b2",
                                 "yt:a1", "yt:a2", "yt:a3", "yt:b1", "yt:b2"]
    # B 这一遍已经开了头，A 还没有 → 先把 B 练完
    started = two_playlists(start=-1, a=3, b=2)
    started["settings"]["scheduleMode"] = "sequential"
    rec(started, -1, mainOverrideVideoId="yt:b1", completed=True, status="completed")
    as_v9(started, today=TODAY)
    settle_past(started)
    assert ids(started, 0, 4) == ["yt:b2", "yt:a1", "yt:a2", "yt:a3"]


def test_a_junk_mode_is_rotate():
    store = two_playlists()
    store["settings"]["scheduleMode"] = "zigzag"
    assert ids(store, 0, 4) == ["yt:a1", "yt:b1", "yt:a2", "yt:b2"]


# ---------------------------------------------------------------------------
# 四、§4.5 日详情里的操作
# ---------------------------------------------------------------------------


def test_rest_moves_this_course_to_the_next_day():
    """「休息：今天不练，这节课挪到明天。」"""
    store = two_playlists()
    before = ids(store, 0, 5)
    rec(store, 0, status="rest", restReason="休息")
    as_v9(store)
    assert ids(store, 0, 6) == ["rest", *before]


def test_merge_takes_the_next_course_too_and_pulls_the_rest_forward():
    """「放在前一天训练：这节课挪到前一天一起练，后面的课都提前一天。」
    引擎这一侧没变：前一天多吃一节队列，轮到的下一个片单的那一节。"""
    store = two_playlists()
    before = ids(store, 0, 6)
    rec(store, 0, courseCount=2)
    as_v9(store)
    got = courses(store, 0, 5)
    assert got[0][1] == tuple(before[:2])
    assert [c[0] for _d, c in got[1:]] == before[2:6]


def test_split_puts_the_second_course_back_on_the_next_day():
    """「拆开：今天只练一节，多出来的那节挪到明天。」"""
    store = two_playlists()
    rec(store, 0, courseCount=2)
    as_v9(store)
    merged = courses(store, 0, 2)
    set_course_count(store, d(0), 1)
    assert ids(store, 0, 2) == [merged[0][1][0], merged[0][1][1]]


def test_an_override_with_a_video_outside_every_followed_playlist_keeps_every_playlist_in_order():
    """§11 第 6 条：某个未来日子改主课视频为 HYROX → 那天显示 HYROX，HYROX 不变成跟练中。

    P9 起：后面不顺延——2 天后占着 A 的位置换成 h1，a2 由 A 的下一个训练日（4 天后）接着排，
    B 一格不动（P9 spec §3.3、§6 第 4 条）。"""
    store = two_playlists()
    add_playlist(store, "yt:PLH", ["yt:h1"], following=False)
    override_day_course(store, d(2), "yt:h1")
    assert ids(store, 0, 7) == ["yt:a1", "yt:b1", "yt:h1", "yt:b2", "yt:a2", "yt:b3", "yt:a3"]
    assert store["library"]["playlists"]["yt:PLH"]["following"] is False
    assert "yt:PLH" not in store["settings"]["playlistOrder"]


def test_an_override_with_a_followed_course_keeps_it_off_every_other_future_day():
    """§4.5：视频属于跟练中的片单，在这一天过去之前，其他未来日子不再排它——前面的也不排。

    P9 起：4 天后排了 a2（自选视频），2 天后的 A 让开它排 a3；4 天后占着 A 的位置，后面不
    顺延，6 天后 A 排 a4（P9 spec §2.2 第 3 条、§3.3）。"""
    store = two_playlists()
    override_day_course(store, d(4), "yt:a2")
    got = ids(store, 0, 8)
    assert got[4] == "yt:a2"
    assert got.count("yt:a2") == 1, got
    assert got == ["yt:a1", "yt:b1", "yt:a3", "yt:b2", "yt:a2", "yt:b3", "yt:a4", "yt:b4"]


def test_an_override_that_passes_checked_in_is_practised_and_not_scheduled_again():
    """P9 起：今天 a3 占着 A 的位置，明天轮到 B（P9 spec §3.3）。"""
    store = two_playlists(start=0)
    override_day_course(store, d(0), "yt:a3")
    store["days"][d(0)].update(completed=True)
    settle_past(store)
    tomorrow = deepcopy(store)
    settle_past(tomorrow, today=TODAY + timedelta(days=1))
    got = ids(tomorrow, 0, 8)
    assert got.count("yt:a3") == 1, got
    assert got[:6] == ["yt:a3", "yt:b1", "yt:a1", "yt:b2", "yt:a2", "yt:b3"]


def test_an_override_that_passes_unchecked_is_scheduled_again():
    """§4.5：「这天过去了还没练，它会重新被排。」

    P9 起：今天 a3 占着 A 的位置、后面不顺延；没打卡，a3 回到它在 A 里的位置（P9 spec §3.3）。"""
    store = two_playlists(start=0)
    override_day_course(store, d(0), "yt:a3")
    settle_past(store)
    assert ids(store, 0, 6).count("yt:a3") == 1
    tomorrow = deepcopy(store)
    settle_past(tomorrow, today=TODAY + timedelta(days=1))
    got = ids(tomorrow, 0, 8)
    assert got[0] == "yt:a3"
    assert got[1:].count("yt:a3") == 1, got              # 回到它在 A 里的位置
    assert got[1:6] == ["yt:b1", "yt:a1", "yt:b2", "yt:a2", "yt:b3"]
    assert got[6] == "yt:a3"


def test_overriding_a_merged_day_drops_the_merge():
    store = two_playlists()
    rec(store, 0, courseCount=2)
    as_v9(store)
    override_day_course(store, d(0), "yt:b5")
    assert len(store["days"][d(0)]["plan"]["slots"]) == 1
    assert courses(store, 0, 1)[0][1] == ("yt:b5",)


def _swap_leaves_other_days(store: dict, a: int, b: int, span: int = 10) -> None:
    before = ids(store, 0, span)
    swap_days(store, d(a), d(b))
    after = ids(store, 0, span)
    expected = list(before)
    expected[a], expected[b] = before[b], before[a]
    assert after == expected, (before, after)


def test_swapping_two_courses_of_different_playlists_changes_only_those_two_days():
    """「和这天交换：两天的课互换，别的日子不变。」"""
    _swap_leaves_other_days(two_playlists(), 0, 1)
    _swap_leaves_other_days(two_playlists(), 1, 6)


def test_swapping_two_courses_of_the_same_playlist_two_days_apart_leaves_the_day_between():
    """spec §4.5 写的「等于给两天各改主课视频一次」照字面做，中间那天会从 B 变成 A：两天都
    不占轮转位置，轮转往前错两位。交换出来的课占着原来那天的位置（`takesTurn`）。"""
    _swap_leaves_other_days(two_playlists(), 0, 2)
    store = two_playlists()
    store["settings"]["playlistOrder"] = ["yt:PLA", "yt:PLA", "yt:PLB"]
    _swap_leaves_other_days(store, 1, 5, span=12)


def test_swapping_a_rest_day_with_a_workout_changes_only_those_two_days():
    """P6 之前 `test_decoupled_days` 钉过同一件事（不相邻的休息和训练日交换，中间的日子
    一节不变）。位置跟着课走的话，中间那几天轮到的片单会错开一位。"""
    store = two_playlists()
    rec(store, 1, status="rest", restReason="休息")
    as_v9(store)
    _swap_leaves_other_days(store, 1, 2)
    assert build_schedule(store)[2]["kind"] == "rest"
    far = two_playlists()
    rec(far, 5, status="rest", restReason="休息")
    as_v9(far)
    _swap_leaves_other_days(far, 1, 5)
    far2 = two_playlists()
    rec(far2, 1, status="rest", restReason="休息")
    as_v9(far2)
    _swap_leaves_other_days(far2, 1, 6, span=12)


def test_a_rest_after_a_swap_still_moves_the_swapped_course_on():
    """P4 那条 bug（交换过的日子没法顺延，课被丢掉或者排两次）在新模型里的样子：交换出来的
    课是那天手动行里的一节（P9 起交换把两天写成手动行，spec §3.1），那天改成休息，它就回到
    排课里，一节不丢、不重复。另一天交换出来的课还钉在它自己的日子上。"""
    store = two_playlists()
    swap_days(store, d(1), d(2))                          # 1: a2，2: b1
    set_rest(store, d(1), "休息")
    got = ids(store, 0, 8)
    assert got[:4] == ["yt:a1", "rest", "yt:b1", "yt:a2"], got
    assert all(got.count(v) == 1 for v in got if v != "rest"), got


def test_a_swap_is_its_own_undo():
    store = two_playlists()
    before = ids(store, 0, 10)
    swap_days(store, d(1), d(4))
    swap_days(store, d(1), d(4))
    assert ids(store, 0, 10) == before


def test_swapped_days_still_come_back_if_they_pass_unchecked():
    store = two_playlists(start=0)
    swap_days(store, d(0), d(1))                   # 今天 b1，明天 a1
    settle_past(store)
    tomorrow = deepcopy(store)
    settle_past(tomorrow, today=TODAY + timedelta(days=1))
    got = ids(tomorrow, 0, 6)
    assert got[:2] == ["yt:b1", "yt:a1"]
    assert got[2:] == ["yt:a2", "yt:b1", "yt:a3", "yt:b2"], got


# ---------------------------------------------------------------------------
# 五、跟练开关 / 排列 / 导入（HTTP）
# ---------------------------------------------------------------------------


def _seed_two() -> None:
    models.save_store(two_playlists(start=0), models.owner_user_id())


def test_turning_following_off_leaves_only_the_other_and_on_again_resumes_where_it_was():
    """§11 第 5 条：关掉 A → 未来只排 B；再打开 → A 从上次练到的地方接着排。"""
    def seed():
        store = two_playlists(start=-2)
        rec(store, -2, completed=True, status="completed")          # a1
        rec(store, -1, completed=True, status="completed")          # b1
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", "/api/playlists/yt%3APLA", {"following": False})
        assert status == 200, body
        store = app.store()
        assert store["settings"]["playlistOrder"] == ["yt:PLB"]
        assert ids(store, 0, 3) == ["yt:b2", "yt:b3", "yt:b4"]

        status, body = app.request("PATCH", "/api/playlists/yt%3APLA", {"following": True})
        assert status == 200, body
        store = app.store()
        assert store["settings"]["playlistOrder"] == ["yt:PLB", "yt:PLA"]
        # 轮转接着已固定的两天往下数（第 3 个位置轮到排列里的第 1 个，B）；A 从 a2 接着排。
        assert ids(store, 0, 4) == ["yt:b2", "yt:a2", "yt:b3", "yt:a3"]


def test_turning_following_off_removes_every_position_in_the_order():
    store = two_playlists()
    store["settings"]["playlistOrder"] = ["yt:PLA", "yt:PLB", "yt:PLA"]
    set_following(store, "yt:PLA", False)
    assert store["settings"]["playlistOrder"] == ["yt:PLB"]
    set_following(store, "yt:PLA", True)
    set_following(store, "yt:PLA", True)
    assert store["settings"]["playlistOrder"] == ["yt:PLB", "yt:PLA"]


def test_patching_a_playlist_checks_what_it_is_given():
    with Boot(seed=_seed_two) as app:
        assert app.request("PATCH", "/api/playlists/yt%3Anope", {"following": True})[0] == 404
        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"excluded": ["yt:b1"]})
        assert status == 400 and "不在这个片单里" in body["error"], body
        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"excluded": [f"yt:a{i}" for i in range(1, 7)]})
        assert status == 400, body
        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"excluded": ["yt:a1", "yt:a1"]})
        assert status == 200, body
        assert app.store()["library"]["playlists"]["yt:PLA"]["excluded"] == ["yt:a1"]
        assert app.request("PATCH", "/api/playlists/yt%3APLA", {"bogus": 1})[0] == 400


def test_an_unchecked_course_leaves_the_round_total():
    """§5：取消勾选的课不算进「一遍」的总节数；练过的记录照样在，勾回来立刻算回来。"""
    store = new_store(-1)
    add_playlist(store, "yt:PLA", ["yt:a1", "yt:a2", "yt:a3"], days=True)
    rec(store, -1, completed=True, status="completed")               # a1
    settle_past(store)
    card = playlist_progress(store)[0]
    assert (card["round"], card["done"], card["total"]) == (1, 1, 3)
    store["library"]["playlists"]["yt:PLA"]["excluded"] = ["yt:a2", "yt:a3"]
    card = playlist_progress(store)[0]
    assert (card["round"], card["done"], card["total"]) == (2, 0, 1)


def test_the_order_only_takes_followed_playlists_and_must_keep_each_of_them():
    with Boot(seed=_seed_two) as app:
        ok = app.request("PATCH", "/api/settings",
                         {"playlistOrder": ["yt:PLB", "yt:PLA", "yt:PLA"]})
        assert ok[0] == 200, ok
        assert app.store()["settings"]["playlistOrder"] == ["yt:PLB", "yt:PLA", "yt:PLA"]
        assert app.request("PATCH", "/api/settings", {"playlistOrder": ["yt:PLX"]})[0] == 400
        assert app.request("PATCH", "/api/settings", {"playlistOrder": ["yt:PLA"]})[0] == 400
        app.request("PATCH", "/api/playlists/yt%3APLB", {"following": False})
        assert app.request("PATCH", "/api/settings",
                           {"playlistOrder": ["yt:PLA", "yt:PLB"]})[0] == 400
        assert app.request("PATCH", "/api/settings", {"trackOrder": ["A"]})[0] == 400


def test_importing_only_puts_a_playlist_into_the_library_and_does_not_follow_it():
    """§6.4：导入只做一件事，放进片库。跟练只由用户手动开关（§2）。"""
    with Boot(seed=_seed_two) as app:
        body = {"videos": [{"id": "yt:n1", "title": "New Day 1", "dayLabel": 1}],
                "playlist": {"id": "yt:PLN", "title": "新片单"}, "enrichDurations": False}
        status, resp = app.request("POST", "/api/library/import", body)
        assert status == 200, resp
        store = app.store()
        new = store["library"]["playlists"]["yt:PLN"]
        assert new["following"] is False and new["excluded"] == []
        assert "yt:PLN" not in store["settings"]["playlistOrder"]
        assert "tracks" not in store


def test_re_importing_adds_new_videos_and_keeps_following_and_unchecked_courses():
    with Boot(seed=_seed_two) as app:
        app.request("PATCH", "/api/playlists/yt%3APLA", {"excluded": ["yt:a6"]})
        body = {"videos": [{"id": "yt:a2"}, {"id": "yt:a7", "title": "A Day 7", "dayLabel": 7}],
                "playlist": {"id": "yt:PLA", "title": "A"}, "enrichDurations": False}
        status, resp = app.request("POST", "/api/library/import", body)
        assert status == 200, resp
        pl = app.store()["library"]["playlists"]["yt:PLA"]
        assert pl["videoIds"] == [f"yt:a{i}" for i in range(1, 8)]
        assert pl["following"] is True and pl["excluded"] == ["yt:a6"]


def test_the_old_import_actions_are_refused_not_silently_ignored():
    with Boot(seed=_seed_two) as app:
        status, _ = app.request("POST", "/api/library/import",
                                {"videos": [], "action": "append_track", "trackId": "A",
                                 "enrichDurations": False})
        assert status == 400


def test_a_single_video_import_without_a_playlist_still_works():
    with Boot(seed=_seed_two) as app:
        status, resp = app.request("POST", "/api/library/import",
                                   {"videos": [{"id": "yt:solo", "title": "Solo"}],
                                    "playlist": None, "enrichDurations": False})
        assert status == 200, resp
        assert "yt:solo" in app.store()["library"]["videos"]


def test_a_brand_new_user_gets_an_empty_state():
    def seed():
        models.save_store(models.empty_store(), models.owner_user_id())

    with Boot(seed=seed) as app:
        status, body = app.request("GET", "/api/state")
        assert status == 200, body
        assert body["schedule"] == [] and body["playlistProgress"] == []
        assert body["store"]["settings"]["playlistOrder"] == []
        assert "progress" not in body and "tracks" not in body["store"]


def test_the_progress_cards_say_which_playlists_are_followed():
    store = two_playlists()
    add_playlist(store, "yt:PLC", ["yt:c1"], following=False)
    cards = {c["id"]: c["following"] for c in playlist_progress(store)}
    assert cards == {"yt:PLA": True, "yt:PLB": True, "yt:PLC": False}


# ---------------------------------------------------------------------------
# 六、旧引擎只许迁移用
# ---------------------------------------------------------------------------


def test_the_frozen_track_engine_is_only_imported_by_migrations():
    offenders = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path.name in ("migrations.py", "legacy_tracks.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("legacy_tracks"):
                offenders.append(str(path.relative_to(ROOT)))
            if isinstance(node, ast.Import) and any(a.name.endswith("legacy_tracks")
                                                    for a in node.names):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], offenders
