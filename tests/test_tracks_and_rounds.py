"""轨道从「一条扁平队列」变成「一叠遍」（P4-B）。

这个 suite 守四件事。

**一、迁移不许动日历。** v3→v4 只是换一种写法：把 41 格的队列在「第一次出现
重复 id」处断开，写成 `rounds: [22, 19]`。**模拟照旧把各遍首尾相接地走一遍**，
所以 `build_schedule()` 迁移前后逐字节相等——过去那截（用户已经打过卡的训练
记录）和未来那截都相等。交接文档 §4 的硬规矩就是这一条：「迁移必须幂等，且不能
改变日历显示的内容」。

**二、`done` 是「封了，不许再往里加课」，不是「模拟看不见它」。**
真实数据里轨道 A 的模拟今天走到第 21 格，而第 1 遍有 22 格——第 1 遍**还没放完**，
用户却早就把第 2 遍的 19 节排在队列后面了。若让 `done` 的遍退出模拟，日历上
7 月 24 日以来每一个 A 日都会换成另一个视频，**用户的整本训练记录被静默重写**。
`test_a_sealed_round_still_feeds_the_calendar` 钉的就是这条。

**三、`consumed_index()` 必须复用 `build_forward_schedule` 的那一次模拟。**
`cursor` 是模拟的**起点**，不是「练到哪了」（真实库里 A 的 cursor 是 0，而模拟
已经吃掉 21 格）。休息冻结队列、顺延吃一格却不出课、并课一天吃好几格——三种滑动
各有一条测试，因为「另写一份推算」正是会在这三处对不上的地方。

**四、「重新导入同一片单 = 同一条轨道」改成按 `playlistId` 查。**
以前靠前端 `derivedTrackId()` 和后端各算一次哈希碰巧相等，服务端**根本答不出**
「这条轨道来自哪个片单」；而且那条路是死的——`append_track` 会把重复 id 全部去重，
再导一次「成功」了但队列纹丝不动（spec §2.2）。现在轨道 id 由服务端生成，来源存成
`track.playlistId`，重复导入开新一遍。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path

from app import models
from app.api.library import ensure_track
from app.days_ops import set_day_course, swap_days
from app.migrations import (
    STORE_VERSION,
    infer_playlist_id,
    run_migrations,
    split_queue_into_rounds,
)
from app.schedule import (
    build_schedule,
    consumed_index,
    open_round,
    track_progress,
    track_queue,
    track_rounds,
)
from tests.boot import Boot, seed_empty

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------


def _round(n: int, queue: list[str], cursor: int = 0, done: bool = False) -> dict:
    return {"n": n, "queue": list(queue), "cursor": cursor,
            "done": done, "finishedAt": None}


def _videos(store: dict, ids: list[str]) -> None:
    for vid in ids:
        store["library"]["videos"][vid] = {
            "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
            "title": vid.upper(), "url": f"https://youtu.be/{vid}",
            "durationSec": 600, "keywords": [], "dayLabel": None, "sourceName": "",
        }


def _store(start: str, **rounds_by_track: list[dict]) -> dict:
    """一个只有轨道的 store，`trackOrder` 收下全部轨道，开练日由调用方给。"""
    store = models.empty_store()
    store["settings"]["startDate"] = start
    store["settings"]["trackOrder"] = list(rounds_by_track)
    for tid, rounds in rounds_by_track.items():
        store["tracks"][tid] = {
            "id": tid, "name": f"{tid} 的片单", "playlistId": None,
            "rounds": rounds, "archived": False,
        }
        _videos(store, [v for r in rounds for v in r["queue"]])
    return store


def _flat_store(start: str, **queues: list[str]) -> dict:
    """v3 形状：一条扁平队列 + 一个游标。迁移的输入长这样。"""
    store = models.empty_store()
    store["version"] = 3
    store["settings"]["startDate"] = start
    store["settings"]["trackOrder"] = list(queues)
    for tid, queue in queues.items():
        store["tracks"][tid] = {"id": tid, "name": f"{tid} 的片单",
                                "queue": list(queue), "cursor": 0}
        _videos(store, queue)
    return store


def _days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _scheduled(store: dict) -> list[tuple[str, str]]:
    """(日期, 视频 id) 流水——日历真正显示的东西。"""
    return [
        (row["date"], entry["scheduledVideoId"])
        for row in build_schedule(store, horizon_days=90)
        for entry in (row.get("mains") or [])
        if entry.get("scheduledVideoId")
    ]


def _import_body(playlist_id: str, title: str, native_ids: list[str], **extra):
    body = {
        "action": "append_track",
        "enrichDurations": False,
        "playlist": {
            "id": f"yt:{playlist_id}",
            "title": title,
            "url": f"https://www.youtube.com/playlist?list={playlist_id}",
        },
        "videos": [
            {"id": f"yt:{n}", "title": f"{title} 第 {i + 1} 课",
             "url": f"https://youtu.be/{n}", "durationSec": 600,
             "keywords": [], "dayLabel": i + 1, "sourceName": title}
            for i, n in enumerate(native_ids)
        ],
    }
    body.update(extra)
    return body


# ---------------------------------------------------------------------------
# 一、模型：一叠遍，首尾相接地喂给模拟
# ---------------------------------------------------------------------------


def test_the_rounds_of_a_track_feed_the_calendar_back_to_back():
    """两遍 = 一条流水线：先放完第 1 遍，再接第 2 遍。"""
    store = _store(_days_ago(0), A=[_round(1, ["yt:a1", "yt:a2"]),
                                    _round(2, ["yt:a1", "yt:a3"])])
    assert track_queue(store["tracks"]["A"]) == ["yt:a1", "yt:a2", "yt:a1", "yt:a3"]
    assert [v for _, v in _scheduled(store)] == ["yt:a1", "yt:a2", "yt:a1", "yt:a3"]


def test_a_sealed_round_still_feeds_the_calendar():
    """**封存 ≠ 从模拟里消失。**

    真实库里第 1 遍标 `done` 的那一刻，模拟才走到它的第 21 格。让 `done` 的遍
    退出模拟，过去每一个 A 日都会换成下一遍的视频——**用户已经打过卡的训练记录
    被静默重写**，而且不报错。`done` 管的是「还能不能往里加课」（P4-C/D 的编排
    入口），不是「模拟看不看得见」。
    """
    store = _store(_days_ago(0),
                   A=[_round(1, ["yt:a1", "yt:a2"], done=True),
                      _round(2, ["yt:a3"])])
    assert [v for _, v in _scheduled(store)] == ["yt:a1", "yt:a2", "yt:a3"]


def test_the_open_round_is_the_last_one_not_done():
    store = _store(_days_ago(0),
                   A=[_round(1, ["yt:a1"], done=True),
                      _round(2, ["yt:a2"], done=True),
                      _round(3, ["yt:a3"])])
    assert open_round(store["tracks"]["A"])["n"] == 3


def test_a_round_cursor_skips_the_head_of_that_round_only():
    """游标还是「模拟从第几格开始」，只是现在每遍各有一个。"""
    store = _store(_days_ago(0), A=[_round(1, ["yt:a1", "yt:a2"], cursor=1),
                                    _round(2, ["yt:a3"])])
    assert [v for _, v in _scheduled(store)] == ["yt:a2", "yt:a3"]


def test_a_pre_v4_track_still_schedules_through_the_compat_shim():
    """迁移链上的 v1→v2 就在老形状上跑 `build_forward_schedule`，它必须读得懂。"""
    store = _flat_store(_days_ago(0), A=["yt:a1", "yt:a2"])
    assert track_rounds(store["tracks"]["A"])[0]["queue"] == ["yt:a1", "yt:a2"]
    assert [v for _, v in _scheduled(store)] == ["yt:a1", "yt:a2"]


# ---------------------------------------------------------------------------
# 二、`consumed_index()`：已经排过去的那条线
# ---------------------------------------------------------------------------


def test_consumed_index_counts_what_the_simulation_already_handed_out():
    """开练 3 天 → 吃掉 3 格。`cursor` 还是 0，它从来不是「练到哪了」。"""
    store = _store(_days_ago(2), A=[_round(1, [f"yt:a{i}" for i in range(1, 8)])])
    assert store["tracks"]["A"]["rounds"][0]["cursor"] == 0
    assert consumed_index(store, "A") == 3


def test_consumed_index_stops_at_the_day_you_ask_about():
    store = _store(_days_ago(4), A=[_round(1, [f"yt:a{i}" for i in range(1, 9)])])
    assert consumed_index(store, "A", as_of=date.today() - timedelta(days=3)) == 2
    assert consumed_index(store, "A") == 5


def test_rest_freezes_the_queue_so_consumed_index_does_not_move():
    """休息（`shiftSchedule` 默认 True）：整条计划往后推，不吃格子。"""
    store = _store(_days_ago(2), A=[_round(1, [f"yt:a{i}" for i in range(1, 8)])])
    store["days"][_days_ago(1)] = {"date": _days_ago(1), "status": "rest",
                                   "extras": [], "note": ""}
    assert consumed_index(store, "A") == 2


def test_skipping_a_day_eats_a_slot_without_showing_a_course():
    """顺延 / 跳过（`shiftSchedule: False`）：不出课，但**吃掉一格**。

    这一格不出现在任何一行的 `mains` 里，所以「照着日历行数数一遍」的推算法
    会在这里少算一格——这正是 `consumed_index` 必须复用模拟本身的理由。
    """
    store = _store(_days_ago(2), A=[_round(1, [f"yt:a{i}" for i in range(1, 8)])])
    store["days"][_days_ago(1)] = {"date": _days_ago(1), "status": "rest",
                                   "shiftSchedule": False, "extras": [], "note": ""}
    assert consumed_index(store, "A") == 3
    shown = [v for d, v in _scheduled(store) if d <= date.today().isoformat()]
    assert shown == ["yt:a1", "yt:a3"], shown


def test_merging_courses_eats_several_slots_on_one_day():
    """并课：一天吃好几格，`consumed_index` 要跟着多走。"""
    store = _store(_days_ago(1), A=[_round(1, [f"yt:a{i}" for i in range(1, 8)])])
    store["days"][_days_ago(0)] = {"date": _days_ago(0), "status": "planned",
                                   "courseCount": 3, "extras": [], "note": ""}
    assert consumed_index(store, "A") == 4


def test_consumed_index_is_zero_while_the_simulation_is_still_inside_an_earlier_round():
    """真实库 A 的形状：第 1 遍还没放完，第 2 遍一格都还没发出去。

    所以「只能改未来」在第 2 遍上是「整遍都能改」——这正是要的答案。
    """
    store = _store(_days_ago(1),
                   A=[_round(1, ["yt:a1", "yt:a2", "yt:a3"], done=True),
                      _round(2, ["yt:b1", "yt:b2"])])
    assert consumed_index(store, "A") == 0


def test_consumed_index_counts_inside_the_open_round_once_the_simulation_gets_there():
    store = _store(_days_ago(3),
                   A=[_round(1, ["yt:a1", "yt:a2"], done=True),
                      _round(2, ["yt:b1", "yt:b2", "yt:b3"])])
    assert consumed_index(store, "A") == 2


# ---------------------------------------------------------------------------
# 三、迁移 v3 → v4
# ---------------------------------------------------------------------------


def test_the_queue_splits_where_an_id_repeats():
    assert split_queue_into_rounds(["a", "b", "c", "a", "b"]) == [["a", "b", "c"],
                                                                 ["a", "b"]]
    assert split_queue_into_rounds(["a", "b"]) == [["a", "b"]]
    assert split_queue_into_rounds([]) == [[]]


def test_migration_splits_a_replayed_queue_into_rounds():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3",
                                         "yt:a1", "yt:a4"])
    run_migrations(store)

    rounds = store["tracks"]["A"]["rounds"]
    assert [r["queue"] for r in rounds] == [["yt:a1", "yt:a2", "yt:a3"],
                                            ["yt:a1", "yt:a4"]]
    assert [r["n"] for r in rounds] == [1, 2]
    assert [r["done"] for r in rounds] == [True, False]
    assert "queue" not in store["tracks"]["A"]
    assert "cursor" not in store["tracks"]["A"]
    assert store["version"] == STORE_VERSION == 4


def test_every_round_is_duplicate_free_and_nothing_is_lost():
    """spec §5.5 第 3 条：每遍内部无重复；各遍长度之和 == 原队列长度。"""
    queue = ["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a2", "yt:a5", "yt:a1"]
    store = _flat_store("2026-07-24", A=list(queue))
    run_migrations(store)

    rounds = store["tracks"]["A"]["rounds"]
    for r in rounds:
        assert len(set(r["queue"])) == len(r["queue"]), r
    assert sum(len(r["queue"]) for r in rounds) == len(queue)
    assert [v for r in rounds for v in r["queue"]] == queue


def test_migration_does_not_move_the_calendar():
    """交接文档 §4 的硬规矩，v2 / v3 都是这么验的：逐行比对，完全一致。

    过去那截是用户已经打过卡的训练记录，未来那截是 spec §5.5 第 2 条。这里两截
    一起验——因为迁移**只换写法**，两截都不该动。
    """
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3", "yt:a1", "yt:a4"],
                        B=["yt:b1", "yt:b2", "yt:b3"])
    before = _scheduled(store)
    assert len(before) == 8

    run_migrations(store)

    assert _scheduled(store) == before


def test_migration_is_idempotent():
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a1"])
    run_migrations(store)
    once = deepcopy(store)
    assert run_migrations(store) is None
    assert store == once


def test_a_cursor_is_spread_over_the_rounds_it_covers():
    """老 `cursor` 是「模拟从第几格开始」，按遍的长度摊下去，摊不满就停在那一遍。"""
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3",
                                         "yt:a1", "yt:a4"])
    store["tracks"]["A"]["cursor"] = 4
    before = _scheduled(store)
    run_migrations(store)

    assert [r["cursor"] for r in store["tracks"]["A"]["rounds"]] == [3, 1]
    assert _scheduled(store) == before


def test_a_zero_cursor_stays_zero_on_every_round():
    """真实库里两条轨道的 `cursor` 都是 0。

    照 spec §5.2 的字面意思给封存的遍填「该遍长度」，第 1 遍那 22 格会整段被
    模拟跳过——7 月 24 日以来每一个 A 日都换视频。所以它必须是 0。
    """
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a1", "yt:a3"])
    run_migrations(store)
    assert [r["cursor"] for r in store["tracks"]["A"]["rounds"]] == [0, 0]


def test_migration_fills_in_the_playlist_a_track_came_from():
    """覆盖率 >= 90% 且只有一个这样的片单 → 取它。按「片单被覆盖了多少」算，
    不按「队列里哪个来源的视频最多」算（spec §5.4）。"""
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:a2", "yt:a3", "yt:x1"])
    store["library"]["playlists"] = {
        "yt:PLa": {"id": "yt:PLa", "title": "A list", "url": "u",
                   "videoIds": ["yt:a1", "yt:a2", "yt:a3"]},
        "yt:PLb": {"id": "yt:PLb", "title": "B list", "url": "u",
                   "videoIds": ["yt:b1", "yt:b2", "yt:b3", "yt:b4"]},
    }
    run_migrations(store)
    assert store["tracks"]["A"]["playlistId"] == "yt:PLa"
    assert store["tracks"]["A"]["archived"] is False


def test_a_hand_built_track_keeps_an_empty_playlist_id():
    """留 `None` 不是失败分支：手搭的、混了几个片单的轨道本来就没有单一来源。"""
    store = _flat_store("2026-07-24", A=["yt:a1", "yt:b1"])
    store["library"]["playlists"] = {
        "yt:PLa": {"id": "yt:PLa", "title": "A", "url": "u",
                   "videoIds": ["yt:a1", "yt:a2", "yt:a3", "yt:a4"]},
        "yt:PLb": {"id": "yt:PLb", "title": "B", "url": "u",
                   "videoIds": ["yt:b1", "yt:b2", "yt:b3", "yt:b4"]},
    }
    run_migrations(store)
    assert store["tracks"]["A"]["playlistId"] is None


def test_two_playlists_both_fully_covered_stay_ambiguous():
    """「>= 90% 的片单只有一个」——两个都满足就不猜。"""
    playlists = {
        "yt:PLa": {"id": "yt:PLa", "title": "A", "url": "u", "videoIds": ["yt:a1"]},
        "yt:PLb": {"id": "yt:PLb", "title": "B", "url": "u", "videoIds": ["yt:b1"]},
    }
    assert infer_playlist_id({"library": {"playlists": playlists}},
                             {"yt:a1", "yt:b1"}) is None
    assert infer_playlist_id({"library": {"playlists": playlists}},
                             {"yt:a1"}) == "yt:PLa"


# ---------------------------------------------------------------------------
# 四、进度按遍算
# ---------------------------------------------------------------------------


def test_progress_reports_which_round_you_are_on():
    """「完成 24 · 剩 22」是一套 46 节课的口径。按遍摊开才是「第 2 遍 · 2/19」。"""
    store = _store("2026-07-24",
                   A=[_round(1, [f"yt:a{i}" for i in range(1, 23)], done=True),
                      _round(2, [f"yt:c{i}" for i in range(1, 20)])])
    store["tracks"]["A"]["history"] = [{"videoId": "h1", "completed": True}] * 5
    # 前向完成 19 节 → 加上 5 条历史 = 24，正好越过第 1 遍那 22 格。
    d = date(2026, 7, 24)
    for _ in range(19):
        store["days"][d.isoformat()] = {"date": d.isoformat(), "status": "completed",
                                        "completed": True, "extras": [], "note": ""}
        d += timedelta(days=1)

    p = track_progress(store)["A"]
    assert p["completedCount"] == 24
    assert (p["roundNumber"], p["roundCompletedCount"], p["roundQueueLen"]) == (2, 2, 19)
    assert p["roundCount"] == 2
    assert p["roundRemaining"] == 17


def test_progress_on_a_single_round_track_is_that_round():
    store = _store("2026-07-24", A=[_round(1, ["yt:a1", "yt:a2", "yt:a3"])])
    p = track_progress(store)["A"]
    assert (p["roundCount"], p["roundNumber"], p["roundQueueLen"]) == (1, 1, 3)


def test_progress_keeps_every_number_the_old_line_printed():
    """老口径的键一个都不能少——`scripts/diff_render.py` 和迁移验收都在读它们。"""
    store = _store("2026-07-24", A=[_round(1, ["yt:a1", "yt:a2"])])
    p = track_progress(store)["A"]
    for key in ("queueLen", "historyCount", "forwardCompletedCount", "completedCount",
                "placedCount", "remaining", "totalCount", "percent", "next"):
        assert key in p, key
    assert p["queueLen"] == 2


# ---------------------------------------------------------------------------
# 五、轨道 id 由服务端生成，来源存成 `playlistId`
# ---------------------------------------------------------------------------


def test_the_server_makes_up_the_track_id_when_the_client_sends_none():
    """前端不再派生 id。服务端给一个不透明的、不承载语义的 id。"""
    with Boot(seed=seed_empty) as app:
        status, body = app.post("/api/library/import",
                                _import_body("PLyoga", "晨间瑜伽", ["y1", "y2"]))
        assert status == 200, body

        store = app.store()
        assert len(store["tracks"]) == 1
        tid = next(iter(store["tracks"]))
        assert tid not in ("", "yt:PLyoga", "晨间瑜伽"), tid
        assert "PLyoga" not in tid and "yoga" not in tid, tid
        # 幽灵轨道不变量：建出来的轨道必然在 order 里。
        assert store["settings"]["trackOrder"] == [tid]
        assert set(store["tracks"]) <= set(store["settings"]["trackOrder"])


def test_a_new_track_records_the_playlist_it_came_from():
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import", _import_body("PLyoga", "晨间瑜伽", ["y1"]))
        track = next(iter(app.store()["tracks"].values()))
        assert track["playlistId"] == "yt:PLyoga"
        assert track["name"] == "晨间瑜伽"
        assert track["archived"] is False
        assert [r["queue"] for r in track["rounds"]] == [["yt:y1"]]


def test_re_importing_the_same_playlist_opens_a_new_round_on_the_same_track():
    """spec §2.2 那条死路：以前去重之后一条都加不进去，页面却提示导入成功。

    现在「同一个片单再导一次」= 同一条轨道开新一遍，靠的是存下来的 `playlistId`，
    不是前后端各算一次哈希碰巧相等。
    """
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import", _import_body("PLyoga", "晨间瑜伽", ["y1", "y2"]))
        app.post("/api/library/import", _import_body("PLyoga", "晨间瑜伽", ["y1", "y2"]))

        store = app.store()
        assert len(store["tracks"]) == 1, "重新导入不该多出一条轨道"
        track = next(iter(store["tracks"].values()))
        assert [r["queue"] for r in track["rounds"]] == [["yt:y1", "yt:y2"],
                                                        ["yt:y1", "yt:y2"]]
        assert [r["done"] for r in track["rounds"]] == [True, False]
        assert store["settings"]["trackOrder"] == [track["id"]], "order 里留了第二份"


def test_appending_fresh_videos_still_lands_in_the_open_round():
    """「接到这个片单」把另一个片单接在后面——真实库的轨道 B 就是这么来的。"""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import", _import_body("PLlevel", "Level Up", ["l1"]))
        tid = next(iter(app.store()["tracks"]))
        app.post("/api/library/import",
                 _import_body("PLhiit", "HIIT", ["h1", "h2"], trackId=tid))

        track = app.store()["tracks"][tid]
        assert [r["queue"] for r in track["rounds"]] == [["yt:l1", "yt:h1", "yt:h2"]]
        assert track["playlistId"] == "yt:PLlevel", "来源不该被后导入的片单改掉"


def test_a_single_video_import_without_a_playlist_still_gets_a_track():
    with Boot(seed=seed_empty) as app:
        body = _import_body("x", "", ["s1"])
        body["playlist"] = {}
        status, resp = app.post("/api/library/import", body)
        assert status == 200, resp
        track = next(iter(app.store()["tracks"].values()))
        assert track["playlistId"] is None
        assert track["name"] == track["id"]


def test_ensure_track_is_still_the_only_door_and_it_maintains_the_order():
    """P4-A 的不变量在新结构下原样成立：建轨道和进 `trackOrder` 是同一个动作。"""
    store = models.empty_store()
    track = ensure_track(store, None, "晨间瑜伽", playlist_id="yt:PLyoga")
    assert store["settings"]["trackOrder"] == [track["id"]]
    assert track["rounds"] == [{"n": 1, "queue": [], "cursor": 0,
                                "done": False, "finishedAt": None}]

    # 第二次按 playlistId 找回同一条，order 里不留第二份。
    again = ensure_track(store, None, "晨间瑜伽", playlist_id="yt:PLyoga")
    assert again is track
    assert store["settings"]["trackOrder"] == [track["id"]]


def test_swapping_two_days_reaches_across_a_round_boundary():
    """交换改的是**队列里那一格**，而队列现在分了遍。

    `days_ops` 拿到的下标数的是「模拟吃掉的第几格」，跨过第 1 遍的末尾就得落到
    第 2 遍的开头去。翻译错了不会报错——只会把另一节课换走。
    """
    store = _store(_days_ago(3),
                   A=[_round(1, ["yt:a1", "yt:a2"]), _round(2, ["yt:b1", "yt:b2"])])
    before = [v for _, v in _scheduled(store)]
    assert before == ["yt:a1", "yt:a2", "yt:b1", "yt:b2"]

    swap_days(store, _days_ago(2), _days_ago(1))     # 第 2 格 ↔ 第 3 格，跨遍

    assert store["tracks"]["A"]["rounds"][0]["queue"] == ["yt:a1", "yt:b1"]
    assert store["tracks"]["A"]["rounds"][1]["queue"] == ["yt:a2", "yt:b2"]
    assert [v for _, v in _scheduled(store)] == ["yt:a1", "yt:b1", "yt:a2", "yt:b2"]


def test_setting_a_day_course_writes_into_the_right_round():
    store = _store(_days_ago(2),
                   A=[_round(1, ["yt:a1"]), _round(2, ["yt:b1", "yt:b2"])])
    _videos(store, ["yt:x9"])
    assert set_day_course(store, _days_ago(1), "yt:x9") is True
    assert store["tracks"]["A"]["rounds"][0]["queue"] == ["yt:a1"]
    assert store["tracks"]["A"]["rounds"][1]["queue"] == ["yt:x9", "yt:b2"]


def test_the_front_end_no_longer_derives_track_ids():
    """`derivedTrackId()` 整个删掉——它是「轨道 ≡ 片单」那条已经为假的断言的
    最后一个持有者，而且服务端没有任何对应物。"""
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "derivedTrackId" not in js
    assert "data-track=" not in js.split("import-into-track")[-1].split("</div>")[0]
