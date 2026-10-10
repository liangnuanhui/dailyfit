"""插入：把 from 那天的课插到 to，中间那一段依次让一格（P9 spec §3.2，P9-B）。

`base_store()`：排列 `[B, A]`，各两节，开练日 2026-07-24，不动它时
24 b1 / 25 a1 / 26 b2 / 27 a2 / 28 b1 / 29 a1 / 30 b2 / 31 a2，每天 `turns` 1。
下面每条的期望值都是照 spec §3.2 手算的，原型上跑过。
"""

from copy import deepcopy

from app import models
from app.days_ops import insert_day, override_day_course, set_course_count, set_rest, swap_days
from app.plan import is_manual, plan_of
from app.schedule import build_schedule
from tests.boot import Boot
from tests.playlist_store import courses, d, rec, two_playlists
from tests.test_schedule import base_store


def _cal(store: dict, n: int = 8) -> list[tuple]:
    """前 n 天：(几号, kind, 主课, turns)。"""
    return [(r["date"][-2:], r["kind"],
             tuple((m.get("video") or {}).get("id")[3:] for m in r["mains"]), r["turns"])
            for r in build_schedule(store)[:n]]


def _ids(store: dict, n: int = 8) -> list[tuple]:
    return [c[2] if c[1] != "rest" else ("rest",) for c in _cal(store, n)]


def test_inserting_a_later_day_earlier_pushes_the_days_between_back():
    """spec §1.1 用户的原话：把 13 号放到 3 号练，3–12 号依次往后延。这里 27 → 24：
    27 号的 a2 到 24 号，24–26 号的 b1 a1 b2 到 25–27 号；28 号起一格不变。"""
    store = base_store()
    insert_day(store, "2026-07-27", "2026-07-24")
    assert _ids(store) == [("a2",), ("b1",), ("a1",), ("b2",),
                           ("b1",), ("a1",), ("b2",), ("a2",)]


def test_inserting_an_earlier_day_later_pulls_the_days_between_forward():
    """反方向（spec §1.1 末句）：24 → 27，24 号的 b1 到 27 号，25–27 号依次提前一天。"""
    store = base_store()
    insert_day(store, "2026-07-24", "2026-07-27")
    assert _ids(store) == [("a1",), ("b2",), ("a2",), ("b1",),
                           ("b1",), ("a1",), ("b2",), ("a2",)]


def test_insert_leaves_the_days_before_and_after_the_range_alone():
    """裁定第 4 条：只动拖动的两天之间那一段。28 → 26：24、25 号和 29 号起逐格不变。"""
    store = base_store()
    before = _cal(store, 12)
    insert_day(store, "2026-07-28", "2026-07-26")
    after = _cal(store, 12)
    assert after[:2] == before[:2]
    assert after[5:] == before[5:]
    assert [c[2] for c in after[2:5]] == [("b1",), ("b2",), ("a2",)]


def test_insert_marks_the_whole_range_manual_and_keeps_turns_on_the_dates():
    """spec §2.4「谁打」表：a 到 b 之间每一行（含两端）；spec §2.3：`turns` 留在原地。"""
    store = base_store()
    set_rest(store, "2026-07-25", "外出")
    turns_before = [c[3] for c in _cal(store)]
    insert_day(store, "2026-07-28", "2026-07-24")
    for n in range(24, 29):
        assert is_manual(store["days"][f"2026-07-{n}"]), n
    assert "plan" not in store["days"].get("2026-07-29", {})
    assert [c[3] for c in _cal(store)] == turns_before


def test_a_rest_day_in_the_range_moves_with_the_others():
    """裁定第 2 条：休息日就是一行没课的日子，和别的行一样跟着挪。25 号休息（turns 0）时
    24 b1 / 25 休息 / 26 a1 / 27 b2 / 28 a2 / 29 b1；28 → 24 之后休息到了 26 号——
    带着 26 号的那一位（turns 1），25 号的 b1 带着 25 号的 0 位。29 号起不变。"""
    store = base_store()
    set_rest(store, "2026-07-25", "外出")
    assert _ids(store, 6) == [("b1",), ("rest",), ("a1",), ("b2",), ("a2",), ("b1",)]
    insert_day(store, "2026-07-28", "2026-07-24")
    assert _cal(store, 7) == [
        ("24", "workout", ("a2",), 1), ("25", "workout", ("b1",), 0),
        ("26", "rest", (), 1), ("27", "workout", ("a1",), 1),
        ("28", "workout", ("b2",), 1), ("29", "workout", ("b1",), 1),
        ("30", "workout", ("a1",), 1)]
    assert plan_of(store["days"]["2026-07-26"])["restReason"] == "外出"


