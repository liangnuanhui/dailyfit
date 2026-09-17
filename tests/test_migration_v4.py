"""v3 → v4：一条扁平队列 → 一叠「遍」（P4-B），外加 `playlistId` / `archived`。

P6 删了轨道，但 v4 仍在迁移链上：一份 v3 的备份导进来，要先过 v4 才能被 v7 换成片单。
v7 用 v4 推断出来的 `playlistId` 决定哪些片单跟练（P6 spec §7.2），所以 v4 推断得对不对
仍然是用户看得见的事。

这些用例原来在 `tests/test_tracks_and_rounds.py`（P6 删了那个文件：轨道模型、队列编辑、
导入建轨道都没了）。「迁移不许动日历」要按 **v4 当时的规则**读，所以用冻结的旧引擎
`app/legacy_tracks.py`，并且只迁到 v6（`run_migrations(stop_at=6)`）。
"""

from __future__ import annotations

from copy import deepcopy

from app import models
from app.legacy_tracks import build_forward_schedule
from app.migrations import infer_playlist_id, run_migrations, split_queue_into_rounds


def _videos(store: dict, ids: list[str]) -> None:
    for vid in ids:
        store["library"]["videos"][vid] = {
            "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
            "title": vid.upper(), "url": f"https://youtu.be/{vid}",
            "durationSec": 600, "keywords": [], "dayLabel": None, "sourceName": "",
        }


def _flat_store(start: str, **queues: list[str]) -> dict:
    """v3 形状：一条扁平队列 + 一个游标。迁移的输入长这样。"""
    store = models.empty_store()
    store["version"] = 3
    store["settings"]["startDate"] = start
    store["settings"]["trackOrder"] = list(queues)
    store["tracks"] = {}
    for tid, queue in queues.items():
        store["tracks"][tid] = {"id": tid, "name": f"{tid} 的片单",
                                "queue": list(queue), "cursor": 0}
        _videos(store, queue)
    return store


def _scheduled(store: dict) -> list[tuple[str, str]]:
    """(日期, 视频 id) 流水——按旧规则，日历真正显示的东西。"""
    return [
        (row["date"], entry["scheduledVideoId"])
        for row in build_forward_schedule(store, horizon_days=90)
        for entry in (row.get("mains") or [])
        if entry.get("scheduledVideoId")
    ]


def test_the_queue_splits_where_an_id_repeats():
    assert split_queue_into_rounds(["a", "b", "c", "a", "b"]) == [["a", "b", "c"],
                                                                 ["a", "b"]]
    assert split_queue_into_rounds(["a", "b"]) == [["a", "b"]]
    assert split_queue_into_rounds([]) == [[]]


def test_migration_splits_a_replayed_queue_into_rounds():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a4"])
    run_migrations(store, stop_at=6)

    rounds = store["tracks"]["A"]["rounds"]
    assert [r["queue"] for r in rounds] == [["yt:a1", "yt:a2", "yt:a3"], ["yt:a1", "yt:a4"]]
    assert [r["n"] for r in rounds] == [1, 2]
    assert [r["done"] for r in rounds] == [True, False]
    assert "queue" not in store["tracks"]["A"]
    assert "cursor" not in store["tracks"]["A"]
    assert store["version"] == 6


def test_every_round_is_duplicate_free_and_nothing_is_lost():
    queue = ["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a2", "yt:a5", "yt:a1"]
    store = _flat_store("2026-07-24", A=list(queue))
    run_migrations(store, stop_at=6)

    rounds = store["tracks"]["A"]["rounds"]
    for r in rounds:
        assert len(set(r["queue"])) == len(r["queue"]), r
    assert [v for r in rounds for v in r["queue"]] == queue


def test_migration_does_not_move_the_calendar():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a4"],
                        B=["yt:b1", "yt:b2", "yt:b3"])
    before = _scheduled(store)
    assert len(before) == 8
    run_migrations(store, stop_at=6)
    assert _scheduled(store) == before


def test_migration_is_idempotent():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a1"])
    run_migrations(store, stop_at=6)
    once = deepcopy(store)
    assert run_migrations(store, stop_at=6) is None
    assert store == once


def test_a_cursor_is_spread_over_the_rounds_it_covers():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a4"])
    store["tracks"]["A"]["cursor"] = 4
    before = _scheduled(store)
    run_migrations(store, stop_at=6)
    assert [r["cursor"] for r in store["tracks"]["A"]["rounds"]] == [3, 1]
    assert _scheduled(store) == before


def test_a_zero_cursor_stays_zero_on_every_round():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a1", "yt:a3"])
    run_migrations(store, stop_at=6)
    assert [r["cursor"] for r in store["tracks"]["A"]["rounds"]] == [0, 0]


def test_migration_fills_in_the_playlist_a_track_came_from():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3", "yt:x1"])
    store["library"]["playlists"] = {
        "yt:PLa": {"id": "yt:PLa", "title": "A list", "url": "u",
                   "videoIds": ["yt:a1", "yt:a2", "yt:a3"]},
        "yt:PLb": {"id": "yt:PLb", "title": "B list", "url": "u",
                   "videoIds": ["yt:b1", "yt:b2", "yt:b3", "yt:b4"]},
    }
    run_migrations(store, stop_at=6)
    assert store["tracks"]["A"]["playlistId"] == "yt:PLa"
    assert store["tracks"]["A"]["archived"] is False
    # 走完整条链：v7 按这个 playlistId 决定 A list 跟练、B list 不跟练
    run_migrations(store)
    playlists = store["library"]["playlists"]
    assert playlists["yt:PLa"]["following"] is True
    assert playlists["yt:PLb"]["following"] is False
    assert store["settings"]["playlistOrder"] == ["yt:PLa"]


def test_a_hand_built_track_keeps_an_empty_playlist_id():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:b1"])
    store["library"]["playlists"] = {
        "yt:PLa": {"id": "yt:PLa", "title": "A", "url": "u",
                   "videoIds": ["yt:a1", "yt:a2", "yt:a3", "yt:a4"]},
        "yt:PLb": {"id": "yt:PLb", "title": "B", "url": "u",
                   "videoIds": ["yt:b1", "yt:b2", "yt:b3", "yt:b4"]},
    }
    run_migrations(store, stop_at=6)
    assert store["tracks"]["A"]["playlistId"] is None


def test_two_playlists_both_fully_covered_stay_ambiguous():
    playlists = {
        "yt:PLa": {"id": "yt:PLa", "title": "A", "url": "u", "videoIds": ["yt:a1"]},
        "yt:PLb": {"id": "yt:PLb", "title": "B", "url": "u", "videoIds": ["yt:b1"]},
    }
    assert infer_playlist_id({"library": {"playlists": playlists}},
                             {"yt:a1", "yt:b1"}) is None
    assert infer_playlist_id({"library": {"playlists": playlists}},
                             {"yt:a1"}) == "yt:PLa"
