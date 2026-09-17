"""排课模式：轮流来（rotate）还是一个练完再练下一个（sequential）？——P4-E。

这个 suite 守的是**一条**性质，和 P4-C / P4-D 是同一条，只是这次动的是取课规则：

    任何编排动作都只许改「还没发出去的那截」。已经排过去的日子，逐字节不动。

外加本期自己的那条：

    sequential 下，**用户改完队列长度之后，顺序依然是「一条练完再下一条」**，
    不需要回去调 `trackOrder`。

## 为什么要新增一个字段，而不是继续摆 `trackOrder`

顺序执行 P4-D 就能表达（spec §14.6 的修订框，验收时实测）：轮转是**按位置**
取模的，把一条轨道重复到它的队列长度就是顺序执行——

    order = ["A","B"]           ->  ABABABABAB
    order = ["A"]*5 + ["B"]*5   ->  AAAAABBBBB   ← 顺序执行

**但它脆**：队列长度被硬编码进了 `trackOrder`，长度一变就散架——

    order = ["A"]*3 + ["B"]*3   （队列各 5 节）  ->  AAABBBAABB

而 `PATCH /api/tracks/{tid}/rounds/current`（P4-D）让用户随时能改队列长度。
所以本期的价值**不是「让它可能」，是「让它在用户改完队列之后仍然正确」**。
正反两头都钉在这里：

* `test_sequential_survives_a_longer_queue` / `..._a_shorter_queue` —— 新写法扛得住；
* `test_the_hardcoded_workaround_breaks_on_the_same_edit` —— 老写法在同一次编辑上散架。

## 三个坑

1. **没有这个键的 store 行为必须逐字节不变。** 和 `trackOrderPrefix` 一样，
   `scheduleMode` **不进 `DEFAULT_STORE`**：缺席就是 `"rotate"`，**这个键不需要
   迁移**。（同一期还了另一笔债、把 `STORE_VERSION` 升到了 5，那是 history 的裸
   id，和排课模式没关系——见 `tests/test_migration_v5.py`。）
2. **换模式要先冻前缀。** 「天然兼容 `trackOrderPrefix`」这句话只在前缀**已经
   存在**时成立。真实库那份 9/11 快照根本没有这个键（它是 P4-C 之后才写的），
   直接给 `settings["scheduleMode"]` 赋值会把过去每一天重算成别的课——和
   spec §7 修订框里那张 39~43 天的表是同一个坑。所以换模式和改顺序一样，
   **只有一个入口** `schedule.set_schedule_mode()`，它先冻后写。
3. **`tracks_exhausted()`。** `trackOrder = ["A"]` 今天就不行：A 空了直接收工，
   B 永远轮不到。sequential 下「A 练完换 B」必须真的换过去——换得过去是因为
   两条都在 `order` 里；**不在 `order` 里的轨道，sequential 也变不出来**
   （`test_a_track_left_out_of_the_order_still_never_gets_a_day`）。
"""

from __future__ import annotations

from datetime import date, timedelta

from app import models
from app.schedule import (
    build_schedule,
    consumed_total,
    freeze_order_prefix,
    order_prefix,
    schedule_mode,
    set_schedule_mode,
    set_track_order,
)
from tests.boot import Boot

# ---------------------------------------------------------------------------
# 脚手架（和 `tests/test_plan_editing.py` / `test_queue_editing.py` 同一套，
# 刻意重复：那两个 suite 守的是顺序和队列内容，这个守的是取课规则）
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
    for tid, rounds in rounds_by_track.items():
        store["tracks"][tid] = {
            "id": tid, "name": f"{tid} 的片单", "playlistId": None,
            "rounds": rounds, "archived": False,
        }
        _videos(store, [v for r in rounds for v in r["queue"]])
    return store


def _days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _ids(n: int, tid: str) -> list[str]:
    return [f"yt:{tid.lower()}{i}" for i in range(1, n + 1)]


def _letters(store: dict) -> str:
    """把日历上的训练日念成一串轨道字母：``"AAAAABBBBB"``。"""
    return "".join(
        r["trackId"] for r in build_schedule(store, horizon_days=200)
        if r.get("kind") == "workout" and r.get("trackId")
    )


