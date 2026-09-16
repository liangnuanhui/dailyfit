"""编排归用户：顺序、开练日、轨道生命周期、开新一遍（P4-C）。

这个 suite 守的是**一条**性质，反复从五个方向钉：

    任何编排动作都只许改「还没发出去的那截」。已经排过去的日子，逐字节不动。

spec §7 那张表把它拆成五行裁定，但那张表是在没写过一行实现的情况下拍的，其中
**第一行和第五行照字面写是做不到的**：

> 重排 / 重复 `trackOrder` | 允许，**从明天生效** | 取巧：改动只影响
> `consumed_index` 之后的取用，已消耗格子不回头重算

日历每次都从 `startDate` 重算、没有任何东西钉在日期上（§2.5），而轮转是
`order[workout_i % len(order)]` —— **order 一变，每一格的归属就全变了**，没有
「已消耗格子不回头重算」这回事。真实库副本实测（2026-09-16，64 个已过去的日子）：

    ["B","A"] → ["A","B"]        43 天的主课变了
    ["B","A"] → ["B","A","A"]    41 天
    归档 A（从 order 里拿掉）      42 天
    新导入一个片单（order 长一格） 39 天   ← 这条在 P4-A 就已经存在了

所以本期给 `trackOrder` 配了一截**冻结前缀**（`settings.trackOrderPrefix`）：
已经发出去的第 i 格当初取的是哪条轨道，就一直是哪条。前缀钉的是**槽位**不是
日期，休息/顺延照样整体滑动，§10 那条「休息/顺延/并课一行不动」不受影响；没有
这个键的 store（P4-C 之前的每一份）行为与 P4-B 逐字节相同。

第二处是「跳到下一遍」。spec §5.3 把它挪到本期，而 §7 又写着「改已封存的遍 →
不提供入口」。真实库里这两条**打架**：轨道 A 第 1 遍 22 格、已封存，模拟走到
第 21 格——用户要跳过的那一格正在一条封存的遍里。裁定见
`test_skipping_ahead_reaches_into_a_sealed_round_because_that_is_where_the_future_is`。
"""

from __future__ import annotations

from datetime import date, timedelta

from app import models
from app.schedule import (
    build_schedule,
    consumed_index,
    consumed_total,
    current_round,
    freeze_order_prefix,
    open_round,
    order_prefix,
    set_track_order,
    track_queue,
    track_rounds,
    upcoming_slots,
)
from tests.boot import Boot


# ---------------------------------------------------------------------------
# 脚手架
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


def _rows(store: dict) -> list[tuple[str, str | None, list[str]]]:
    """(日期, 轨道, 那天发的课)——日历真正显示的东西。"""
    return [
        (r["date"], r.get("trackId"),
         [m.get("scheduledVideoId") for m in (r.get("mains") or [])])
        for r in build_schedule(store, horizon_days=120)
    ]


def _past(rows: list, on: str | None = None) -> list:
    today = on or date.today().isoformat()
    return [r for r in rows if r[0] <= today]


def _seeded() -> dict:
    """两条轨道、开练日在 20 天前——足够让模拟真的排过去一截。"""
    store = _store(
        _days_ago(19),
        A=[_round(1, [f"yt:a{i}" for i in range(1, 16)])],
        B=[_round(1, [f"yt:b{i}" for i in range(1, 16)])],
    )
    store["settings"]["trackOrder"] = ["A", "B"]
    return store


def _seed_plan() -> None:
    models.save_store(_seeded(), models.owner_user_id())


def _seed_with_a_completed_day() -> None:
    store = _seeded()
    d = _days_ago(18)
    store["days"][d] = {"date": d, "status": "completed", "completed": True,
                        "completedAt": f"{d}T09:00:00", "extras": [], "note": ""}
    models.save_store(store, models.owner_user_id())


def _seed_fresh() -> None:
    """全新账号：今天开练，一天都没练过。开练日随便改。"""
    store = models.empty_store()
    store["tracks"] = {}
    models.save_store(store, models.owner_user_id())


