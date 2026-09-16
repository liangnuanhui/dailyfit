"""一个片单 = 一条轨道，名字来自片单（P4-A）。

这个 suite 守两件事。

**一、幽灵轨道不变量。** 建一条轨道和把它加进 `settings.trackOrder` 是**同一个
动作**。分开做，或者只做前一半，会造出一条**幽灵轨道**：轨道在 `store["tracks"]`
里、队列有货、片库页面和进度条都看得见它，**但日历上永远不出现，而且没有任何
报错**。原因在 `app/schedule.py`：

    cursors = {tid: ... for tid in order}
    queues  = {tid: ... for tid in order}

`build_schedule` 按 `order` 取数据，不是按 `tracks`。不在 `order` 里 = 不存在。
`track_progress` 反过来遍历 `tracks`，所以进度条还会照常显示它——症状因此更像
「我导入的东西去哪了」而不是一个 bug。

下面两条测试从两头钉它：
`test_importing_a_playlist_puts_the_new_track_into_the_track_order` 验导入建的轨道
必然在 order 里且真的排进日历；`test_a_track_missing_from_the_track_order_is_silently_dropped`
直接演示「不在 order 里会怎样」——**它是前一条的理由**，没有它，前一条看起来
只是个洁癖断言。

**二、新用户拿到的是「空」，不是「别人的空」。** `DEFAULT_STORE` 以前预置两条
轨道，名字是 `FORGE` 和 `Level Up → HIIT Hard`——原主人的 YouTube 播放列表名，
`startDate` 也写死成他开练那天。现在新 store 零轨道、开练日是当天，而**已经在用的
store 一个字节都不受影响**（`merge_defaults` 已有数据优先）。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date

from app import models
from app.schedule import build_schedule, track_progress, track_queue
from tests.boot import Boot, ab_store, seed_empty


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------


def _import_body(track_id: str, playlist_id: str, title: str, native_ids: list[str]):
    """一次「把这个片单导入成一条轨道」的请求，离线（时长已知，不上网补）。"""
    return {
        "action": "append_track",
        "trackId": track_id,
        "enrichDurations": False,
        "playlist": {
            "id": f"yt:{playlist_id}",
            "title": title,
            "url": f"https://www.youtube.com/playlist?list={playlist_id}",
        },
        "videos": [
            {
                "id": f"yt:{n}",
                "title": f"{title} 第 {i + 1} 课",
                "url": f"https://youtu.be/{n}",
                "durationSec": 600,
                "keywords": [],
                "dayLabel": i + 1,
                "sourceName": title,
            }
            for i, n in enumerate(native_ids)
        ],
    }


def _scheduled_video_ids(store: dict) -> list[str]:
    """日历上真正排出来的课，按顺序。幽灵轨道的课不会出现在这里。"""
    return [
        entry["scheduledVideoId"]
        for row in build_schedule(store, horizon_days=60)
        for entry in (row.get("mains") or [])
        if entry.get("scheduledVideoId")
    ]


def _track(tid: str, name: str, queue: list[str]) -> dict:
    return {"id": tid, "name": name, "playlistId": None, "archived": False,
            "rounds": [{"n": 1, "queue": list(queue), "cursor": 0,
                        "done": False, "finishedAt": None}]}


def _store_with_tracks(**queues: list[str]) -> dict:
    """一个只有轨道和视频的 store，`trackOrder` 默认收下全部轨道。"""
    store = models.empty_store()
    store["settings"]["startDate"] = date.today().isoformat()
    for tid, vids in queues.items():
        store["tracks"][tid] = _track(tid, f"{tid} 的片单", vids)
        for vid in vids:
            store["library"]["videos"][vid] = {
                "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[1],
                "title": vid, "url": f"https://youtu.be/{vid}", "durationSec": 600,
                "keywords": [], "dayLabel": None, "sourceName": "",
            }
    store["settings"]["trackOrder"] = list(queues)
    return store


# ---------------------------------------------------------------------------
# 一、幽灵轨道不变量
# ---------------------------------------------------------------------------


def test_importing_a_playlist_puts_the_new_track_into_the_track_order():
    """导入建出来的轨道**必然**在 `trackOrder` 里，而且它的课真的排进了日历。

    这条测试是 `ensure_track` 里那三行 order 维护的**唯一**看守。把它们删掉：
    轨道照样建出来、`/api/library/import` 照样 200、片库页面照样显示——
    只有这里会红。
    """
    with Boot(seed=seed_empty) as app:
        status, body = app.post(
            "/api/library/import",
            _import_body("pl-yoga", "PLyoga", "晨间瑜伽", ["y1", "y2"]),
        )
        assert status == 200, body

        store = app.store()
        assert "pl-yoga" in store["tracks"], store["tracks"]

        # 不变量本身：`tracks` 里的每一条都在 `order` 里，一条不漏。
        assert set(store["tracks"]) <= set(store["settings"]["trackOrder"]), (
            "幽灵轨道：建出来了却没进 trackOrder，排期永远看不到它 —— "
            f"tracks={list(store['tracks'])} trackOrder={store['settings']['trackOrder']}"
        )
        assert store["settings"]["trackOrder"] == ["pl-yoga"]

        # 不变量的**后果**：课真的到得了日历。少了 order 那一步，这里是空的。
        assert _scheduled_video_ids(store) == ["yt:y1", "yt:y2"]


def test_a_track_missing_from_the_track_order_is_silently_dropped():
    """**这就是不变量要防的事**：轨道在 `tracks` 里，不在 `order` 里 → 排期取不到它。

    不抛异常、不打日志、不留任何线索：`build_schedule` 只是不看它。
    `track_progress` 却照样统计它，所以进度条上它还在——用户看到的是
    「有这条轨道、有剩余集数、日历上永远排不到」。
    """
    store = _store_with_tracks(A=["yt:a1", "yt:a2"], C=["yt:c1", "yt:c2"])
    store["settings"]["trackOrder"] = ["A"]          # C 掉出 order = 变成幽灵

    scheduled = _scheduled_video_ids(store)

    assert scheduled == ["yt:a1", "yt:a2"], scheduled
    assert not [v for v in scheduled if v.startswith("yt:c")], "C 竟然排出来了？"
    # 而且一声不吭：C 还在 store 里，进度条还在统计它。
    assert "C" in store["tracks"]
    assert track_progress(store)["C"]["remaining"] == 2


def test_a_second_playlist_becomes_a_second_track_and_both_reach_the_calendar():
    """导入第二个片单 → 两条轨道都在 order 里，日历两条都取得到（交替）。"""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import",
                 _import_body("pl-yoga", "PLyoga", "晨间瑜伽", ["y1", "y2"]))
        app.post("/api/library/import",
                 _import_body("pl-core", "PLcore", "核心力量", ["c1", "c2"]))

        store = app.store()
        assert store["settings"]["trackOrder"] == ["pl-yoga", "pl-core"]
        assert set(store["tracks"]) == {"pl-yoga", "pl-core"}

        scheduled = _scheduled_video_ids(store)
        assert sorted(scheduled) == ["yt:c1", "yt:c2", "yt:y1", "yt:y2"], scheduled
        # 两条轨道交替出课——引擎本来就支持任意条，卡住的从来不是它。
        assert scheduled[0] == "yt:y1" and scheduled[1] == "yt:c1", scheduled


def test_importing_the_same_playlist_twice_does_not_duplicate_the_track_order_entry():
    """重复导入同一个片单：追加队列，不在 order 里留第二份。

    order 允许重复（「练两天 A 再一天 B」就是这么表达的），所以 `ensure_track`
    每次都盲目 append 也不会报错——只会让这条轨道悄悄地出两倍的课。
    """
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import",
                 _import_body("pl-yoga", "PLyoga", "晨间瑜伽", ["y1"]))
        app.post("/api/library/import",
                 _import_body("pl-yoga", "PLyoga", "晨间瑜伽", ["y2"]))

        store = app.store()
        assert store["settings"]["trackOrder"] == ["pl-yoga"]
        assert track_queue(store["tracks"]["pl-yoga"]) == ["yt:y1", "yt:y2"]


# ---------------------------------------------------------------------------
# 二、轨道的名字来自片单
# ---------------------------------------------------------------------------


def test_a_new_track_is_named_after_the_playlist_not_after_its_id():
    """轨道名 = 片单标题。以前是 `"name": track_id`，用户会看到一个内部 id。"""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import",
                 _import_body("pl-yoga", "PLyoga", "晨间瑜伽 30 天", ["y1"]))

        track = app.store()["tracks"]["pl-yoga"]
        assert track["name"] == "晨间瑜伽 30 天", track
        assert track["name"] != track["id"]


def test_without_a_playlist_title_the_track_falls_back_to_its_id():
    """单集导入没有片单标题：退回 id，不是崩溃、也不是一个空名字。"""
    with Boot(seed=seed_empty) as app:
        body = _import_body("pl-single", "x", "", ["s1"])
        body["playlist"] = {}
        status, resp = app.post("/api/library/import", body)
        assert status == 200, resp
        assert app.store()["tracks"]["pl-single"]["name"] == "pl-single"


def test_re_importing_never_renames_a_track_the_user_already_has():
    """轨道已经在了就不改名——用户后来可能自己改过，重导不该把它改回去。"""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import",
                 _import_body("pl-yoga", "PLyoga", "晨间瑜伽", ["y1"]))
        store = app.store()
        store["tracks"]["pl-yoga"]["name"] = "我的晨练"
        models.save_store(store, models.owner_user_id())

        app.post("/api/library/import",
                 _import_body("pl-yoga", "PLyoga", "晨间瑜伽", ["y2"]))
        assert app.store()["tracks"]["pl-yoga"]["name"] == "我的晨练"


# ---------------------------------------------------------------------------
# 三、新 store 是空的，而且不会崩
# ---------------------------------------------------------------------------


def test_a_brand_new_store_has_no_tracks_and_starts_today():
    """新 store：零轨道、空 order、开练日是**今天**。

    `startDate` 以前写死 `2026-07-24`（原主人开练那天）。它必须是「建这个 store
    的那天」，而且是**每次建**都取一遍——写进模块级常量的话，import 时求值一次，
    进程跑过夜就给第二天注册的人发昨天。
    """
    store = models.empty_store()
    assert store["tracks"] == {}
    assert store["settings"]["trackOrder"] == []
    assert store["settings"]["startDate"] == date.today().isoformat()
    assert "FORGE" not in repr(store) and "Level Up" not in repr(store)

    # 不是同一个对象的两次引用：改一份不能动到另一份。
    other = models.empty_store()
    other["tracks"]["X"] = _track("X", "X", [])
    assert models.empty_store()["tracks"] == {}


def test_zero_tracks_does_not_crash_the_schedule_or_the_progress():
    """一条轨道都没有：排期 0 行、进度 0 条，都不抛异常。

    `pull_course` 里有 `order[workout_i % len(order)]`——空 order 会是
    ZeroDivisionError。救它的是 `tracks_exhausted()` 对空集合返回 True 从而提前
    break，这条测试钉的就是那条提前退出。
    """
    store = models.empty_store()
    assert build_schedule(store) == []
    assert track_progress(store) == {}


def test_the_state_endpoint_answers_for_a_user_with_no_tracks():
    """整条 `/api/state` 也要活着——空状态页下一期才做，但接口现在就得能答。"""
    with Boot(seed=seed_empty) as app:
        status, body = app.request("GET", "/api/state")
        assert status == 200, body
        assert body["store"]["tracks"] == {}
        assert body["schedule"] == []
        assert body["progress"] == {}
        assert body["todayRow"] is None


# ---------------------------------------------------------------------------
# 四、已有用户零影响
# ---------------------------------------------------------------------------


def test_an_existing_store_keeps_its_tracks_and_order_through_merge_defaults():
    """owner 那条 `FORGE` 轨道、他的 `trackOrder` 和 `startDate`：一个字节都不许动。

    `merge_defaults` 是读 store 的必经之路（`app/models.py` 的 `load_store`）。
    默认值只能填**缺的键**，绝不能覆盖已有的值——空 `tracks` / 空 `trackOrder`
    /「今天」如果盖了上去，owner 的 81 个视频就会从日历上整个消失。
    """
    existing = ab_store()
    existing["tracks"]["A"]["rounds"][0]["queue"] = ["yt:a1", "yt:a2"]
    existing["tracks"]["B"]["rounds"][0]["queue"] = ["yt:b1"]
    existing["days"]["2026-08-01"] = {"date": "2026-08-01", "status": "completed",
                                      "extras": [], "note": "练过了"}
    before = deepcopy(existing)

    merged = models.merge_defaults(existing)

    assert merged["tracks"] == before["tracks"], "已有轨道被默认值动了"
    assert merged["tracks"]["A"]["name"] == "FORGE"
    assert merged["settings"]["trackOrder"] == ["B", "A"]
    assert merged["settings"]["startDate"] == "2026-07-24", "开练日被改成今天了"
    assert merged["days"] == before["days"]


def test_an_existing_store_survives_a_full_save_load_round_trip():
    """不只是内存里的合并：存进库再读出来，轨道和 order 还是原样。"""
    with Boot(seed=seed_empty) as app:
        existing = ab_store()
        existing["tracks"]["A"]["rounds"][0]["queue"] = ["yt:a1", "yt:a2"]
        models.save_store(existing, models.owner_user_id())

        loaded = models.load_store(models.owner_user_id())
        assert loaded["tracks"]["A"] == {
            "id": "A", "name": "FORGE", "playlistId": None, "archived": False,
            "rounds": [{"n": 1, "queue": ["yt:a1", "yt:a2"], "cursor": 0,
                        "done": False, "finishedAt": None}]}
        assert loaded["tracks"]["B"]["name"] == "Level Up → HIIT Hard"
        assert loaded["settings"]["trackOrder"] == ["B", "A"]
        assert loaded["settings"]["startDate"] == "2026-07-24"
