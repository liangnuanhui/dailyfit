"""并课：a date can take several courses, the mirror of 休息 taking none."""

from datetime import date

from app import models
from app.schedule import (
    build_schedule,
    completed_duration_by_day,
    duration_in_range,
    find_day,
    practiced_counts,
    settled_of,
)

from tests.boot import Boot
from tests.playlist_store import courses, d, ids, rec, two_playlists
from tests.test_schedule import base_store


def shown(store, date_str):
    row = find_day(build_schedule(store), date_str)
    return (row.get("main") or {}).get("id") if row else None


def kinds(store):
    return {r["date"]: r["kind"] for r in build_schedule(store)}


def rest(store, date_str):
    store["days"][date_str] = {"date": date_str, "status": "rest", "restReason": "休息",
                               "mainOverrideVideoId": None, "extras": [], "completed": False,
                               "completedAt": None, "note": ""}


def merge(store, date_str, count):
    store["days"].setdefault(
        date_str,
        {
            "date": date_str,
            "status": "planned",
            "restReason": "",
            "mainOverrideVideoId": None,
            "extras": [],
            "completed": False,
            "completedAt": None,
            "note": "",
        },
    )
    store["days"][date_str]["courseCount"] = count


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
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "planned",
        "restReason": "",
        "mainOverrideVideoId": "yt:x1",
        "extras": [],
        "completed": False,
        "completedAt": None,
        "note": "",
    }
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
        old_slot0 = settled_of(before["days"][d(0)])["slots"][0]

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)

        after = app.store()
        fixed = settled_of(after["days"][d(0)])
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
        assert settled_of(app.store()["days"][d(0)])["slots"][0]["videoId"] == "yt:b7"

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)
        fixed = settled_of(app.store()["days"][d(0)])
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
        fixed = settled_of(app.store()["days"][d(0)])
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
        old_slot0 = settled_of(before["days"][d(0)])["slots"][0]
        was_second = settled_of(before["days"][d(0)])["slots"][1]["videoId"]

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 1})
        assert status == 200, (status, body)

        after = app.store()
        fixed = settled_of(after["days"][d(0)])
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
        assert settled_of(before["days"][d(0)])["kind"] == "custom"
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
        assert settled_of(s["days"][d(0)])["kind"] == "workout", s["days"][d(0)]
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
        assert settled_of(after["days"][d(0)]) is None, after["days"][d(0)]
        assert after["days"][d(0)]["courseCount"] == 2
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


def test_a_pinned_day_moves_its_video_and_pulls_the_block_forward():
    """spec §3.2：视频挪到前一天当加练，钉死块整体前移一天，块尾回到自动排课。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 0, "yt:a9")      # 今天：目标日，也是钉死的
        _pinned(s, 1, "yt:a10")     # 点它
        _pinned(s, 2, "yt:a11")
        _pinned(s, 3, "yt:a12")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        auto_at_4 = _first_main(before, d(4))

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        # 视频挪到了前一天的加练
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a10"]
        # 块整体前移一天
        assert after["days"][d(1)]["mainOverrideVideoId"] == "yt:a11"
        assert after["days"][d(2)]["mainOverrideVideoId"] == "yt:a12"
        # 块尾回到自动排课
        assert after["days"][d(3)].get("mainOverrideVideoId") is None
        assert after["days"][d(3)].get("takesTurn") is None
        # 块之后一天都不动（轮转账没变）
        assert _first_main(after, d(4)) == auto_at_4


def test_a_lone_pinned_day_falls_back_to_the_queue():
    """Review Focus 1：块只有一天，块尾就是它自己。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 1, "yt:a10")
        _seed(s)
    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a10"]
        assert after["days"][d(1)].get("mainOverrideVideoId") is None


def test_a_rest_day_ends_the_pinned_block():
    """Review Focus 2：块在休息日处断开，休息日本身不动。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 1, "yt:a10")
        rec(s, 2, status="rest", restReason="休息")
        _pinned(s, 3, "yt:a12")
        _seed(s)
    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert after["days"][d(1)].get("mainOverrideVideoId") is None
        assert after["days"][d(2)]["status"] == "rest"
        assert after["days"][d(3)]["mainOverrideVideoId"] == "yt:a12"   # 块外，没动


def test_moving_a_video_already_added_there_refuses():
    """Review Focus 3：同一天不许重复加练同一个视频。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        rec(s, 0, extras=[{"videoId": "yt:a10", "id": "yt:a10", "title": "A10",
                           "durationSec": 600}])
        _pinned(s, 1, "yt:a10")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 409, (status, body)
        assert app.store() == before