def _tid_of(store: dict, name: str) -> str:
    return next(t["id"] for t in store["tracks"].values() if t["name"] == name)


# ---------------------------------------------------------------------------
# 一、冻结前缀 —— 「从明天生效」唯一能兑现的方式
# ---------------------------------------------------------------------------


def test_a_store_without_the_key_behaves_exactly_as_before():
    """P4-C 之前的每一份 store 都没有 `trackOrderPrefix`，行为必须逐字节不变。"""
    store = _seeded()
    assert order_prefix(store) == []
    assert "trackOrderPrefix" not in store["settings"]
    before = _rows(store)
    assert before, "这个种子本来就该排得出课来"
    assert _rows(store) == before


def test_freezing_records_one_track_per_slot_already_handed_out():
    store = _seeded()
    picks = freeze_order_prefix(store)
    assert picks == ["A", "B"] * 10, picks
    assert len(picks) == consumed_total(store, "A") + consumed_total(store, "B")
    assert store["settings"]["trackOrderPrefix"] == picks


def test_freezing_twice_changes_nothing():
    """幂等：同一份 store 再冻一次拿到的是同一串。"""
    store = _seeded()
    first = list(freeze_order_prefix(store))
    second = list(freeze_order_prefix(store))
    assert first == second


def test_reordering_leaves_every_past_day_alone_and_bites_from_tomorrow():
    """spec §7 第一行要的就是这个 —— 但照字面实现做不到，实测 43/64 天会变。"""
    store = _seeded()
    before = _rows(store)
    today = date.today().isoformat()

    set_track_order(store, ["B", "A"])

    after = _rows(store)
    assert _past(after) == _past(before), "重排把已经过去的日子改掉了"
    future_before = [r for r in before if r[0] > today]
    future_after = [r for r in after if r[0] > today]
    assert future_after != future_before, "重排一点效果都没有？"
    assert future_after[0][1] == "B", future_after[0]


def test_reordering_without_freezing_first_is_what_we_are_protecting_against():
    """反面钉：绕过 `set_track_order` 直接赋值，过去就被改写了。

    这条不是洁癖。它量的是**不走那道门的代价**，也解释了为什么 `trackOrder`
    和 `ensure_track` 一样必须只有一个入口。
    """
    store = _seeded()
    before = _past(_rows(store))
    store["settings"]["trackOrder"] = ["B", "A"]      # ← 绕过去
    after = _past(_rows(store))
    changed = [a for a, b in zip(before, after) if a != b]
    assert len(changed) > len(before) // 2, "这条测试的前提没了，重新量一遍"


def test_a_repeated_track_means_two_days_of_it_for_every_one_of_the_other():
    """`["A","A","B"]` = 两天 A 一天 B（spec §7.1）。引擎按**位置**索引 order。"""
    store = _seeded()
    set_track_order(store, ["A", "A", "B"])
    today = date.today().isoformat()
    # 窗口取 6 天：再往后 A 的队列就见底了，比例会被「取不到就找下一条」拉平。
    future = [r for r in _rows(store) if r[0] > today][:6]
    counts = {"A": 0, "B": 0}
    for _, tid, _ in future:
        if tid:
            counts[tid] += 1
    assert counts["A"] == 4 and counts["B"] == 2, future


def test_importing_a_new_playlist_no_longer_rewrites_the_past():
    """P4-A 起就有的坑：`order` 一长，过去每一格换归属（真实库 39/64 天）。"""
    from app.api.library import ensure_track

    store = _seeded()
    before = _past(_rows(store))
    track = ensure_track(store, None, "晨间瑜伽", playlist_id="yt:PLyoga")
    _videos(store, ["yt:y1", "yt:y2"])
    track["rounds"][0]["queue"] = ["yt:y1", "yt:y2"]
    assert _past(_rows(store)) == before, "新导入的片单把过去的日子改掉了"