def _rows(store: dict) -> list[tuple[str, str | None, list[str]]]:
    """(日期, 轨道, 那天发的课)——日历真正显示的东西。"""
    return [
        (r["date"], r.get("trackId"),
         [m.get("scheduledVideoId") for m in (r.get("mains") or [])])
        for r in build_schedule(store, horizon_days=200)
    ]


def _past(rows: list) -> list:
    today = date.today().isoformat()
    return [r for r in rows if r[0] <= today]


def _future(rows: list) -> list:
    today = date.today().isoformat()
    return [r for r in rows if r[0] > today]


def _ab(a: int = 5, b: int = 5, *, start_days_ago: int = 0) -> dict:
    store = _store(
        _days_ago(start_days_ago),
        A=[_round(1, _ids(a, "A"))],
        B=[_round(1, _ids(b, "B"))],
    )
    store["settings"]["trackOrder"] = ["A", "B"]
    return store


# ---------------------------------------------------------------------------
# 一、缺席即今天 —— 没有 `scheduleMode` 的 store 逐字节不变
# ---------------------------------------------------------------------------


def test_a_store_without_the_key_is_rotate_and_says_so():
    store = _ab()
    assert "scheduleMode" not in store["settings"]
    assert schedule_mode(store) == "rotate"


def test_a_store_without_the_key_schedules_exactly_as_before():
    """本期的底线，和 `trackOrderPrefix` 那条一模一样。"""
    store = _ab()
    before = _rows(store)
    assert before, "这个种子本来就该排得出课来"
    assert _letters(store) == "ABABABABAB"
    assert _rows(store) == before
    assert "scheduleMode" not in store["settings"]


def test_writing_rotate_explicitly_changes_not_one_row():
    """把今天的行为显式写下来，日历一行都不许动。"""
    store = _ab()
    before = _rows(store)
    store["settings"]["scheduleMode"] = "rotate"
    assert _rows(store) == before


def test_a_junk_mode_falls_back_to_rotate_instead_of_blowing_up():
    """手改过的库 / 老备份里可能有任何东西。日历不该因为一个字符串停摆。"""
    store = _ab()
    before = _rows(store)
    store["settings"]["scheduleMode"] = "zigzag"
    assert schedule_mode(store) == "rotate"
    assert _rows(store) == before


# ---------------------------------------------------------------------------
# 二、sequential 到底是什么
# ---------------------------------------------------------------------------


def test_sequential_finishes_one_track_before_starting_the_next():
    store = _ab()
    store["settings"]["scheduleMode"] = "sequential"
    assert _letters(store) == "AAAAABBBBB"


def test_rotate_is_still_the_interleaving_it_always_was():
    store = _ab()
    store["settings"]["scheduleMode"] = "rotate"
    assert _letters(store) == "ABABABABAB"


def test_sequential_follows_the_order_the_user_put_the_tracks_in():
    """`trackOrder` 在 sequential 下不再是「逐格轮转的模板」，而是**先后顺序**。"""
    store = _ab()
    store["settings"]["scheduleMode"] = "sequential"
    store["settings"]["trackOrder"] = ["B", "A"]
    assert _letters(store) == "BBBBBAAAAA"


def test_sequential_ignores_the_repetitions_the_old_workaround_needed():
    """老写法那串重复元素在 sequential 下是无害的噪声，不是第二套语义。"""
    store = _ab()
    store["settings"]["scheduleMode"] = "sequential"
    store["settings"]["trackOrder"] = ["A"] * 3 + ["B"] * 3
    assert _letters(store) == "AAAAABBBBB"


def test_three_tracks_run_one_after_another():
    store = _store(
        _days_ago(0),
        A=[_round(1, _ids(2, "A"))],
        B=[_round(1, _ids(3, "B"))],
        C=[_round(1, _ids(2, "C"))],
    )
    store["settings"]["trackOrder"] = ["A", "B", "C"]
    store["settings"]["scheduleMode"] = "sequential"
    assert _letters(store) == "AABBBCC"


