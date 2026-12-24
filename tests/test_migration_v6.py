"""v5 → v6：补录的历史（`tracks[*].history`）并进普通的日记录。

用户原话（P5-A 上线之后）：

    目前这个网站只有我一个人在用，数据也只是我一个人的，我之前的数据比较混乱，
    7月17-7月24的确是直接补进去当完成了的，但是把7月17日开始的所有日期看作和平常
    一样的训练日即可，不需要存两个逻辑、分类！！！！

两套逻辑的代价是用户点开 7/15 看到的：休息·顺延、并课、取消完成都能点、服务端都回
200、库里也写进了一条 7/15 的日记录——页面却一个字不变。开练日之前的日子由
`build_history_rows` 从 `history` 渲染，**根本不读日记录**。

迁移之后，那些日子就是普通的日子：

* 开练日之前的每条历史 → 一个「自定义主课·不占课表」的已完成日子，已固定
  （形状与 P5-A 固定下来的 custom 日子相同）。**不能**写成占课表的训练日：B 片单的
  Level Up Day 1–7 根本不在 B 的课表里，已固定区里每条轨道消耗的格子必须从 0 连续
  （P5 §5.2）。
* 开练日挪到最早那条历史；新旧开练日之间没有历史的日子写成**已固定的空日子**，
  否则引擎会从新开练日起给它们排课，把之后所有课往前挪。
* 开练日之后的历史（那几天已经有日记录）：以日记录为准，只在备注为空时补上历史备注。
  对不上的**不覆盖**，原样挪到 `historyConflicts`，记进统计。
* 新旧开练日之间已经存在的日记录（那个 bug 写进去的）：从来没生效过。计划类字段丢弃，
  完成状态和视频以历史为准，非空的备注和加练留下。比新开练日还早的一个字节不碰。

P6 删了轨道：「日历不动」按 v6 当时的规则读（冻结的旧引擎 `app/legacy_tracks.py`），
迁移只走到 v6。HTTP 那几条走真正的 `load_store`，会一路迁到 v7。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta

from app import models
from app.legacy_tracks import build_forward_schedule as build_schedule
from app.migrations import migrate_history_into_days, run_migrations
from app.schedule import playlist_progress
from app.settle import settle_past
from app.legacy_schedule import settled_of
from tests.boot import Boot
from tests.legacy_days import as_v9

TODAY = date.today()
S = -30                                   # 开练日 = 30 天前


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def _videos(store: dict, ids: list[str], source: str = "") -> None:
    for vid in ids:
        store["library"]["videos"][vid] = {
            "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
            "title": vid.upper(), "url": f"https://youtu.be/{vid}",
            "durationSec": 600, "keywords": [], "dayLabel": None, "sourceName": source,
        }


def _round(n: int, queue: list[str], done: bool = False) -> dict:
    return {"n": n, "queue": list(queue), "cursor": 0, "done": done, "finishedAt": None}


def _custom(ds: str, vid: str, **kw) -> dict:
    return {"date": ds, "status": "completed", "restReason": "", "shiftSchedule": True,
            "mainOverrideVideoId": vid, "consumeTrack": False, "extras": [],
            "completed": True, "completedAt": f"{ds}T20:00:00", "note": "", **kw}


def legacy_shaped() -> dict:
    """真实库的形状（v5，还没迁移）：

    * B 的历史 = 开练日前 10..4 天，7 节**不在 B 课表里**的课（Level Up Day 1–7）；
    * A 的历史 = 开练日前 3、2 天，两节**在 A 课表里**的课（A 第 1 遍的最后两格）；
    * 开练日前 1 天两边都没有记录（真实库的 7/23）；
    * A 在开练日之后还有三条历史，那几天已经有 custom 日记录（真实库的 7/27/28/30）：
      两条对得上（一条日记录备注为空、一条已有备注），一条对不上（视频不同）。
    """
    store = models.empty_store()
    store["version"] = 5
    store["settings"]["startDate"] = _d(S)
    store["settings"]["trackOrder"] = ["B", "A"]
    a1 = [f"yt:a{i}" for i in range(1, 21)]
    b1 = [f"yt:b{i}" for i in range(1, 41)]
    lu = [f"yt:lu{i}" for i in range(1, 8)]
    store["tracks"] = {
        "A": {"id": "A", "name": "FORGE", "playlistId": None, "archived": False,
              "rounds": [_round(1, a1)],
              "history": [
                  {"date": _d(S - 3), "videoId": "yt:a19", "completed": True},
                  {"date": _d(S - 2), "videoId": "yt:a20", "completed": True},
                  {"date": _d(S + 3), "videoId": "yt:a18", "completed": True,
                   "completedAt": f"{_d(S + 3)}T20:00:00", "note": "已完成 Day3"},
                  {"date": _d(S + 4), "videoId": "yt:a17", "completed": True,
                   "note": "历史里的备注"},
                  {"date": _d(S + 6), "videoId": "yt:a16", "completed": True,
                   "note": "对不上的那条"},
              ]},
        "B": {"id": "B", "name": "HIIT", "playlistId": None, "archived": False,
              "rounds": [_round(1, b1)],
              "history": [{"date": _d(S - 10 + i), "videoId": vid, "completed": True}
                          for i, vid in enumerate(lu)]},
    }
    _videos(store, a1 + b1)
    _videos(store, lu, source="NEW LEVEL UP 2.0 CHALLENGE")
    days = store["days"]
    days[_d(S + 1)] = {"date": _d(S + 1), "status": "rest", "restReason": "休息",
                       "shiftSchedule": True}
    days[_d(S + 3)] = _custom(_d(S + 3), "yt:a18")
    days[_d(S + 4)] = _custom(_d(S + 4), "yt:a17", note="日记录上的备注")
    days[_d(S + 6)] = _custom(_d(S + 6), "yt:a15")
    days[_d(S + 8)] = {"date": _d(S + 8), "status": "completed", "completed": True}
    return store


def _migrated(store: dict | None = None) -> tuple[dict, dict]:
    store = deepcopy(store or legacy_shaped())
    stats = migrate_history_into_days(store)
    return store, stats


def _rows(store: dict) -> dict[str, dict]:
    return {r["date"]: r for r in build_schedule(store)}


def _row_view(r: dict) -> tuple:
    """一行在页面上的全部样子，除了备注（开练日之后那几天会多出备注，是本期的本意）。"""
    r = {k: v for k, v in r.items() if k != "note"}
    return tuple(sorted((k, repr(v)) for k, v in r.items()))


# ---------------------------------------------------------------------------
# 一、开练日之前：补录的日子变成普通的日子
# ---------------------------------------------------------------------------


def test_a_history_day_before_the_start_becomes_an_ordinary_settled_custom_day():
    store, _ = _migrated()
    rec = store["days"][_d(S - 10)]
    assert rec["mainOverrideVideoId"] == "yt:lu1"
    assert rec["consumeTrack"] is False, "补录的课不是从课表里取的，不许占课表"
    assert rec["completed"] is True and rec["status"] == "completed"
    assert settled_of(rec) == {"kind": "custom", "slots": [], "restored": False}

    row = _rows(store)[_d(S - 10)]
    assert row["kind"] == "custom" and row["completed"] is True
    assert row["main"]["id"] == "yt:lu1"
    assert row["settled"] is True
    assert "fromHistory" not in row


def test_completed_at_is_copied_not_invented():
    """历史条目没写时间就是没有时间。老的历史行显示的 `T12:00:00` 是渲染时编出来的。"""
    store, _ = _migrated()
    assert store["days"][_d(S - 10)]["completedAt"] is None
    assert store["days"][_d(S - 10)]["note"] == ""


def test_the_start_moves_to_the_earliest_history_and_the_gap_is_an_empty_settled_day():
    store, stats = _migrated()
    assert store["settings"]["startDate"] == _d(S - 10)
    gap = store["days"][_d(S - 1)]
    assert gap == {"date": _d(S - 1),
                   "settled": {"kind": "empty", "slots": [], "restored": False}}
    assert _d(S - 1) not in _rows(store), "空日子不出行，和 P5-A 固定下来的空日子一样"
    assert stats["startDate"] == {"from": _d(S), "to": _d(S - 10)}
    assert stats["historyToDays"] == 9
    assert stats["emptyDays"] == 1


def test_every_day_from_the_old_start_on_renders_the_same_except_the_filled_notes():
    """挪开练日不许把任何一节课挪动：新旧开练日之间全是已固定、不占课表的日子，
    所以模拟走到旧开练日时，游标和轮转序号都还是 0。未来一行不变。"""
    before = legacy_shaped()
    after, _ = _migrated(before)
    old = {d: r for d, r in _rows(before).items() if d >= _d(S)}
    new = {d: r for d, r in _rows(after).items() if d >= _d(S)}
    assert list(old) == list(new)
    assert {d: _row_view(r) for d, r in old.items()} == \
        {d: _row_view(r) for d, r in new.items()}
    # P5-A2 时这里还验了「固定之后也一样」。P6 起 `settle_past` 用的是片单引擎，一份 v6 的
    # store 在 `load_store` 里总是先迁到 v7 才固定，那一截由 `tests/test_migration_v7.py` 验。


def test_the_migrated_days_do_not_consume_a_single_slot():
    store, _ = _migrated()
    for ds in [_d(S - 10 + i) for i in range(10)]:
        assert settled_of(store["days"][ds])["slots"] == []
    first_b = next(r for r in build_schedule(store) if r.get("trackId") == "B")
    first_a = next(r for r in build_schedule(store) if r.get("trackId") == "A")
    assert first_b["main"]["id"] == "yt:b1" and first_a["main"]["id"] == "yt:a1"


# ---------------------------------------------------------------------------
# 二、开练日之后：日记录为准
# ---------------------------------------------------------------------------


def test_after_the_start_the_day_record_wins_and_only_an_empty_note_is_filled():
    store, stats = _migrated()
    assert store["days"][_d(S + 3)]["note"] == "已完成 Day3"
    assert store["days"][_d(S + 4)]["note"] == "日记录上的备注"
    assert stats["notesFilled"] == 1
    assert stats["matched"] == 2
    for ds in (_d(S + 3), _d(S + 4)):
        assert store["days"][ds]["mainOverrideVideoId"] in ("yt:a18", "yt:a17")
        assert "settled" not in store["days"][ds], "迁移不替 load_store 固定开练日之后的日子"


def test_a_history_entry_that_disagrees_with_its_day_is_set_aside_not_applied():
    before = legacy_shaped()
    store, stats = _migrated(before)
    assert store["days"][_d(S + 6)] == before["days"][_d(S + 6)], "对不上的不许覆盖"
    assert [c["date"] for c in stats["conflicts"]] == [_d(S + 6)]
    kept = store["tracks"]["A"]["historyConflicts"]
    assert [(h["date"], h["videoId"], h["note"]) for h in kept] == \
        [(_d(S + 6), "yt:a16", "对不上的那条")]
    assert kept[0]["reason"]


def test_a_history_entry_after_the_start_without_a_day_record_is_a_conflict():
    before = legacy_shaped()
    before["tracks"]["A"]["history"].append(
        {"date": _d(S + 9), "videoId": "yt:a14", "completed": True})
    store, stats = _migrated(before)
    assert _d(S + 9) not in store["days"]
    assert _d(S + 9) in [c["date"] for c in stats["conflicts"]]


# ---------------------------------------------------------------------------
# 三、那个 bug 写进去的日记录
# ---------------------------------------------------------------------------


def test_leftovers_of_the_drawer_bug_lose_their_plan_and_follow_the_history():
    """线上点过 7/15 的「休息·顺延」「并课」「取消完成」：那条日记录从来没被读过。"""
    before = legacy_shaped()
    before["days"][_d(S - 9)] = {
        "date": _d(S - 9), "status": "rest", "restReason": "休息", "shiftSchedule": False,
        "courseCount": 2, "mainOverrideVideoId": "yt:b3", "consumeTrack": True,
        "completed": False, "completedAt": None, "note": "那天膝盖疼",
        "extras": [{"id": "yt:x1", "videoId": "yt:x1", "title": "X1", "durationSec": 300}],
    }
    store, stats = _migrated(before)
    rec = store["days"][_d(S - 9)]
    assert rec["completed"] is True, "完成状态以历史为准"
    assert rec["mainOverrideVideoId"] == "yt:lu2" and rec["consumeTrack"] is False
    assert rec["status"] == "completed" and rec["shiftSchedule"] is True
    assert "courseCount" not in rec and rec["restReason"] == ""
    assert rec["note"] == "那天膝盖疼"
    assert [e["id"] for e in rec["extras"]] == ["yt:x1"]
    assert stats["strayRecords"] == 1

    row = _rows(store)[_d(S - 9)]
    assert (row["kind"], row["completed"], row["coursesConsumed"]) == ("custom", True, 0)
    assert row["note"] == "那天膝盖疼" and len(row["extras"]) == 1


def test_a_stray_record_in_the_gap_keeps_only_its_note_and_extras():
    before = legacy_shaped()
    before["days"][_d(S - 1)] = {
        "date": _d(S - 1), "status": "rest", "courseCount": 3, "completed": True,
        "completedAt": "x", "note": "补一句", "extras": []}
    store, _ = _migrated(before)
    assert store["days"][_d(S - 1)] == {
        "date": _d(S - 1), "note": "补一句",
        "settled": {"kind": "empty", "slots": [], "restored": False}}


def test_a_record_before_the_new_start_is_left_alone():
    """迁移前后都不在日历上的日记录，没有理由改。老界面里开练日之前没有行的格子点不开，
    那个 bug 只可能写在有历史行的日子上。"""
    before = legacy_shaped()
    before["days"][_d(S - 20)] = {"date": _d(S - 20), "status": "rest", "courseCount": 2}
    store, stats = _migrated(before)
    assert store["days"][_d(S - 20)] == before["days"][_d(S - 20)]
    assert stats["strayRecords"] == 0


# ---------------------------------------------------------------------------
# 四、收尾
# ---------------------------------------------------------------------------


def test_history_is_gone_and_running_it_again_changes_nothing():
    store, _ = _migrated()
    assert all("history" not in t for t in store["tracks"].values())
    again = deepcopy(store)
    stats = migrate_history_into_days(again)
    assert again == store
    assert stats["historyToDays"] == 0 and stats["startDate"] is None


def test_run_migrations_takes_a_v5_store_to_v6_once():
    store = legacy_shaped()
    stats = run_migrations(store, stop_at=6)
    assert store["version"] == 6
    assert stats["historyIntoDays"]["historyToDays"] == 9
    assert run_migrations(store, stop_at=6) is None


def test_a_store_without_history_is_left_exactly_as_it_was():
    """包括开练日之前的日记录：没有历史的账号，开练日可能被挪到过已有日记录之后
    （`tests/test_import_script.py` 那份没写开练日的老 store 就是这个形状）。"""
    before = legacy_shaped()
    for t in before["tracks"].values():
        t.pop("history")
    before["days"][_d(S - 5)] = {"date": _d(S - 5), "status": "planned"}
    store, stats = _migrated(before)
    assert store == before
    assert stats["startDate"] is None


def test_the_migrated_past_counts_like_any_other_custom_day():
    """一视同仁：补录的日子和别的自定义主课一样，**算进它那个视频所在的片单**。

    P5-A2 时这里钉的是「补录的日子不算进片单完成数」——那时进度按轨道课表里打了卡的
    格子数，自定义主课从来不算。P5-A3 把进度换成「片单里每一节练过几次」，练过的视频
    不管是从哪条课表排出来的、还是自选的，都算。于是真实库 B 的 Level Up Day 1–7
    （7 月补录、不在任何课表里）又算进了 Level Up 片单——这次算进的是**对的片单**，
    而不是 B 的课表。"""
    before = legacy_shaped()
    lu = [f"yt:lu{i}" for i in range(1, 8)]
    before["library"]["playlists"]["yt:LU"] = {
        "id": "yt:LU", "title": "NEW LEVEL UP", "url": "", "videoIds": lu}
    before["tracks"]["B"]["rounds"][0]["queue"].append("yt:lu1")
    store, _ = _migrated(before)
    as_v9(store, today=TODAY)       # v9 之后 `load_store` 读出来就是这个形状
    card = {c["id"]: c for c in playlist_progress(store)}["yt:LU"]
    assert (card["round"], card["done"], card["total"]) == (2, 0, 7)


# ---------------------------------------------------------------------------
# 五、真的 HTTP：过去的日子一视同仁
# ---------------------------------------------------------------------------


def _seed_legacy() -> None:
    models.save_store(legacy_shaped(), models.owner_user_id())


def test_over_http_a_migrated_day_refuses_planning_like_any_past_day():
    with Boot(seed=_seed_legacy) as app:
        for body in ({"status": "rest", "restReason": "休息"},
                     {"courseCount": 2},
                     {"mainOverrideVideoId": None}):
            status, resp = app.request("PATCH", f"/api/days/{_d(S - 9)}", body)
            assert status == 409, (body, status, resp)
        status, resp = app.request("PATCH", f"/api/days/{_d(S - 1)}", {"status": "rest"})
        assert status == 409, "新旧开练日之间的空日子也是过去"


def test_over_http_a_migrated_day_takes_notes_and_check_ins_and_shows_them():
    with Boot(seed=_seed_legacy) as app:
        status, body = app.request("PATCH", f"/api/days/{_d(S - 9)}", {"note": "补记"})
        assert status == 200, body
        row = next(r for r in body["schedule"] if r["date"] == _d(S - 9))
        assert row["note"] == "补记"

        status, body = app.request("PATCH", f"/api/days/{_d(S - 9)}", {"completed": False})
        assert status == 200, body
        row = next(r for r in body["schedule"] if r["date"] == _d(S - 9))
        assert row["completed"] is False, "取消完成要真的生效——bug 就是这里不生效"


def test_a_track_whose_only_past_was_history_goes_away_and_the_days_stay():
    """老代码：有 `history` 的轨道永远删不掉，因为删了那几行就没了。v6 之后那几天是
    日记录，不挂在轨道上；P6 的 v7 把轨道整个删了，那几天照样在。"""
    def seed():
        store = legacy_shaped()
        store["tracks"]["L"] = {
            "id": "L", "name": "老片单", "playlistId": None, "archived": False,
            "rounds": [_round(1, [])],
            "history": [{"date": _d(S - 12), "videoId": "yt:b40", "completed": True}]}
        models.save_store(store, models.owner_user_id())

    with Boot(seed=seed) as app:
        status, body = app.request("GET", "/api/state")
        assert status == 200, body
        assert "tracks" not in body["store"]
        row = next(r for r in body["schedule"] if r["date"] == _d(S - 12))
        assert row["main"]["id"] == "yt:b40" and row["completed"] is True


# ---------------------------------------------------------------------------
# 六、开练日：一个理由
# ---------------------------------------------------------------------------


def test_the_start_date_lock_gives_one_plain_reason():
    with Boot(seed=_seed_legacy) as app:
        status, body = app.request("PATCH", "/api/settings", {"startDate": _d(S)})
        assert status == 409, body
        reason = body["error"]
        for word in ("固定", "记录", "完成标记", "打卡"):
            assert word not in reason, (word, reason)
        assert reason.count("。") == 1, reason


def test_a_past_made_only_of_custom_days_still_locks_the_start_date():
    """锁的判据不能只看「排出过课」：一个过去全是自定义主课的账号，挪开练日会把
    那些日子挪到开练日之前，从日历上消失。"""
    from app.api.plan import start_date_lock

    store = models.empty_store()
    store["settings"]["startDate"] = _d(-3)
    store["days"][_d(-2)] = _custom(_d(-2), "yt:free")
    _videos(store, ["yt:free"])
    settle_past(store)
    assert start_date_lock(store)

    empty = models.empty_store()
    empty["settings"]["startDate"] = _d(-3)
    settle_past(empty)
    assert start_date_lock(empty) is None


def test_the_start_date_step_has_a_single_reason_in_the_page():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    zh = (root / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")
    zh_map = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', zh))

    body = js.split("function startDateStepHtml(")[1].split("\n  function ")[0]
    locked = body.split("/* 没锁：真能改的时候才给控件 */")[0]
    assert locked.count('t("plan.startWhy")') == 1, "锁住的理由只有一个"
    assert 't("plan.startWhyBody")' in locked
    assert zh_map["plan.startWhy"] == "为什么？"
    fixed_text = zh_map["plan.startFixed"]
    reason = zh_map["plan.startWhyBody"]
    assert "完成标记" not in fixed_text and "整张日历的起点" not in fixed_text
    assert "完成标记" not in reason and "整张日历的起点" not in reason
    for word in ("固定", "记录"):
        assert word not in reason, word


def test_the_drawer_asks_the_store_whether_a_day_is_settled():
    """已固定的空日子（新旧开练日之间那天）在日历上没有行，抽屉不能因为没有行就把
    休息、并课都摆出来。"""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")
    drawer = js.split("function openDrawer(")[1].split("\n  function ")[0]
    assert "const settled = isSettledDate(dateStr" in drawer
    helper = js.split("function isSettledDate(")[1].split("\n  function ")[0]
    assert "store.days" in helper