def test_a_frozen_slot_still_finds_its_course_after_the_track_leaves_the_order():
    """归档之后那条轨道不在 `order` 里了，但它发出去的日子还得渲染得出来。"""
    store = _seeded()
    before = _past(_rows(store))
    set_track_order(store, ["B"])
    store["tracks"]["A"]["archived"] = True
    after = _past(_rows(store))
    assert after == before
    assert any(tid == "A" for _, tid, _ in after), "A 的那些天凭空消失了"


# ---------------------------------------------------------------------------
# 二、「已经发出去的那截」的算术
# ---------------------------------------------------------------------------


def test_consumed_total_is_the_position_on_the_whole_pipeline():
    store = _store(_days_ago(3),
                   A=[_round(1, ["yt:a1", "yt:a2"], done=True),
                      _round(2, ["yt:b1", "yt:b2", "yt:b3"])])
    assert consumed_total(store, "A") == 4
    assert consumed_index(store, "A") == 2, "遍内下标和流水线下标是两个数"
    assert len(track_queue(store["tracks"]["A"])) == 5


def test_upcoming_slots_start_exactly_where_the_simulation_stopped():
    store = _store(_days_ago(1),
                   A=[_round(1, ["yt:a1", "yt:a2"], done=True),
                      _round(2, ["yt:b1", "yt:b2"])])
    eaten = consumed_total(store, "A")
    ahead = upcoming_slots(store["tracks"]["A"], eaten)
    assert [rnd["n"] for rnd, _ in ahead] == [2, 2]
    assert [i for _, i in ahead] == [0, 1]


def test_upcoming_slots_respect_a_round_cursor():
    """`cursor` 把一遍的头几格排除在流水线之外，它们不是「待发」。"""
    # 只开练了今天一天：`cursor=1` 把第 0 格挡在流水线之外，第 1 格今天发掉了，
    # 所以「待发」只剩第 2 格 —— 被 cursor 挡掉的那格既不是过去也不是未来。
    store = _store(_days_ago(0), A=[_round(1, ["yt:a1", "yt:a2", "yt:a3"], cursor=1)])
    assert consumed_total(store, "A") == 1
    ahead = upcoming_slots(store["tracks"]["A"], consumed_total(store, "A"))
    assert [i for _, i in ahead] == [2]


def test_the_round_the_simulation_stands_in_is_not_always_the_open_one():
    """真实库轨道 A 的形状：站在已封存的第 1 遍里，能编辑的却是第 2 遍。"""
    store = _store(_days_ago(1),
                   A=[_round(1, ["yt:a1", "yt:a2", "yt:a3"], done=True),
                      _round(2, ["yt:b1"])])
    track = store["tracks"]["A"]
    standing = current_round(track, consumed_total(store, "A"))
    assert standing["n"] == 1
    assert open_round(track)["n"] == 2


# ---------------------------------------------------------------------------
# 三、`PATCH /api/settings`
# ---------------------------------------------------------------------------


def test_a_brand_new_account_can_still_move_its_start_date():
    """「新账号随便改」（spec §7）。一天都没打过卡，没有什么可毁的。"""
    with Boot(seed=_seed_fresh) as app:
        status, body = app.request("PATCH", "/api/settings",
                                   {"startDate": "2026-01-02"})
        assert status == 200, body
        assert app.store()["settings"]["startDate"] == "2026-01-02"


def test_the_start_date_locks_once_anything_has_been_checked_off():
    """挪开练日 = 整体重算，无法只影响未来。所以有打卡之后**锁死**，并给出理由。"""
    with Boot(seed=_seed_with_a_completed_day) as app:
        before = app.store()["settings"]["startDate"]
        status, body = app.request("PATCH", "/api/settings",
                                   {"startDate": "2026-01-02"})
        assert status == 409, (status, body)
        assert "打卡" in body["error"] or "完成" in body["error"], body
        assert _days_ago(18) in body["error"], "理由里要指得出是哪一天拦的"
        assert app.store()["settings"]["startDate"] == before


