"""P5-A：把过去固定下来（`docs/plans/2026-09-17-p5-settle-the-past.md`）。

这个文件钉的是**引擎和固定本身**：边界（§3）、数据形状（§4）、在读取时固定
（§5.1）、引擎读固定的日子和那条连续性断言（§5.2）、补回错过的课（§6.1）、
回滚兼容（§4.1）。「每一条写路由都不许改到已固定的日子」那张表在
`tests/test_settled_leak_table.py`。

所有日期都相对 `date.today()` 现算，不写死——「今天之前有几天」这种数每天都在变。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta

from app import db, models
from app.schedule import (
    SettledHistoryError,
    build_forward_schedule,
    build_schedule,
    freeze_order_prefix,
    track_queue,
)
from app.settle import (
    SettledDayError,
    missed_days,
    restore_missed,
    settle_past,
    settled_counts,
)
from scripts.diff_render import render_lines
from tests.boot import Boot

TODAY = date.today()


def _d(n: int) -> str:
    """n 天之后（负数 = 之前）。"""
    return (TODAY + timedelta(days=n)).isoformat()


def _videos(store: dict, ids: list[str]) -> None:
    for vid in ids:
        store["library"]["videos"][vid] = {
            "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
            "title": vid.upper(), "url": f"https://youtu.be/{vid}",
            "durationSec": 600, "keywords": [], "dayLabel": None, "sourceName": "",
        }


def _round(n: int, queue: list[str], done: bool = False) -> dict:
    return {"n": n, "queue": list(queue), "cursor": 0, "done": done, "finishedAt": None}


def real_shaped(start_days_ago: int = 30) -> dict:
    """真实库的形状：B/A 轮换、A 第 1 遍已封存且第 2 遍是重练、没有冻结前缀，
    过去撒着休息·顺延、跳过、并课、自定义主课、打卡、备注、加练。"""
    store = models.empty_store()
    s = -start_days_ago
    store["settings"]["startDate"] = _d(s)
    store["settings"]["trackOrder"] = ["B", "A"]
    a1 = [f"yt:a{i}" for i in range(1, 21)]
    a2 = [f"yt:a{i}" for i in range(1, 11)]          # 第 2 遍 = 第 1 遍的重练
    b1 = [f"yt:b{i}" for i in range(1, 41)]
    store["tracks"] = {
        "A": {"id": "A", "name": "FORGE", "playlistId": None, "archived": False,
              "rounds": [_round(1, a1, done=True), _round(2, a2)]},
        "B": {"id": "B", "name": "HIIT", "playlistId": None, "archived": False,
              "rounds": [_round(1, b1)]},
    }
    _videos(store, a1 + b1 + ["yt:free", "yt:x1", "yt:new"])
    days = store["days"]

    def rec(n, **kw):
        ds = _d(n)
        days[ds] = {"date": ds, **kw}

    rec(s + 1, status="rest", restReason="休息", shiftSchedule=True)
    rec(s + 2, status="completed", completed=True, completedAt=f"{_d(s + 2)}T09:00:00")
    rec(s + 4, status="rest", restReason="跳过", shiftSchedule=False)
    rec(s + 5, courseCount=2, completed=True, status="completed")
    rec(s + 7, mainOverrideVideoId="yt:free", consumeTrack=False)
    rec(s + 8, note="腿酸", extras=[{"videoId": "yt:x1", "id": "yt:x1", "title": "X1",
                                    "durationSec": 300}])
    rec(s + 11, status="completed", completed=True)
    return store


def _lines_by_date(store: dict) -> dict[str, str]:
    return {line.split("|", 1)[0]: line for line in render_lines(store)
            if line[:4].isdigit()}


def _past_lines(store: dict, *, through: str | None = None) -> dict[str, str]:
    through = through or _d(-1)
    return {d: l for d, l in _lines_by_date(store).items() if d <= through}


def _settled(store: dict) -> dict:
    out = deepcopy(store)
    settle_past(out)
    return out


# ---------------------------------------------------------------------------
# 一、固定之后日历逐行不变（§8 验收第一条的单元版）
# ---------------------------------------------------------------------------


def test_settling_does_not_change_a_single_rendered_line():
    store = real_shaped()
    assert render_lines(_settled(store)) == render_lines(store)


def test_settling_an_exhausted_plan_still_renders_the_same():
    """轨道全空、模拟中途收工的账号：收工之后的过去日子固定成 `empty`，照样逐行相同。"""
    store = real_shaped(start_days_ago=60)
    store["tracks"]["B"]["rounds"][0]["queue"] = ["yt:b1", "yt:b2"]
    store["days"][_d(-3)] = {"date": _d(-3), "note": "收工之后写的备注"}
    settled = _settled(store)
    assert render_lines(settled) == render_lines(store)
    kinds = {rec["settled"]["kind"] for rec in settled["days"].values() if "settled" in rec}
    assert "empty" in kinds, kinds


def test_every_past_day_gets_a_record_and_new_ones_carry_only_two_keys():
    store = real_shaped()
    had = set(store["days"])
    settled = _settled(store)
    past = [_d(n) for n in range(-30, 0)]
    assert all("settled" in settled["days"][d] for d in past)
    fresh = [d for d in past if d not in had]
    assert fresh, "种子里每天都有记录，测不到新建"
    assert all(set(settled["days"][d]) == {"date", "settled"} for d in fresh)
    # 已有记录的日子：原有字段一个不动，只多一个键
    for d in had:
        before, after = store["days"][d], settled["days"][d]
        assert {k: v for k, v in after.items() if k != "settled"} == before


def test_slots_record_what_was_taken_including_skip_and_merge():
    s = -30
    settled = _settled(real_shaped())["days"]
    skip = settled[_d(s + 4)]["settled"]
    assert skip["kind"] == "rest" and len(skip["slots"]) == 1, skip
    merge = settled[_d(s + 5)]["settled"]
    assert merge["kind"] == "workout" and len(merge["slots"]) == 2, merge
    assert settled[_d(s + 1)]["settled"] == {"kind": "rest", "slots": [], "restored": False}
    assert settled[_d(s + 7)]["settled"]["kind"] == "custom"
    # index 是每条轨道从 0 起连续的
    seen: dict[str, list[int]] = {}
    for d in sorted(settled):
        for slot in (settled[d].get("settled") or {}).get("slots") or []:
            seen.setdefault(slot["trackId"], []).append(slot["index"])
    for tid, idxs in seen.items():
        assert idxs == list(range(len(idxs))), (tid, idxs)


def test_settling_is_idempotent_and_leaves_settled_days_alone():
    once = _settled(real_shaped())
    twice = deepcopy(once)
    assert settle_past(twice) == []
    assert twice == once


# ---------------------------------------------------------------------------
# 二、§3 边界：今天
# ---------------------------------------------------------------------------


def test_today_is_settled_only_after_checking_in():
    store = real_shaped()
    settle_past(store)
    assert "settled" not in store["days"].get(_d(0), {})
    store["days"][_d(0)] = {"date": _d(0), "completed": True, "status": "completed"}
    assert settle_past(store) == [_d(0)]
    assert store["days"][_d(0)]["settled"]["kind"] == "workout"


def test_unchecking_today_unsettles_it_but_unchecking_the_past_does_not():
    store = real_shaped()
    store["days"][_d(0)] = {"date": _d(0), "completed": True}
    settle_past(store)
    store["days"][_d(0)]["completed"] = False
    store["days"][_d(-19)]["completed"] = False
    settle_past(store)
    assert "settled" not in store["days"][_d(0)]
    assert "settled" in store["days"][_d(-19)]


def test_a_future_day_checked_in_early_is_not_settled():
    store = real_shaped()
    store["days"][_d(2)] = {"date": _d(2), "completed": True}
    settle_past(store)
    assert "settled" not in store["days"][_d(2)]


def test_a_stale_settled_record_in_the_future_is_dropped():
    """时钟回拨才会出现。留着它，引擎会在「没固定的今天之后又碰到固定的日子」上报错。"""
    store = real_shaped()
    store["days"][_d(3)] = {"date": _d(3), "settled": {"kind": "empty", "slots": [],
                                                       "restored": False}}
    settle_past(store)
    assert _d(3) not in store["days"]


# ---------------------------------------------------------------------------
# 三、§5.1 固定必须基于改动之前的状态
# ---------------------------------------------------------------------------


def test_settling_before_the_change_keeps_the_past_settling_after_does_not():
    """这条就是「为什么放在 load 不放在 save」。

    直接赋值 `trackOrder`（绕过 `set_track_order` 那道闸）：先固定再改，过去一行不变；
    先改再固定，固定下来的正是被改写之后的过去。
    """
    base = real_shaped()
    before = _past_lines(base)

    right = _settled(base)
    right["settings"]["trackOrder"] = ["A", "B"]
    settle_past(right)
    assert _past_lines(right) == before

    wrong = deepcopy(base)
    wrong["settings"]["trackOrder"] = ["A", "B"]
    settle_past(wrong)
    changed = [d for d in before if _past_lines(wrong)[d] != before[d]]
    assert changed, "反面没咬住：save 时固定应当会固定成被改写后的过去"


def test_ungated_plan_changes_cannot_reach_settled_days():
    """§1.2 那几种改计划，**不走闸**直接改 store：已固定的日子一行不变。

    P5-A 不拆闸，这条证明的是 P5-B 能拆的前提——闸之外，固定本身就挡得住。
    """
    def reorder(s): s["settings"]["trackOrder"] = ["A", "B"]
    def duplicate(s): s["settings"]["trackOrder"] = ["B", "A", "A"]
    def archive(s): s["settings"]["trackOrder"] = ["B"]
    def new_track(s):
        s["tracks"]["C"] = {"id": "C", "name": "C", "rounds": [_round(1, ["yt:new"])]}
        s["settings"]["trackOrder"] = ["B", "A", "C"]
    def mode(s): s["settings"]["scheduleMode"] = "sequential"
    def replace_all(s): s["tracks"]["B"]["rounds"][0]["queue"] = ["yt:new"] * 40
    def rest_a_past_day(s):
        s["days"][_d(-20)].update(status="rest", shiftSchedule=True)
    def merge_a_past_day(s): s["days"][_d(-20)]["courseCount"] = 2
    def unrest_a_past_day(s): s["days"][_d(-29)]["status"] = "planned"
    def freestyle_a_past_day(s):
        s["days"][_d(-20)].update(mainOverrideVideoId="yt:free", consumeTrack=False)

    def course(line: str) -> str:
        cols = line.split("|")
        return "|".join(cols[5:8] + cols[15:17])      # 轨道、课、mains、消耗几格

    plan_changes = (reorder, duplicate, archive, new_track, mode, replace_all)
    day_changes = {rest_a_past_day: _d(-20), merge_a_past_day: _d(-20),
                   unrest_a_past_day: _d(-29), freestyle_a_past_day: _d(-20)}
    for change in plan_changes + tuple(day_changes):
        store = _settled(real_shaped())
        before = _past_lines(store)
        change(store)
        settle_past(store)
        after = _past_lines(store)
        target = day_changes.get(change)
        # spec §1.3 数的是「**其他**过去日子」；被改的那一天本身，课也不许变
        # （它的 status 列会照抄日记录上被直接改掉的字段——走 API 这一步是 409）。
        others = [d for d in before if d != target and after.get(d) != before[d]]
        assert others == [], (change.__name__, others)
        if target:
            assert course(after[target]) == course(before[target]), change.__name__


# ---------------------------------------------------------------------------
# 四、§5.2 引擎：计数对得上、断言够响
# ---------------------------------------------------------------------------


def test_settled_days_advance_the_cursors_and_the_rotation_like_simulation():
    store = real_shaped()
    plain_cursors, plain_picks = {}, []
    build_forward_schedule(store, until=TODAY + timedelta(days=20),
                           cursors_out=plain_cursors, picks_out=plain_picks)
    settled = _settled(store)
    cursors, picks = {}, []
    build_forward_schedule(settled, until=TODAY + timedelta(days=20),
                           cursors_out=cursors, picks_out=picks)
    assert (cursors, picks) == (plain_cursors, plain_picks)
    assert freeze_order_prefix(deepcopy(settled)) == freeze_order_prefix(deepcopy(store))


def test_a_settled_index_out_of_line_is_loud():
    store = _settled(real_shaped())
    slot = store["days"][_d(-10)]["settled"]["slots"][0]
    slot["index"] += 1
    try:
        build_schedule(store)
    except SettledHistoryError as e:
        assert _d(-10) in str(e)
    else:
        raise AssertionError("index 对不上却没报错——静默兜底了")


def test_a_settled_day_after_an_unsettled_one_is_loud():
    store = _settled(real_shaped())
    del store["days"][_d(-12)]["settled"]
    try:
        build_schedule(store)
    except SettledHistoryError as e:
        assert "连续" in str(e)
    else:
        raise AssertionError("已固定区里有缺口却没报错")


def test_a_renamed_track_still_names_its_past_and_a_deleted_one_keeps_its_name():
    store = _settled(real_shaped())
    store["tracks"]["A"]["name"] = "新名字"
    names = {r["trackName"] for r in build_schedule(store)
             if r.get("settled") and r.get("trackId") == "A"}
    assert names == {"新名字"}, names
    day = next(d for d, rec in store["days"].items()
               if (rec.get("settled") or {}).get("slots")
               and rec["settled"]["slots"][0]["trackId"] == "A")
    assert store["days"][day]["settled"]["slots"][0]["trackName"] == "FORGE"


def test_rows_say_which_days_are_settled_and_missed():
    store = _settled(real_shaped())
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows[_d(-28)]["settled"] and not rows[_d(-28)]["missed"]      # 打了卡
    assert rows[_d(-27)]["missed"]                                       # 没打卡的训练日
    assert not rows[_d(-26)]["missed"]                                   # 跳过不算错过
    assert "settled" not in rows[_d(0)]


# ---------------------------------------------------------------------------
# 五、§4.1 回滚兼容
# ---------------------------------------------------------------------------


def test_old_code_reading_a_settled_store_renders_the_same_calendar():
    """P5-A 之前的引擎 = 这个引擎减去 `settled` 分支。把 `settled` 键摘掉、**新建的
    那些只剩 `date` 的记录留着**，就是旧代码眼里的这份库。真正拿 `47f6a78` 的代码树
    跑的那一遍在交付报告里。"""
    settled = _settled(real_shaped())
    # 再在固定之后做几件 P5-A 允许的事：打卡、备注、补回
    settled["days"][_d(-27)]["completed"] = True
    settled["days"][_d(-25)]["note"] = "补记"
    restore_missed(settled, [missed_days(settled)[0]])
    old_view = deepcopy(settled)
    stubs = 0
    for rec in old_view["days"].values():
        rec.pop("settled", None)
        stubs += set(rec) == {"date"}
    assert stubs, "回滚测试没覆盖到只为固定而新建的记录"
    assert _past_lines(old_view) == _past_lines(settled)


# ---------------------------------------------------------------------------
# 六、§6.1 补回错过的课
# ---------------------------------------------------------------------------


def test_restoring_puts_missed_courses_first_in_date_order_and_leaves_the_past():
    store = _settled(real_shaped())
    before = _past_lines(store)
    missed = missed_days(store)
    picks = [d for d in missed
             if store["days"][d]["settled"]["slots"][0]["trackId"] == "B"][:3]
    videos = [store["days"][d]["settled"]["slots"][0]["videoId"] for d in picks]
    k = settled_counts(store)["B"]

    stats = restore_missed(store, list(reversed(picks)))
    assert stats["inserted"] == 3, stats
    assert track_queue(store["tracks"]["B"])[k:k + 3] == videos
    assert _past_lines(store) == before
    assert all(store["days"][d]["settled"]["restored"] for d in picks)
    assert not set(picks) & set(missed_days(store))

    # 下一个 B 日（从今天起）排到的就是第一节补回的课
    nxt = next(r for r in build_schedule(store)
               if r["date"] >= _d(0) and r.get("trackId") == "B")
    assert nxt["scheduledVideoId"] == videos[0]


def test_restoring_twice_does_not_insert_twice():
    store = _settled(real_shaped())
    day = missed_days(store)[0]
    restore_missed(store, [day])
    queues = deepcopy(store["tracks"])
    try:
        restore_missed(store, [day])
    except SettledDayError:
        pass
    else:
        raise AssertionError("第二次补回应当被拒")
    assert store["tracks"] == queues


def test_a_course_already_ahead_in_its_own_round_is_not_inserted_again():
    store = _settled(real_shaped())
    day = next(d for d in missed_days(store)
               if store["days"][d]["settled"]["slots"][0]["trackId"] == "B")
    vid = store["days"][day]["settled"]["slots"][0]["videoId"]
    store["tracks"]["B"]["rounds"][0]["queue"].append(vid)   # 同一遍里还没发出去
    stats = restore_missed(store, [day])
    assert stats["inserted"] == 0 and stats["skipped"], stats
    assert store["days"][day]["settled"]["restored"]


def test_a_rerun_in_the_next_round_does_not_swallow_the_restore():
    """FORGE 第 2 遍是第 1 遍的重练。第 1 遍错过的课在第 2 遍里「还没发出去」，
    但那是下一遍——补回照样要插。（spec §6.1 字面写的是跨遍去重，见交付报告。）"""
    store = _settled(real_shaped())
    day = next(d for d in missed_days(store)
               if store["days"][d]["settled"]["slots"][0]["trackId"] == "A")
    vid = store["days"][day]["settled"]["slots"][0]["videoId"]
    k = settled_counts(store)["A"]
    assert vid in track_queue(store["tracks"]["A"])[k:], "种子没摆出跨遍重复"
    stats = restore_missed(store, [day])
    assert stats["inserted"] == 1, stats
    assert track_queue(store["tracks"]["A"])[k] == vid


def test_restoring_into_a_sealed_round_is_allowed():
    """P4-C §7.2：封存保护的是已经发出去的那截。A 第 1 遍封存着、还没发完。"""
    store = _settled(real_shaped())
    k = settled_counts(store)["A"]
    assert k < 20, "种子里 A 第 1 遍应当还没发完"
    day = next(d for d in missed_days(store)
               if store["days"][d]["settled"]["slots"][0]["trackId"] == "A")
    restore_missed(store, [day])
    assert len(store["tracks"]["A"]["rounds"][0]["queue"]) == 21


def test_a_merged_missed_day_restores_both_courses():
    store = real_shaped()
    store["days"][_d(-25)]["completed"] = False
    settle_past(store)
    stats = restore_missed(store, [_d(-25)])
    assert stats["inserted"] == 2, stats


def test_only_missed_days_can_be_restored():
    store = _settled(real_shaped())
    for ds in (_d(-28), _d(-26), _d(-29), _d(-23), _d(3)):   # 打了卡 / 跳过 / 休息 / 自定义 / 未来
        try:
            restore_missed(store, [ds])
        except SettledDayError:
            continue
        raise AssertionError(f"{ds} 不是错过的课，却被补回了")


def test_a_missed_course_of_an_archived_track_is_refused():
    store = _settled(real_shaped())
    day = next(d for d in missed_days(store)
               if store["days"][d]["settled"]["slots"][0]["trackId"] == "A")
    store["settings"]["trackOrder"] = ["B"]
    store["tracks"]["A"]["archived"] = True
    try:
        restore_missed(store, [day])
    except SettledDayError as e:
        assert "不在排课里" in str(e)
    else:
        raise AssertionError("补回到一条不排课的轨道，课永远排不出来")


# ---------------------------------------------------------------------------
# 七、读路径：固定只在内存里
# ---------------------------------------------------------------------------


def _seed_real_shaped() -> None:
    models.save_store(real_shaped(), models.owner_user_id())


def _dump() -> dict:
    conn = db.connect(models.DB_PATH)
    try:
        return db.load_dump(conn, db.ensure_owner(conn))
    finally:
        conn.close()


def _seed_without_extras() -> None:
    store = real_shaped()
    for rec in store["days"].values():
        rec.pop("extras", None)
    models.save_store(store, models.owner_user_id())


def test_a_plain_state_read_does_not_persist_but_the_next_write_does():
    """`GET /api/state` 只在 `hydrate_store_extras` 修好了 extras 时才 `save_store`
    （`app/payloads.py`）。种子里的加练是完整的，所以这次读不落盘；随后任何一次写
    都会把固定好的记录一起带进库。"""
    with Boot(seed=_seed_without_extras) as app:
        status, _ = app.request("GET", "/api/state")
        assert status == 200
        assert not any("settled" in r for r in _dump()["days"].values())
        app.request("PATCH", f"/api/days/{_d(-20)}", {"note": "写一下"})
        dumped = _dump()["days"]
        assert all("settled" in dumped[_d(n)] for n in range(-30, 0))


def test_a_state_read_that_repairs_extras_also_writes_the_settled_records():
    """`app/payloads.py:44` 那次顺带的 `save_store`：读请求里补齐的固定记录跟着落盘。
    spec §5.1 说这是对的（补出来的就是当前状态的过去）。"""
    def seed():
        store = real_shaped()
        store["days"][_d(-5)] = {"date": _d(-5), "extras": [{"url": "https://youtu.be/x1"}]}
        store["library"]["videos"]["yt:x1"]["title"] = "X1"
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        app.request("GET", "/api/state")
        assert all("settled" in _dump()["days"][_d(n)] for n in range(-30, 0))


# ---------------------------------------------------------------------------
# 八、今天：打卡后固定、取消打卡撤销（HTTP）
# ---------------------------------------------------------------------------


def _today_course(app) -> str | None:
    row = next((r for r in build_schedule(app.store()) if r["date"] == _d(0)), None)
    return (row or {}).get("scheduledVideoId")


def test_checking_in_today_settles_it_and_reordering_leaves_it():
    with Boot(seed=_seed_real_shaped) as app:
        app.request("PATCH", f"/api/days/{_d(0)}", {"completed": True})
        assert "settled" in _dump()["days"][_d(0)], "打了卡的今天没固定"
        course = _today_course(app)
        status, _ = app.request("PATCH", "/api/settings", {"trackOrder": ["A", "B"]})
        assert status == 200
        assert _today_course(app) == course


def test_unchecking_today_removes_the_settled_record_from_the_db():
    with Boot(seed=_seed_real_shaped) as app:
        app.request("PATCH", f"/api/days/{_d(0)}", {"completed": True})
        app.request("PATCH", f"/api/days/{_d(0)}", {"completed": False})
        assert "settled" not in _dump()["days"][_d(0)]
        # 撤销之后今天是可以改计划的
        status, _ = app.request("PATCH", f"/api/days/{_d(0)}",
                                {"status": "rest", "shiftSchedule": True})
        assert status == 200


def test_today_unchecked_can_still_be_replanned_and_its_course_changes():
    with Boot(seed=_seed_real_shaped) as app:
        course = _today_course(app)
        status, _ = app.request("PATCH", f"/api/days/{_d(0)}", {"courseCount": 2})
        assert status == 200
        row = next(r for r in build_schedule(app.store()) if r["date"] == _d(0))
        assert len(row["mains"]) == 2 and row["scheduledVideoId"] == course
        status, _ = app.request("PATCH", f"/api/days/{_d(0)}",
                                {"status": "rest", "shiftSchedule": True, "courseCount": 1})
        assert status == 200
        assert _today_course(app) is None


def test_today_unchecked_reordering_in_p5a_still_keeps_today_via_the_prefix():
    """spec §5.3 写「今天还没打卡时调换顺序，今天那节课会变」——那是 **P5-B**（拆掉
    `trackOrderPrefix` 之后）的行为。P5-A 里前缀照旧冻到今天（含），所以今天不变。
    P5-B 拆闸时这条要翻过来。"""
    with Boot(seed=_seed_real_shaped) as app:
        course = _today_course(app)
        status, _ = app.request("PATCH", "/api/settings", {"trackOrder": ["A", "B"]})
        assert status == 200
        assert _today_course(app) == course


def test_start_date_is_locked_once_a_settled_day_holds_a_course():
    with Boot(seed=_seed_real_shaped) as app:
        s = app.store()
        for rec in s["days"].values():
            rec["completed"] = False
        models.save_store(s, models.owner_user_id())
        status, body = app.request("PATCH", "/api/settings", {"startDate": _d(-10)})
        assert status == 409, (status, body)
        assert "已经过去的日子" in body["error"], body


def test_start_date_stays_free_when_the_settled_past_holds_no_course():
    def seed():
        store = models.empty_store()
        store["settings"]["startDate"] = _d(-5)
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        assert "settled" in app.store()["days"][_d(-3)]
        status, body = app.request("PATCH", "/api/settings", {"startDate": _d(-2)})
        assert status == 200, body
        days = app.store()["days"]
        assert _d(-3) not in days and "settled" in days[_d(-1)]
