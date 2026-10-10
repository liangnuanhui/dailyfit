"""P9-A：日历从 `plan` 读（spec §2）。"""

from app.models import ensure_day
from app.plan import (
    LEGACY_DAY_KEYS,
    is_manual,
    is_recorded,
    plan_from_row,
    plan_of,
    plan_slots,
    plan_turns,
)


def test_plan_of_ignores_a_missing_or_malformed_plan():
    assert plan_of(None) is None
    assert plan_of({"date": "2026-10-08"}) is None
    assert plan_of({"plan": "workout"}) is None


def test_recorded_and_manual_are_exclusive():
    recorded = {"plan": {"kind": "workout", "slots": [], "turns": 1, "settled": True, "manual": True}}
    manual = {"plan": {"kind": "workout", "slots": [], "turns": 1, "manual": True}}
    auto = {"date": "2026-10-08"}
    assert is_recorded(recorded) and not is_manual(recorded)
    assert is_manual(manual) and not is_recorded(manual)
    assert not is_manual(auto) and not is_recorded(auto)


def test_turns_fall_back_to_the_number_of_slots():
    plan = {"kind": "workout", "slots": [{"playlistId": "p", "videoId": "v"}, "junk"]}
    assert plan_slots(plan) == [{"playlistId": "p", "videoId": "v"}]
    assert plan_turns(plan) == 1
    assert plan_turns({**plan, "turns": 0}) == 0


def test_plan_from_row_keeps_kind_slots_turns_and_rest_reason():
    workout = {"kind": "workout", "turns": 2, "mains": [
        {"playlistId": "yt:PLA", "video": {"id": "yt:a1"}},
        {"playlistId": "yt:PLB", "video": {"id": "yt:b1"}},
    ]}
    assert plan_from_row(workout) == {"kind": "workout", "turns": 2, "slots": [
        {"playlistId": "yt:PLA", "videoId": "yt:a1"},
        {"playlistId": "yt:PLB", "videoId": "yt:b1"},
    ]}
    rest = {"kind": "rest", "turns": 0, "mains": [], "restReason": "外出"}
    assert plan_from_row(rest) == {"kind": "rest", "slots": [], "turns": 0, "restReason": "外出"}
    assert plan_from_row(None) == {"kind": "empty", "slots": [], "turns": 0}


def test_ensure_day_creates_no_legacy_key():
    store = {"days": {}}
    day = ensure_day(store, "2026-10-08")
    assert not set(day) & set(LEGACY_DAY_KEYS)
    assert day == {"date": "2026-10-08", "extras": [], "completed": False,
                   "completedAt": None, "note": ""}

from app.schedule import SettledHistoryError, build_schedule, find_day
from tests.playlist_store import d, ids, two_playlists
from tests.test_schedule import base_store

# base_store：A / B 两个跟练中的片单各两节，排列 [B, A]，开练日 2026-07-24。
# 不带 plan 时：24 b1，25 a1，26 b2，27 a2，28 b1，29 a1 ……


def _ids(rows, n=6):
    return [(r["date"][-2:], r["kind"], [m["video"]["id"] for m in r["mains"]]) for r in rows[:n]]


def test_a_store_without_plans_rotates_exactly_as_before():
    rows = build_schedule(base_store())
    assert [r["main"]["id"] for r in rows[:6]] == ["yt:b1", "yt:a1", "yt:b2", "yt:a2", "yt:b1", "yt:a1"]
    assert all(r["status"] == "planned" and r["turns"] == 1 for r in rows[:6])


def test_a_manual_row_is_shown_as_written_and_consumed_on_its_date():
    """25 号手动排了 a2：照表出，走到 25 号 a2 才算练过（spec §2.2 第 1 条），所以 27 号的 A 排 a1。"""
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "plan": {
        "kind": "workout", "turns": 1, "manual": True,
        "slots": [{"playlistId": "yt:PLA", "videoId": "yt:a2"}]}}
    rows = build_schedule(store)
    assert _ids(rows, 4) == [("24", "workout", ["yt:b1"]), ("25", "workout", ["yt:a2"]),
                             ("26", "workout", ["yt:b2"]), ("27", "workout", ["yt:a1"])]


def test_a_manual_rest_takes_no_turn_and_the_rest_moves_on_a_day():
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "plan": {
        "kind": "rest", "slots": [], "turns": 0, "restReason": "外出", "manual": True}}
    rows = build_schedule(store)
    assert rows[1]["kind"] == "rest" and rows[1]["restReason"] == "外出"
    assert rows[1]["status"] == "rest" and rows[1]["turns"] == 0
    assert rows[2]["main"]["id"] == "yt:a1" and rows[2]["playlistId"] == "yt:PLA"


