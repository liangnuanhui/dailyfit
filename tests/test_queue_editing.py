"""当前这一遍的队列可以编辑（P4-D），外加两笔债。

这个 suite 守的还是 P4-C 那一条性质，只是这次动的是**队列内容**：

    任何编排动作都只许改「还没发出去的那截」。已经排过去的日子，逐字节不动。

三块，各自钉两头：

1. **`PATCH /api/tracks/{tid}/rounds/current`** —— 插课 / 删课 / 重排。边界是
   `consumed_total()`，**不是** `round.cursor`（cursor 是模拟的起点，真实库里
   轨道 A 的 cursor 是 0 而模拟已经吃掉 21 格）。请求要带上**整遍**队列，
   已消耗的那截必须逐字相同，否则 409 —— 与其让服务端默默拼接一份客户端没见过
   的结果，不如让一个拿着旧数据的页面当场撞墙。

2. **债一：`replace_track_remaining`**（handoff §8、spec §13.1）。它原来是
   `current["queue"] = list(ids)` + `cursor = 0`，**整遍换掉**，名字里的
   remaining 是假的。真实库上对轨道 B 用一次，7 月 24 日以来 B 的每一天都会
   换成别的课。不修的话，页面上会多两个安全的编辑入口，而导入那条老路照旧能
   把记录冲掉。

3. **债二：`consuming_slots` 漏记顺延吃掉的槽位**（spec §12.1、handoff §8）。
   顺延那天的行是 `consumesTrack: True` / `coursesConsumed: 1` 但
   `trackId: None` / `mains: []`，而 `consuming_slots` 是
   `for entry in row_mains(row)` 数的 —— 一次都不循环，于是顺延之后该轨道所有
   下标**整体偏早一格**，任何走 `days_ops` 的交换 / 改主课都会改错条目。
   P4-B、P4-C 都绕开了它（`consumed_index` / `consumed_total` 从模拟自己的游标
   取数，不数行），但队列编辑器要把下标显示给人看、还要按下标删课，绕不过去了。

   修它要动顺延那段的**行形状**，这与 spec §10「休息/顺延语义一行不动」冲突；
   §10 那条的适用范围到本期为止。所以这里正反两头都钉：行里多了一个
   `consumedSlots`，而休息 / 顺延 / 并课 / 自定义主课的**行为**一格不变
   （`test_the_row_shape_change_is_additive_only`，外加真实库副本上 97 行逐行
   相等的验收，写在 commit message 里）。
"""

from __future__ import annotations

from datetime import date, timedelta

from app import models
from app.days_ops import set_day_course, swap_days
from app.migrations import consuming_slots
from app.schedule import (
    build_schedule,
    consumed_index,
    consumed_total,
    open_round,
    order_prefix,
    row_consumed_tracks,
    track_queue,
)
from tests.boot import Boot

# ---------------------------------------------------------------------------
# 脚手架（和 `tests/test_plan_editing.py` 同一套，刻意重复：那个 suite 守的是
# 顺序和生命周期，这个守的是队列内容，两边各自改各自的种子不该互相拖累）
# ---------------------------------------------------------------------------


def _round(n: int, queue: list[str], cursor: int = 0, done: bool = False) -> dict:
    return {"n": n, "queue": list(queue), "cursor": cursor,
            "done": done, "finishedAt": None}


def _videos(store: dict, ids: list[str]) -> None:
    for vid in ids:
        store["library"]["videos"][vid] = {
            "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
            "title": vid.upper(), "url": f"https://youtu.be/{vid}",
            "durationSec": 600, "keywords": [], "dayLabel": None, "sourceName": "",
        }


def _store(start: str, **rounds_by_track: list[dict]) -> dict:
    store = models.empty_store()
    store["settings"]["startDate"] = start
    store["settings"]["trackOrder"] = list(rounds_by_track)
    store["tracks"] = {}
    for tid, rounds in rounds_by_track.items():
        store["tracks"][tid] = {
            "id": tid, "name": f"{tid} 的片单", "playlistId": None,
            "rounds": rounds, "archived": False,
        }
        _videos(store, [v for r in rounds for v in r["queue"]])
    return store


def _days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _rows(store: dict) -> list[tuple[str, str | None, list[str]]]:
    """(日期, 轨道, 那天发的课)——日历真正显示的东西。"""
    return [
        (r["date"], r.get("trackId"),
         [m.get("scheduledVideoId") for m in (r.get("mains") or [])])
        for r in build_schedule(store, horizon_days=120)
    ]