def test_a_manual_day_in_the_range_moves_with_the_others():
    """裁定第 3 条：中间手动排过的日子也一起挪。26 号改主课成 x1（自选视频），
    24 → 27 之后 x1 到了 25 号，仍然是 `custom`；28 号起不变。"""
    store = base_store()
    override_day_course(store, "2026-07-26", "yt:x1")
    before = _cal(store, 10)
    assert before[:4] == [("24", "workout", ("b1",), 1), ("25", "workout", ("a1",), 1),
                          ("26", "custom", ("x1",), 1), ("27", "workout", ("a2",), 1)]
    insert_day(store, "2026-07-24", "2026-07-27")
    after = _cal(store, 10)
    assert after[:4] == [("24", "workout", ("a1",), 1), ("25", "custom", ("x1",), 1),
                         ("26", "workout", ("a2",), 1), ("27", "workout", ("b1",), 1)]
    assert after[4:] == before[4:]


def test_a_merged_day_in_the_range_moves_as_a_whole():
    """spec §3.2：并课的日子当普通的一行跟着移，两节一起走，`turns` 留在日期上。25 号并课
    （a1 + b2，turns 2）；25 → 27：26、27 号的 a2、b1 提前一天，两节课落在 27 号
    （turns 1），25 号的 a2 带着 2 位。28 号起不变。"""
    store = base_store()
    set_course_count(store, "2026-07-25", 2)
    before = _cal(store, 10)
    assert before[1:4] == [("25", "workout", ("a1", "b2"), 2), ("26", "workout", ("a2",), 1),
                           ("27", "workout", ("b1",), 1)]
    insert_day(store, "2026-07-25", "2026-07-27")
    after = _cal(store, 10)
    assert after[1:4] == [("25", "workout", ("a2",), 2), ("26", "workout", ("b1",), 1),
                          ("27", "workout", ("a1", "b2"), 1)]
    assert after[0] == before[0] and after[4:] == before[4:]


def test_notes_and_extras_stay_on_their_date_and_completed_moves_with_the_course():
    """加练和备注属于日期（spec §3.2）；练没练跟着课走，和交换一样（P9-B 裁定，spec §9）。"""
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "note": "留在 24 号",
                                   "extras": [{"title": "core", "durationSec": 60}]}
    store["days"]["2026-07-26"] = {"date": "2026-07-26", "completed": True,
                                   "completedAt": "2026-07-26T09:00:00"}
    insert_day(store, "2026-07-26", "2026-07-24")
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows["2026-07-24"]["note"] == "留在 24 号" and len(rows["2026-07-24"]["extras"]) == 1
    assert rows["2026-07-24"]["main"]["id"] == "yt:b2" and rows["2026-07-24"]["completed"]
    assert rows["2026-07-25"]["note"] == "" and rows["2026-07-25"]["extras"] == []
    assert not rows["2026-07-26"]["completed"] and rows["2026-07-26"]["main"]["id"] == "yt:a1"


def test_inserting_into_the_next_day_is_the_same_as_swapping():
    """spec §3.2：from 和 to 相邻时，插入和交换结果相同（两个方向都是）。"""
    for a, b in (("2026-07-25", "2026-07-26"), ("2026-07-26", "2026-07-25")):
        inserted, swapped = base_store(), base_store()
        insert_day(inserted, a, b)
        swap_days(swapped, a, b)
        assert inserted["days"] == swapped["days"], (a, b)


def test_inserting_back_undoes_an_insert():
    """27 → 24 再 24 → 27：日历逐格回到原样（这一段留成手动行）。"""
    store = base_store()
    before = _cal(store, 12)
    insert_day(store, "2026-07-27", "2026-07-24")
    insert_day(store, "2026-07-24", "2026-07-27")
    assert _cal(store, 12) == before


def test_insert_and_swap_compose():
    """插入之后再交换（反过来也一样），每一步都只改它自己那一段 / 那两天。

    27 → 24 之后：24 a2 / 25 b1 / 26 a1 / 27 b2 / 28 b1 / 29 a1 / 30 b2；再交换 24 ↔ 29：
    只有 24、29 号互换。先交换 24 ↔ 29（24 a1 … 29 b1），再 27 → 24：24–27 号是那时的
    a1 a1 b2 a2 循环移一位，28 号起不变。
    """
    store = base_store()
    insert_day(store, "2026-07-27", "2026-07-24")
    mid = _ids(store)
    swap_days(store, "2026-07-24", "2026-07-29")
    assert _ids(store) == [mid[5]] + mid[1:5] + [mid[0]] + mid[6:]
    assert _ids(store) == [("a1",), ("b1",), ("a1",), ("b2",), ("b1",), ("a2",),
                           ("b2",), ("a2",)]

    store = base_store()
    swap_days(store, "2026-07-24", "2026-07-29")
    mid = _ids(store)
    assert mid[:6] == [("a1",), ("a1",), ("b2",), ("a2",), ("b1",), ("b1",)]
    insert_day(store, "2026-07-27", "2026-07-24")
    assert _ids(store) == [mid[3]] + mid[0:3] + mid[4:]