def test_moving_into_a_checked_in_today_only_adds_an_extra():
    """Review Focus 4：目标日是已打卡的今天。加练在已固定的日子上本来就允许，
    但今天的固定记录一格都不许变。"""
    def seed() -> None:
        s = two_playlists(start=-5, a=20, b=20)
        for n in range(-5, 0):
            rec(s, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
        rec(s, 0, status="completed", completed=True, completedAt=f"{d(0)}T09:00:00")
        _pinned(s, 1, "yt:a10")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        fixed_before = settled_of(before["days"][d(0)])

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a10"]
        assert settled_of(after["days"][d(0)]) == fixed_before


def test_a_queue_day_still_goes_through_course_count():
    """spec §3.1：普通训练日那条路不变——目标日 courseCount + 1。"""
    def seed() -> None:
        _seed(two_playlists(start=-1, a=20, b=20))
    with Boot(seed=seed) as app:
        before = app.store()
        was_at_2 = _first_main(before, d(2))
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert after["days"][d(0)]["courseCount"] == 2
        assert _first_main(after, d(1)) == was_at_2


def test_a_queue_day_whose_previous_day_is_pinned_moves_its_course_in():
    """问题三（原 P8-B spec §4.3 的「本期不做」）：前一天是钉死的日子，这天的队列课
    挪过去当加练，**后面的课整体提前一天**——这天变成原来后一天的课，以此类推。

    光占住那节课不够：轮流来的时候这天还占着同一个轮转位，会排成同一个片单的下一节。
    所以这条加练带走这天的轮转位（`takesTurn`）。原来这里是 409。"""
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
        extras = after["days"][d(0)]["extras"]
        assert [e["videoId"] for e in extras] == [moved], extras
        assert extras[0]["takesTurn"] is True, extras
        assert after["days"][d(0)]["mainOverrideVideoId"] == "yt:a9"    # 钉死的不动
        assert ids(after, 1, 15) == ids(before, 2, 15)
        # 昨天没打卡，那节课还没练过，所以它本来就是昨天排过的那一节；从今天往后数。
        this_round = [a for a in _appearances(after, moved) if d(0) <= a[0] < d(30)]
        assert this_round == [(d(0), "extra")], this_round

        # 这一天固定下来时，轮转位要跟着记进 `settled.turns`，后面一格不变。
        status, body = app.request("POST", "/api/days/complete", {"date": d(0)})
        assert status == 200, (status, body.get("error"))
        done = app.store()
        assert settled_of(done["days"][d(0)])["turns"] == 2, done["days"][d(0)]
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
    """问题一的线上复现：钉死的 a3 挪成今天的加练之后，几天后的主课又是 a3。

    今天还没打卡，a3 只活在一条未来日子的加练里；引擎进入推算时只占住了
    `mainOverrideVideoId`，没占加练，于是 a3 在它自然该出现的位置又被排了一次。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        rec(s, 1, mainOverrideVideoId="yt:a3", status="planned", takesTurn=True)
        _seed(s)
    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a3"]
        # A、B 各 20 节、轮流来：一遍要 40 天。这一遍里 a3 只出现这一次。
        this_round = [a for a in _appearances(after, "yt:a3") if a[0] < d(30)]
        assert this_round == [(d(0), "extra")], this_round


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
        old_slot0 = settled_of(before["days"][d(0)])["slots"][0]

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        fixed = settled_of(after["days"][d(0)])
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
        slot0 = settled_of(app.store()["days"][d(0)])["slots"][0]
        assert slot0["videoId"] == "yt:b7"

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        fixed = settled_of(app.store()["days"][d(0)])
        assert fixed["slots"][0] == slot0, fixed
        assert len(fixed["slots"]) == 2, fixed


def test_merging_into_a_checked_in_today_with_nothing_left_refuses():
    """问题二 + P8 spec §4.4：重推出来的今天没变长 → 409「后面没有课可以挪过来了」，
    一个字节都不落库。

    真实数据走不到这里（明天有队列课，队列就排不空），所以把 `train_with_previous_day`
    看到的日历换成「明天还有一节」，而真正重推今天时片单已经全部退出跟练。"""
    from app import days_ops

    def seed() -> None:
        store = _store_with_today_done()
        models.save_store(store, models.owner_user_id())
        s = models.load_store(models.owner_user_id())
        assert settled_of(s["days"][d(0)])["kind"] == "workout"
        for pid in list(s["library"]["playlists"]):
            s["library"]["playlists"][pid]["following"] = False
        s["settings"]["playlistOrder"] = []
        models.save_store(s, models.owner_user_id())

    def stale_calendar(_store, **_kw):
        one = [{"playlistId": "yt:PLA", "video": {"id": "yt:a9"}}]
        return [{"date": d(0), "kind": "workout", "mains": one},
                {"date": d(1), "kind": "workout", "mains": one}]

    real = days_ops.build_schedule
    days_ops.build_schedule = stale_calendar
    try:
        with Boot(seed=seed) as app:
            before = app.store()
            status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                       {"trainWithPreviousDay": True})
            assert status == 409, (status, body.get("error"))
            assert body["error"] == "后面没有课可以挪过来了", body
            assert app.store() == before
    finally:
        days_ops.build_schedule = real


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


def test_deleting_the_moved_extra_puts_everything_back():
    """问题三的撤销：删掉那条加练（前端发的是整份 `extras`），位置和视频都还回去。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 0, "yt:b9")
        _seed(s)
    with Boot(seed=seed) as app:
        before = courses(app.store(), 0, 20)
        status, _ = app.request("PATCH", f"/api/days/{d(1)}", {"trainWithPreviousDay": True})
        assert status == 200
        assert courses(app.store(), 0, 20) != before
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"extras": []})
        assert status == 200, (status, body.get("error"))
        assert courses(app.store(), 0, 20) == before