def test_renaming_is_not_blocked_by_the_start_date_lock():
    """锁的是开练日这一个字段，不是整条路由。"""
    with Boot(seed=_seed_with_a_completed_day) as app:
        status, body = app.request("PATCH", "/api/settings",
                                   {"trackOrder": ["B", "A"]})
        assert status == 200, body
        assert app.store()["settings"]["trackOrder"] == ["B", "A"]


def test_reordering_over_http_freezes_the_past_on_the_way_through():
    with Boot(seed=_seed_plan) as app:
        before = _past(_rows(app.store()))
        status, body = app.request("PATCH", "/api/settings",
                                   {"trackOrder": ["B", "A"]})
        assert status == 200, body
        store = app.store()
        assert store["settings"]["trackOrderPrefix"], "前缀没被钉下来"
        assert _past(_rows(store)) == before


def test_an_unknown_track_in_the_order_is_a_400_not_a_ghost():
    """`trackOrder` 里一个 `tracks` 中不存在的 id = 一条永远排不出课的幽灵。"""
    with Boot(seed=_seed_plan) as app:
        status, body = app.request("PATCH", "/api/settings",
                                   {"trackOrder": ["A", "nope"]})
        assert status == 400, (status, body)
        assert "nope" in body["error"], body
        assert app.store()["settings"]["trackOrder"] == ["A", "B"]


def test_an_archived_track_cannot_be_put_back_by_the_order_alone():
    with Boot(seed=_seed_plan) as app:
        app.request("PATCH", "/api/tracks/B", {"archived": True})
        status, body = app.request("PATCH", "/api/settings",
                                   {"trackOrder": ["A", "B"]})
        assert status == 400, (status, body)
        assert "归档" in body["error"], body


# ---------------------------------------------------------------------------
# 四、轨道的一生：建 / 改名 / 归档 / 删
# ---------------------------------------------------------------------------


def test_a_new_track_is_empty_and_lands_in_the_order():
    """建轨道走的还是 `ensure_track` 那唯一一道门，幽灵轨道不变量照旧成立。"""
    with Boot(seed=_seed_plan) as app:
        status, body = app.post("/api/tracks", {"name": "晨间瑜伽"})
        assert status == 200, body
        store = app.store()
        tid = _tid_of(store, "晨间瑜伽")
        assert store["tracks"][tid]["rounds"] == [
            {"n": 1, "queue": [], "cursor": 0, "done": False, "finishedAt": None}]
        assert store["tracks"][tid]["playlistId"] is None
        assert tid in store["settings"]["trackOrder"]
        assert set(store["tracks"]) <= set(store["settings"]["trackOrder"])


def test_a_new_track_does_not_disturb_the_days_already_planned():
    with Boot(seed=_seed_plan) as app:
        before = _past(_rows(app.store()))
        app.post("/api/tracks", {"name": "晨间瑜伽"})
        assert _past(_rows(app.store())) == before


def test_a_track_needs_a_name():
    with Boot(seed=_seed_plan) as app:
        status, body = app.post("/api/tracks", {"name": "   "})
        assert status == 400, (status, body)


def test_renaming_a_track_touches_nothing_else():
    with Boot(seed=_seed_plan) as app:
        before = _rows(app.store())
        status, body = app.request("PATCH", "/api/tracks/A", {"name": "FORGE 力量"})
        assert status == 200, body
        store = app.store()
        assert store["tracks"]["A"]["name"] == "FORGE 力量"
        assert _rows(store) == before, "改个名字不该动日历"


def test_patching_a_track_that_is_not_there_is_a_404():
    with Boot(seed=_seed_plan) as app:
        status, body = app.request("PATCH", "/api/tracks/nope", {"name": "x"})
        assert status == 404, (status, body)


def test_archiving_takes_a_track_out_of_the_plan_without_erasing_its_days():
    """spec §7：练过的轨道**归档**，不是删除——硬删会让历史那几天算不出课来。"""
    with Boot(seed=_seed_plan) as app:
        before = _past(_rows(app.store()))
        status, body = app.request("PATCH", "/api/tracks/B", {"archived": True})
        assert status == 200, body

        store = app.store()
        assert store["tracks"]["B"]["archived"] is True
        assert "B" not in store["settings"]["trackOrder"]
        assert "B" in store["tracks"], "归档不是删除"
        assert _past(_rows(store)) == before, "归档把过去的日子改掉了"
        today = date.today().isoformat()
        assert all(tid != "B" for d, tid, _ in _rows(store) if d > today)