def test_sequential_walks_every_round_of_a_track_before_moving_on():
    """「练完」的口径是**整条流水线**（各遍首尾相接），不是「当前这一遍」。"""
    store = _store(
        _days_ago(0),
        A=[_round(1, _ids(2, "A"), done=True),
           _round(2, ["yt:a3", "yt:a4"])],
        B=[_round(1, _ids(2, "B"))],
    )
    _videos(store, ["yt:a3", "yt:a4"])
    store["settings"]["trackOrder"] = ["A", "B"]
    store["settings"]["scheduleMode"] = "sequential"
    assert _letters(store) == "AAAABB"


# ---------------------------------------------------------------------------
# 三、`tracks_exhausted()` 那个坑（约束 3）
# ---------------------------------------------------------------------------


def test_when_the_first_track_runs_out_the_next_one_really_takes_over():
    """A 空了之后必须真的换到 B，而不是当场收工。

    `trackOrder = ["A"]` 今天就是当场收工（下一条测试），所以这条不是白写的：
    sequential 的「优先取第一条还有课的」如果和 `tracks_exhausted()` 没对齐，
    日历会在 A 的最后一节之后直接断掉，B 的课一节都发不出来。
    """
    store = _ab(a=2, b=3)
    store["settings"]["scheduleMode"] = "sequential"
    assert _letters(store) == "AABBB"
    assert len([r for r in build_schedule(store, horizon_days=200)
                if r.get("kind") == "workout"]) == 5


def test_a_track_left_out_of_the_order_still_never_gets_a_day():
    """sequential **不是**「不用管 trackOrder 了」。

    `trackOrder = ["A"]` 的意思一直是「只排 A」。A 空了日历就到头，B 一节都不发
    ——两种模式下都一样。spec §14.6 那半句「`trackOrder = ["A"]` 确实不行」说的
    就是这件事，它不是本期要修的 bug，是「轨道得先进 order」这条不变量的样子。
    """
    store = _ab(a=2, b=3)
    store["settings"]["trackOrder"] = ["A"]
    store["settings"]["scheduleMode"] = "sequential"
    assert _letters(store) == "AA"


def test_an_empty_track_in_front_does_not_stall_the_queue_behind_it():
    """一条空轨道排在最前面，只是被跳过，不是把后面的都堵住。"""
    store = _store(
        _days_ago(0),
        A=[_round(1, [])],
        B=[_round(1, _ids(3, "B"))],
    )
    store["settings"]["trackOrder"] = ["A", "B"]
    store["settings"]["scheduleMode"] = "sequential"
    assert _letters(store) == "BBB"


# ---------------------------------------------------------------------------
# 四、本期真正的验收：改完队列长度之后，顺序依然对
# ---------------------------------------------------------------------------


def test_the_old_workaround_only_works_at_one_exact_queue_length():
    """spec §14.6 修订框里那两行，钉成测试。"""
    store = _ab()
    store["settings"]["trackOrder"] = ["A"] * 5 + ["B"] * 5
    assert _letters(store) == "AAAAABBBBB"

    store["settings"]["trackOrder"] = ["A"] * 3 + ["B"] * 3
    assert _letters(store) == "AAABBBAABB"


def test_the_hardcoded_workaround_breaks_on_the_same_edit():
    """老写法：给 A 加两节课，顺序当场散架。**这就是本期存在的理由。**"""
    store = _ab()
    store["settings"]["trackOrder"] = ["A"] * 5 + ["B"] * 5
    assert _letters(store) == "AAAAABBBBB"

    _videos(store, ["yt:a6", "yt:a7"])
    store["tracks"]["A"]["rounds"][0]["queue"] += ["yt:a6", "yt:a7"]
    assert _letters(store) == "AAAAABBBBBAA", "老写法要是没散架，这一期就白做了"


def test_sequential_survives_a_longer_queue():
    """同一次编辑，sequential 仍然是「一条练完再下一条」，`trackOrder` 没动过。"""
    store = _ab()
    store["settings"]["scheduleMode"] = "sequential"
    order_before = list(store["settings"]["trackOrder"])
    assert _letters(store) == "AAAAABBBBB"

    _videos(store, ["yt:a6", "yt:a7"])
    store["tracks"]["A"]["rounds"][0]["queue"] += ["yt:a6", "yt:a7"]
    assert _letters(store) == "AAAAAAABBBBB"
    assert store["settings"]["trackOrder"] == order_before, "用户不该需要回去改顺序"


