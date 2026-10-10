"""并课：a date can take several courses, the mirror of 休息 taking none."""

from datetime import date

from app import models
from app.schedule import (
    build_schedule,
    completed_duration_by_day,
    duration_in_range,
    find_day,
    practiced_counts,
)

from app.days_ops import override_day_course, set_course_count, set_rest
from app.plan import is_recorded, plan_of
from tests.boot import Boot
from tests.playlist_store import courses, d, ids, rec, two_playlists
from tests.test_schedule import base_store


def shown(store, date_str):
    row = find_day(build_schedule(store), date_str)
    return (row.get("main") or {}).get("id") if row else None


def kinds(store):
    return {r["date"]: r["kind"] for r in build_schedule(store)}


def rest(store, date_str):
    set_rest(store, date_str, "休息")


def merge(store, date_str, count):
    set_course_count(store, date_str, count)


def full_sequence(store, n=12):
    """The first `n` courses in calendar order — a 并课 day contributes more than one.

    P6 起排课不会收工（一遍练完自动下一遍），所以只比前 `n` 节。"""
    return [
        m["video"]["id"]
        for r in build_schedule(store)
        if r["kind"] == "workout"
        for m in r["mains"]
    ][:n]


def test_a_normal_day_holds_exactly_one_course():
    store = base_store()
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["turns"] == 1
    assert len(row["mains"]) == 1
    # the singular fields still mirror the first course
    assert row["main"]["id"] == row["mains"][0]["video"]["id"]
    assert row["playlistId"] == row["mains"][0]["playlistId"]
    assert row["displayLabel"] == row["mains"][0]["label"]


def test_merging_pulls_the_next_course_and_moves_the_plan_earlier():
    store = base_store()
    before = full_sequence(store)
    day2, day3 = shown(store, "2026-07-25"), shown(store, "2026-07-26")

    merge(store, "2026-07-25", 2)

    row = find_day(build_schedule(store), "2026-07-25")
    assert row["turns"] == 2
    assert [m["video"]["id"] for m in row["mains"]] == [day2, day3]
    # everything after moves one day earlier; the order itself is untouched
    assert full_sequence(store) == before
    assert shown(store, "2026-07-26") != day3


def test_merged_day_counts_both_courses_and_their_duration():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed", completed=True, completedAt="2026-07-24T20:00:00"
    )
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-24")
    total = sum(m["video"]["durationSec"] for m in row["mains"])

    by_day = completed_duration_by_day(sched)["2026-07-24"]
    assert by_day["mainSessions"] == 2
    assert by_day["sessions"] == 2
    assert by_day["durationSec"] == total

    rng = duration_in_range(store, date(2026, 7, 24), date(2026, 7, 24), sched)
    assert rng["sessions"] == 2 and rng["durationSec"] == total


def test_merged_day_with_extras_counts_all_of_them():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed",
        completed=True,
        completedAt="2026-07-24T20:00:00",
        extras=[{"title": "stretch", "durationSec": 300}],
    )
    sched = build_schedule(store)
    by_day = completed_duration_by_day(sched)["2026-07-24"]
    assert by_day["mainSessions"] == 2
    assert by_day["sessions"] == 3


def test_each_merged_course_counts_as_practised():
    store = base_store()
    merge(store, "2026-07-24", 2)
    store["days"]["2026-07-24"].update(
        status="completed", completed=True, completedAt="2026-07-24T20:00:00"
    )
    sched = build_schedule(store)
    row = find_day(sched, "2026-07-24")
    # the two courses come off different playlists (the calendar alternates)
    assert {m["playlistId"] for m in row["mains"]} == {"yt:PLA", "yt:PLB"}

    # 并课那天两节课各算练过一次，不是一天算一节（P5-A3：进度按视频数，
    # 算进哪个片单看视频在哪个片单里，不看它从哪条课表里排出来）。
    counts = practiced_counts(sched)
    assert all(counts[m["video"]["id"]] == 1 for m in row["mains"])
    assert sum(counts.values()) == 2