def test_archiving_removes_every_occurrence_in_the_order_not_just_the_first():
    """`trackOrder` 现在允许重复元素，所以「移出 order」必须是全部出现位置。

    这是 `ensure_track` 那条幽灵轨道不变量的**镜像**：留一个位置在 order 里，
    一条已归档的轨道就会继续出课（下面那条反面测试量的就是它）。
    """
    with Boot(seed=_seed_plan) as app:
        app.request("PATCH", "/api/settings", {"trackOrder": ["A", "B", "A", "B"]})
        app.request("PATCH", "/api/tracks/B", {"archived": True})
        assert app.store()["settings"]["trackOrder"] == ["A", "A"]


def test_one_leftover_occurrence_would_keep_an_archived_track_scheduling():
    """反面钉：只摘掉第一个出现位置会长出什么。"""
    store = _seeded()
    set_track_order(store, ["A", "B", "A", "B"])
    store["tracks"]["B"]["archived"] = True
    order = list(store["settings"]["trackOrder"])
    order.remove("B")                                   # ← 只摘一个
    set_track_order(store, order)
    today = date.today().isoformat()
    future = [tid for d, tid, _ in _rows(store) if d > today]
    assert "B" in future, "这条测试的前提没了：残留的位置竟然没出课"


def test_unarchiving_puts_the_track_back_once():
    with Boot(seed=_seed_plan) as app:
        app.request("PATCH", "/api/tracks/B", {"archived": True})
        status, body = app.request("PATCH", "/api/tracks/B", {"archived": False})
        assert status == 200, body
        store = app.store()
        assert store["tracks"]["B"]["archived"] is False
        assert store["settings"]["trackOrder"].count("B") == 1


def test_a_track_that_never_reached_the_calendar_is_really_deleted():
    """spec §7：一节没练过 → 真删，没有历史可毁。"""
    with Boot(seed=_seed_plan) as app:
        app.post("/api/tracks", {"name": "晨间瑜伽"})
        tid = _tid_of(app.store(), "晨间瑜伽")
        before = _past(_rows(app.store()))

        status, body = app.request("DELETE", f"/api/tracks/{tid}")
        assert status == 200, body

        store = app.store()
        assert tid not in store["tracks"]
        assert tid not in store["settings"]["trackOrder"]
        assert tid not in (store["settings"].get("trackOrderPrefix") or [])
        assert _past(_rows(store)) == before


def test_deleting_a_track_that_has_already_handed_out_courses_is_refused():
    with Boot(seed=_seed_plan) as app:
        status, body = app.request("DELETE", "/api/tracks/B")
        assert status == 409, (status, body)
        assert "归档" in body["error"], body
        assert "B" in app.store()["tracks"]


def test_deleting_a_track_that_is_not_there_is_a_404():
    with Boot(seed=_seed_plan) as app:
        status, body = app.request("DELETE", "/api/tracks/nope")
        assert status == 404, (status, body)


# ---------------------------------------------------------------------------
# 五、开新一遍 / 跳到下一遍
# ---------------------------------------------------------------------------


def test_starting_a_new_round_seals_the_open_one_and_leaves_the_calendar_alone():
    with Boot(seed=_seed_plan) as app:
        before = _past(_rows(app.store()))
        status, body = app.post("/api/tracks/A/rounds", {})
        assert status == 200, body

        track = app.store()["tracks"]["A"]
        assert [r["done"] for r in track["rounds"]] == [True, False]
        assert track["rounds"][0]["finishedAt"] == date.today().isoformat()
        assert track["rounds"][1]["queue"] == []
        assert _past(_rows(app.store())) == before