def _past(rows: list) -> list:
    today = date.today().isoformat()
    return [r for r in rows if r[0] <= today]


def _future(rows: list) -> list:
    today = date.today().isoformat()
    return [r for r in rows if r[0] > today]


def _rest(store: dict, date_str: str, *, shift: bool) -> None:
    """休息（`shift=True`，队列整体后推）/ 顺延（`shift=False`，吃掉一格）。"""
    store["days"][date_str] = {
        "date": date_str, "status": "rest", "restReason": "",
        "shiftSchedule": shift, "mainOverrideVideoId": None, "consumeTrack": None,
        "extras": [], "completed": False, "completedAt": None, "note": "",
    }


def _seeded() -> dict:
    """一条轨道，两遍：第 1 遍已封存但还没走完，第 2 遍开着。

    这就是真实库轨道 A 的形状（第 1 遍 22 格 done、第 2 遍 19 格开着），本期
    所有边界问题都从这个形状上长出来。
    """
    store = _store(
        _days_ago(9),
        A=[_round(1, [f"yt:a{i}" for i in range(1, 13)], done=True),
           _round(2, [f"yt:c{i}" for i in range(1, 8)])],
    )
    return store


def _seed_plan() -> None:
    models.save_store(_seeded(), models.owner_user_id())


def _seed_two_tracks() -> None:
    store = _store(
        _days_ago(9),
        A=[_round(1, [f"yt:a{i}" for i in range(1, 13)])],
        B=[_round(1, [f"yt:b{i}" for i in range(1, 13)])],
    )
    models.save_store(store, models.owner_user_id())


def _seed_sealed() -> None:
    """每一遍都封存了 —— 没有可编辑的那一遍。"""
    store = _store(_days_ago(3), A=[_round(1, ["yt:a1", "yt:a2"], done=True)])
    models.save_store(store, models.owner_user_id())


CURRENT = "/api/tracks/A/rounds/current"


# ---------------------------------------------------------------------------
# 一、队列编辑器：边界是 `consumed_total`
# ---------------------------------------------------------------------------


def test_the_editable_part_starts_where_the_simulation_stopped():
    """`consumed_index()` 是遍内下标，`consumed_total()` 是流水线下标。

    真实库的轨道 A：`consumed_total` 21、`consumed_index` 0 —— 第 1 遍 12/22 格
    已经发出去，第 2 遍一格都没发。所以「第 2 遍整遍都能改」，而口径**只能**从
    `consumed_total` 推，写死一个数字下次跑就错了（spec 的提醒：本机库是 9/11
    快照，线上更靠前）。
    """
    store = _seeded()
    eaten = consumed_total(store, "A")
    assert eaten == 10, eaten            # 开练日在 9 天前，含今天 10 天
    assert consumed_index(store, "A") == 0, "模拟还没走进第 2 遍"
    assert len(track_queue(store["tracks"]["A"])) == 19


def test_reordering_the_upcoming_queue_leaves_every_past_day_alone():
    with Boot(seed=_seed_plan) as app:
        before = _rows(app.store())
        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue[::-1]})
        assert status == 200, body

        after = _rows(app.store())
        assert _past(after) == _past(before), "重排把已经过去的日子改掉了"
        assert app.store()["tracks"]["A"]["rounds"][1]["queue"] == queue[::-1]


def test_inserting_a_course_reaches_the_calendar_without_touching_the_past():
    """用户真正要的那件事：往当前这一遍里补课（真实库是 19 → 24）。"""
    with Boot(seed=_seed_plan) as app:
        store = app.store()
        _videos(store, ["yt:new1"])
        models.save_store(store, models.owner_user_id())
        before = _rows(app.store())

        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue + ["yt:new1"]})
        assert status == 200, body

        after = _rows(app.store())
        assert _past(after) == _past(before)
        assert any("yt:new1" in vids for _, _, vids in _future(after)), \
            "补进去的课没有出现在未来的日历上"
        assert len(track_queue(app.store()["tracks"]["A"])) == 20


def test_removing_an_upcoming_course_pulls_the_rest_forward_only():
    with Boot(seed=_seed_plan) as app:
        before = _rows(app.store())
        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue[1:]})
        assert status == 200, body

        after = _rows(app.store())
        assert _past(after) == _past(before)
        assert not any(queue[0] in vids for _, _, vids in after), \
            "删掉的课还在日历上"