def test_merging_is_reversible():
    store = base_store()
    before = [(r["date"], (r.get("main") or {}).get("id")) for r in build_schedule(store)]
    merge(store, "2026-07-25", 2)
    merge(store, "2026-07-25", 1)
    assert [
        (r["date"], (r.get("main") or {}).get("id")) for r in build_schedule(store)
    ] == before


def test_merging_more_than_two_has_no_cap():
    store = base_store()
    merge(store, "2026-07-24", 3)
    row = find_day(build_schedule(store), "2026-07-24")
    assert row["turns"] == 3
    assert len({m["video"]["id"] for m in row["mains"]}) == 3


def test_merging_more_courses_than_a_round_holds_starts_the_next_round():
    """P6 之前这里钉的是「并课要的比剩下的多，就停在课表末尾」。一遍练完自动下一遍，
    没有末尾了：多出来的那几节就是下一遍的开头。"""
    store = base_store()
    merge(store, "2026-07-24", 6)
    row = find_day(build_schedule(store), "2026-07-24")
    assert [m["video"]["id"] for m in row["mains"]] == [
        "yt:b1", "yt:a1", "yt:b2", "yt:a2", "yt:b1", "yt:a1"]


def test_merge_composes_with_rest():
    """休息 pulls none, 并课 pulls two — they cancel out over the pair."""
    store = base_store()
    before = full_sequence(store)
    rest(store, "2026-07-24")
    merge(store, "2026-07-25", 2)
    assert kinds(store)["2026-07-24"] == "rest"
    # the day after the rest swallows two, so the plan lands back where it started
    assert shown(store, "2026-07-26") == before[2]
    assert full_sequence(store) == before


def test_rest_and_custom_rows_carry_an_empty_or_single_mains_list():
    store = base_store()
    rest(store, "2026-07-25")
    store["library"]["videos"]["yt:x1"] = {
        "id": "yt:x1",
        "title": "X1",
        "url": "https://youtu.be/x1",
        "durationSec": 500,
        "keywords": [],
        "dayLabel": None,
        "sourceName": "",
    }
    override_day_course(store, "2026-07-24", "yt:x1")
    sched = build_schedule(store)
    assert find_day(sched, "2026-07-25")["mains"] == []
    custom = find_day(sched, "2026-07-24")
    assert len(custom["mains"]) == 1
    assert custom["mains"][0]["playlistId"] is None
    assert all("mains" in r for r in sched)


# ---------------------------------------------------------------------------
# P8 · 放在前一天训练（docs/plans/2026-09-25-train-with-previous-day.md）
#
# 今天在明天到来之前都还在发生：它练了几节，今天自己说了算（spec §4.1）。
# 真正过去的日子一格都不许动——下面一半的用例钉的是那条边。
# ---------------------------------------------------------------------------


def _first_main(store: dict, date_str: str) -> str | None:
    """这一天排到的第一节课的视频 id；不是训练日就是 None。"""
    row = find_day(build_schedule(store), date_str)
    mains = (row or {}).get("mains") or []
    return (mains[0].get("video") or {}).get("id") if mains else None


def _store_with_today_done(**today_fields) -> dict:
    """开练日 5 天前、每天都已打卡；load 时 `settle_past` 会把今天固定下来。"""
    store = two_playlists(start=-5, a=20, b=20)
    for n in range(-5, 0):
        rec(store, n, status="completed", completed=True,
            completedAt=f"{d(n)}T09:00:00")
    rec(store, 0, status="completed", completed=True,
        completedAt=f"{d(0)}T09:00:00", **today_fields)
    return store


def _seed_today_done() -> None:
    models.save_store(_store_with_today_done(), models.owner_user_id())