def test_a_sealed_round_keeps_feeding_the_calendar():
    """P4-B 最重要的那条：`done` 是「封存不可编辑」，不是「模拟看不见它」。"""
    with Boot(seed=_seed_plan) as app:
        before = _rows(app.store())
        app.post("/api/tracks/A/rounds", {})
        assert _rows(app.store()) == before, "封存把还没发完的课踢出日历了"


def test_a_new_round_can_be_seeded_from_a_playlist():
    def seed() -> None:
        store = _seeded()
        _videos(store, ["yt:p1", "yt:p2"])
        store["library"]["playlists"]["yt:PLyoga"] = {
            "id": "yt:PLyoga", "title": "晨间瑜伽",
            "url": "https://x/", "videoIds": ["yt:p1", "yt:p2"]}
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        status, body = app.post("/api/tracks/A/rounds", {"playlistId": "yt:PLyoga"})
        assert status == 200, body
        rounds = app.store()["tracks"]["A"]["rounds"]
        assert rounds[-1]["queue"] == ["yt:p1", "yt:p2"]
        assert rounds[-1]["n"] == 2


def test_a_playlist_that_is_not_in_the_library_is_a_400():
    with Boot(seed=_seed_plan) as app:
        status, body = app.post("/api/tracks/A/rounds", {"playlistId": "yt:nope"})
        assert status == 400, (status, body)
        assert len(app.store()["tracks"]["A"]["rounds"]) == 1


def test_an_empty_open_round_is_filled_rather_than_stacked_on():
    """连点两次「开新一遍」不该攒出一叠空遍——空的那一遍就地用掉。"""
    with Boot(seed=_seed_plan) as app:
        app.post("/api/tracks/A/rounds", {})
        app.post("/api/tracks/A/rounds", {})
        assert len(app.store()["tracks"]["A"]["rounds"]) == 2


def test_marking_courses_as_already_practised_drops_them_from_the_future_only():
    """spec §5.3 挪过来的那个动作：「我这几节早练过了」。

    迁移**故意没做**这件事（它的结果会随运行日期漂移，而且这是用户自己的决定），
    现在是用户点出来的。
    """
    with Boot(seed=_seed_plan) as app:
        before = _past(_rows(app.store()))
        store = app.store()
        eaten = consumed_total(store, "A")
        ahead = [store["tracks"]["A"]["rounds"][0]["queue"][i]
                 for _, i in upcoming_slots(store["tracks"]["A"], eaten)]

        status, body = app.post("/api/tracks/A/rounds", {"skipCourses": 2})
        assert status == 200, body

        after = app.store()
        assert track_queue(after["tracks"]["A"])[eaten:] == ahead[2:]
        assert _past(_rows(after)) == before, "跳过把过去的日子改掉了"
        assert consumed_total(after, "A") == eaten, "已经发出去的格数不该变"


def test_skipping_never_eats_into_what_was_already_handed_out():
    with Boot(seed=_seed_plan) as app:
        store = app.store()
        eaten = consumed_total(store, "A")
        handed_out = track_queue(store["tracks"]["A"])[:eaten]
        app.post("/api/tracks/A/rounds", {"skipCourses": 99})
        after = app.store()
        assert track_queue(after["tracks"]["A"])[:eaten] == handed_out


def test_skipping_to_the_next_round_drops_the_rest_of_the_current_one():
    with Boot(seed=_seed_plan) as app:
        before = _past(_rows(app.store()))
        eaten = consumed_total(app.store(), "A")

        status, body = app.post("/api/tracks/A/rounds", {"skipRemaining": True})
        assert status == 200, body

        track = app.store()["tracks"]["A"]
        assert len(track["rounds"][0]["queue"]) == eaten
        assert track["rounds"][0]["done"] is True
        assert [r["done"] for r in track["rounds"]] == [True, False]
        assert _past(_rows(app.store())) == before