def test_rewriting_a_slot_that_has_already_been_handed_out_is_refused():
    """本期最重要的那条不变量，正面钉。

    `consumed_index` 之前的那截是只读的。客户端要么原样带回来，要么 409 —— 静默
    接受并把它挪回原位，等于让一个拿着旧数据的页面以为自己改成功了。
    """
    with Boot(seed=_seed_plan) as app:
        # 让模拟走进第 2 遍：第 1 遍缩到 8 格，10 格的消耗会吃进第 2 遍两格。
        store = app.store()
        store["tracks"]["A"]["rounds"][0]["queue"] = [f"yt:a{i}" for i in range(1, 9)]
        models.save_store(store, models.owner_user_id())
        assert consumed_index(app.store(), "A") == 2, "这条测试的前提没了"

        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue[::-1]})
        assert status == 409, (status, body)
        assert "已经" in body["error"], body
        assert app.store()["tracks"]["A"]["rounds"][1]["queue"] == queue, \
            "被拒绝的请求居然写进去了"


def test_the_delivered_prefix_may_be_reordered_nowhere_not_even_by_one_slot():
    """反面钉：只挪动已消耗那截里的一格，同样 409。"""
    with Boot(seed=_seed_plan) as app:
        store = app.store()
        store["tracks"]["A"]["rounds"][0]["queue"] = [f"yt:a{i}" for i in range(1, 9)]
        models.save_store(store, models.owner_user_id())
        frozen = consumed_index(app.store(), "A")
        assert frozen == 2, frozen

        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        swapped = list(queue)
        swapped[0], swapped[1] = swapped[1], swapped[0]
        status, body = app.request("PATCH", CURRENT, {"queue": swapped})
        assert status == 409, (status, body)


def test_the_cursor_is_never_touched_by_an_edit():
    """`cursor` 是这一遍喂给模拟的**起点**，不是「练到哪了」。

    动它等于把已经发出去的课从流水线里抽走，整条日历往前塌一格 —— P4-C 在「跳到
    下一遍」上已经栽过这一跤，队列编辑器不许重蹈。
    """
    with Boot(seed=_seed_plan) as app:
        store = app.store()
        store["tracks"]["A"]["rounds"][1]["cursor"] = 1
        models.save_store(store, models.owner_user_id())
        before = _rows(app.store())

        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue + ["yt:c1"]})
        assert status == 200, body
        assert app.store()["tracks"]["A"]["rounds"][1]["cursor"] == 1
        assert _past(_rows(app.store())) == _past(before)


def test_a_slot_before_the_cursor_is_read_only_too():
    """`cursor` 之前的格子压根不在流水线上，改它什么都不会发生 —— 所以一律锁住。

    锁的范围是 `queue[:consumed_index]`，而 `consumed_index >= cursor`。宁可多锁
    一截也不给「改了没反应」这种体验。
    """
    with Boot(seed=_seed_plan) as app:
        store = app.store()
        store["tracks"]["A"]["rounds"][1]["cursor"] = 2
        models.save_store(store, models.owner_user_id())

        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue[1:]})
        assert status == 409, (status, body)


def test_a_track_whose_rounds_are_all_sealed_has_no_editor():
    """spec §7：「改已封存的遍 → 不提供入口」。先开新一遍，再编排。"""
    with Boot(seed=_seed_sealed) as app:
        status, body = app.request("PATCH", CURRENT, {"queue": ["yt:a1"]})
        assert status == 409, (status, body)
        assert "封存" in body["error"], body


def test_an_unknown_track_is_a_404():
    with Boot(seed=_seed_plan) as app:
        status, body = app.request(
            "PATCH", "/api/tracks/nope/rounds/current", {"queue": []})
        assert status == 404, (status, body)


def test_a_course_that_is_not_in_the_library_is_refused():
    """队列里放一个片库里没有的 id，日历上会出现一行**没有视频**的课。

    那一行不报错、也点不开，是最难查的一种脏数据，所以在入口拦。
    """
    with Boot(seed=_seed_plan) as app:
        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue + ["yt:ghost"]})
        assert status == 400, (status, body)
        assert "yt:ghost" in body["error"], body