def test_todays_count_goes_up_after_check_in():
    """spec §7.1-1：下午又练了一节——补记进今天，明天排成原来后天的课。"""
    with Boot(seed=_seed_today_done) as app:
        before = app.store()
        was_tomorrow = _first_main(before, d(1))
        was_day_after = _first_main(before, d(2))
        old_slot0 = plan_of(before["days"][d(0)])["slots"][0]

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)

        after = app.store()
        fixed = plan_of(after["days"][d(0)])
        assert len(fixed["slots"]) == 2, fixed
        assert fixed["turns"] == 2, fixed
        assert fixed["slots"][0] == old_slot0, fixed          # 原有那节一个字节没变
        assert fixed["slots"][1]["videoId"] == was_tomorrow, fixed
        assert _first_main(after, d(1)) == was_day_after      # 后面的课提前一天


def test_a_recount_keeps_an_overridden_main_on_a_settled_today():
    """spec §7.1-2：改主课视频改的是 `settled["slots"][0]["videoId"]`，日记录上不留痕迹。
    重推一遍不许把那次修正吃掉。"""
    def seed() -> None:
        models.save_store(_store_with_today_done(), models.owner_user_id())
    with Boot(seed=seed) as app:
        app.request("PATCH", f"/api/days/{d(0)}", {
            "overrideVideo": {"id": "yt:b7", "title": "B7", "durationSec": 600},
            "mainOverrideVideoId": "yt:b7",
        })
        assert plan_of(app.store()["days"][d(0)])["slots"][0]["videoId"] == "yt:b7"

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)
        fixed = plan_of(app.store()["days"][d(0)])
        assert fixed["slots"][0]["videoId"] == "yt:b7", fixed
        assert len(fixed["slots"]) == 2, fixed


def test_a_recount_keeps_an_overridden_main_when_going_back_down():
    """spec §7.1-2b：减的方向同样不许吃掉那次修正。"""
    def seed() -> None:
        models.save_store(_store_with_today_done(courseCount=2), models.owner_user_id())
    with Boot(seed=seed) as app:
        app.request("PATCH", f"/api/days/{d(0)}", {
            "overrideVideo": {"id": "yt:b7", "title": "B7", "durationSec": 600},
            "mainOverrideVideoId": "yt:b7",
        })
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 1})
        assert status == 200, (status, body)
        fixed = plan_of(app.store()["days"][d(0)])
        assert fixed["slots"][0]["videoId"] == "yt:b7", fixed
        assert len(fixed["slots"]) == 1, fixed


def test_a_real_past_day_still_refuses_a_recount():
    """spec §7.1-3：口子只对今天开。昨天照旧 409，store 一个字节不变。"""
    with Boot(seed=_seed_today_done) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(-2)}", {"courseCount": 2})
        assert status == 409, (status, body)
        assert app.store() == before


def test_todays_count_goes_back_down_after_check_in():
    """spec §7.1-4：并错了——在今天的卡片上拆回一节，打卡状态不动。"""
    def seed() -> None:
        models.save_store(_store_with_today_done(courseCount=2), models.owner_user_id())
    with Boot(seed=seed) as app:
        before = app.store()
        old_slot0 = plan_of(before["days"][d(0)])["slots"][0]
        was_second = plan_of(before["days"][d(0)])["slots"][1]["videoId"]

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 1})
        assert status == 200, (status, body)

        after = app.store()
        fixed = plan_of(after["days"][d(0)])
        assert len(fixed["slots"]) == 1, fixed
        assert fixed["turns"] == 1, fixed
        assert fixed["slots"][0] == old_slot0, fixed
        assert after["days"][d(0)]["completed"] is True       # 打卡状态不动
        assert _first_main(after, d(1)) == was_second          # 那节退回到明天


def test_a_settled_custom_today_still_refuses_a_recount():
    """Review Focus 2：今天固定成「自选视频日」时没有队列位可加减，仍然 409。"""
    def seed() -> None:
        store = two_playlists(start=-5, a=20, b=20)
        rec(store, 0, status="completed", completed=True,
            completedAt=f"{d(0)}T09:00:00", mainOverrideVideoId="yt:b9", takesTurn=True)
        models.save_store(store, models.owner_user_id())
    with Boot(seed=seed) as app:
        before = app.store()
        assert plan_of(before["days"][d(0)])["kind"] == "custom"
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 409, (status, body)
        assert app.store() == before


