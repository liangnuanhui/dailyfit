"""「恢复自动排课」：手动行删掉 `plan`，回到自动行（P9 spec §6 第 3 条，P9-C）。

`two_playlists()`：排列 `[A, B]`，各六节，今天开练，不动它时
a1 b1 a2 b2 a3 b3 a4 b4 a5 b5 a6 b6，每天 `turns` 1。

手动行只由用户的操作产生（spec §2.4「谁打」表），生成器对没有 `plan` 的日子是确定的：
所以「一个操作只写了某几天，把这几天都恢复」= 日历逐格回到操作之前。下面几条都是这个形状。
"""

from copy import deepcopy

from app import models
from app.days_ops import (
    insert_day,
    override_day_course,
    restore_auto,
    set_course_count,
    set_rest,
    swap_days,
)
from app.plan import plan_of
from app.settle import SettledDayError, settle_past
from tests.boot import Boot
from tests.playlist_store import courses, d, rec, two_playlists


def _plan(store: dict, n: int):
    return plan_of((store.get("days") or {}).get(d(n)))


def test_restoring_an_overridden_day_puts_back_what_the_playlists_give_it():
    """改主课视频（spec §3.3）再恢复：这一天回到 a2，后面一格不变。"""
    store = two_playlists()
    before = courses(store, 0, 12)
    override_day_course(store, d(2), "yt:x1")
    assert courses(store, 2, 1) == [(d(2), ("yt:x1",))]
    restore_auto(store, d(2))
    assert _plan(store, 2) is None
    assert courses(store, 0, 12) == before


def test_restoring_a_rest_day_is_the_same_as_cancelling_the_rest():
    """休息（spec §3.4）再恢复：和「取消休息」一样，后面的课都提前回来一天。"""
    store = two_playlists()
    before = courses(store, 0, 12)
    set_rest(store, d(1), "外出")
    assert courses(store, 1, 1) == [(d(1), ("rest",))]
    restore_auto(store, d(1))
    assert courses(store, 0, 12) == before


def test_restoring_a_merged_day_takes_the_merge_back():
    """并课（d1 接过 d2 的 a2，d2 回到自动行）再恢复 d1：两节拆回两天。"""
    store = two_playlists()
    before = courses(store, 0, 12)
    set_course_count(store, d(1), 2)
    assert courses(store, 1, 1) == [(d(1), ("yt:b1", "yt:a2"))]
    restore_auto(store, d(1))
    assert courses(store, 0, 12) == before


def test_restoring_every_day_of_a_swap_or_an_insert_puts_the_calendar_back():
    """交换 / 插入把整段冻结成手动行（spec §3.1、§3.2）；整段逐天恢复，日历回到原样。"""
    for op in (lambda s: swap_days(s, d(1), d(4)), lambda s: insert_day(s, d(5), d(1)),
               lambda s: insert_day(s, d(1), d(5))):
        store = two_playlists()
        before = courses(store, 0, 12)
        op(store)
        assert courses(store, 0, 12) != before
        for n in range(1, 6):
            restore_auto(store, d(n))
        assert courses(store, 0, 12) == before
        assert all(_plan(store, n) is None for n in range(0, 12))


def test_restore_keeps_notes_extras_and_completed_on_the_date():
    """加练、备注、练没练属于日期（spec §3.7），恢复只删 `plan`。"""
    store = two_playlists()
    override_day_course(store, d(3), "yt:x1")
    store["days"][d(3)].update(note="留着", extras=[{"title": "core", "durationSec": 60}],
                               completed=True, completedAt=f"{d(3)}T09:00:00")
    restore_auto(store, d(3))
    day = store["days"][d(3)]
    assert "plan" not in day
    assert day["note"] == "留着" and len(day["extras"]) == 1 and day["completed"] is True


def test_restoring_an_automatic_day_changes_nothing():
    """本来就是自动行：什么都不做（开着旧页面的客户端可能晚一步发过来）。"""
    store = two_playlists()
    rec(store, 2, note="只有备注")
    kept = deepcopy(store)
    restore_auto(store, d(2))
    restore_auto(store, d(7))
    assert store == kept


def test_restoring_a_settled_day_is_refused_and_changes_nothing():
    """spec §2.5：过去的日子（含已打卡的今天）一律 409，写定的 `plan` 一个字不动。"""
    store = two_playlists(start=-3)
    rec(store, 0, completed=True, completedAt=f"{d(0)}T09:00:00")
    settle_past(store)
    kept = deepcopy(store)
    for n in (-2, 0):
        try:
            restore_auto(store, d(n))
        except SettledDayError as e:
            assert "过去" in str(e), e
        else:
            raise AssertionError(f"expected restoring {d(n)} to be refused")
        assert store == kept, n


# ---------------------------------------------------------------------------
# 路由：PATCH /api/days/<date> {"restoreAuto": true}
# ---------------------------------------------------------------------------


def _seed_with(store: dict):
    return lambda: models.save_store(store, models.owner_user_id())


def test_restore_route_puts_the_course_back_and_returns_the_whole_state():
    store = two_playlists(start=0)
    with Boot(seed=_seed_with(store)) as app:
        before = courses(app.store(), 0, 12)
        status, body = app.request("PATCH", f"/api/days/{d(2)}",
                                   {"overrideVideo": {"id": "yt:x1", "title": "X1"},
                                    "mainOverrideVideoId": "yt:x1"})
        assert status == 200, body
        assert courses(app.store(), 2, 1) == [(d(2), ("yt:x1",))]
        status, body = app.request("PATCH", f"/api/days/{d(2)}", {"restoreAuto": True})
        assert status == 200, (status, body)
        shown = next(r for r in body["schedule"] if r["date"] == d(2))
        assert shown["main"]["id"] == "yt:a2" and "store" in body, shown
        assert "plan" not in body["store"]["days"][d(2)]
        assert courses(app.store(), 0, 12) == before


def test_restore_route_refuses_past_days_with_409_and_writes_nothing():
    """已经过去的日子和已打卡的今天：409，store 一个字节不变。"""
    store = two_playlists(start=-3)
    rec(store, 0, completed=True, completedAt=f"{d(0)}T09:00:00")
    with Boot(seed=_seed_with(store)) as app:
        kept = app.store()
        for n in (-2, 0):
            status, body = app.request("PATCH", f"/api/days/{d(n)}", {"restoreAuto": True})
            assert status == 409, (n, status, body)
            assert "过去" in body["error"], body
            assert app.store() == kept, n