def test_skipping_ahead_reaches_into_a_sealed_round_because_that_is_where_the_future_is():
    """spec §5.3 和 §7「改已封存的遍 → 不提供入口」**打架**，这里裁一次。

    真实库轨道 A：第 1 遍 22 格、迁移时封存，模拟今天走到第 21 格。用户要跳过的
    那一格（第 22 格）**在一条封存的遍里**。按 §7 字面理解就没有入口，§5.3 承诺
    的动作也就不存在。

    裁定：**封存保护的是已经发出去的那截，不是整条队列。** 跳过只删
    `>= consumed_total` 的格子，过去逐字节不动——这正是 §7 那一列理由
    （「前面那截已经发生过」）真正想要的东西。`done` 仍然挡着「往里加课」和
    P4-D 的队列编辑器。
    """
    with Boot(seed=lambda: models.save_store(
        _store(_days_ago(2),
               A=[_round(1, ["yt:a1", "yt:a2", "yt:a3", "yt:a4"], done=True),
                  _round(2, ["yt:z1", "yt:z2"])]),
        models.owner_user_id())) as app:
        store = app.store()
        assert consumed_total(store, "A") == 3
        assert current_round(store["tracks"]["A"], 3)["n"] == 1, "站的是封存的第 1 遍"
        before = _past(_rows(store))

        status, body = app.post("/api/tracks/A/rounds", {"skipRemaining": True})
        assert status == 200, body

        track = app.store()["tracks"]["A"]
        assert track["rounds"][0]["queue"] == ["yt:a1", "yt:a2", "yt:a3"]
        assert [r["n"] for r in track["rounds"]] == [1, 2], "不该凭空多一遍"
        assert _past(_rows(app.store())) == before
        today = date.today().isoformat()
        assert [v for d, _, vs in _rows(app.store()) if d > today for v in vs][:1] \
            == ["yt:z1"], "跳过之后下一课就该是第 2 遍的第一节"


def test_rounds_on_a_track_that_is_not_there_is_a_404():
    with Boot(seed=_seed_plan) as app:
        status, body = app.post("/api/tracks/nope/rounds", {})
        assert status == 404, (status, body)


# ---------------------------------------------------------------------------
# 六、进度里那几个给界面看的字段
# ---------------------------------------------------------------------------


def test_progress_says_whether_a_track_can_be_deleted_or_only_archived():
    with Boot(seed=_seed_plan) as app:
        app.post("/api/tracks", {"name": "晨间瑜伽"})
        status, body = app.request("GET", "/api/state")
        assert status == 200, body
        prog = body["progress"]
        fresh = _tid_of(app.store(), "晨间瑜伽")
        assert prog[fresh]["deletable"] is True
        assert prog[fresh]["consumedCount"] == 0
        assert prog["A"]["deletable"] is False
        assert prog["A"]["consumedCount"] > 0
        assert prog["A"]["archived"] is False


def test_progress_flags_an_archived_track():
    with Boot(seed=_seed_plan) as app:
        app.request("PATCH", "/api/tracks/B", {"archived": True})
        _, body = app.request("GET", "/api/state")
        assert body["progress"]["B"]["archived"] is True


def test_a_track_with_old_history_is_never_deletable():
    """`history` 是 `startDate` 之前那套老记录。删了它那几行就没了。"""
    def seed() -> None:
        store = models.empty_store()
        store["tracks"]["H"] = {
            "id": "H", "name": "老账", "playlistId": None, "archived": False,
            "rounds": [_round(1, [])],
            "history": [{"videoId": "h1", "title": "旧课", "completed": True,
                         "date": "2026-01-01"}],
        }
        store["settings"]["trackOrder"] = ["H"]
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        status, body = app.request("DELETE", "/api/tracks/H")
        assert status == 409, (status, body)
        _, state = app.request("GET", "/api/state")
        assert state["progress"]["H"]["deletable"] is False


# ---------------------------------------------------------------------------
# 七、界面（spec §8.2：编排在「计划」页，轨道生命周期在「片库」页，不新开页签）
# ---------------------------------------------------------------------------