def test_merging_with_nothing_left_to_pull_refuses():
    """spec §7.1-6 / Review Focus 5：重推出来的记录没变长，就是一节都没挪到。
    这时必须明说，不许把今天的记录悄悄换成一条空的。

    怎么走到这一步：今天已经固定成训练日了，之后用户把所有片单都退出跟练——
    队列里一节课都不剩，重推今天只能得到一条 `kind="empty"` 的空记录。
    （`take()` 平时**排不空**：一遍练完自动开下一遍，见 `app/schedule.py:580-588`。
    所以这条守卫是安全网，不是常走的路。）
    """
    def seed() -> None:
        store = two_playlists(start=-2, a=20, b=20)
        rec(store, 0, status="completed", completed=True, completedAt=f"{d(0)}T09:00:00")
        models.save_store(store, models.owner_user_id())
        # 读一次把今天固定下来，再把片单全部退出跟练。
        s = models.load_store(models.owner_user_id())
        assert plan_of(s["days"][d(0)])["kind"] == "workout", s["days"][d(0)]
        for pid in list(s["library"]["playlists"]):
            s["library"]["playlists"][pid]["following"] = False
        s["settings"]["playlistOrder"] = []
        models.save_store(s, models.owner_user_id())

    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 409, (status, body)
        assert body["error"] == "后面没有课可以挪过来了", body
        assert app.store() == before


def test_recount_together_with_uncheck_does_not_blow_up():
    """Review Focus 1：同一次 PATCH 又改节数又取消打卡。尾部会把 `settled` 摘掉，
    贴回逻辑拿到的是 None——不许抛，今天回到未固定、按新的节数排。"""
    with Boot(seed=_seed_today_done) as app:
        status, body = app.request("PATCH", f"/api/days/{d(0)}",
                                   {"courseCount": 2, "completed": False})
        assert status == 200, (status, body)
        after = app.store()
        assert not is_recorded(after["days"][d(0)]), after["days"][d(0)]
        assert len(plan_of(after["days"][d(0)])["slots"]) == 2
        row = find_day(build_schedule(after), d(0))
        assert len(row["mains"]) == 2, row


def test_a_recount_over_the_cap_is_still_a_400():
    """spec §7.1-8：`Field(ge=1, le=MAX_COURSE_COUNT)` 那道校验不许回归。"""
    with Boot(seed=_seed_today_done) as app:
        status, _ = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 11})
        assert status == 400, status


def test_merging_across_a_rest_day_keeps_the_rest_day():
    """spec §7.1-9 / Review Focus 3：休息日不占队列位，所以跨得过去——
    前一天吃两节，中间那天照样休息，再后面的课提前一天。"""
    store = two_playlists(start=0, a=20, b=20)
    rest(store, d(1))
    before = [_first_main(store, d(n)) for n in range(4)]
    merge(store, d(0), 2)

    rows = {r["date"]: r for r in build_schedule(store)}
    assert len(rows[d(0)]["mains"]) == 2, rows[d(0)]
    assert rows[d(1)]["kind"] == "rest", rows[d(1)]
    assert _first_main(store, d(2)) == before[3], (before, rows[d(2)])


# ---------------------------------------------------------------------------
# P8-B · 钉死的日子也能「放在前一天训练」
#   docs/plans/2026-09-25-p8b-pinned-days.md
# ---------------------------------------------------------------------------


def _pinned(store: dict, n: int, vid: str, takes_turn: bool = True) -> None:
    """交换留下的那种日子：钉死一个视频，但还占着轮转位。"""
    fields = {"mainOverrideVideoId": vid, "status": "planned"}
    if takes_turn:
        fields["takesTurn"] = True
    rec(store, n, **fields)


