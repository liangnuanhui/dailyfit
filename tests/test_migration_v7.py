"""v6 → v7：去掉轨道，排课直接按片单（P6 spec §7.2）。

1. 被一条没「不练了」的轨道用 `playlistId` 指着的片单 → 跟练；其余不跟练。
2. `trackOrder` 里的轨道 id 换成 `playlistId`，保留重复和先后。
3. 没关联片单的轨道：不猜，从排列里去掉，名字和还没排出去的课记进统计。
4. 删掉 `tracks` / `trackOrder` / `trackOrderPrefix`。
5. 已固定的日子一个字节不动；还没固定的日子：跳过 → 休息，`shiftSchedule` / `consumeTrack`
   删掉。

幂等，结果不依赖运行日期。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta

from app import models
from app.migrations import STORE_VERSION, migrate_tracks_into_playlists, run_migrations
from app.schedule import build_schedule
from app.settle import settle_past
from tests.boot import Boot
from tests.legacy_days import as_v9

TODAY = date.today()


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def _videos(store: dict, ids: list[str], *, days: bool = True) -> None:
    for i, vid in enumerate(ids, start=1):
        store["library"]["videos"][vid] = {
            "id": vid, "provider": "yt", "nativeId": vid[3:], "title": vid.upper(),
            "url": "", "durationSec": 600, "keywords": [], "sourceName": "",
            "dayLabel": i if days else None}


def _round(n, queue, done=False):
    return {"n": n, "queue": list(queue), "cursor": 0, "done": done, "finishedAt": None}


def v6_store() -> dict:
    """P5-A3 线上的形状（名字、id 都是编的）：

    * 轨道 A（关联片单 PA，倒序导入）、B（关联片单 PB），排列 `[B, A]`；
    * 轨道 C 已「不练了」，关联片单 PC；片单 PD 没被任何轨道指着；
    * 轨道 U 没关联片单、不在排列里；轨道 V 没关联片单、在排列里；
    * 过去 3 天已固定（旧形状的 slots，带 `trackId` / `index`）；
    * 未来：一天「跳过」、一天休息、一天「替换课表里这节」留下的 consumeTrack=True、
      一天普通改主课视频、一天并课、一天有备注。
    """
    store = models.empty_store()
    store["version"] = 6
    store["settings"]["startDate"] = _d(-3)
    store["settings"]["trackOrder"] = ["B", "A", "V", "A"]
    store["settings"]["trackOrderPrefix"] = ["B", "A"]
    store["settings"].pop("playlistOrder")
    a = [f"yt:a{i}" for i in range(1, 5)]
    b = [f"yt:b{i}" for i in range(1, 5)]
    _videos(store, a + b + ["yt:c1", "yt:d1", "yt:u1", "yt:u2", "yt:v1"])
    store["library"]["playlists"] = {
        "yt:PA": {"id": "yt:PA", "title": "A 片单", "url": "", "videoIds": list(reversed(a))},
        "yt:PB": {"id": "yt:PB", "title": "B 片单", "url": "", "videoIds": b},
        "yt:PC": {"id": "yt:PC", "title": "C 片单", "url": "", "videoIds": ["yt:c1"]},
        "yt:PD": {"id": "yt:PD", "title": "D 片单", "url": "", "videoIds": ["yt:d1"]},
    }
    store["tracks"] = {
        "A": {"id": "A", "name": "A", "playlistId": "yt:PA", "archived": False,
              "rounds": [_round(1, a)]},
        "B": {"id": "B", "name": "B", "playlistId": "yt:PB", "archived": False,
              "rounds": [_round(1, b)],
              "historyConflicts": [{"date": "2026-07-01", "videoId": "yt:b9", "reason": "x"}]},
        "C": {"id": "C", "name": "C", "playlistId": "yt:PC", "archived": True,
              "rounds": [_round(1, ["yt:c1"])]},
        "U": {"id": "U", "name": "没来源 U", "playlistId": None, "archived": False,
              "rounds": [_round(1, ["yt:u1", "yt:u2"])]},
        "V": {"id": "V", "name": "没来源 V", "playlistId": None, "archived": False,
              "rounds": [_round(1, ["yt:v1"])]},
    }
    days = store["days"]
    days[_d(-3)] = {"date": _d(-3), "completed": True, "status": "completed",
                    "shiftSchedule": True, "consumeTrack": None, "settled": {
                        "kind": "workout", "restored": False,
                        "slots": [{"trackId": "B", "trackName": "B", "videoId": "yt:b1",
                                   "index": 0}]}}
    days[_d(-2)] = {"date": _d(-2), "status": "rest", "restReason": "跳过",
                    "shiftSchedule": False, "settled": {
                        "kind": "rest", "restored": False,
                        "slots": [{"trackId": "A", "trackName": "A", "videoId": "yt:a1",
                                   "index": 0}]}}
    days[_d(-1)] = {"date": _d(-1), "settled": {
        "kind": "workout", "restored": False,
        "slots": [{"trackId": "V", "trackName": "没来源 V", "videoId": "yt:v1", "index": 0}]}}
    days[_d(1)] = {"date": _d(1), "status": "rest", "restReason": "跳过", "shiftSchedule": False,
                   "mainOverrideVideoId": None, "consumeTrack": None}
    days[_d(2)] = {"date": _d(2), "status": "rest", "restReason": "出差", "shiftSchedule": True}
    days[_d(3)] = {"date": _d(3), "mainOverrideVideoId": "yt:d1", "consumeTrack": True}
    days[_d(4)] = {"date": _d(4), "mainOverrideVideoId": "yt:c1", "consumeTrack": False}
    days[_d(5)] = {"date": _d(5), "courseCount": 2, "shiftSchedule": True}
    days[_d(6)] = {"date": _d(6), "note": "记一笔", "extras": [{"videoId": "yt:u1"}],
                   "completed": True}
    return store


def _migrated() -> tuple[dict, dict]:
    store = v6_store()
    return store, migrate_tracks_into_playlists(store)


def test_playlists_pointed_at_by_a_live_track_are_followed_and_the_rest_are_not():
    store, stats = _migrated()
    following = {pid: pl["following"] for pid, pl in store["library"]["playlists"].items()}
    assert following == {"yt:PA": True, "yt:PB": True, "yt:PC": False, "yt:PD": False}
    assert all(pl["excluded"] == [] for pl in store["library"]["playlists"].values())
    assert stats["archivedTracks"] == ["C"]


def test_the_order_maps_track_ids_to_playlists_keeping_repeats_and_dropping_unlinked_ones():
    store, stats = _migrated()
    assert store["settings"]["playlistOrder"] == ["yt:PB", "yt:PA", "yt:PA"]
    assert stats["playlistOrder"] == ["yt:PB", "yt:PA", "yt:PA"]
    assert stats["appendedToOrder"] == []


def test_unlinked_tracks_are_not_guessed_and_their_unsent_courses_are_recorded():
    """「还没排出去」数的是已固定记录里用掉的格子，不是今天的日期：V 固定过 1 格。"""
    store, stats = _migrated()
    unlinked = {t["id"]: t for t in stats["unlinkedTracks"]}
    assert set(unlinked) == {"U", "V"}
    assert unlinked["U"] == {"id": "U", "name": "没来源 U", "inOrder": False,
                             "unsent": ["yt:u1", "yt:u2"]}
    assert unlinked["V"]["inOrder"] is True and unlinked["V"]["unsent"] == []
    assert not store["library"]["playlists"]["yt:PD"]["following"]


def test_tracks_and_their_settings_are_gone_but_history_conflicts_are_kept():
    store, _ = _migrated()
    assert "tracks" not in store
    assert "trackOrder" not in store["settings"]
    assert "trackOrderPrefix" not in store["settings"]
    assert store["settings"]["legacyHistoryConflicts"] == [
        {"date": "2026-07-01", "videoId": "yt:b9", "reason": "x", "trackId": "B"}]


def test_settled_days_are_left_byte_for_byte():
    before = v6_store()
    store, _ = _migrated()
    for n in (-3, -2, -1):
        assert store["days"][_d(n)] == before["days"][_d(n)], n


def test_open_days_lose_skip_shift_and_consume_track_and_keep_everything_else():
    store, stats = _migrated()
    days = store["days"]
    assert days[_d(1)] == {"date": _d(1), "status": "rest", "restReason": "休息",
                           "mainOverrideVideoId": None}
    assert days[_d(2)] == {"date": _d(2), "status": "rest", "restReason": "出差"}
    assert days[_d(3)] == {"date": _d(3), "mainOverrideVideoId": "yt:d1", "takesTurn": True}
    assert days[_d(4)] == {"date": _d(4), "mainOverrideVideoId": "yt:c1"}
    assert days[_d(5)] == {"date": _d(5), "courseCount": 2}
    assert days[_d(6)]["note"] == "记一笔" and days[_d(6)]["completed"] is True
    assert stats["days"] == {
        "skipToRest": 1, "skipReasonRenamed": 1, "shiftScheduleDropped": 3,
        "consumeTrackDropped": 3, "consumeTrackToTakesTurn": 1,
        "restKept": 2, "courseCountKept": 1, "overrideKept": 2,
        "completedKept": 1, "noteKept": 1, "extrasKept": 1,
    }


def test_the_migration_is_idempotent():
    store, _ = _migrated()
    once = deepcopy(store)
    stats = migrate_tracks_into_playlists(store)
    assert store == once
    assert stats["days"]["skipToRest"] == 0 and stats["unlinkedTracks"] == []


def test_run_migrations_takes_a_v6_store_to_v7_and_again_changes_nothing():
    store = v6_store()
    stats = run_migrations(store)
    assert store["version"] == STORE_VERSION
    assert stats["tracksIntoPlaylists"]["playlistOrder"] == ["yt:PB", "yt:PA", "yt:PA"]
    once = deepcopy(store)
    assert run_migrations(store) is None
    assert store == once


def test_a_store_already_marked_v7_that_still_has_tracks_is_migrated_anyway():
    """`meta.version` 是库级的（交接文档 §8）：owner 迁完之后，第二个用户的 store 读出来已经
    标着 v7。v7 删的是轨道，带着轨道被当成 v7 读，排课就空了——所以按形状再认一次。"""
    store = v6_store()
    store["version"] = 7
    stats = run_migrations(store)
    assert stats and "tracks" not in store
    assert store["settings"]["playlistOrder"] == ["yt:PB", "yt:PA", "yt:PA"]


def test_a_track_not_in_the_order_still_follows_its_playlist_and_joins_the_order():
    """跟练和在排列里是同一件事：一个开着跟练却不在排列里的片单，永远排不到。"""
    store = v6_store()
    store["settings"]["trackOrder"] = ["B"]
    stats = migrate_tracks_into_playlists(store)
    assert store["settings"]["playlistOrder"] == ["yt:PB", "yt:PA"]
    assert stats["appendedToOrder"] == ["yt:PA"]


def test_the_migration_does_not_read_the_date():
    """同一份 store，换一个「今天」再迁一次，结果逐字节相同。"""
    import app.migrations as migrations

    class FakeDate(date):
        @classmethod
        def today(cls):
            return date(2030, 1, 1)

    first, _ = _migrated()
    old = migrations.date
    migrations.date = FakeDate
    try:
        second, _ = _migrated()
    finally:
        migrations.date = old
    assert first == second


def test_after_the_migration_the_past_renders_from_its_records_and_the_future_from_playlists():
    store, _ = _migrated()
    as_v9(store, today=date.today())        # v9 之后 `load_store` 先做的就是这一步
    settle_past(store)
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows[_d(-3)]["main"]["id"] == "yt:b1" and rows[_d(-3)]["playlistName"] == "B"
    assert rows[_d(-2)]["kind"] == "rest" and rows[_d(-2)]["restReason"] == "跳过"
    assert rows[_d(-1)]["main"]["id"] == "yt:v1" and rows[_d(-1)]["playlistName"] == "没来源 V"
    # 三个旧记录占了 3 个轮转位置 → 今天轮到排列 [PB, PA, PA] 的第 1 个（下标 0）…
    # b1 练过了，所以是 b2；A 按 Day 数字从 a1 起（导入时是倒序）。
    assert rows[_d(0)]["playlistId"] == "yt:PB" and rows[_d(0)]["main"]["id"] == "yt:b2"
    assert rows[_d(1)]["kind"] == "rest"
    assert rows[_d(3)]["main"]["id"] == "yt:d1" and rows[_d(3)]["turns"] == 1


def test_over_http_a_v6_database_comes_up_on_playlists():
    def seed():
        models.save_store(v6_store(), models.owner_user_id())

    with Boot(seed=seed) as app:
        status, body = app.request("GET", "/api/state")
        assert status == 200, body
        assert "tracks" not in body["store"]
        assert body["store"]["settings"]["playlistOrder"] == ["yt:PB", "yt:PA", "yt:PA"]
        assert [c["id"] for c in body["playlistProgress"] if c["following"]] == ["yt:PA", "yt:PB"]
