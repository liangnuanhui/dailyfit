"""v9：日记录上的旧字段 → `plan`（P9 spec §5）。"""

from copy import deepcopy
from datetime import date

from app.legacy_schedule import build_forward_schedule as legacy_build
from app.schedule import build_schedule
from tests.test_schedule import base_store


def test_the_frozen_engine_matches_todays_engine_on_a_plain_store():
    store = base_store()
    assert legacy_build(deepcopy(store)) == build_schedule(deepcopy(store))


from app.legacy_schedule import settle_past as legacy_settle_past
from app.migrations import STORE_VERSION, has_legacy_day_fields, migrate_days_to_plan, run_migrations
from app.plan import LEGACY_DAY_KEYS

START = date(2026, 7, 24)           # base_store 的开练日：「今天」取它，迁移什么都不用先固定


def _day(ds, **kw):
    return {"date": ds, "extras": [], "completed": False, "completedAt": None, "note": "", **kw}


def _same_calendar(store, today=START):
    """迁移前（旧规则固定过去 + 旧引擎，P9 之前 `load_store` 之后看到的）和迁移后（新引擎）
    逐日相同，旧字段一个不剩。"""
    old = deepcopy(store)
    legacy_settle_past(old, today=today)
    before = legacy_build(old)
    migrated = deepcopy(store)
    stats = migrate_days_to_plan(migrated, today=today)
    after = build_schedule(migrated)
    sig = lambda rows: [(r["date"], r["kind"], [m["video"]["id"] for m in r["mains"]],
                         r.get("restReason"), r["turns"], r["completed"]) for r in rows]
    assert sig(after) == sig(before)
    assert not has_legacy_day_fields(migrated)
    for rec in migrated["days"].values():
        assert not set(rec) & set(LEGACY_DAY_KEYS), rec
    return migrated, stats


def test_a_rest_day_becomes_a_manual_rest_plan():
    store = base_store()
    store["days"]["2026-07-25"] = _day("2026-07-25", status="rest", restReason="外出",
                                       mainOverrideVideoId=None)
    migrated, stats = _same_calendar(store)
    assert migrated["days"]["2026-07-25"]["plan"] == {
        "kind": "rest", "slots": [], "turns": 0, "restReason": "外出", "manual": True}
    assert stats == {"recorded": 0, "pinned": 1, "widened": 0}


def test_an_override_becomes_a_manual_custom_plan():
    store = base_store()
    store["days"]["2026-07-25"] = _day("2026-07-25", status="planned", mainOverrideVideoId="yt:x1")
    migrated, _ = _same_calendar(store)
    assert migrated["days"]["2026-07-25"]["plan"] == {
        "kind": "custom", "turns": 0, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:x1"}]}


def test_a_swapped_pair_keeps_its_turns_on_the_dates():
    store = base_store()
    store["days"]["2026-07-24"] = _day("2026-07-24", status="rest", restReason="休息",
                                       mainOverrideVideoId=None, takesTurn=True)
    store["days"]["2026-07-27"] = _day("2026-07-27", status="planned", mainOverrideVideoId="yt:b1")
    migrated, _ = _same_calendar(store)
    assert migrated["days"]["2026-07-24"]["plan"]["turns"] == 1
    assert migrated["days"]["2026-07-27"]["plan"]["turns"] == 0


def test_a_merged_day_becomes_a_manual_two_slot_plan():
    store = base_store()
    store["days"]["2026-07-24"] = _day("2026-07-24", courseCount=2)
    migrated, _ = _same_calendar(store)
    plan = migrated["days"]["2026-07-24"]["plan"]
    assert [s["videoId"] for s in plan["slots"]] == ["yt:b1", "yt:a1"] and plan["turns"] == 2


def test_settled_records_become_recorded_plans():
    store = base_store()
    store["days"]["2026-07-24"] = _day("2026-07-24", completed=True, status="completed",
                                       settled={"kind": "workout", "turns": 1,
                                                "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"}]})
    store["days"]["2026-07-25"] = _day("2026-07-25", status="planned", mainOverrideVideoId="yt:x1",
                                       settled={"kind": "custom", "slots": [], "turns": 0})
    store["days"]["2026-07-26"] = _day("2026-07-26", status="rest", restReason="病了",
                                       settled={"kind": "rest", "slots": [], "turns": 0})
    migrated, stats = _same_calendar(store, today=date(2026, 7, 27))
    days = migrated["days"]
    assert days["2026-07-24"]["plan"] == {"kind": "workout", "turns": 1, "settled": True,
                                          "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"}]}
    assert days["2026-07-25"]["plan"]["slots"] == [{"playlistId": None, "videoId": "yt:x1"}]
    assert days["2026-07-26"]["plan"]["restReason"] == "病了"
    assert stats == {"recorded": 3, "pinned": 0, "widened": 0}


