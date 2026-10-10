"""P5-A：把过去固定下来（`docs/plans/2026-09-17-p5-settle-the-past.md`）。

这个文件钉的是**引擎和固定本身**：边界（§3）、数据形状（§4）、在读取时固定
（§5.1）、引擎读固定的日子和那条连续性断言（§5.2）。「每一条写路由都不许改到已固定的
日子」那张表在 `tests/test_settled_leak_table.py`。

P6 删了轨道（`docs/plans/2026-09-17-p6-follow-playlists.md`）：固定记录里记的是片单和视频、
这一天占了几个轮转位置；「每条轨道已固定格子从 0 连续」那条断言和「补回错过的课」一起删了
（P6 spec §4.2、§4.4）。P6 之前固定下来的记录原样留着，照旧能读。

所有日期都相对 `date.today()` 现算，不写死——「今天之前有几天」这种数每天都在变。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta

from app import db, models
from app.schedule import SettledHistoryError, build_schedule
from app.settle import settle_past, unsettle_today_and_after
from scripts.diff_render import render_lines
from tests.boot import Boot
from app.plan import is_recorded, plan_of
from tests.legacy_days import as_v9
from tests.playlist_store import TODAY, add_playlist, d as _d, new_store, rec
from tests.test_schedule import base_store


def real_shaped(start_days_ago: int = 30) -> dict:
    """真实库的形状：两个跟练中的片单 B / A 轮换（A 是倒序导入的，和线上 FORGE 一样），
    过去撒着休息、并课、自选视频、打卡、备注、加练，未来有一天休息。"""
    s = -start_days_ago
    store = new_store(s)
    a = [f"yt:a{i}" for i in range(20, 0, -1)]
    add_playlist(store, "yt:PLA", a, title="FORGE")
    for i in range(1, 21):
        store["library"]["videos"][f"yt:a{i}"]["dayLabel"] = i
    add_playlist(store, "yt:PLB", [f"yt:b{i}" for i in range(1, 41)], title="HIIT", days=True)
    add_playlist(store, "yt:PLR", ["yt:free", "yt:x1", "yt:new"], title="ROX", following=False)
    store["settings"]["playlistOrder"] = ["yt:PLB", "yt:PLA"]

    rec(store, s + 1, status="rest", restReason="休息")
    rec(store, s + 2, status="completed", completed=True, completedAt=f"{_d(s + 2)}T09:00:00")
    rec(store, s + 4, status="rest", restReason="膝盖疼")
    rec(store, s + 5, courseCount=2, completed=True, status="completed")
    rec(store, s + 7, mainOverrideVideoId="yt:free")
    rec(store, s + 8, note="腿酸", extras=[{"videoId": "yt:x1", "id": "yt:x1", "title": "X1",
                                           "durationSec": 300}])
    rec(store, s + 11, status="completed", completed=True)
    rec(store, 5, status="rest", restReason="休息")
    return store


def _real_v9(start_days_ago: int = 30) -> dict:
    """`real_shaped` 过一遍 v9（不先固定过去）：直接拿 store 调 `settle_past` /
    `build_schedule` 的测试用它；经 `Boot` 读的照旧用 `real_shaped`，`load_store` 自己迁。"""
    return as_v9(real_shaped(start_days_ago))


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


def test_settling_does_not_change_a_single_past_line():
    """过去逐行不变。

    **未来会变，这是 P6 有意的**（P6 spec §4.2「没打卡的课会自动再排回来」）：没固定时，
    推算把过去每一天排到的课都记成「练过」；固定之后，没打卡的那几天的课没练过，会重新
    排到今天以后。周 / 月回顾只数打了卡的日子，所以逐行不变。"""
    store = _real_v9()
    assert _past_lines(_settled(store)) == _past_lines(store)
    stats = [line for line in render_lines(store) if line.startswith(("week|", "month|"))]
    assert [line for line in render_lines(_settled(store))
            if line.startswith(("week|", "month|"))] == stats


def test_settling_brings_unchecked_past_courses_back_into_the_future():
    store = _real_v9()
    unsettled = [r["main"]["id"] for r in build_schedule(store, until=TODAY + timedelta(days=3))
                 if r["date"] >= _d(0) and r["kind"] == "workout"]
    settled = [r["main"]["id"] for r in build_schedule(_settled(store),
                                                        until=TODAY + timedelta(days=3))
               if r["date"] >= _d(0) and r["kind"] == "workout"]
    assert settled != unsettled
    assert settled[0] == "yt:b1", settled   # 开练第一天排到、没打卡的那节


def test_settling_a_plan_with_nothing_followed_still_renders_the_same():
    """没有跟练中的片单：推算排到第一个训练日就收工，之后的过去日子固定成 `empty`。"""
    store = _real_v9(start_days_ago=10)
    for pl in store["library"]["playlists"].values():
        pl["following"] = False
    store["days"][_d(-3)] = {"date": _d(-3), "note": "收工之后写的备注"}
    settled = _settled(store)
    assert _past_lines(settled) == _past_lines(store)
    kinds = {rec["plan"]["kind"] for rec in settled["days"].values() if is_recorded(rec)}
    assert "empty" in kinds, kinds


def test_every_past_day_gets_a_record_and_new_ones_carry_only_two_keys():
    store = _real_v9()
    had = set(store["days"])
    settled = _settled(store)
    past = [_d(n) for n in range(-30, 0)]
    assert all(is_recorded(settled["days"][d]) for d in past)
    fresh = [d for d in past if d not in had]
    assert fresh, "种子里每天都有记录，测不到新建"
    assert all(set(settled["days"][d]) == {"date", "plan"} for d in fresh)
    for d in had:
        before, after = store["days"][d], settled["days"][d]
        assert {k: v for k, v in after.items() if k != "plan"} == {
            k: v for k, v in before.items() if k != "plan"}


def test_records_say_which_playlist_and_video_and_how_many_turns():
    s = -30
    settled = _settled(_real_v9())["days"]
    merge = settled[_d(s + 5)]["plan"]
    assert merge["kind"] == "workout" and merge["turns"] == 2, merge
    assert [slot["playlistId"] for slot in merge["slots"]] == ["yt:PLA", "yt:PLB"], merge
    assert settled[_d(s)]["plan"] == {
        "kind": "workout", "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"}], "turns": 1,
        "settled": True}
    assert settled[_d(s + 1)]["plan"] == {"kind": "rest", "slots": [], "turns": 0,
                                          "restReason": "休息", "manual": True, "settled": True}
    assert settled[_d(s + 7)]["plan"] == {"kind": "custom", "turns": 0, "manual": True,
                                          "settled": True,
                                          "slots": [{"playlistId": None, "videoId": "yt:free"}]}


def test_settling_is_idempotent_and_leaves_settled_days_alone():
    once = _settled(_real_v9())
    twice = deepcopy(once)
    assert settle_past(twice) == []
    assert twice == once


# ---------------------------------------------------------------------------
# 二、§3 边界：今天
# ---------------------------------------------------------------------------


def test_today_is_settled_only_after_checking_in():
    store = _real_v9()
    settle_past(store)
    assert not is_recorded(store["days"].get(_d(0)))
    store["days"][_d(0)] = {"date": _d(0), "completed": True}
    assert settle_past(store) == [_d(0)]
    assert store["days"][_d(0)]["plan"]["kind"] == "workout"


def test_unchecking_today_unsettles_it_but_unchecking_the_past_does_not():
    store = _real_v9()
    store["days"][_d(0)] = {"date": _d(0), "completed": True}
    settle_past(store)
    store["days"][_d(0)]["completed"] = False
    store["days"][_d(-19)]["completed"] = False
    settle_past(store)
    assert not is_recorded(store["days"][_d(0)])
    assert is_recorded(store["days"][_d(-19)])


def test_a_future_day_checked_in_early_is_not_settled():
    store = _real_v9()
    store["days"][_d(2)] = {"date": _d(2), "completed": True}
    settle_past(store)
    assert not is_recorded(store["days"][_d(2)])


def test_a_stale_settled_record_in_the_future_is_dropped():
    """时钟回拨才会出现。留着它，引擎会在「没固定的今天之后又碰到固定的日子」上报错。"""
    store = _real_v9()
    store["days"][_d(3)] = {"date": _d(3), "plan": {"kind": "empty", "slots": [], "turns": 0,
                                                    "settled": True}}
    settle_past(store)
    assert _d(3) not in store["days"]


# ---------------------------------------------------------------------------
# 三、§5.1 固定必须基于改动之前的状态
# ---------------------------------------------------------------------------


def test_settling_before_the_change_keeps_the_past_settling_after_does_not():
    """这条就是「为什么放在 load 不放在 save」：先固定再改排列，过去一行不变；
    先改再固定，固定下来的正是被改写之后的过去。"""
    base = _real_v9()
    before = _past_lines(base)

    right = _settled(base)
    right["settings"]["playlistOrder"] = ["yt:PLA", "yt:PLB"]
    settle_past(right)
    assert _past_lines(right) == before

    wrong = deepcopy(base)
    wrong["settings"]["playlistOrder"] = ["yt:PLA", "yt:PLB"]
    settle_past(wrong)
    changed = [d for d in before if _past_lines(wrong)[d] != before[d]]
    assert changed, "反面没咬住：save 时固定应当会固定成被改写后的过去"


def test_plan_changes_made_straight_on_the_store_cannot_reach_settled_days():
    """改排列、换模式、开关跟练、取消勾选、往片单里加课，以及直接改过去某天的计划字段：
    已固定的日子一行不变（路由那一层对后几种是 409，这里证明不靠 409 也挡得住）。"""
    def reorder(s): s["settings"]["playlistOrder"] = ["yt:PLA", "yt:PLB"]
    def duplicate(s): s["settings"]["playlistOrder"] = ["yt:PLB", "yt:PLA", "yt:PLA"]
    def unfollow(s):
        s["library"]["playlists"]["yt:PLA"]["following"] = False
        s["settings"]["playlistOrder"] = ["yt:PLB"]
    def follow(s):
        s["library"]["playlists"]["yt:PLR"]["following"] = True
        s["settings"]["playlistOrder"] = ["yt:PLB", "yt:PLA", "yt:PLR"]
    def mode(s): s["settings"]["scheduleMode"] = "sequential"
    def exclude(s): s["library"]["playlists"]["yt:PLB"]["excluded"] = ["yt:b1", "yt:b2"]
    def grow(s): s["library"]["playlists"]["yt:PLB"]["videoIds"].insert(0, "yt:new")
    def rest_a_past_day(s): s["days"][_d(-20)].update(status="rest")
    def merge_a_past_day(s): s["days"][_d(-20)]["courseCount"] = 2
    def unrest_a_past_day(s): s["days"][_d(-29)]["status"] = "planned"
    def override_a_past_day(s): s["days"][_d(-20)]["mainOverrideVideoId"] = "yt:free"

    def course(line: str) -> str:
        cols = line.split("|")
        return "|".join(cols[5:7] + cols[8:10] + cols[13:14])   # 片单、轮转、课、mains

    plan_changes = (reorder, duplicate, unfollow, follow, mode, exclude, grow)
    day_changes = {rest_a_past_day: _d(-20), merge_a_past_day: _d(-20),
                   unrest_a_past_day: _d(-29), override_a_past_day: _d(-20)}
    for change in plan_changes + tuple(day_changes):
        store = _settled(_real_v9())
        before = _past_lines(store)
        change(store)
        settle_past(store)
        after = _past_lines(store)
        target = day_changes.get(change)
        others = [d for d in before if d != target and after.get(d) != before[d]]
        assert others == [], (change.__name__, others)
        if target:
            assert course(after[target]) == course(before[target]), change.__name__


# ---------------------------------------------------------------------------
# 四、引擎读固定的日子
# ---------------------------------------------------------------------------


def test_the_rotation_after_settled_days_goes_on_where_the_records_leave_it():
    """已固定的日子占的轮转位置照记录算：轮到哪个片单，和没固定时推算的一样。"""
    store = _real_v9()
    until = TODAY + timedelta(days=20)
    assert [r["playlistId"] for r in build_schedule(_settled(store), until=until)] == \
        [r["playlistId"] for r in build_schedule(store, until=until)]


def test_a_settled_day_after_an_unsettled_one_is_loud():
    store = _settled(_real_v9())
    del store["days"][_d(-12)]["plan"]
    try:
        build_schedule(store)
    except SettledHistoryError as e:
        assert "连续" in str(e)
    else:
        raise AssertionError("已固定区里有缺口却没报错")


def test_a_settled_workout_without_a_course_is_loud():
    store = _settled(_real_v9())
    store["days"][_d(-10)]["plan"]["slots"] = []
    try:
        build_schedule(store)
    except SettledHistoryError as e:
        assert _d(-10) in str(e)
    else:
        raise AssertionError("固定成训练日却没有课，没报错")


def test_a_record_settled_before_p6_keeps_its_track_name_and_its_turn():
    """P6 spec §4.4：旧记录里的 `trackId` / `trackName` 留作快照，只用来显示。没有 `turns`
    的旧记录每一格占一个轮转位置——旧引擎就是这么数的——而 `index` 不再被校验。"""
    store = new_store(-2)
    add_playlist(store, "yt:PLA", ["yt:a1", "yt:a2"], title="A 片单", days=True)
    add_playlist(store, "yt:PLB", ["yt:b1", "yt:b2"], title="B 片单", days=True)
    rec(store, -2, completed=True, settled={
        "kind": "workout", "restored": False,
        "slots": [{"trackId": "T", "trackName": "旧轨道", "videoId": "yt:b1", "index": 7}]})
    rec(store, -1, status="rest", settled={
        "kind": "rest", "restored": False,
        "slots": [{"trackId": "T", "trackName": "旧轨道", "videoId": "yt:a1", "index": 8}]})
    as_v9(store, today=TODAY)
    rows = build_schedule(store)
    assert rows[0]["playlistName"] == "旧轨道" and rows[0]["playlistId"] is None
    assert rows[0]["main"]["id"] == "yt:b1" and rows[0]["settled"]
    assert rows[1]["kind"] == "rest" and rows[1]["mains"] == []
    # 两个旧记录占了两个位置：今天轮到排列里的第 1 个（A），B 的 b1 已经练过
    assert [r["main"]["id"] for r in rows[2:5]] == ["yt:a1", "yt:b2", "yt:a2"]


def test_rows_say_which_days_are_settled():
    store = _settled(_real_v9())
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows[_d(-28)]["settled"]
    assert "settled" not in rows[_d(0)]
    assert not any("missed" in r or "restored" in r for r in rows.values())


# ---------------------------------------------------------------------------
# 五、读路径：固定只在内存里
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
    # v9 形状：旧形状的种子第一次读就会跑 v9 迁移、连同固定好的过去一起落库，测不到「纯读不落盘」。
    store = _real_v9()
    for rec_ in store["days"].values():
        rec_.pop("extras", None)
    models.save_store(store, models.owner_user_id())


def test_a_plain_state_read_does_not_persist_but_the_next_write_does():
    """`GET /api/state` 只在 `hydrate_store_extras` 修好了 extras 时才 `save_store`
    （`app/payloads.py`）。种子里没有加练，所以这次读不落盘；随后任何一次写都会把固定好的
    记录一起带进库。"""
    with Boot(seed=_seed_without_extras) as app:
        status, _ = app.request("GET", "/api/state")
        assert status == 200
        assert not any(is_recorded(r) for r in _dump()["days"].values())
        app.request("PATCH", f"/api/days/{_d(-20)}", {"note": "写一下"})
        dumped = _dump()["days"]
        assert all(is_recorded(dumped[_d(n)]) for n in range(-30, 0))


def test_a_state_read_that_repairs_extras_also_writes_the_settled_records():
    """`app/payloads.py` 那次顺带的 `save_store`：读请求里补齐的固定记录跟着落盘。"""
    def seed():
        store = _real_v9()
        store["days"][_d(-5)] = {"date": _d(-5), "extras": [{"url": "https://youtu.be/x1"}]}
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        app.request("GET", "/api/state")
        assert all(is_recorded(_dump()["days"][_d(n)]) for n in range(-30, 0))


# ---------------------------------------------------------------------------
# 六、今天：打卡后固定、取消打卡撤销（HTTP）
# ---------------------------------------------------------------------------


def _today_course(app) -> str | None:
    row = next((r for r in build_schedule(app.store()) if r["date"] == _d(0)), None)
    return ((row or {}).get("main") or {}).get("id")


def test_checking_in_today_settles_it_and_reordering_leaves_it():
    with Boot(seed=_seed_real_shaped) as app:
        app.request("PATCH", f"/api/days/{_d(0)}", {"completed": True})
        assert is_recorded(_dump()["days"][_d(0)]), "打了卡的今天没固定"
        course = _today_course(app)
        status, _ = app.request("PATCH", "/api/settings",
                                {"playlistOrder": ["yt:PLA", "yt:PLB"]})
        assert status == 200
        assert _today_course(app) == course


def test_unchecking_today_removes_the_settled_record_from_the_db():
    with Boot(seed=_seed_real_shaped) as app:
        app.request("PATCH", f"/api/days/{_d(0)}", {"completed": True})
        app.request("PATCH", f"/api/days/{_d(0)}", {"completed": False})
        assert not is_recorded(_dump()["days"][_d(0)])
        status, _ = app.request("PATCH", f"/api/days/{_d(0)}", {"status": "rest"})
        assert status == 200


def test_today_unchecked_can_still_be_replanned_and_its_course_changes():
    with Boot(seed=_seed_real_shaped) as app:
        course = _today_course(app)
        status, _ = app.request("PATCH", f"/api/days/{_d(0)}", {"courseCount": 2})
        assert status == 200
        row = next(r for r in build_schedule(app.store()) if r["date"] == _d(0))
        assert len(row["mains"]) == 2 and row["main"]["id"] == course
        status, _ = app.request("PATCH", f"/api/days/{_d(0)}",
                                {"status": "rest", "courseCount": 1})
        assert status == 200
        assert _today_course(app) is None


def test_today_unchecked_reordering_changes_todays_course():
    """P5 spec §5.3：「今天还没打卡时调换顺序，今天那节课会变。没练的课不算历史。」

    P5-A 里 `trackOrderPrefix` 把今天也冻住了，这条是反过来的（P5-A 的测试 docstring 写着
    「P5-B 拆闸时这条要翻过来」）。P6 删了前缀，这里翻过来。"""
    with Boot(seed=_seed_real_shaped) as app:
        course = _today_course(app)
        status, _ = app.request("PATCH", "/api/settings",
                                {"playlistOrder": ["yt:PLA", "yt:PLB"]})
        assert status == 200
        assert _today_course(app) != course


def test_start_date_is_locked_once_a_settled_day_holds_a_course():
    with Boot(seed=_seed_real_shaped) as app:
        s = app.store()
        for rec_ in s["days"].values():
            rec_["completed"] = False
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
        assert is_recorded(app.store()["days"][_d(-3)])
        status, body = app.request("PATCH", "/api/settings", {"startDate": _d(-2)})
        assert status == 200, body
        days = app.store()["days"]
        assert _d(-3) not in days and is_recorded(days[_d(-1)])


def test_settling_keeps_the_manual_flag_and_unsettling_today_restores_it():
    from datetime import date

    store = base_store()
    store["settings"]["startDate"] = "2026-10-07"
    store["days"]["2026-10-08"] = {"date": "2026-10-08", "completed": True, "plan": {
        "kind": "custom", "turns": 0, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:x1"}]}}
    settle_past(store, today=date(2026, 10, 8))
    plan = store["days"]["2026-10-08"]["plan"]
    assert plan["settled"] is True and plan["manual"] is True
    store["days"]["2026-10-08"]["completed"] = False
    unsettle_today_and_after(store, today=date(2026, 10, 8))
    assert store["days"]["2026-10-08"]["plan"] == {
        "kind": "custom", "turns": 0, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:x1"}]}


def test_unsettling_an_auto_day_drops_its_plan():
    from datetime import date

    store = base_store()
    store["settings"]["startDate"] = "2026-10-08"
    store["days"]["2026-10-08"] = {"date": "2026-10-08", "completed": True}
    settle_past(store, today=date(2026, 10, 8))
    assert store["days"]["2026-10-08"]["plan"]["settled"] is True
    store["days"]["2026-10-08"]["completed"] = False
    unsettle_today_and_after(store, today=date(2026, 10, 8))
    assert "plan" not in store["days"]["2026-10-08"]


def test_a_settled_rest_day_writes_its_reason_into_the_plan():
    from datetime import date

    store = base_store()
    store["settings"]["startDate"] = "2026-10-06"
    store["days"]["2026-10-06"] = {"date": "2026-10-06", "plan": {
        "kind": "rest", "slots": [], "turns": 0, "restReason": "出差", "manual": True}}
    settle_past(store, today=date(2026, 10, 8))
    assert store["days"]["2026-10-06"]["plan"]["restReason"] == "出差"
    assert store["days"]["2026-10-07"]["plan"]["kind"] == "workout"


def test_a_manual_row_settles_with_its_plan_unchanged():
    """手动行写定时 `plan` 原样留下，只加 `settled`——不从日历那一行反推（那样会丢掉行上
    表达不出来的东西）。"""
    store = base_store()
    plan = {"kind": "custom", "turns": 0, "manual": True,
            "slots": [{"playlistId": None, "videoId": "yt:x1", "addedBy": "insert"}]}
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "plan": deepcopy(plan)}
    from datetime import date
    settle_past(store, today=date(2026, 7, 25))
    assert store["days"]["2026-07-24"]["plan"] == {**plan, "settled": True}