def _seed(store: dict) -> None:
    models.save_store(store, models.owner_user_id())


def test_a_queue_day_moves_its_course_into_the_previous_day():
    """P9 起：被挪的课接到前一天的 `slots` 末尾，前一天多占一个位置（spec §3.5）。"""
    def seed() -> None:
        _seed(two_playlists(start=-1, a=20, b=20))
    with Boot(seed=seed) as app:
        before = app.store()
        was_at_2 = _first_main(before, d(2))
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        plan = plan_of(after["days"][d(0)])
        assert len(plan["slots"]) == 2 and plan["turns"] == 2, plan
        assert _first_main(after, d(1)) == was_at_2


def test_a_queue_day_whose_previous_day_is_pinned_moves_its_course_into_its_slots():
    """问题三（原 P8-B spec §4.3 的「本期不做」）：前一天是钉死的日子，这天的队列课挪过去，
    **后面的课整体提前一天**——这天变成原来后一天的课，以此类推。

    P9 起：被挪的课接到钉死那天的 `slots` 末尾、带走这天的位置（spec §3.5），不再是一条带
    `takesTurn` 的加练。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 0, "yt:a9")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        moved = _first_main(before, d(1))
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        assert [s["videoId"] for s in plan_of(after["days"][d(0)])["slots"]] == ["yt:a9", moved]
        assert not after["days"][d(0)].get("extras")
        assert ids(after, 1, 15) == ids(before, 2, 15)
        # 昨天没打卡，那节课还没练过，所以它本来就是昨天排过的那一节；从今天往后数。
        this_round = [a for a in _appearances(after, moved) if d(0) <= a[0] < d(30)]
        assert this_round == [(d(0), "main")], this_round

        # 这一天固定下来时，轮转位要跟着记进 `settled.turns`，后面一格不变。
        status, body = app.request("POST", "/api/days/complete", {"date": d(0)})
        assert status == 200, (status, body.get("error"))
        done = app.store()
        assert plan_of(done["days"][d(0)])["turns"] == 2, done["days"][d(0)]
        assert ids(done, 1, 15) == ids(before, 2, 15)


def test_a_settled_day_cannot_be_moved():
    """已经过去的日子是记录，不是计划。"""
    def seed() -> None:
        s = two_playlists(start=-5, a=20, b=20)
        for n in range(-5, 0):
            rec(s, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(-2)}",
                                   {"trainWithPreviousDay": True})
        assert status == 409, (status, body)
        assert app.store() == before


# ---------------------------------------------------------------------------
# 修「放在前一天训练」的三个线上问题
#   一、挪成加练的课在后面又排了一次（加练没被占住）
#   二、前一天是已打卡的今天：点了 200，日历一格没变
#   三、前一天是钉死的日子：409，按钮也不出现
# ---------------------------------------------------------------------------


def _appearances(store: dict, vid: str) -> list[tuple[str, str]]:
    """这个视频在整张日历上出现在哪儿：`(日期, "main" | "extra")`。"""
    out = []
    for r in build_schedule(store):
        for m in r.get("mains") or []:
            if (m.get("video") or {}).get("id") == vid:
                out.append((r["date"], "main"))
        for e in r.get("extras") or []:
            if (e.get("videoId") or e.get("id")) == vid:
                out.append((r["date"], "extra"))
    return out


def test_a_moved_pinned_video_is_not_scheduled_again_later():
    """问题一的线上复现：钉死的 a3 挪进今天之后，几天后的主课又是 a3。

    P9 起：a3 接到今天的 `slots` 里（spec §3.5），走到今天就算练过一次，这一遍里不会再排。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        rec(s, 1, mainOverrideVideoId="yt:a3", status="planned", takesTurn=True)
        _seed(s)
    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert [s["videoId"] for s in plan_of(after["days"][d(0)])["slots"]][-1] == "yt:a3"
        # A、B 各 20 节、轮流来：一遍要 40 天。这一遍里 a3 只出现这一次。
        this_round = [a for a in _appearances(after, "yt:a3") if a[0] < d(30)]
        assert this_round == [(d(0), "main")], this_round