def test_the_past_is_settled_by_the_old_rules_before_migrating():
    """spec §5.2 第 0 条：P9 之前每次读取都先固定过去，迁移也先这么做。今天是 27 号、24–26 号
    没打卡也没固定：迁移按旧规则把它们写定（和旧代码读出来时一样，没打卡的课在后面排回来），
    再迁 28 号的休息；迁完之后新的 `settle_past` 什么都不用补。"""
    from app.settle import settle_past

    store = base_store()
    store["days"]["2026-07-28"] = _day("2026-07-28", status="rest", restReason="外出")
    migrated, stats = _same_calendar(store, today=date(2026, 7, 27))
    assert [migrated["days"][f"2026-07-2{n}"]["plan"]["settled"] for n in (4, 5, 6)] == [True] * 3
    assert stats == {"recorded": 3, "pinned": 1, "widened": 0}
    assert settle_past(migrated, today=date(2026, 7, 27)) == []


def test_a_pre_p6_slot_keeps_its_track_name():
    store = base_store()
    store["days"]["2026-07-24"] = _day("2026-07-24", completed=True, settled={
        "kind": "workout", "slots": [{"trackId": "t1", "trackName": "老轨道", "videoId": "yt:b1", "index": 0}]})
    migrated, _ = _same_calendar(store)
    assert migrated["days"]["2026-07-24"]["plan"]["slots"][0]["trackName"] == "老轨道"
    assert migrated["days"]["2026-07-24"]["plan"]["turns"] == 1


def test_a_record_left_with_only_its_date_is_dropped():
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "status": "planned", "restReason": "",
                                   "mainOverrideVideoId": None}
    migrated, _ = _same_calendar(store)
    assert "2026-07-25" not in migrated["days"]


def test_a_pin_beyond_the_default_horizon_survives():
    store = base_store()
    store["days"]["2026-12-31"] = _day("2026-12-31", status="rest", restReason="跨年")
    migrated, _ = _same_calendar(store)
    assert migrated["days"]["2026-12-31"]["plan"]["kind"] == "rest"


def _sig(rows):
    return [(r["date"], r["kind"], [m["video"]["id"] for m in r["mains"]],
             r.get("restReason"), r["turns"], r["completed"]) for r in rows]