def test_turns_stay_with_the_date():
    """spec §2.3 的例子：训练日和休息日交换，中间、之后的日子一格不动。

    交换前 27 号休息（不占位）：24 b1，25 a1，26 b2，27 休息，28 a2，29 b1。
    24 ↔ 27 交换之后（spec §3.1：24–27 整段冻结成手动行，只换两端）：24 号是占 1 位的
    休息，27 号是占 0 位的 b1。25、26 号照旧，28 号往前数还是 3 个位置 → 轮到 A。
    """
    store = base_store()
    frozen = {
        "2026-07-24": {"kind": "rest", "slots": [], "turns": 1, "restReason": "休息"},
        "2026-07-25": {"kind": "workout", "turns": 1,
                       "slots": [{"playlistId": "yt:PLA", "videoId": "yt:a1"}]},
        "2026-07-26": {"kind": "workout", "turns": 1,
                       "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b2"}]},
        "2026-07-27": {"kind": "workout", "turns": 0,
                       "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"}]},
    }
    for ds, plan in frozen.items():
        store["days"][ds] = {"date": ds, "plan": {**plan, "manual": True}}
    rows = build_schedule(store)
    assert _ids(rows, 6) == [("24", "rest", []), ("25", "workout", ["yt:a1"]),
                             ("26", "workout", ["yt:b2"]), ("27", "workout", ["yt:b1"]),
                             ("28", "workout", ["yt:a2"]), ("29", "workout", ["yt:b1"])]


def test_a_chosen_video_on_a_later_day_is_not_scheduled_before_it():
    """spec §2.2 第 3 条：27 号手动排了 a1（自选视频，`playlistId` 为空）。a1 这一遍还没练，
    又在后面占着一次，25 号的 A 让开它排 a2；走到 27 号 a1 才算练过，29 号 A 进下一遍。"""
    store = base_store()
    store["days"]["2026-07-27"] = {"date": "2026-07-27", "plan": {
        "kind": "custom", "turns": 1, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:a1"}]}}
    rows = build_schedule(store)
    assert _ids(rows, 6) == [("24", "workout", ["yt:b1"]), ("25", "workout", ["yt:a2"]),
                             ("26", "workout", ["yt:b2"]), ("27", "custom", ["yt:a1"]),
                             ("28", "workout", ["yt:b1"]), ("29", "workout", ["yt:a1"])]


def test_a_playlist_slot_on_a_later_day_does_not_hold_its_course():
    """spec §2.2 第 3 条的另一半：从片单排出来的那几格（交换冻结的、并课的、迁移钉住的）
    **不占**——它们就是生成器当初排在那一天的。这里 27 号手动行里是 A 的 a1：25 号照排 a1，
    27 号照表也是 a1（这种形状只会在手动行原地不动、别的日子绕着它挪过之后出现，spec §6
    第 2 条）。要是它也占，交换一段跨遍的日子就会改到这一段之前的日子（P9 裁定 D1 的精确化，
    见 `test_swapping_across_a_round_leaves_the_days_before_alone`）。"""
    store = base_store()
    store["days"]["2026-07-27"] = {"date": "2026-07-27", "plan": {
        "kind": "workout", "turns": 1, "manual": True,
        "slots": [{"playlistId": "yt:PLA", "videoId": "yt:a1"}]}}
    rows = build_schedule(store)
    assert [r["main"]["id"] for r in rows[:6]] == ["yt:b1", "yt:a1", "yt:b2", "yt:a1",
                                                  "yt:b1", "yt:a2"]


def test_a_future_extra_is_one_appearance_of_its_course():
    """P9 裁定 D3（取代 P6 §4.2 修订 3）：没写定的日子上的加练，走到那天算练过一次，在那
    之前的自动行不抢先排它。A 有四节，6 天后加练 a2：2 天后的 A 让开 a2 排 a3，6 天后那天
    A 这一遍已经没有空着的课了，进下一遍排 a1；8 天后 a2——A 的课串正好少了第一次出现的 a2。"""
    store = two_playlists(start=0, a=4, b=4)
    assert ids(store, 0, 10) == ["yt:a1", "yt:b1", "yt:a2", "yt:b2", "yt:a3",
                                 "yt:b3", "yt:a4", "yt:b4", "yt:a1", "yt:b1"]
    store["days"][d(6)] = {"date": d(6), "extras": [
        {"videoId": "yt:a2", "id": "yt:a2", "title": "A2"}]}
    assert ids(store, 0, 10) == ["yt:a1", "yt:b1", "yt:a3", "yt:b2", "yt:a4",
                                 "yt:b3", "yt:a1", "yt:b4", "yt:a2", "yt:b1"]


def test_sequential_mode_starts_a_playlist_only_on_days_already_walked():
    """sequential：「这一遍开没开头」只认走过的日子（spec §2.2）。5 天后加练 b2，B 并没有
    因此「开了头」，今天照旧从 A 练起；B 这一遍到 5 天后只剩被占住的 b2，就让出来给 A 的
    下一遍——队列流正好少了第一次出现的 b2。"""
    store = two_playlists(start=0, a=3, b=3)
    store["settings"]["scheduleMode"] = "sequential"
    assert ids(store, 0, 12) == ["yt:a1", "yt:a2", "yt:a3", "yt:b1", "yt:b2", "yt:b3",
                                 "yt:a1", "yt:a2", "yt:a3", "yt:b1", "yt:b2", "yt:b3"]
    store["days"][d(5)] = {"date": d(5), "extras": [
        {"videoId": "yt:b2", "id": "yt:b2", "title": "B2"}]}
    assert ids(store, 0, 12) == ["yt:a1", "yt:a2", "yt:a3", "yt:b1", "yt:b3", "yt:a1",
                                 "yt:a2", "yt:a3", "yt:b1", "yt:b2", "yt:b3", "yt:a1"]


def test_a_recorded_day_is_read_back_and_counts_when_completed():
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "completed": True, "plan": {
        "kind": "workout", "turns": 1, "settled": True,
        "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b2"}]}}
    rows = build_schedule(store)
    assert rows[0]["settled"] is True and rows[0]["main"]["id"] == "yt:b2"
    assert rows[0]["status"] == "completed"
    # b2 练过了，B 这一遍下一节是 b1；A 照常 a1。
    assert [r["main"]["id"] for r in rows[1:3]] == ["yt:a1", "yt:b1"]