def test_emptying_the_upcoming_part_is_allowed_and_still_spares_the_past():
    """清空当前这一遍是合法的，而且只清得掉这一遍。

    第 1 遍（已封存）里还没发出去的那两格**不归这个入口管**——它们要走「跳到
    下一遍」。这正是「封存 = 不提供编辑入口」和「只许改未来」两条规矩的交界处。
    """
    with Boot(seed=_seed_plan) as app:
        before = _rows(app.store())
        eaten = consumed_total(app.store(), "A")
        status, body = app.request("PATCH", CURRENT, {"queue": []})
        assert status == 200, body
        after = _rows(app.store())
        assert _past(after) == _past(before)
        left = [v for _, _, vids in _future(after) for v in vids]
        assert left == [f"yt:a{i}" for i in range(eaten + 1, 13)], left


def test_a_queue_edit_does_not_disturb_the_frozen_rotation_prefix():
    """P4-C 的冻结前缀钉的是**槽位**。改队列内容不该碰它 —— 但要验，别假设。"""
    with Boot(seed=_seed_two_tracks) as app:
        app.request("PATCH", "/api/settings", {"trackOrder": ["B", "A"]})
        before = list(order_prefix(app.store()))
        assert before, "这条测试的前提是已经有一截冻结前缀"

        queue = list(app.store()["tracks"]["A"]["rounds"][0]["queue"])
        frozen = consumed_index(app.store(), "A")
        status, body = app.request(
            "PATCH", CURRENT, {"queue": queue[:frozen] + queue[frozen:][::-1]})
        assert status == 200, body
        assert order_prefix(app.store()) == before


def test_the_whole_state_payload_comes_back_so_the_page_can_just_redraw():
    with Boot(seed=_seed_plan) as app:
        queue = list(app.store()["tracks"]["A"]["rounds"][1]["queue"])
        status, body = app.request("PATCH", CURRENT, {"queue": queue})
        assert status == 200, body
        assert {"store", "schedule", "progress", "auth"} <= set(body), sorted(body)
        assert body["progress"]["A"]["editableFrom"] == consumed_index(app.store(), "A")
        assert body["progress"]["A"]["editableRound"] == 2


# ---------------------------------------------------------------------------
# 二、债一：`replace_track_remaining` 只换「剩下的」
# ---------------------------------------------------------------------------


def _import_replace(app: Boot, ids: list[str]) -> tuple[int, dict]:
    return app.request("POST", "/api/library/import", {
        "action": "replace_track_remaining",
        "trackId": "A",
        "enrichDurations": False,
        "videos": [{"id": v, "title": v.upper(),
                    "url": f"https://youtu.be/{v}"} for v in ids],
    })


def test_replacing_the_remaining_courses_spares_the_ones_already_handed_out():
    """债一，正面钉（handoff §8、spec §13.1）。

    原来是 `current["queue"] = list(ids)` + `cursor = 0` —— 整遍换掉。真实库上
    对轨道 B 用一次，改写 39 天过去的记录。
    """
    with Boot(seed=_seed_plan) as app:
        before = _rows(app.store())
        status, body = _import_replace(app, ["yt:z1", "yt:z2"])
        assert status == 200, body

        after = _rows(app.store())
        assert _past(after) == _past(before), "导入把已经过去的日子改掉了"
        assert [v for _, _, vids in _future(after) for v in vids] == ["yt:z1", "yt:z2"]


def test_replacing_drops_the_undelivered_tail_of_a_sealed_round_too():
    """「剩下的」是整条流水线上还没发出去的那截，跨遍。

    真实库的轨道 A 第 1 遍已封存却还剩一格没发；那一格也是「剩下的」，
    不然替换完它会从中间冒出来。
    """
    with Boot(seed=_seed_plan) as app:
        eaten = consumed_total(app.store(), "A")
        assert eaten < 12, "前提：第 1 遍还有没发出去的格子"
        status, body = _import_replace(app, ["yt:z1"])
        assert status == 200, body
        assert len(track_queue(app.store()["tracks"]["A"])) == eaten + 1


def test_replacing_on_a_brand_new_track_still_just_sets_the_queue():
    """一格都没发出去过的轨道，行为和以前逐字相同。"""
    with Boot(seed=_seed_plan) as app:
        status, body = app.request("POST", "/api/library/import", {
            "action": "replace_track_remaining",
            "trackId": "NEW",
            "enrichDurations": False,
            "videos": [{"id": "yt:z1", "title": "Z1", "url": "u"},
                       {"id": "yt:z2", "title": "Z2", "url": "u"}],
        })
        assert status == 200, body
        assert track_queue(app.store()["tracks"]["NEW"]) == ["yt:z1", "yt:z2"]