def test_a_pin_far_ahead_does_not_change_the_days_the_user_sees():
    """§5.1 比的是用户看到的日历：旧引擎默认窗口（从第一个没写定的日子起 120 天）。130 天后
    的改主课视频在旧代码里看不见、也不占位，迁移不许把它算进来——不然 25 号的并课按一个
    更宽的日历钉下来，成了 a1、a2 而不是 b1、a1。窗口外钉死的日子一对一翻译。"""
    store = base_store()
    store["days"]["2026-07-25"] = _day("2026-07-25", courseCount=2)
    store["days"]["2026-12-01"] = _day("2026-12-01", status="planned", mainOverrideVideoId="yt:a1")
    migrated, _ = _same_calendar(store)
    assert migrated["days"]["2026-12-01"]["plan"] == {
        "kind": "custom", "turns": 0, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:a1"}]}


def test_a_far_extra_of_a_long_time_user_does_not_change_the_days_the_user_sees():
    """开练 200 天的老用户：窗口从今天起算，不从开练日起算。今天 + 150 的加练不在窗口里。"""
    store = base_store()
    today = date(2027, 2, 9)                          # START + 200
    store["days"]["2027-02-10"] = _day("2027-02-10", courseCount=2)
    store["days"]["2027-07-09"] = _day("2027-07-09", extras=[
        {"id": "yt:a1", "videoId": "yt:a1", "title": "A1"}])
    migrated, _ = _same_calendar(store, today=today)
    assert [e["id"] for e in migrated["days"]["2027-07-09"]["extras"]] == ["yt:a1"]


def test_pins_the_old_calendar_never_reaches_are_translated_one_to_one():
    """迁移那一刻没有跟练中的片单，旧日历第一天就收工，休息和改主课视频都没出现在日历上；
    比开练日还早的休息也一样。它们照样一对一翻译成手动行，不许丢——之后重新跟练，日历和
    旧代码看到的一样。"""
    store = base_store()
    for p in store["library"]["playlists"].values():
        p["following"] = False
    store["days"]["2026-07-20"] = _day("2026-07-20", status="rest", restReason="开练前")
    store["days"]["2026-07-29"] = _day("2026-07-29", status="rest", restReason="出差", takesTurn=True)
    store["days"]["2026-08-01"] = _day("2026-08-01", status="planned", mainOverrideVideoId="yt:x1")
    migrated, stats = _same_calendar(store)
    days = migrated["days"]
    assert days["2026-07-20"]["plan"] == {
        "kind": "rest", "slots": [], "turns": 0, "restReason": "开练前", "manual": True}
    assert days["2026-07-29"]["plan"] == {
        "kind": "rest", "slots": [], "turns": 1, "restReason": "出差", "manual": True}
    assert days["2026-08-01"]["plan"] == {
        "kind": "custom", "turns": 0, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:x1"}]}
    assert stats["pinned"] == 3
    old = deepcopy(store)
    for s in (old, migrated):
        for p in s["library"]["playlists"].values():
            p["following"] = True
    legacy_settle_past(old, today=START)
    assert _sig(build_schedule(migrated)) == _sig(legacy_build(old))


def test_an_override_whose_video_is_not_in_the_library_keeps_its_video():
    """改主课视频的视频不在片库里：日历上那一行没有主课，但 `plan` 里不许丢掉这个视频。"""
    store = base_store()
    store["days"]["2026-07-25"] = _day("2026-07-25", status="planned", mainOverrideVideoId="yt:gone")
    migrated, _ = _same_calendar(store)
    assert migrated["days"]["2026-07-25"]["plan"]["slots"] == [
        {"playlistId": None, "videoId": "yt:gone"}]


def test_when_the_new_rules_would_change_a_day_the_migration_widens_the_pins():
    """spec §5.3：新旧引擎规则不完全一样，迁移必须自己把差出来的那一段也钉住。

    sequential，排列 [B, A]，27 号改主课成 a2。旧引擎进入推算就把 a2 记成练过，A 在它眼里
    「这一遍开了头」，24 号起先练 A：24 a1，25 b1，26 b2，27 a2。新引擎「开没开头」只认走过的
    日子（P9 裁定 D1），只钉 27 号的话 24 号会排 b1。所以迁移把 24 号也钉成 a1（`widened`
    正好 1），日历一格不变。"""
    store = base_store()
    store["settings"]["scheduleMode"] = "sequential"
    store["days"]["2026-07-27"] = _day("2026-07-27", status="planned", mainOverrideVideoId="yt:a2")
    migrated, stats = _same_calendar(store)
    assert stats == {"recorded": 0, "pinned": 1, "widened": 1}
    assert migrated["days"]["2026-07-24"]["plan"] == {
        "kind": "workout", "turns": 1, "manual": True,
        "slots": [{"playlistId": "yt:PLA", "videoId": "yt:a1"}]}


def test_a_day_with_a_turn_taking_extra_is_pinned_and_the_flag_is_dropped():
    """P9 裁定 D4。旧的「放在前一天训练」把 26 号的队列课 a1 挪成 25 号（改主课成 x1）的加练，
    加练上带 `takesTurn`、25 号因此占 1 位。迁移：25 号钉成手动行，`turns` 取旧引擎那一行的 1
    （已经含挪进来的那一位），加练上的 `takesTurn` 摘掉——P9 里它就是一条普通的未来加练
    （P9 裁定 D3）。"""
    store = base_store()
    store["days"]["2026-07-25"] = _day(
        "2026-07-25", status="planned", restReason="", mainOverrideVideoId="yt:x1",
        extras=[{"videoId": "yt:a1", "id": "yt:a1", "title": "A1", "durationSec": 800,
                 "dayLabel": 1, "takesTurn": True}])
    migrated, stats = _same_calendar(store)
    day = migrated["days"]["2026-07-25"]
    assert day["plan"] == {"kind": "custom", "turns": 1, "manual": True,
                           "slots": [{"playlistId": None, "videoId": "yt:x1"}]}
    assert day["extras"] == [{"videoId": "yt:a1", "id": "yt:a1", "title": "A1",
                              "durationSec": 800, "dayLabel": 1}]
    assert stats == {"recorded": 0, "pinned": 1, "widened": 0}


def test_a_settled_day_keeps_its_turns_and_loses_the_extras_flag():
    """已固定的日子上的 `takesTurn` 加练：那一位早就记在 `settled.turns` 里了，照抄、摘标记。"""
    store = base_store()
    store["days"]["2026-07-24"] = _day(
        "2026-07-24", completed=True,
        settled={"kind": "workout", "turns": 2,
                 "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"}]},
        extras=[{"videoId": "yt:a1", "id": "yt:a1", "title": "A1", "takesTurn": True}])
    migrated, stats = _same_calendar(store)
    day = migrated["days"]["2026-07-24"]
    assert day["plan"]["turns"] == 2 and day["plan"]["settled"] is True
    assert "takesTurn" not in day["extras"][0]
    assert stats == {"recorded": 1, "pinned": 0, "widened": 0}


