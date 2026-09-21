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


## store v6 之后

v6（`migrate_history_into_days`）把 `history` 并成了普通的日记录，
`build_history_rows` 连同 `history` 一起退场。v5 这一步仍在迁移链上，而且**顺序是
要紧的**：v6 把历史的 id 原样抄进 `days[*].mainOverrideVideoId`，v5 没先跑，
抄进去的就是裸 id，那几天照样显示乱码。所以下面分两种测法：

* v5 这一步本身（前缀加得对不对、幂等、不碰别的来源）直接调
  `migrate_history_video_ids`，看的是历史条目；
* 用户看得见的结果走完整条迁移链，看的是那几天的日历行。

删掉的三条（`test_before_the_migration_history_rows_show_the_raw_id`、
`test_the_calendar_structure_does_not_move`、`test_what_does_change_is_exactly_the_lookup`）
比的都是 `build_history_rows` 渲染出来的行：渲染器没了，「迁移前」那一侧已经无从
渲染；「日历骨架不变」在 v6 里也不再成立（那几天从占课表的历史行变成了自定义主课，
这正是 v6 的本意，由 `tests/test_migration_v6.py` 钉着）。

P6 删了轨道：用户看得见的结果仍然走迁移链，但只走到 v6（`run_migrations(stop_at=6)`），
按 v6 当时的规则读日历（冻结的旧引擎 `app/legacy_tracks.py`）。
"""

from copy import deepcopy

from app.legacy_tracks import build_forward_schedule as build_schedule
from app.migrations import migrate_history_video_ids, run_migrations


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


def _rows_by_date(store):
    return {r["date"]: r for r in build_schedule(store)}


# ---------------------------------------------------------------------------
# 一、那几天终于查得到视频（走完整条迁移链，v6 之后它们是普通日子）
# ---------------------------------------------------------------------------


def test_the_history_rows_stop_showing_raw_ids():
    store = v4_store()
    run_migrations(store, stop_at=6)
    assert store["days"]["2026-07-14"]["mainOverrideVideoId"] == "yt:h1", \
        "v6 抄进日记录的必须是 v5 加过前缀的 id"
    row = _rows_by_date(store)["2026-07-14"]
    assert row["main"] is not None
    assert row["main"] is store["library"]["videos"]["yt:h1"], "拿到的还是占位"
    assert row["main"]["title"] == "历史第一节"
    assert row["main"]["url"] == "https://youtu.be/h1"
    assert row["main"]["durationSec"] == 1200
    # P6-B：标签用的是片单的名字（这里没起短名字，所以是 `sourceName` 原样）。
    # 从前这里是「Level Up」——那是 `short_source_name` 里写死的一张映射表，
    # 只对原主人那三个片单成立，P6-B 换成用户可编辑的 `displayName` 之后删了。
    assert row["displayLabel"] == "NEW LEVEL UP Day1", row["displayLabel"]


def test_history_extras_are_namespaced_too():
    """v3 处理了 `days[*].extras`，`history[*].extras` 是同一个漏洞的另一半。"""
    store = v4_store()
    run_migrations(store, stop_at=6)
    extras = _rows_by_date(store)["2026-07-15"]["extras"]
    assert [e["id"] for e in extras] == ["yt:e1"]
    assert extras[0]["title"] == "核心加练"


# ---------------------------------------------------------------------------
# 三、幂等 / 不二次加前缀 / 不碰别的来源
# ---------------------------------------------------------------------------


def test_is_idempotent():
    store = v4_store()
    run_migrations(store, stop_at=6)
    once = deepcopy(store)
    assert run_migrations(store, stop_at=6) is None
    assert store == once
    assert store["version"] == 6


def test_already_namespaced_history_ids_are_left_alone():
    """半迁移过的库不许迁出 `yt:yt:h1` 来。"""
    store = v4_store()
    store["tracks"]["A"]["history"][0]["videoId"] = "yt:h1"
    migrate_history_video_ids(store)
    assert store["tracks"]["A"]["history"][0]["videoId"] == "yt:h1"


def test_a_bilibili_history_id_is_not_relabelled_as_youtube():
    """带前缀就是带前缀，不管是哪个来源——判据是分隔符，不是「像不像 yt」。"""
    store = v4_store()
    store["tracks"]["A"]["history"][0]["videoId"] = "bili:BV1xx411c7mD"
    migrate_history_video_ids(store)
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

    run_migrations(store, stop_at=6)
    assert store["version"] == 6
    assert store["days"]["2026-07-14"]["mainOverrideVideoId"] == "yt:h1"
    assert _rows_by_date(store)["2026-07-14"]["main"]["title"] == "历史第一节"


def test_a_history_entry_without_a_video_is_left_alone():
    """半截数据不该让迁移炸掉——当年的 `build_history_rows` 自己也是跳过它的。
    v6 不把它编成一天，原样放进 `historyConflicts`。"""
    store = v4_store()
    store["tracks"]["A"]["history"].append({"date": "2026-07-13", "completed": True})
    migrate_history_video_ids(store)
    assert store["tracks"]["A"]["history"][-1] == {"date": "2026-07-13",
                                                   "completed": True}
    run_migrations(store, stop_at=6)
    assert "2026-07-13" not in store["days"]
    kept = store["tracks"]["A"]["historyConflicts"]
    assert [{k: v for k, v in h.items() if k != "reason"} for h in kept] == \
        [{"date": "2026-07-13", "completed": True}]