def test_a_missed_manual_day_in_the_past_gives_its_course_back():
    """过去的手动行没打卡：它的课**不算练过**，会再排回来（Review Focus 第 3 条）。"""
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "plan": {
        "kind": "workout", "turns": 1, "settled": True, "manual": True,
        "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b2"}]}}
    rows = build_schedule(store)
    assert [r["main"]["id"] for r in rows[1:3]] == ["yt:a1", "yt:b1"]
    assert rows[3]["main"]["id"] == "yt:a2"
    assert rows[4]["main"]["id"] == "yt:b2"        # 没打卡，b2 回来了


def test_a_custom_plan_renders_as_a_custom_row():
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "plan": {
        "kind": "custom", "turns": 0, "manual": True,
        "slots": [{"playlistId": None, "videoId": "yt:x1"}]}}
    row = find_day(build_schedule(store), "2026-07-25")
    assert row["kind"] == "custom" and row["overridden"] is True
    assert row["main"]["id"] == "yt:x1" and row["playlistId"] is None and row["turns"] == 0


def test_a_merged_manual_day_shows_both_courses():
    store = base_store()
    store["days"]["2026-07-24"] = {"date": "2026-07-24", "plan": {
        "kind": "workout", "turns": 2, "manual": True,
        "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b1"},
                  {"playlistId": "yt:PLA", "videoId": "yt:a1"}]}}
    rows = build_schedule(store)
    assert [m["video"]["id"] for m in rows[0]["mains"]] == ["yt:b1", "yt:a1"]
    assert rows[1]["main"]["id"] == "yt:b2"


def test_a_recorded_day_after_an_unrecorded_one_is_a_bug():
    store = base_store()
    store["days"]["2026-07-26"] = {"date": "2026-07-26", "plan": {
        "kind": "workout", "turns": 1, "settled": True,
        "slots": [{"playlistId": "yt:PLB", "videoId": "yt:b2"}]}}
    try:
        build_schedule(store)
    except SettledHistoryError as e:
        assert "连续" in str(e)
    else:
        raise AssertionError("expected SettledHistoryError")


def test_legacy_day_keys_are_ignored_by_the_new_engine():
    """引擎**不读**旧字段：v9 迁移之后它们就不存在了，读它们等于留一条暗门。"""
    store = base_store()
    store["days"]["2026-07-25"] = {"date": "2026-07-25", "status": "rest",
                                   "courseCount": 3, "mainOverrideVideoId": "yt:x1"}
    rows = build_schedule(store)
    assert rows[1]["kind"] == "workout" and rows[1]["main"]["id"] == "yt:a1"

