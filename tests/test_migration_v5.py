"""v4 → v5：`tracks[*].history` 的裸 id 也要加来源前缀——v3 漏掉的那一处。

## 这笔债当初被判成「无害」，判错了

migration v3（`migrate_namespace_video_ids`）给 `library.videos`、
`library.playlists`、`days[*].mainOverrideVideoId`、`days[*].extras` 和
`tracks[*].queue` 的 id 都加了来源前缀，**唯独没有遍历 `tracks[*].history`**。
spec §10 和交接文档 §8 把它记成「不清理 history 的无前缀 id，它不影响本期任何
断言」——**前半句是事实，后半句是错的**。

`build_history_rows` 拿 `h["videoId"]` 去 `video_view(store, vid)` 查库
（`app/schedule.py`）。裸 id 在库里必然查不到（库里的键全带前缀），而
`video_view` 查不到时**现编一个占位**：`title` 就是 id 本身，`url` 由 id 拼出来，
`durationSec` 是 `None`、`keywords` / `dayLabel` / `sourceName` 全空。于是

* 标题退化成一串乱码 id ——用户看到的就是这个；
* 时长是 0，周 / 月统计里那几天白练；
* `displayLabel` 拿不到 `Level Up Day1` 这种标签，也退化成 id。

用户报的原话是「7月14-22日的课，是没有取到完整的视频标题和链接的，名称也显示
错误」。真实库副本实测：9 条历史行 9 条全中。**「链接」那半其实是好的**——
拼出来的 `watch?v=<id>` 对 YouTube id 恰好能打开，坏的是标题和时长。

## 所以这次修的是数据

日历的**行数、日期、kind、status、completed、completedAt、归属轨道**一列都不许
变——那几列是「这一天练没练」，迁移不该有意见。会变的只有「查得到了」：标题、
时长、`displayLabel`，以及跟着回来的周 / 月**时长**。

**节数不变**：占位也是一节课（`mains` 非空），所以那几天一直算在
`sessions` / `mainSessions` 里，只是时长记成 0。这比「那几天完全没进统计」轻。
两头都钉在下面（`test_the_calendar_structure_does_not_move` 和
`test_the_history_rows_stop_showing_raw_ids`）。
"""

from copy import deepcopy

from app.migrations import STORE_VERSION, run_migrations
from app.schedule import build_history_rows, build_schedule


def v4_store():
    """一份 v4 的 store：库里是带前缀的 id，history 里是裸 id（真实库的形状）。"""
    return {
        "version": 4,
        "settings": {"startDate": "2026-07-24", "trackOrder": ["B", "A"]},
        "library": {
            "videos": {
                "yt:a1": {"id": "yt:a1", "provider": "yt", "nativeId": "a1",
                          "title": "A 第一节", "url": "https://youtu.be/a1",
                          "durationSec": 800, "keywords": [], "dayLabel": 1,
                          "sourceName": "FORGE", "playlistId": "yt:PLa"},
                "yt:a2": {"id": "yt:a2", "provider": "yt", "nativeId": "a2",
                          "title": "A 第二节", "url": "https://youtu.be/a2",
                          "durationSec": 900, "keywords": [], "dayLabel": 2,
                          "sourceName": "FORGE", "playlistId": "yt:PLa"},
                "yt:h1": {"id": "yt:h1", "provider": "yt", "nativeId": "h1",
                          "title": "历史第一节", "url": "https://youtu.be/h1",
                          "durationSec": 1200, "keywords": [], "dayLabel": 1,
                          "sourceName": "NEW LEVEL UP", "playlistId": "yt:PLb"},
                "yt:e1": {"id": "yt:e1", "provider": "yt", "nativeId": "e1",
                          "title": "核心加练", "url": "https://youtu.be/e1",
                          "durationSec": 420, "keywords": [], "dayLabel": None,
                          "sourceName": ""},
            },
            "playlists": {
                "yt:PLa": {"id": "yt:PLa", "title": "FORGE", "url": "u",
                           "videoIds": ["yt:a1", "yt:a2"]},
                "yt:PLb": {"id": "yt:PLb", "title": "NEW LEVEL UP", "url": "u",
                           "videoIds": ["yt:h1"]},
            },
        },
        "tracks": {
            "A": {
                "id": "A", "name": "FORGE", "playlistId": "yt:PLa", "archived": False,
                "rounds": [{"n": 1, "queue": ["yt:a1", "yt:a2"], "cursor": 0,
                            "done": False, "finishedAt": None}],
                # ← v3 没碰这里，所以裸 id 一直留着
                "history": [{"date": "2026-07-14", "videoId": "h1", "completed": True}],
            },
            "B": {
                "id": "B", "name": "Level Up → HIIT Hard", "playlistId": None,
                "archived": False,
                "rounds": [{"n": 1, "queue": [], "cursor": 0,
                            "done": False, "finishedAt": None}],
                "history": [{"date": "2026-07-15", "videoId": "h1",
                             "completed": True,
                             "extras": [{"id": "e1", "videoId": "e1",
                                         "title": "核心加练", "durationSec": 420}]}],
            },
        },
        "days": {},
    }


def _history_by_date(store):
    return {r["date"]: r for r in build_history_rows(store)}


def _structure(store):
    """日历的「骨架」：哪一天、什么性质、练没练。迁移不许动这几列。"""
    return [
        (r["date"], r["kind"], r["status"], r.get("completed"),
         r.get("completedAt"), r.get("trackId"), r.get("fromHistory"))
        for r in build_schedule(store)
    ]


# ---------------------------------------------------------------------------
# 一、病象：迁移之前，历史行拿不到视频
# ---------------------------------------------------------------------------