def test_sequential_survives_a_shorter_queue():
    store = _ab()
    store["settings"]["scheduleMode"] = "sequential"
    del store["tracks"]["A"]["rounds"][0]["queue"][3:]
    assert _letters(store) == "AAABBBBB"


def test_sequential_survives_a_queue_edit_made_through_the_api():
    """端到端：用 P4-D 那条路由真的改一次队列长度，past 不动、future 仍然顺序。

    这条是本期的验收标准本身（「改完队列长度之后排课顺序依然是一条练完再下一条，
    不需要用户回去调 `trackOrder`」），所以走的是**真实的 HTTP 入口**，不是
    直接改 dict：中间隔着 `consumed_index` 的 409 校验和 `trackOrderPrefix`，
    少验一层都不算数。
    """

    def seed() -> None:
        store = _ab(a=8, b=8, start_days_ago=5)
        store["settings"]["scheduleMode"] = "sequential"
        freeze_order_prefix(store)
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        before = _rows(app.store())
        assert _letters(app.store()).startswith("AAAAAAAA"), _letters(app.store())

        store = app.store()
        eaten = consumed_total(store, "A")
        assert 0 < eaten < 8, f"种子要让模拟正好排在 A 的中间，现在是 {eaten}"

        queue = list(store["tracks"]["A"]["rounds"][0]["queue"])
        # 队列末尾插两节新课（片库里得先有），再删掉最后一节没发出去的。
        for vid in ("yt:a9", "yt:a10"):
            store["library"]["videos"][vid] = {
                "id": vid, "provider": "yt", "nativeId": vid.split(":")[1],
                "title": vid.upper(), "url": f"https://youtu.be/{vid}",
                "durationSec": 600, "keywords": [], "dayLabel": None,
                "sourceName": "",
            }
        models.save_store(store, models.owner_user_id())
        new_queue = queue[:-1] + ["yt:a9", "yt:a10"]

        status, _ = app.request(
            "PATCH", "/api/tracks/A/rounds/current", {"queue": new_queue})
        assert status == 200, status

        after_store = app.store()
        after = _rows(after_store)
        assert _past(after) == _past(before), "改队列把已经过去的日子改掉了"

        letters = _letters(after_store)
        assert letters == "A" * 9 + "B" * 8, letters
        assert after_store["settings"]["trackOrder"] == ["A", "B"], \
            "用户没有、也不该需要回去调 trackOrder"


# ---------------------------------------------------------------------------
# 五、和 `trackOrderPrefix` 的关系（约束 2）—— 验，不假设
# ---------------------------------------------------------------------------


def test_switching_the_mode_without_freezing_first_is_what_we_are_protecting_against():
    """反面：直接给 `settings["scheduleMode"]` 赋值会重写过去。

    spec §14.6 写的「和冻结前缀天然兼容，所以不需要迁移」只说对了后半句。
    前缀**不存在**时（P4-C 之前存下来的每一份 store，包括真实库那份 9/11 快照）
    换模式和换 `trackOrder` 是同一个坑：日历每次从 `startDate` 整条重算，
    取课规则一变，早已过去的那些天跟着变。
    """
    store = _ab(a=10, b=10, start_days_ago=12)
    assert "trackOrderPrefix" not in store["settings"]
    before = _rows(store)

    store["settings"]["scheduleMode"] = "sequential"

    changed = [(b, a) for b, a in zip(_past(before), _past(_rows(store))) if a != b]
    assert changed, "这条测试要是不再报警，说明保护没了，不是坑没了"


def test_switching_to_sequential_leaves_every_past_day_alone():
    """正面：走 `set_schedule_mode()`，过去逐字节不动，明天才换口径。"""
    store = _ab(a=10, b=10, start_days_ago=12)
    before = _rows(store)

    set_schedule_mode(store, "sequential")

    after = _rows(store)
    assert _past(after) == _past(before), "换模式把已经过去的日子改掉了"
    assert _future(after) != _future(before), "换了模式，未来总该不一样"
    assert schedule_mode(store) == "sequential"