def test_has_legacy_day_fields_and_the_version():
    store = base_store()
    assert not has_legacy_day_fields(store)
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "restReason": ""}
    assert has_legacy_day_fields(store)
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "extras": [
        {"videoId": "yt:a1", "takesTurn": True}]}
    assert has_legacy_day_fields(store)
    assert STORE_VERSION == 9


def test_a_v9_store_with_a_stray_legacy_day_keeps_its_plans():
    """已经是 v9 的 store 又带上了一条旧字段的日记录（回滚过、或者别的进程照旧形状写了）：
    已有的 `plan` 一个字不动；那一条能一对一翻译的照译（休息、改主课视频），剩下的旧字段摘掉。
    **不和旧引擎比**：旧引擎读不懂 `plan`，它算出来的「迁移前」不是用户看到的。"""
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "completed": True, "plan": {
        "kind": "workout", "turns": 1, "settled": True,
        "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"}]}}
    store["days"]["2026-07-26"] = _day("2026-07-26", status="rest", restReason="腰疼",
                                       mainOverrideVideoId="yt:a2", takesTurn=True, courseCount=3)
    kept = deepcopy(store["days"]["2026-07-24"])
    stats = migrate_days_to_plan(store, today=START)
    assert store["days"]["2026-07-24"] == kept
    assert store["days"]["2026-07-26"]["plan"] == {
        "kind": "rest", "slots": [], "turns": 1, "restReason": "腰疼", "manual": True}
    assert not has_legacy_day_fields(store)
    assert stats == {"recorded": 0, "pinned": 1, "widened": 0}


def test_run_migrations_reruns_v9_on_a_store_that_claims_v9_but_has_legacy_keys():
    store = base_store()
    store["version"] = 9
    store["days"]["2026-07-25"] = _day("2026-07-25", status="rest", restReason="外出")
    stats = run_migrations(store)
    assert stats is not None and "daysToPlan" in stats
    assert store["days"]["2026-07-25"]["plan"]["kind"] == "rest"


def test_migrating_twice_changes_nothing():
    store = base_store()
    store["days"]["2026-07-25"] = _day("2026-07-25", status="rest", restReason="外出")
    once, _ = _same_calendar(store)
    twice = deepcopy(once)
    migrate_days_to_plan(twice, today=START)
    assert twice == once


def test_the_frozen_schedule_is_only_imported_by_migrations():
    """`app/legacy_schedule.py` 读的是 v9 之前的旧字段：业务代码 import 它，就是留了一条
    读旧字段的暗门（和 `tests/test_follow_playlists.py` 守 `legacy_tracks` 同一个道理）。"""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    offenders = []
    for path in sorted((root / "app").rglob("*.py")):
        if path.name in ("migrations.py", "legacy_schedule.py", "legacy_tracks.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("legacy_schedule"):
                offenders.append(str(path.relative_to(root)))
            if isinstance(node, ast.Import) and any(a.name.endswith("legacy_schedule")
                                                    for a in node.names):
                offenders.append(str(path.relative_to(root)))
    assert offenders == [], offenders