def test_a_future_extra_from_a_followed_playlist_is_not_scheduled_as_a_main():
    """问题一的一般形：直接给未来某天加一条跟练片单里的视频当加练，
    它和改主课视频一样被占住，不会再被排成别的日子的主课。"""
    store = two_playlists(start=0, a=6, b=6)
    rec(store, 1, extras=[{"videoId": "yt:a3", "id": "yt:a3", "title": "A3",
                           "durationSec": 600}])
    assert _appearances(store, "yt:a3")[:1] == [(d(1), "extra")]
    assert all(kind == "extra" or day > d(12)
               for day, kind in _appearances(store, "yt:a3")), _appearances(store, "yt:a3")


def test_a_queue_day_merges_into_a_checked_in_today():
    """问题二：前一天是已打卡、已固定的今天（P8 spec §1.2、§2 第 4 条「前一天已经打卡
    也要能并」）。效果必须和 `PATCH 今天 {"courseCount": n+1}` 一模一样。

    原来只往今天的日记录上写 `courseCount`，可今天已固定，引擎读的是 `settled`；
    尾部重固定又只看 `date_str == 今天`，而这里打的是明天——200，日历一格没变。"""
    with Boot(seed=_seed_today_done) as app:
        before = app.store()
        was_tomorrow = _first_main(before, d(1))
        was_day_after = _first_main(before, d(2))
        old_slot0 = plan_of(before["days"][d(0)])["slots"][0]

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        fixed = plan_of(after["days"][d(0)])
        assert len(fixed["slots"]) == 2, fixed
        assert fixed["turns"] == 2, fixed
        assert fixed["slots"][0] == old_slot0, fixed
        assert fixed["slots"][1]["videoId"] == was_tomorrow, fixed
        assert _first_main(after, d(1)) == was_day_after
        merged_calendar = courses(after, -5, 20)

    with Boot(seed=_seed_today_done) as app:
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)
        assert courses(app.store(), -5, 20) == merged_calendar


def test_merging_into_a_checked_in_today_keeps_its_overridden_main():
    """问题二 + P8 spec §7.1-2：上午改过今天的主课（只改在 `settled.slots[0]` 上），
    下午从明天并一节进来，上午那次修正一个字节不变。"""
    with Boot(seed=_seed_today_done) as app:
        app.request("PATCH", f"/api/days/{d(0)}", {
            "overrideVideo": {"id": "yt:b7", "title": "B7", "durationSec": 600},
            "mainOverrideVideoId": "yt:b7",
        })
        slot0 = plan_of(app.store()["days"][d(0)])["slots"][0]
        assert slot0["videoId"] == "yt:b7"

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        fixed = plan_of(app.store()["days"][d(0)])
        assert fixed["slots"][0] == slot0, fixed
        assert len(fixed["slots"]) == 2, fixed


def _move_onto_pinned(mode: str) -> tuple[dict, dict]:
    """开练日昨天、今天钉死 `yt:b9`（交换留下的，占位），明天是队列课。
    返回 (挪之前, 挪之后)，直接调 `days_ops`，不经过 HTTP。"""
    from app.days_ops import train_with_previous_day
    store = two_playlists(start=-1, a=20, b=20)
    store["settings"]["scheduleMode"] = mode
    _pinned(store, 0, "yt:b9")
    before = __import__("copy").deepcopy(store)
    assert train_with_previous_day(store, d(1)) == d(0)
    return before, store


def test_moving_onto_a_pinned_day_pulls_everything_forward_when_rotating():
    """问题三，轮流来：这天之后逐格等于挪之前后一天之后的那些天。"""
    before, after = _move_onto_pinned("rotate")
    assert ids(after, 1, 20) == ids(before, 2, 20)