def test_moving_onto_a_checked_in_pinned_today_and_back():
    """问题三，前一天是已打卡、已固定的钉死日子（今天，kind custom）：加练写进今天，
    今天的 `settled.turns` +1；把那条加练删掉，`settled.turns` 还回去。"""
    def seed() -> None:
        _seed(_store_with_today_done(mainOverrideVideoId="yt:b9", takesTurn=True))
    with Boot(seed=seed) as app:
        before = app.store()
        fixed = settled_of(before["days"][d(0)])
        assert fixed["kind"] == "custom" and fixed["turns"] == 1, fixed
        moved = _first_main(before, d(1))

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body.get("error"))
        after = app.store()
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == [moved]
        assert settled_of(after["days"][d(0)])["turns"] == 2
        assert ids(after, 1, 15) == ids(before, 2, 15)

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"extras": []})
        assert status == 200, (status, body.get("error"))
        back = app.store()
        assert settled_of(back["days"][d(0)]) == fixed
        assert courses(back, 0, 15) == courses(before, 0, 15)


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


def test_swapping_a_day_that_holds_a_moved_in_extra_keeps_the_rotation():
    """占位的加练属于日期、不跟着课走（`_SWAP_KEYS` 里没有 extras），它占的那一位也留在
    日期上。`swap_days` 只能按「课本身占不占位」决定 `takesTurn`，否则把一个只靠加练
    占位的日子换走，会凭空多出一个轮转位，换完之后的每一天都错开。"""
    from app.days_ops import swap_days, train_with_previous_day
    store = two_playlists(start=0, a=20, b=20)
    rec(store, 0, mainOverrideVideoId="yt:b9", status="planned")    # 改主课视频：占 0 位
    train_with_previous_day(store, d(1))                             # 加练带走 1 位
    before = ids(store, 4, 15)
    swap_days(store, d(0), d(3))
    assert ids(store, 4, 15) == before


# ---------------------------------------------------------------------------
# 复核补的三条
# ---------------------------------------------------------------------------


def test_deleting_a_moved_extra_from_a_real_past_day_keeps_its_record():
    """P5「过去不许改写」：真正过去的日子上删掉一条占位加练，改的是「那天练了什么」的
    记录，允许；但它的 `settled.turns` 一格不动——否则今天以后整张日历错一位，
    界面上没有任何办法恢复。只有已固定的今天和没固定的日子才还轮转位。"""
    def seed() -> None:
        s = two_playlists(start=-4, a=20, b=20)
        rec(s, -4, status="completed", completed=True, completedAt=f"{d(-4)}T09:00:00")
        rec(s, -3, mainOverrideVideoId="yt:a9", status="completed", completed=True,
            completedAt=f"{d(-3)}T09:00:00",
            extras=[{"videoId": "yt:b1", "id": "yt:b1", "title": "B1",
                     "durationSec": 600, "takesTurn": True}])
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        fixed = settled_of(before["days"][d(-3)])
        assert fixed == {"kind": "custom", "slots": [], "turns": 1}, fixed

        def rotation(store: dict) -> list:
            rows = {r["date"]: r for r in build_schedule(store)}
            return [rows[d(n)]["playlistId"] for n in range(20)]
        future = rotation(before)

        status, body = app.request("PATCH", f"/api/days/{d(-3)}", {"extras": []})
        assert status == 200, (status, body.get("error"))
        after = app.store()
        assert after["days"][d(-3)]["extras"] == []
        assert settled_of(after["days"][d(-3)]) == fixed
        # 轮转一位不错。b1 那天没练了，它作为 B 的下一节排回来——和删任何一条过去的
        # 加练一样，那是「那天练了什么」变了，不是过去被改写。
        assert rotation(after) == future
        assert _first_main(after, next(d(n) for n in range(20)
                                       if rotation(after)[n] == "yt:PLB")) == "yt:b1"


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
    assert settled_of(store["days"][d(0)])["slots"][0]["videoId"] == shown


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


def test_moving_a_video_onto_a_day_whose_main_is_that_video_refuses():
    """`train_with_previous_day` 写加练走的是 `_add_library_extra`，同一条规矩：两天钉着
    同一个视频（各改了一次主课视频），后一天挪到前一天 → 409，不落库。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 0, "yt:a9", takes_turn=False)
        _pinned(s, 1, "yt:a9", takes_turn=False)
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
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
        today = settled_of(app.store()["days"][d(0)])["slots"][0]["videoId"]
        status, _ = app.request("PATCH", f"/api/days/{d(2)}", {"mainOverrideVideoId": None})
        assert status == 200
        clicked = _first_main(app.store(), d(1))
        assert clicked != today, (clicked, today)

        status, body = app.request("PATCH", f"/api/days/{d(1)}", {"trainWithPreviousDay": True})
        assert status == 200, (status, body.get("error"))
        slots = [x["videoId"] for x in settled_of(app.store()["days"][d(0)])["slots"]]
        assert slots == [today, clicked], slots