def test_switching_back_to_rotate_also_leaves_the_past_alone():
    store = _ab(a=10, b=10, start_days_ago=12)
    set_schedule_mode(store, "sequential")
    before = _rows(store)

    set_schedule_mode(store, "rotate")

    assert _past(_rows(store)) == _past(before)
    assert schedule_mode(store) == "rotate"


def test_switching_the_mode_freezes_exactly_the_slots_already_handed_out():
    store = _ab(a=10, b=10, start_days_ago=12)
    set_schedule_mode(store, "sequential")
    prefix = order_prefix(store)
    assert prefix, "换模式必须先冻前缀"
    assert len(prefix) == consumed_total(store, "A") + consumed_total(store, "B")


def test_switching_the_mode_twice_is_idempotent_on_the_prefix():
    store = _ab(a=10, b=10, start_days_ago=12)
    set_schedule_mode(store, "sequential")
    first = list(order_prefix(store))
    set_schedule_mode(store, "sequential")
    assert order_prefix(store) == first


def test_the_frozen_prefix_still_wins_over_the_mode_for_slots_already_out():
    """前缀钉的是**槽位**：前 N 格照前缀走，第 N+1 格起才按新模式取。"""
    store = _ab(a=10, b=10, start_days_ago=12)
    set_schedule_mode(store, "sequential")
    prefix = order_prefix(store)
    letters = _letters(store)
    assert letters[:len(prefix)] == "".join(prefix)
    tail = letters[len(prefix):]
    assert tail == "A" * tail.count("A") + "B" * tail.count("B"), tail


def test_a_mode_switch_then_a_queue_edit_still_leaves_the_past_alone():
    """两件事叠起来做——本期最容易出事的组合。"""
    store = _ab(a=10, b=10, start_days_ago=12)
    set_schedule_mode(store, "sequential")
    before = _rows(store)

    _videos(store, ["yt:a11", "yt:a12"])
    store["tracks"]["A"]["rounds"][0]["queue"] += ["yt:a11", "yt:a12"]

    assert _past(_rows(store)) == _past(before)


def test_reordering_under_sequential_still_only_bites_from_tomorrow():
    store = _ab(a=10, b=10, start_days_ago=12)
    set_schedule_mode(store, "sequential")
    before = _rows(store)

    set_track_order(store, ["B", "A"])

    assert _past(_rows(store)) == _past(before)


# ---------------------------------------------------------------------------
# 六、休息 / 顺延 / 并课 / 自定义主课：语义一行不动（约束 4）
# ---------------------------------------------------------------------------


def _sprinkled(mode: str) -> dict:
    """同一份日记录，两种模式各跑一遍——行的**形状**必须一模一样。"""
    store = _ab(a=10, b=10, start_days_ago=12)
    store["settings"]["scheduleMode"] = mode
    store["days"] = {
        _days_ago(10): {"date": _days_ago(10), "status": "rest",
                        "restReason": "休息", "shiftSchedule": True,
                        "extras": [], "note": ""},
        _days_ago(8): {"date": _days_ago(8), "status": "rest",
                       "restReason": "跳过", "shiftSchedule": False,
                       "extras": [], "note": ""},
        _days_ago(6): {"date": _days_ago(6), "status": "planned",
                       "courseCount": 2, "extras": [], "note": ""},
        _days_ago(4): {"date": _days_ago(4), "status": "planned",
                       "mainOverrideVideoId": "yt:a10", "consumeTrack": False,
                       "extras": [], "note": ""},
    }
    return store


def _shape(store: dict) -> list[tuple]:
    return [
        (r["date"], r["kind"], r["status"], r.get("restReason"),
         r.get("consumesTrack"), r.get("coursesConsumed"), r.get("shiftSchedule"),
         len(r.get("consumedSlots") or []))
        for r in build_schedule(store, horizon_days=200)
    ]


def test_rest_and_shift_and_merged_days_keep_their_shape_in_sequential():
    """模式换的是「这一格取哪条轨道」，不是「哪天出不出课、出几节」。"""
    assert _shape(_sprinkled("sequential")) == _shape(_sprinkled("rotate"))