def test_replacing_does_not_reset_the_cursor():
    with Boot(seed=_seed_plan) as app:
        store = app.store()
        store["tracks"]["A"]["rounds"][1]["cursor"] = 1
        models.save_store(store, models.owner_user_id())
        _import_replace(app, ["yt:z1"])
        assert app.store()["tracks"]["A"]["rounds"][1]["cursor"] == 1


# ---------------------------------------------------------------------------
# 三、债二：顺延吃掉的那一格要记进行里
# ---------------------------------------------------------------------------


def _one_track(start_days_ago: int, n: int = 5) -> dict:
    return _store(_days_ago(start_days_ago),
                  A=[_round(1, [f"yt:v{i}" for i in range(n)])])


def test_a_skipped_day_records_the_slot_it_ate():
    """spec §12.1 的最小复现。

        模拟实际发的课                 修之前 `consuming_slots` 认为的
          D0 → v0                       (D0, A, 0) → queue[0] = v0   ✓
          D1 顺延（吃掉 v1）             —— 一行都不出，计数器不走
          D2 → v2                       (D2, A, 1) → queue[1] = v1   ✗ 早一格
    """
    store = _one_track(4)
    _rest(store, _days_ago(3), shift=False)
    rows = build_schedule(store)
    skipped = next(r for r in rows if r["date"] == _days_ago(3))

    assert skipped["kind"] == "rest"
    assert skipped["consumesTrack"] is True
    assert skipped["coursesConsumed"] == 1
    assert skipped["trackId"] is None, "顺延那天没有主课，行上也不该有轨道"
    assert skipped["mains"] == []
    assert skipped["consumedSlots"] == [{"trackId": "A", "videoId": "yt:v1"}]

    slots = consuming_slots(rows)
    assert [(t, i) for _d, t, i in slots][:3] == [("A", 0), ("A", 1), ("A", 2)]
    by_date = {d: i for d, _t, i in slots}
    assert by_date[_days_ago(4)] == 0
    assert by_date[_days_ago(3)] == 1, "顺延吃掉的是第 1 格"
    assert by_date[_days_ago(2)] == 2, "顺延之后的下标整体偏早了一格"


def test_a_plain_rest_day_eats_nothing_and_says_so():
    store = _one_track(4)
    _rest(store, _days_ago(3), shift=True)
    row = next(r for r in build_schedule(store) if r["date"] == _days_ago(3))
    assert row["consumesTrack"] is False
    assert row["coursesConsumed"] == 0
    assert row["consumedSlots"] == []
    assert [i for _d, _t, i in consuming_slots(build_schedule(store))][:3] == [0, 1, 2]


def test_changing_the_course_after_a_skipped_day_hits_the_one_that_day_shows():
    """债二真正的后果：走 `days_ops` 的改主课改的是错的那一条。"""
    store = _one_track(4)
    _rest(store, _days_ago(3), shift=False)
    target = _days_ago(2)
    shown = next(r for r in build_schedule(store) if r["date"] == target)
    assert shown["scheduledVideoId"] == "yt:v2"

    _videos(store, ["yt:fixed"])
    assert set_day_course(store, target, "yt:fixed") is True
    after = next(r for r in build_schedule(store) if r["date"] == target)
    assert after["scheduledVideoId"] == "yt:fixed"
    # 顺延吃掉的那一格不该被动到。
    assert store["tracks"]["A"]["rounds"][0]["queue"][1] == "yt:v1"


def test_swapping_two_days_across_a_skipped_one_moves_the_right_courses():
    store = _one_track(5, n=6)
    _rest(store, _days_ago(3), shift=False)
    before = {d: vids for d, _t, vids in _rows(store)}
    a, b = _days_ago(5), _days_ago(2)
    assert before[a] == ["yt:v0"] and before[b] == ["yt:v3"]

    swap_days(store, a, b)
    after = {d: vids for d, _t, vids in _rows(store)}
    assert after[a] == ["yt:v3"] and after[b] == ["yt:v0"]
    assert after[_days_ago(4)] == before[_days_ago(4)], "中间那天不该跟着变"