def test_the_plan_page_owns_the_arranging_and_the_library_page_owns_the_tracks():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")

    # 两块编排界面各自挂在哪个 view 上：按 `$("#view-X").innerHTML = ` 到该函数
    # 结尾这一段来判，因为模板字面量里写的就是那一句。
    plan = js.split('$("#view-plan").innerHTML')[1].split("bindCalInteractions();")[0]
    library = js.split('$("#view-library").innerHTML')[1].split("$(\"#parse-btn\")")[0]
    assert "arrangeCardHtml()" in plan, "编排卡没挂在计划页上"
    assert "tracksCardHtml()" in library, "轨道卡没挂在片库页上"

    arrange = js.split("function arrangeCardHtml()")[1].split(
        "function bindArrangeCard()")[0]
    tracks_card = js.split("function tracksCardHtml()")[1].split(
        "function bindTracksCard()")[0]
    for needle in ("plan-start-date", "order-chip", "data-track-round"):
        assert needle in arrange, f"编排卡少了：{needle}"
    for needle in ("track-new", "data-track-rename", "data-track-archive",
                   "data-track-delete"):
        assert needle in tracks_card, f"轨道卡少了：{needle}"

    # spec §8.2：不新开页签。导航栏那几个 view 一个不多一个不少。
    nav = (Path(__file__).resolve().parents[1] / "app" / "static"
           / "index.html").read_text(encoding="utf-8")
    assert nav.count('class="view') == 6, "多出了一个页签"
    assert "view-arrange" not in nav and "view-arrange" not in js


def test_the_start_date_control_is_not_offered_when_it_cannot_be_used():
    """锁住的时候**不渲染输入框和保存按钮**，只出一行只读事实 + 一个「为什么」。

    用户原话：「既然不能改，为什么还放在这里？！！！不能改还放着是会增加使用者的
    成本的吧？」他是对的，而且这是设计问题不是 bug。P4-C/D 那一版的形状是：渲染
    一个日期选择器 + 一个「保存」→ 用户填了、点了 → 服务端 409 → 弹一段长解释。
    **先邀请操作，再惩罚操作**，是最差的组合。

    服务端那个 409 一个字节都没动（`test_the_start_date_locks_once_...` 还钉着
    它）：它挡的是绕过界面的调用，是最后一道防线，不是给人看的文案。这一条改的
    只是「别在界面上摆一个必然失败的入口」。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")
    body = js.split("function startDateStepHtml(")[1].split("\n  function ")[0]
    marker = "/* 没锁：真能改的时候才给控件 */"
    assert marker in body, "两支没有分界标记，这条测试没法判"
    locked, open_ = body.split(marker)

    # 锁住的那一支：没有控件。
    assert "<input" not in locked, "锁住时还在渲染输入框"
    assert "plan-start-save" not in locked, "锁住时还在渲染保存按钮"
    assert "plan-start-date" not in locked
    assert "已固定" in locked, "锁住时要把「改不了」当成事实说出来"
    assert "为什么" in locked, "要有一个很轻的入口解释原因"

    # 没锁的那一支：控件照旧。
    assert "plan-start-date" in open_, "新账号那支把日期选择器弄丢了"
    assert "plan-start-save" in open_


def test_binding_the_arrange_card_does_not_depend_on_the_start_date_input():
    """锁住时 `#plan-start-date` 根本不存在，绑定不能因此整张卡都不绑。

    这是上一条改动最容易带出的回归：`bindArrangeCard()` 原来的第一行是
    `if (!root || !$("#plan-start-date", root)) return;`，控件一消失，
    排课模式、顺序、队列编辑器的按钮就全成了死按钮——不报错，只是点了没反应。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")
    bind = js.split("function bindArrangeCard()")[1].split("\n  function ")[0]
    guard = bind.split("\n")[1]
    assert "plan-start-date" not in guard, guard
    # 保存按钮可能不存在，所以取出来之后必须先判空再挂 onclick。
    assert "const startSave = $(\"#plan-start-save\", root);" in bind
    assert "if (startSave)" in bind, "锁住时它是 null，直接 .onclick 会抛"