def test_before_the_migration_history_rows_show_the_raw_id():
    """这条测试描述的是**用户看到的那个 bug**，不是内部细节。

    注意它到底坏在哪：`video_view()` 查不到时并不返回 `None`，而是**现编一个
    占位**（`title` = id 本身，`url` 由 id 拼出来，`durationSec` 是 `None`）。
    所以坏掉的是**标题和时长**，链接反而是对的——那些 id 恰好都是 YouTube 的，
    拼出来的 `watch?v=` 能打开。用户报的「没有取到完整的视频标题和链接」里，
    「标题」是真的，「链接」是他从一串乱码标题上做的合理推断。

    占位还意味着 `mains` 是**非空**的（一节课），所以周 / 月统计里那几天的
    **节数一直是对的**，只有时长是 0。这条比「那几天完全没算进统计」轻，
    修法不变，但报告里不能把它说大。
    """
    store = v4_store()
    row = _history_by_date(store)["2026-07-14"]
    assert row["main"]["title"] == "h1", "标题没退化成 id？那这笔债已经不在了"
    assert row["main"]["durationSec"] is None
    assert row["displayLabel"] == "h1", row["displayLabel"]
    assert len(row["mains"]) == 1, "占位也是一节课，节数口径没坏"


def test_the_history_rows_stop_showing_raw_ids():
    store = v4_store()
    run_migrations(store)
    row = _history_by_date(store)["2026-07-14"]
    assert row["main"] is not None
    assert row["main"] is store["library"]["videos"]["yt:h1"], "拿到的还是占位"
    assert row["main"]["title"] == "历史第一节"
    assert row["main"]["url"] == "https://youtu.be/h1"
    assert row["main"]["durationSec"] == 1200
    assert row["scheduledVideoId"] == "yt:h1"
    assert row["displayLabel"] == "Level Up Day1", row["displayLabel"]


def test_history_extras_are_namespaced_too():
    """v3 处理了 `days[*].extras`，`history[*].extras` 是同一个漏洞的另一半。"""
    store = v4_store()
    run_migrations(store)
    extras = _history_by_date(store)["2026-07-15"]["extras"]
    assert [e["id"] for e in extras] == ["yt:e1"]
    assert extras[0]["title"] == "核心加练"


# ---------------------------------------------------------------------------
# 二、修的是数据，不是行为
# ---------------------------------------------------------------------------


def test_the_calendar_structure_does_not_move():
    """行数、日期、kind、status、完成状态、归属轨道——一列都不许变。"""
    store = v4_store()
    before = _structure(store)
    run_migrations(store)
    assert _structure(store) == before
    assert len(before) > 2


def test_what_does_change_is_exactly_the_lookup():
    """变的只有「查得到了」这件事，而且它必须真的变——否则这次迁移是空转。"""
    store = v4_store()
    before = {r["date"]: (r["main"], r["displayLabel"])
              for r in build_history_rows(store)}
    run_migrations(store)
    after = {r["date"]: (r["main"], r["displayLabel"])
             for r in build_history_rows(store)}
    assert set(before) == set(after)
    assert all(before[d] != after[d] for d in before), before


# ---------------------------------------------------------------------------
# 三、幂等 / 不二次加前缀 / 不碰别的来源
# ---------------------------------------------------------------------------


def test_is_idempotent():
    store = v4_store()
    run_migrations(store)
    once = deepcopy(store)
    assert run_migrations(store) is None
    assert store == once
    assert store["version"] == STORE_VERSION


def test_already_namespaced_history_ids_are_left_alone():
    """半迁移过的库不许迁出 `yt:yt:h1` 来。"""
    store = v4_store()
    store["tracks"]["A"]["history"][0]["videoId"] = "yt:h1"
    run_migrations(store)
    assert store["tracks"]["A"]["history"][0]["videoId"] == "yt:h1"


def test_a_bilibili_history_id_is_not_relabelled_as_youtube():
    """带前缀就是带前缀，不管是哪个来源——判据是分隔符，不是「像不像 yt」。"""
    store = v4_store()
    store["tracks"]["A"]["history"][0]["videoId"] = "bili:BV1xx411c7mD"
    run_migrations(store)
    assert store["tracks"]["A"]["history"][0]["videoId"] == "bili:BV1xx411c7mD"


def test_a_v2_store_gets_the_history_fixed_on_the_way_through():
    """从 v2 一路迁上来的 store，history 也得是对的——不能只有 v4 那一档管。"""
    store = v4_store()
    store["version"] = 2
    store["library"]["videos"] = {
        k.split(":", 1)[1]: {**v, "id": k.split(":", 1)[1],
                             "playlistId": (v.get("playlistId") or "").split(":", 1)[-1]
                             or None}
        for k, v in store["library"]["videos"].items()
    }
    store["library"]["playlists"] = {
        k.split(":", 1)[1]: {**v, "id": k.split(":", 1)[1],
                             "videoIds": [i.split(":", 1)[1] for i in v["videoIds"]]}
        for k, v in store["library"]["playlists"].items()
    }
    for track in store["tracks"].values():
        track["queue"] = [i.split(":", 1)[1] for i in track["rounds"][0]["queue"]]
        track["cursor"] = 0
        del track["rounds"]

    run_migrations(store)
    assert store["version"] == STORE_VERSION
    assert store["tracks"]["A"]["history"][0]["videoId"] == "yt:h1"
    assert _history_by_date(store)["2026-07-14"]["main"] is not None


def test_a_history_entry_without_a_video_is_left_alone():
    """半截数据不该让迁移炸掉——`build_history_rows` 自己也是跳过它的。"""
    store = v4_store()
    store["tracks"]["A"]["history"].append({"date": "2026-07-13", "completed": True})
    run_migrations(store)
    assert store["tracks"]["A"]["history"][-1] == {"date": "2026-07-13",
                                                   "completed": True}