def test_moving_onto_a_pinned_day_pulls_everything_forward_when_sequential():
    """问题三，一个练完再练下一个：同一条性质。"""
    before, after = _move_onto_pinned("sequential")
    assert ids(after, 1, 20) == ids(before, 2, 20)


def test_a_moved_extra_cannot_be_given_a_turn_by_the_client():
    """`takesTurn` 只有「放在前一天训练」能写上：前端发回来的整份 `extras` 里，
    原来没有它的那条不许凭空多占一个轮转位（也就没有「删掉时多还一位」的账）。"""
    def seed() -> None:
        _seed(two_playlists(start=-1, a=20, b=20))
    with Boot(seed=seed) as app:
        before = courses(app.store(), 0, 15)
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"extras": [
            {"videoId": "yt:b19", "id": "yt:b19", "takesTurn": True}]})
        assert status == 200, (status, body.get("error"))
        after = app.store()
        assert "takesTurn" not in after["days"][d(0)]["extras"][0]
        assert courses(after, 0, 15) == before


# ---------------------------------------------------------------------------
# 复核补的三条
# ---------------------------------------------------------------------------


def test_settling_today_records_what_was_shown_at_check_in():
    """固定下来的 = 打卡那一刻看到的。`settle_past` 原来只推到今天（`until=last`），
    占位窗口跟着被截断：明天加练了今天本来的那节课，今天显示的是下一节，打卡后
    固定下来的却是被占住的那节。"""
    from app.settle import settle_past
    store = two_playlists(start=-2, a=6, b=6)
    for n in (-2, -1):
        rec(store, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
    settle_past(store)
    natural = _first_main(store, d(0))
    rec(store, 1, extras=[{"videoId": natural, "id": natural, "title": "x",
                           "durationSec": 600}])
    shown = _first_main(store, d(0))
    assert shown != natural, (shown, natural)

    rec(store, 0, status="completed", completed=True, completedAt=f"{d(0)}T10:00:00")
    settle_past(store)
    assert plan_of(store["days"][d(0)])["slots"][0]["videoId"] == shown


def test_adding_a_days_own_main_as_its_extra_refuses():
    """把这天自己的主课加成这天的加练：原来主课会被换成下一节（加练被占住了）。
    409「这节课就是这天的主课」，一个字节不落库。"""
    def seed() -> None:
        s = two_playlists(start=-2, a=20, b=20)
        for n in (-2, -1):
            rec(s, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        main = _first_main(before, d(0))
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"addExtra": {
            "videoId": main, "id": main, "title": main.upper(), "durationSec": 600}})
        assert status == 409, (status, body.get("error"))
        assert body["error"] == "这节课就是这天的主课", body
        assert app.store() == before