def test_a_shift_day_eats_one_slot_off_the_sequential_track():
    """顺延仍然吃一格，只是那一格现在从「正在练的那条」上扣。"""
    store = _ab(a=6, b=6, start_days_ago=0)
    store["settings"]["scheduleMode"] = "sequential"
    day = _days_ago(-1)  # 明天：顺延，且落在前缀之外
    store["days"][day] = {"date": day, "status": "rest", "restReason": "跳过",
                          "shiftSchedule": False, "extras": [], "note": ""}
    row = next(r for r in build_schedule(store, horizon_days=200)
               if r["date"] == day)
    assert row["consumedSlots"] == [{"trackId": "A", "videoId": "yt:a2"}], row
    assert _letters(store) == "A" * 5 + "B" * 6, _letters(store)


# ---------------------------------------------------------------------------
# 七、API
# ---------------------------------------------------------------------------


def _seed_api() -> None:
    store = _ab(a=10, b=10, start_days_ago=12)
    models.save_store(store, models.owner_user_id())


def test_patching_the_mode_stores_it_and_freezes_the_prefix():
    with Boot(seed=_seed_api) as app:
        before = _past(_rows(app.store()))
        status, body = app.request(
            "PATCH", "/api/settings", {"scheduleMode": "sequential"})
        assert status == 200, (status, body)

        store = app.store()
        assert store["settings"]["scheduleMode"] == "sequential"
        assert order_prefix(store), "换模式没冻前缀"
        assert _past(_rows(store)) == before, "换模式把过去改掉了"


def test_an_unknown_mode_is_refused_before_it_touches_the_store():
    with Boot(seed=_seed_api) as app:
        status, body = app.request(
            "PATCH", "/api/settings", {"scheduleMode": "zigzag"})
        assert status in (400, 422), (status, body)
        assert "scheduleMode" not in app.store()["settings"]


def test_patching_only_the_start_date_does_not_invent_a_mode():
    """部分更新：没传的字段一个都不许碰（`SettingsPatch` 的规矩）。"""
    # P5-A：排出过课的过去已经固定，开练日锁住（`start_date_lock`）。这条测的是
    # 部分更新，用一个还没开始排课的账号。
    def seed() -> None:
        models.save_store(_ab(a=10, b=10, start_days_ago=0), models.owner_user_id())

    with Boot(seed=seed) as app:
        status, _ = app.request(
            "PATCH", "/api/settings", {"startDate": "2026-07-01"})
        assert status == 200, status
        assert "scheduleMode" not in app.store()["settings"]


def test_order_and_mode_can_be_changed_in_one_patch():
    with Boot(seed=_seed_api) as app:
        before = _past(_rows(app.store()))
        status, _ = app.request("PATCH", "/api/settings",
                                {"trackOrder": ["B", "A"],
                                 "scheduleMode": "sequential"})
        assert status == 200, status
        store = app.store()
        assert store["settings"]["trackOrder"] == ["B", "A"]
        assert store["settings"]["scheduleMode"] == "sequential"
        assert _past(_rows(store)) == before, "一次改两样把过去改掉了"


def test_the_state_payload_carries_the_mode_so_the_page_can_show_it():
    with Boot(seed=_seed_api) as app:
        app.request("PATCH", "/api/settings", {"scheduleMode": "sequential"})
        _, state = app.request("GET", "/api/state")
        assert state["store"]["settings"]["scheduleMode"] == "sequential"


# ---------------------------------------------------------------------------
# 八、界面：② 那一步的第五档
# ---------------------------------------------------------------------------


def test_the_plan_page_offers_the_fifth_mode():
    """spec §14.5 那张卡现在是五档，第五档必须真的把 `scheduleMode` 发出去。"""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")
    modes = js.split("function modeOptionsHtml(")[1].split("function manualOpen()")[0]
    assert '"sequential"' in modes, "模式选择器里没有第五档"
    for key in ("rotate", "weighted", "single", "manual"):
        assert f'"{key}"' in modes, f"原来的第 {key} 档没了"

    bind = js.split("function bindArrangeCard()")[1]
    assert "scheduleMode" in bind, "保存时没把 scheduleMode 发给服务端"

    # 「引擎今天做不到」那段旧注释必须撤掉——它现在是假的。
    assert "引擎今天做不到" not in js