def test_the_row_shape_change_is_additive_only():
    """§10 说「休息/顺延/并课/自定义主课的规则一行不动」。本期只是把消耗的槽位
    **记进行里**，行为一格没变 —— 这里把四种日子的可见结果一次性钉住。

    （真实库副本上的 97 行逐行相等是另一半验收，记在 commit message 里。）
    """
    store = _one_track(6, n=8)
    _videos(store, ["yt:custom"])
    _rest(store, _days_ago(5), shift=True)      # 休息：整体后推
    _rest(store, _days_ago(4), shift=False)     # 顺延：吃掉一格，不出课
    store["days"][_days_ago(3)] = {             # 并课：一天两节
        "date": _days_ago(3), "status": "planned", "restReason": "",
        "shiftSchedule": True, "mainOverrideVideoId": None, "consumeTrack": None,
        "courseCount": 2, "extras": [], "completed": False,
        "completedAt": None, "note": "",
    }
    store["days"][_days_ago(2)] = {             # 自定义主课：不吃队列
        "date": _days_ago(2), "status": "planned", "restReason": "",
        "shiftSchedule": True, "mainOverrideVideoId": "yt:custom",
        "consumeTrack": False, "extras": [], "completed": False,
        "completedAt": None, "note": "",
    }
    rows = {r["date"]: r for r in build_schedule(store)}

    d = rows[_days_ago(6)]
    assert (d["kind"], d["coursesConsumed"], d["scheduledVideoId"]) == \
        ("workout", 1, "yt:v0")

    d = rows[_days_ago(5)]
    assert (d["kind"], d["consumesTrack"], d["coursesConsumed"]) == ("rest", False, 0)

    d = rows[_days_ago(4)]
    assert (d["kind"], d["consumesTrack"], d["coursesConsumed"]) == ("rest", True, 1)
    assert d["mains"] == [] and d["trackId"] is None

    d = rows[_days_ago(3)]
    assert d["coursesConsumed"] == 2
    assert [m["scheduledVideoId"] for m in d["mains"]] == ["yt:v2", "yt:v3"]

    d = rows[_days_ago(2)]
    assert (d["kind"], d["consumesTrack"], d["coursesConsumed"]) == ("custom", False, 0)
    assert d["main"]["id"] == "yt:custom"

    d = rows[_days_ago(1)]
    assert d["scheduledVideoId"] == "yt:v4", "自定义主课那天不吃队列，下一节接着来"


def test_row_consumed_tracks_is_the_one_way_to_count_eaten_slots():
    """反面钉：`row_mains` 数不出顺延吃掉的那一格，所以别再拿它数。"""
    store = _one_track(3)
    _rest(store, _days_ago(2), shift=False)
    rows = build_schedule(store)
    skipped = next(r for r in rows if r["date"] == _days_ago(2))

    from app.schedule import row_mains

    assert row_mains(skipped) == []
    assert row_consumed_tracks(skipped) == ["A"]
    # 历史行和自定义主课行都不吃队列。
    assert all(row_consumed_tracks(r) == []
               for r in rows if r.get("fromHistory") or r["kind"] == "custom")


def test_a_skipped_day_with_no_courses_left_eats_nothing():
    """队列见底时顺延什么都吃不到 —— `consumedSlots` 必须是空的，不能凭空记一格。"""
    store = _one_track(3, n=2)
    _rest(store, date.today().isoformat(), shift=False)
    rows = build_schedule(store)
    today = next((r for r in rows if r["date"] == date.today().isoformat()), None)
    if today is not None and today["kind"] == "rest":
        assert today["consumedSlots"] == []


def test_the_collapsed_round_block_says_there_is_something_to_fill_in():
    """「一键补齐」埋在三层点击之下，折叠状态要先说一句「下面有东西可点」。

    路径是：计划页 → 找到这个片单 → 点「改这一遍的课」展开 → 才看得见那个按钮。
    而它解决的正是用户最早提的那个问题（FORGE 片单 24 条，页面只排了 19）。
    数的是**同一个数**：队列编辑器读 `state.queueDraft.queue`（从能编辑的那一遍
    拷出来的），折叠时直接读同一遍的 `queue`，所以两处不会打架。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")
    block = js.split("function roundBlockHtml(")[1].split("\n  /**")[0]
    assert "unplacedCount(p)" in block, "折叠状态没算「还差几节」"
    assert "一键补齐" in block, "提示里要指得出下面那个按钮叫什么"
    # 展开的时候不要重复说一遍——编辑器里就有那个按钮。
    assert "open ? 0 : unplacedCount(p)" in block

    counter = js.split("function unplacedCount(p)")[1].split("\n  /**")[0]
    assert "(r) => !r.done" in counter, "数的必须是能编辑的那一遍（open_round）"
    assert "playlistId" in counter, "没有来源片单就没有「还差几节」可言"