def test_merging_into_today_adds_exactly_the_clicked_course():
    """随机测试找到的：并进已打卡的今天，多出来的那一节必须正是被点的那天的课。

    recount 重推今天、再把记录里的第一节贴回去——它假设重推出来的第一节就是记录里那节。
    今天打卡之后队列变过（这里：打卡时 a2 钉在后天，今天排的是 a3；打卡后把钉子清掉，
    a2 回到明天），重推出来的是 [a2, a3]，贴回第一节变成 [a3, a3]：同一节课一天两遍，
    被点的 a2 不见了。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        s["settings"]["scheduleMode"] = "sequential"
        rec(s, -1, status="completed", completed=True, completedAt=f"{d(-1)}T09:00:00")
        rec(s, 2, mainOverrideVideoId="yt:a2", status="planned")
        _seed(s)
    with Boot(seed=seed) as app:
        status, _ = app.request("POST", "/api/days/complete", {"date": d(0)})
        assert status == 200
        today = plan_of(app.store()["days"][d(0)])["slots"][0]["videoId"]
        status, _ = app.request("PATCH", f"/api/days/{d(2)}", {"mainOverrideVideoId": None})
        assert status == 200
        clicked = _first_main(app.store(), d(1))
        assert clicked != today, (clicked, today)

        status, body = app.request("PATCH", f"/api/days/{d(1)}", {"trainWithPreviousDay": True})
        assert status == 200, (status, body.get("error"))
        slots = [x["videoId"] for x in plan_of(app.store()["days"][d(0)])["slots"]]
        assert slots == [today, clicked], slots


def test_moving_a_pinned_day_puts_its_course_into_the_previous_day():
    """P8-B 那条岔路收回成一份：被挪的课进前一天的 mains，不再是加练。"""
    from app.days_ops import override_day_course, train_with_previous_day

    store = base_store()
    override_day_course(store, "2026-07-25", "yt:x1")
    train_with_previous_day(store, "2026-07-25")
    rows = build_schedule(store)
    assert [m["video"]["id"] for m in rows[0]["mains"]] == ["yt:b1", "yt:x1"]
    assert rows[0]["extras"] == []
    assert "plan" not in store["days"]["2026-07-25"]


def test_moving_a_day_back_pulls_later_auto_days_forward_and_leaves_manual_days_put():
    """spec §6 第 2 条：后面手动排过的日子留在原地。"""
    from app.days_ops import override_day_course, train_with_previous_day

    store = base_store()
    override_day_course(store, "2026-07-28", "yt:x1")
    before = build_schedule(store)
    train_with_previous_day(store, "2026-07-25")
    after = build_schedule(store)
    assert [m["video"]["id"] for m in after[0]["mains"]] == ["yt:b1", "yt:a1"]
    assert after[1]["main"]["id"] == before[2]["main"]["id"]
    assert after[4]["date"] == "2026-07-28" and after[4]["main"]["id"] == "yt:x1"


def test_recount_today_keeps_the_course_fixed_this_morning():
    """P8 §4.3：已打卡的今天改过主课，再加一节，上午那节不能被冲掉。"""
    from datetime import date

    from app.days_ops import set_course_count

    today = date.today().isoformat()
    store = base_store()
    store["settings"]["startDate"] = today
    store["days"][today] = {"date": today, "completed": True, "plan": {
        "kind": "workout", "turns": 1, "settled": True,
        "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b2"}]}}
    set_course_count(store, today, 2)
    plan = store["days"][today]["plan"]
    assert plan["slots"][0]["videoId"] == "yt:b2" and len(plan["slots"]) == 2
    assert plan["settled"] is True and plan["turns"] == 2
    set_course_count(store, today, 1)
    assert [s["videoId"] for s in store["days"][today]["plan"]["slots"]] == ["yt:b2"]


def test_splitting_gives_the_course_back_to_the_next_day():
    from app.days_ops import set_course_count, train_with_previous_day

    store = base_store()
    before = build_schedule(store)
    train_with_previous_day(store, "2026-07-25")
    set_course_count(store, "2026-07-24", 1)
    after = build_schedule(store)
    assert [r["main"]["id"] for r in after[:6]] == [r["main"]["id"] for r in before[:6]]


def test_merging_takes_one_course_from_a_merged_next_day():
    """并课一次只并一节（P8「并入下一节」）：后面第一个有课的日子自己并了两节时，只拿它的
    第一节和一个位置，剩下那节留在那天；再往后的日子不动。"""
    from app.days_ops import set_course_count

    store = base_store()
    set_course_count(store, "2026-07-25", 2)          # 25 号：a1 + b2
    before = build_schedule(store)
    assert [m["video"]["id"] for m in before[1]["mains"]] == ["yt:a1", "yt:b2"]
    set_course_count(store, "2026-07-24", 2)
    after = build_schedule(store)
    assert [m["video"]["id"] for m in after[0]["mains"]] == ["yt:b1", "yt:a1"]
    assert [m["video"]["id"] for m in after[1]["mains"]] == ["yt:b2"] and after[1]["turns"] == 1
    assert [r["main"]["id"] for r in after[2:5]] == [r["main"]["id"] for r in before[2:5]]