def test_inserting_a_day_into_itself_is_refused():
    try:
        insert_day(base_store(), "2026-07-25", "2026-07-25")
    except ValueError as e:
        assert "自己" in str(e)
        return
    raise AssertionError("expected insert to be refused")


def test_inserting_with_a_day_the_calendar_does_not_reach_is_refused_and_changes_nothing():
    """和交换一样（spec §3.1 第 3 条）：200 天后（推算窗口 120 天）、开练日之前都不在日历上，
    400，store 一个字不动——不许把中间一整段冻结成手动行。两个方向都试。"""
    store = base_store()
    kept = deepcopy(store)
    for a, b in (("2026-07-25", "2027-02-09"), ("2027-02-09", "2026-07-25"),
                 ("2026-07-20", "2026-07-25"), ("2026-07-25", "2026-07-20")):
        try:
            insert_day(store, a, b)
        except ValueError as e:
            assert "日历" in str(e), (a, b, e)
        else:
            raise AssertionError(f"expected insert {a} → {b} to be refused")
        assert store == kept, (a, b)


def test_inserting_to_a_far_future_day_is_refused_as_off_calendar_without_overflow():
    """to 在 9999-12-31：先查两端在不在日历上，不先造 span（否则 OverflowError → 500，
    或是在锁里造出几百万个日期）。400，store 不动。"""
    store = base_store()
    kept = deepcopy(store)
    for a, b in (("2026-07-25", "9999-12-31"), ("9999-12-31", "2026-07-25"),
                 ("0001-01-01", "9999-12-30")):
        try:
            insert_day(store, a, b)
        except ValueError as e:
            assert "日历" in str(e), (a, b, e)
        else:
            raise AssertionError(f"expected insert {a} → {b} to be refused")
        assert store == kept, (a, b)


# ---------------------------------------------------------------------------
# 路由：POST /api/days/insert
# ---------------------------------------------------------------------------


def _seed_with(store: dict):
    return lambda: models.save_store(store, models.owner_user_id())


def test_insert_route_moves_the_course_and_returns_the_whole_state():
    """`{from, to}`，和 `/api/days/swap` 一样返回整份 state。`two_playlists`：排列 [A, B]，
    今天起 a1 b1 a2 b2 a3 b3 a4；5 天后（b3）插到 1 天后。"""
    store = two_playlists(start=0)
    with Boot(seed=_seed_with(store)) as app:
        before = courses(app.store(), 0, 8)
        assert [c[1] for c in before] == [("yt:a1",), ("yt:b1",), ("yt:a2",), ("yt:b2",),
                                          ("yt:a3",), ("yt:b3",), ("yt:a4",), ("yt:b4",)]
        status, body = app.request("POST", "/api/days/insert", {"from": d(5), "to": d(1)})
        assert status == 200, (status, body)
        shown = next(r for r in body["schedule"] if r["date"] == d(1))
        assert shown["main"]["id"] == "yt:b3" and "store" in body, shown
        after = courses(app.store(), 0, 8)
        assert [c[1] for c in after] == [("yt:a1",), ("yt:b3",), ("yt:b1",), ("yt:a2",),
                                         ("yt:b2",), ("yt:a3",), ("yt:a4",), ("yt:b4",)]


def test_insert_route_refuses_past_days_with_409_and_writes_nothing():
    """spec §2.5：涉及的日期有一天过去了就 409（`SettledDayError`，和交换同一个状态码），
    store 一个字节不变。过去 → 未来、未来 → 过去、已打卡的今天，三种都试。"""
    store = two_playlists(start=-3)
    rec(store, 0, completed=True, completedAt=f"{d(0)}T09:00:00")
    with Boot(seed=_seed_with(store)) as app:
        kept = app.store()
        for frm, to in ((d(-2), d(3)), (d(3), d(-1)), (d(0), d(4)), (d(4), d(0))):
            status, body = app.request("POST", "/api/days/insert", {"from": frm, "to": to})
            assert status == 409, (frm, to, status, body)
            assert "过去" in body["error"], body
            assert app.store() == kept, (frm, to)


def test_insert_route_refuses_bad_bodies_and_off_calendar_days_with_400():
    store = two_playlists(start=0)
    with Boot(seed=_seed_with(store)) as app:
        kept = app.store()
        for body in ({"from": "nope", "to": d(1)},
                     {"from": d(1)},
                     {"dateA": d(1), "dateB": d(2)},
                     {"from": d(2), "to": d(2)},
                     {"from": d(2), "to": d(200)}):
            status, resp = app.request("POST", "/api/days/insert", body)
            assert status == 400 and "error" in resp, (body, status, resp)
            assert app.store() == kept, body
