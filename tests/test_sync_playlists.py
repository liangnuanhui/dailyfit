"""P7-A：同步片单 + 手动排序 + §3.4 那笔债（`docs/plans/2026-09-22-p7-sync-and-review.md`）。

五节，按「哪一条错了最贵」排：

1. **同步的四种差异**（spec §3.2 那张表）：加、改、顺序、没了。
2. **护栏**：空结果不当删除、退化标题不许覆盖好标题、成批移除要点头。
   这一节是这个文件存在的主要理由——同步是仓库里唯一会删 `videoIds` 的写路径。
3. **排课顺序**（spec §3.3）：没手动排过一个字不变；排过就整份走手动顺序；
   官方序号存下来但**不参与排课**。
4. **§3.4 那笔债**：认片单先认 `playlistId`，认不到退回 `sourceName`，
   而且**绝不**按 id 去各个片单的 `videoIds` 里搜。
5. **两段式和失败可见**：HTTP 层的慢调用在锁外、失败留痕、dry-run 不写。
"""

from __future__ import annotations

from app import models
from app.api import library as library_routes
from app.providers import ParseError
from app.schedule import (
    build_schedule,
    manual_order,
    playlist_progress,
    playlist_sequence,
    series_display_name,
)
from app.sync_playlists import (
    SyncError,
    bulk_removal_limit,
    describe,
    plan_sync,
    record_failure,
    sync_playlist,
)
from tests.boot import Boot, lock_is_free, patched
from tests.playlist_store import add_playlist, d, new_store, video

PID = "yt:PL1"


def _store(ids: list[str] | None = None, *, days: bool = True) -> dict:
    store = new_store(-3)
    add_playlist(store, PID, ids or ["yt:v1", "yt:v2", "yt:v3"], title="老标题", days=days)
    return store


def _parsed(ids: list[str], *, title: str = "老标题",
            titles: dict[str, str] | None = None,
            durations: dict[str, int | None] | None = None) -> dict:
    titles = titles or {}
    durations = durations or {}
    return {
        "type": "playlist",
        "playlistId": PID,
        "title": title,
        "url": "https://www.youtube.com/playlist?list=PL1",
        "videos": [
            {"id": vid,
             "title": titles.get(vid, vid.upper()),
             "durationSec": durations.get(vid, 600)}
            for vid in ids
        ],
    }


# ---------------------------------------------------------------------------
# 一、四种差异（spec §3.2 那张表逐行）
# ---------------------------------------------------------------------------


def test_a_video_youtube_added_gets_appended_to_the_playlist():
    store = _store()
    plan = sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3", "yt:v4"]))
    assert [row["id"] for row in plan["added"]] == ["yt:v4"]
    assert store["library"]["playlists"][PID]["videoIds"] == [
        "yt:v1", "yt:v2", "yt:v3", "yt:v4"]
    assert store["library"]["videos"]["yt:v4"]["title"] == "YT:V4"


def test_a_changed_title_overwrites_and_re_extracts_the_day_number():
    """spec §3.2 第二行：标题变了就**重新抽一次** `dayLabel`。"""
    store = _store()
    store["library"]["videos"]["yt:v2"]["dayLabel"] = 2
    plan = sync_playlist(store, PID, _parsed(
        ["yt:v1", "yt:v2", "yt:v3"], titles={"yt:v2": "Day 9 挪到第九天了"}))
    assert [row["id"] for row in plan["updated"]] == ["yt:v2"]
    assert store["library"]["videos"]["yt:v2"]["dayLabel"] == 9
    assert store["library"]["videos"]["yt:v2"]["title"] == "Day 9 挪到第九天了"
    # 没变的那两节：`dayLabel` 一个字不许碰。凭空重算等于拿显示逻辑改排课。
    assert store["library"]["videos"]["yt:v1"]["dayLabel"] == 1


def test_a_changed_duration_overwrites_but_an_unchanged_one_is_not_an_update():
    store = _store()
    plan = sync_playlist(store, PID, _parsed(
        ["yt:v1", "yt:v2", "yt:v3"], durations={"yt:v3": 1800}))
    assert [row["id"] for row in plan["updated"]] == ["yt:v3"]
    assert store["library"]["videos"]["yt:v3"]["durationSec"] == 1800
    assert store["library"]["videos"]["yt:v1"]["durationSec"] == 600


def test_the_official_index_is_stored_for_every_course():
    """spec §3.3：官方序号**存下来**（线上 81 条里 0 条有值，交接文档 §8 那条债）。"""
    store = _store()
    sync_playlist(store, PID, _parsed(["yt:v3", "yt:v1", "yt:v2"]))
    got = {vid: store["library"]["videos"][vid]["playlistIndex"]
           for vid in ("yt:v1", "yt:v2", "yt:v3")}
    assert got == {"yt:v3": 1, "yt:v1": 2, "yt:v2": 3}


def test_a_video_gone_from_youtube_leaves_the_playlist_but_keeps_its_record():
    """spec §3.2.1：从 `videoIds` 里移除，`library.videos` 那条**保留**。

    已固定的日子记的是 `{playlistId, videoId}`，标题和时长要靠片库里那条记录显示。
    删掉它，日历上那一天就只剩一串 id。
    """
    store = _store()
    plan = sync_playlist(store, PID, _parsed(["yt:v1", "yt:v3"]))
    assert [row["id"] for row in plan["removed"]] == ["yt:v2"]
    assert store["library"]["playlists"][PID]["videoIds"] == ["yt:v1", "yt:v3"]
    assert store["library"]["videos"]["yt:v2"]["title"] == "YT:V2"


def test_removing_a_course_shrinks_the_round_and_that_is_the_point():
    """「一遍」的总节数跟着变小 —— spec §3.2.1 说这是应有后果，不是 bug。"""
    store = _store(["yt:v1", "yt:v2", "yt:v3", "yt:v4"])
    before = [c["total"] for c in playlist_progress(store) if c["id"] == PID][0]
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"]))
    after = [c["total"] for c in playlist_progress(store) if c["id"] == PID][0]
    assert (before, after) == (4, 3)


def test_removing_a_course_also_drops_it_from_excluded_and_from_the_manual_order():
    store = _store(["yt:v1", "yt:v2", "yt:v3"])
    store["library"]["playlists"][PID]["excluded"] = ["yt:v2"]
    store["library"]["playlists"][PID]["order"] = ["yt:v3", "yt:v2", "yt:v1"]
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v3"]))
    playlist = store["library"]["playlists"][PID]
    assert playlist["excluded"] == []
    assert playlist["order"] == ["yt:v3", "yt:v1"]


def test_a_course_in_videoids_without_a_library_record_gets_one():
    """线上 `yt:ptjqXKyhOwY` 的形状：在 `videoIds` 里，片库里没有记录。

    **这不是「YouTube 上没了」**——实测（2026-09-22，yt-dlp 拉线上那四个片单）它
    还好好地在 YouTube 上，标题「28 DAY CHALLENGE - HIIT IT HARD the comeback…」、
    488 秒。所以同步的正确结果是**补一条记录**，不是移除它。spec §2.3 ③ / §5 第 4 条
    「它在 YouTube 上取不到，第一次检查就会被移除」是错的，见 spec 的修订记录。
    """
    store = _store(["yt:v1", "yt:v2"])
    store["library"]["playlists"][PID]["videoIds"].append("yt:ghost")
    assert "yt:ghost" not in store["library"]["videos"]
    plan = sync_playlist(store, PID, _parsed(
        ["yt:v1", "yt:v2", "yt:ghost"], titles={"yt:ghost": "28 DAY CHALLENGE"}))
    assert [row["id"] for row in plan["recorded"]] == ["yt:ghost"]
    assert plan["removed"] == []
    assert store["library"]["videos"]["yt:ghost"]["title"] == "28 DAY CHALLENGE"
    assert "yt:ghost" in store["library"]["playlists"][PID]["videoIds"]


def test_a_renamed_playlist_gets_the_new_title_but_keeps_the_users_short_name():
    store = _store()
    store["library"]["playlists"][PID]["displayName"] = "力量"
    plan = sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"], title="新标题"))
    assert plan["titleChanged"] is True
    assert store["library"]["playlists"][PID]["title"] == "新标题"
    assert store["library"]["playlists"][PID]["displayName"] == "力量"


def test_syncing_an_identical_playlist_changes_nothing_and_says_so():
    """内容一样就是一样。**但第一次同步还要补官方序号，那也要说一句。**

    线上 81 条视频里 0 条有 `playlistIndex`（spec §2.1），所以第一次同步每个片单都
    会写一批序号——这是一次真的写库，让它看起来像「什么都没做」就是另一种静默。
    """
    store = _store()
    before = {k: v for k, v in store["library"]["playlists"][PID].items()}
    plan = plan_sync(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"]))
    assert plan["changed"] is False
    assert plan["reindexed"] == 3
    assert "顺手补上 3 条官方序号" in describe(plan)
    assert store["library"]["playlists"][PID] == before

    # 序号也已经补过之后：真的一个字都不用改。
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"]))
    again = plan_sync(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"]))
    assert (again["changed"], again["reindexed"]) == (False, 0)
    assert describe(again) == "和 YouTube 上一模一样，没什么要改的"


# ---------------------------------------------------------------------------
# 二、护栏（spec §6.1）—— 这个文件存在的主要理由
# ---------------------------------------------------------------------------


def test_an_empty_parse_result_is_a_failure_not_a_mass_deletion():
    """空结果绝不解释成「YouTube 上这个片单被清空了」。

    配额用完、网络抖动、`playlistItems` 翻页翻了一半，都可能长成一个空列表。
    把它当成「删掉全部 29 节」是这一期最贵的一种错。
    """
    store = _store()
    try:
        plan_sync(store, PID, _parsed([]))
    except SyncError as e:
        assert "一条视频都没返回" in str(e), e
    else:
        raise AssertionError("空结果被当成了一次合法的同步")
    assert store["library"]["playlists"][PID]["videoIds"] == ["yt:v1", "yt:v2", "yt:v3"]


def test_a_degenerate_title_never_overwrites_a_good_one():
    """`youtube._api_playlist` 对「`playlistItems` 列了、`videos.list` 不给详情」的
    条目会产出 `title = 裸 id`、`durationSec = None`（私享 / 已删除）。

    **那不是新标题**。挡不住这种退化值，一次同步就能把 81 条好标题换成 81 串 id。
    """
    store = _store()
    store["library"]["videos"]["yt:v2"]["title"] = "很好的标题"
    plan = sync_playlist(store, PID, _parsed(
        ["yt:v1", "yt:v2", "yt:v3"],
        titles={"yt:v2": "yt:v2"}, durations={"yt:v2": None}))
    assert plan["updated"] == []
    assert store["library"]["videos"]["yt:v2"]["title"] == "很好的标题"
    assert store["library"]["videos"]["yt:v2"]["durationSec"] == 600


def test_a_bare_native_id_as_the_title_is_degenerate_too():
    """API 给的是**裸** id（`v2`），不是带前缀的（`yt:v2`）。两种都要挡。"""
    store = _store()
    store["library"]["videos"]["yt:v2"]["title"] = "很好的标题"
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"],
                                      titles={"yt:v2": "v2"}))
    assert store["library"]["videos"]["yt:v2"]["title"] == "很好的标题"


def test_bulk_removal_is_flagged_but_a_normal_one_is_not():
    assert bulk_removal_limit(29) == 14
    assert bulk_removal_limit(4) == 3      # 小片单的下限是 3，不是 2
    store = _store([f"yt:v{i}" for i in range(1, 11)])
    assert plan_sync(store, PID, _parsed([f"yt:v{i}" for i in range(1, 9)]))[
        "bulkRemoval"] is False
    assert plan_sync(store, PID, _parsed(["yt:v1", "yt:v2"]))["bulkRemoval"] is True


def test_a_playlist_that_is_not_in_the_library_is_a_sync_error():
    try:
        plan_sync(_store(), "yt:PLnope", _parsed(["yt:v1"]))
    except SyncError as e:
        assert "没有这个片单" in str(e), e
    else:
        raise AssertionError("同步了一个片库里没有的片单")


def test_sync_claims_a_missing_playlist_id_but_never_steals_one():
    """一个视频理论上能属于多个片单，所以只在缺的时候认领它。"""
    store = _store()
    store["library"]["videos"]["yt:v1"]["playlistId"] = "yt:PLother"
    store["library"]["videos"]["yt:v2"]["playlistId"] = None
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"]))
    assert store["library"]["videos"]["yt:v1"]["playlistId"] == "yt:PLother"
    assert store["library"]["videos"]["yt:v2"]["playlistId"] == PID


# ---------------------------------------------------------------------------
# 三、排课顺序（spec §3.3）
# ---------------------------------------------------------------------------


def test_a_playlist_nobody_ordered_by_hand_still_sorts_by_day_number():
    """**P6 那条规则一个字没改**，这是 P7-A 的第一条验收。"""
    store = _store(["yt:v3", "yt:v1", "yt:v2"])
    for i, vid in enumerate(["yt:v3", "yt:v1", "yt:v2"], start=1):
        store["library"]["videos"][vid]["dayLabel"] = {"yt:v1": 1, "yt:v2": 2, "yt:v3": 3}[vid]
    assert manual_order(store["library"]["playlists"][PID]) == []
    assert playlist_sequence(store, PID) == ["yt:v1", "yt:v2", "yt:v3"]


def test_the_official_index_is_not_a_sort_key():
    """存下来了，但**不拿它排课**：线上 FORGE 的官方第 1 条是 Day 24。"""
    store = _store(["yt:v1", "yt:v2", "yt:v3"])
    sync_playlist(store, PID, _parsed(["yt:v3", "yt:v2", "yt:v1"]))
    assert [store["library"]["videos"][v]["playlistIndex"]
            for v in ("yt:v1", "yt:v2", "yt:v3")] == [3, 2, 1]
    assert playlist_sequence(store, PID) == ["yt:v1", "yt:v2", "yt:v3"]


def test_a_manual_order_wins_over_the_day_numbers_entirely():
    """**整份**手动顺序，不是逐条插队（spec §3.3，用户原话「我自己排就可以」）。"""
    store = _store()
    store["library"]["playlists"][PID]["order"] = ["yt:v2", "yt:v3", "yt:v1"]
    assert playlist_sequence(store, PID) == ["yt:v2", "yt:v3", "yt:v1"]


def test_a_playlist_with_no_day_numbers_at_all_can_be_ordered_by_hand():
    """线上 PROJECT ROX 的形状：10 节一个 Day 数字都没有（spec §2.3 ②）。"""
    store = _store([f"yt:r{i}" for i in range(1, 11)], days=False)
    assert all(store["library"]["videos"][f"yt:r{i}"]["dayLabel"] is None
               for i in range(1, 11))
    want = [f"yt:r{i}" for i in (5, 1, 9, 3, 7, 2, 10, 4, 8, 6)]
    store["library"]["playlists"][PID]["order"] = want
    assert playlist_sequence(store, PID) == want


def test_courses_the_manual_order_never_heard_of_go_to_the_end():
    """同步之后新接进来的那几节：手动顺序里没有它们，接在末尾、保持 `videoIds` 的先后。"""
    store = _store(["yt:v1", "yt:v2", "yt:v3"])
    store["library"]["playlists"][PID]["order"] = ["yt:v3", "yt:v1", "yt:v2"]
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3", "yt:v4", "yt:v5"]))
    assert playlist_sequence(store, PID) == [
        "yt:v3", "yt:v1", "yt:v2", "yt:v4", "yt:v5"]


def test_a_manual_order_still_respects_the_unchecked_courses():
    store = _store()
    store["library"]["playlists"][PID]["order"] = ["yt:v2", "yt:v3", "yt:v1"]
    store["library"]["playlists"][PID]["excluded"] = ["yt:v3"]
    assert playlist_sequence(store, PID) == ["yt:v2", "yt:v1"]
    # 片库那张清单要连取消勾选的一起排，位置不变（P6-B）。
    assert playlist_sequence(store, PID, include_excluded=True) == [
        "yt:v2", "yt:v3", "yt:v1"]


def test_the_manual_order_actually_moves_the_courses_on_the_calendar():
    """spec §6 验收第 4 条：排一个顺序，打开跟练，排课就是那个顺序。"""
    store = _store([f"yt:r{i}" for i in range(1, 11)], days=False)
    want = [f"yt:r{i}" for i in (10, 9, 8, 7, 6, 5, 4, 3, 2, 1)]
    store["library"]["playlists"][PID]["order"] = want
    rows = [r for r in build_schedule(store) if r["kind"] == "workout"][:10]
    assert [(r["main"] or {}).get("id") for r in rows] == want


def test_the_progress_card_says_whether_this_playlist_was_ordered_by_hand():
    store = _store()
    assert [c["manualOrder"] for c in playlist_progress(store) if c["id"] == PID] == [False]
    store["library"]["playlists"][PID]["order"] = ["yt:v2", "yt:v1", "yt:v3"]
    assert [c["manualOrder"] for c in playlist_progress(store) if c["id"] == PID] == [True]


# ---------------------------------------------------------------------------
# 四、§3.4 那笔债：认片单先认 id
# ---------------------------------------------------------------------------


def test_a_renamed_playlist_no_longer_loses_the_short_name():
    """这笔债的原样复现：片单在 YouTube 上改了名，老视频的 `sourceName` 还是旧标题。

    改前：标签退回「旧标题的截断」。改后：认 `playlistId`，用户起的短名字还在。
    """
    store = _store()
    playlist = store["library"]["playlists"][PID]
    playlist["displayName"] = "力量"
    store["library"]["videos"]["yt:v1"]["playlistId"] = PID
    store["library"]["videos"]["yt:v1"]["sourceName"] = "老标题"
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v2", "yt:v3"], title="改了名的新标题"))
    assert store["library"]["videos"]["yt:v1"]["sourceName"] == "老标题"  # 没刷新，不需要
    assert series_display_name(store, store["library"]["videos"]["yt:v1"]) == "力量"


def test_a_course_with_no_playlist_id_falls_back_to_the_source_name():
    """线上 7 条没有 `playlistId` 的视频仍然走 `sourceName`（spec §3.4）。"""
    store = _store()
    store["library"]["playlists"][PID]["displayName"] = "力量"
    v = {"id": "yt:old", "playlistId": None, "sourceName": "老标题"}
    assert series_display_name(store, v) == "力量"
    v2 = {"id": "yt:old2", "sourceName": "FitnessBlender"}
    assert series_display_name(store, v2) == "FitnessBlender"


def test_a_course_in_videoids_with_no_record_grows_no_playlist_label():
    """债务表那句警告：**别按 id 去各个片单的 `videoIds` 里搜**。

    加练、片库里根本没有记录的视频，不该因为恰好躺在某个片单的 `videoIds` 里就
    凭空长出一个片单标签——那正好盖住「这节课取不到标题」这件事。
    """
    store = _store()
    store["library"]["playlists"][PID]["videoIds"].append("yt:ghost")
    # `video_view` 对片库里没有的视频现编一个占位：没有 `playlistId`、`sourceName` 空。
    placeholder = {"id": "yt:ghost", "title": "yt:ghost", "sourceName": ""}
    assert series_display_name(store, placeholder) == ""
    assert series_display_name(store, {"id": "yt:extra", "sourceName": "加练"}) == "加练"


def test_a_playlist_id_pointing_at_a_deleted_playlist_falls_back_too():
    store = _store()
    store["library"]["playlists"][PID]["displayName"] = "力量"
    v = {"id": "yt:x", "playlistId": "yt:PLgone", "sourceName": "老标题"}
    assert series_display_name(store, v) == "力量"
    v2 = {"id": "yt:y", "playlistId": "yt:PLgone", "sourceName": ""}
    assert series_display_name(store, v2) == ""


# ---------------------------------------------------------------------------
# 五、失败留痕 + 两段式（spec §3.5、§6.1）
# ---------------------------------------------------------------------------


def test_a_failure_is_written_into_the_library_not_swallowed():
    """网络不通 / 配额用完要留痕：**不能静默跳过一个月**（spec §3.5）。"""
    store = _store()
    row = record_failure(store, PID, "YouTube API 配额已用完")
    assert row["ok"] is False and "配额" in row["error"]
    assert store["library"]["playlists"][PID]["lastSync"]["ok"] is False
    # 失败只写 `lastSync`，片单的内容一个字节不动。
    assert store["library"]["playlists"][PID]["videoIds"] == ["yt:v1", "yt:v2", "yt:v3"]
    assert record_failure(store, "yt:PLnope", "x") is None


def test_a_successful_sync_records_what_it_changed():
    store = _store()
    sync_playlist(store, PID, _parsed(["yt:v1", "yt:v3", "yt:v9"]))
    last = store["library"]["playlists"][PID]["lastSync"]
    assert last["ok"] is True
    assert (last["added"], last["removed"]) == (1, 1)
    assert last["removedIds"] == ["yt:v2"]
    assert last["error"] == ""


def _seed_sync_store() -> None:
    store = new_store(-3)
    add_playlist(store, PID, ["yt:v1", "yt:v2", "yt:v3"], title="老标题", days=True)
    models.save_store(store, models.owner_user_id())


def test_sync_does_not_hold_the_lock_while_it_is_on_the_network():
    """**两段式**：联网在锁外，写在锁内。

    把这条路由标成 `@store_guard` 会让一次同步冻住整站，而且测试全绿、页面正常
    ——交接文档 §8 那次「50 个视频握着锁 200 秒、整站冻结三分半」。所以这里用的是
    和 `tests/test_api_routes.py` 同一套办法：把慢调用换成一个**在里面探锁**的假货。
    """
    seen: list[bool] = []

    def slow_parse(url):
        seen.append(lock_is_free(timeout=2))
        return _parsed(["yt:v1", "yt:v2", "yt:v3", "yt:v4"])

    with Boot(seed=_seed_sync_store) as app:
        with patched(library_routes, "parse_url", slow_parse):
            status, resp = app.post("/api/library/sync",
                                    {"playlistId": PID, "dryRun": False})
    assert status == 200, resp
    assert seen == [True], "联网的时候锁被握着——两段式破了"


def test_sync_writes_the_failure_and_answers_502_when_youtube_says_no():
    def boom(url):
        raise ParseError("YouTube API 配额已用完")

    with Boot(seed=_seed_sync_store) as app:
        with patched(library_routes, "parse_url", boom):
            status, resp = app.post("/api/library/sync", {"playlistId": PID})
            assert status == 502, (status, resp)
            assert "配额" in str(resp)
            after = app.store()
    last = after["library"]["playlists"][PID]["lastSync"]
    assert last["ok"] is False and "配额" in last["error"]


def test_the_dry_run_answers_a_plan_and_writes_nothing():
    with Boot(seed=_seed_sync_store) as app:
        with patched(library_routes, "parse_url",
                     lambda url: _parsed(["yt:v1", "yt:v9"])):
            status, resp = app.post("/api/library/sync", {"playlistId": PID})
            after = app.store()
    assert status == 200, resp
    plan = resp["syncPlan"]
    assert plan["dryRun"] is True
    assert [row["id"] for row in plan["removed"]] == ["yt:v2", "yt:v3"]
    assert [row["id"] for row in plan["added"]] == ["yt:v9"]
    assert "lastSync" not in after["library"]["playlists"][PID]
    assert after["library"]["playlists"][PID]["videoIds"] == ["yt:v1", "yt:v2", "yt:v3"]


def _seed_ten() -> None:
    store = new_store(-3)
    add_playlist(store, PID, [f"yt:v{i}" for i in range(1, 11)], title="十节", days=True)
    models.save_store(store, models.owner_user_id())


def test_a_bulk_removal_is_refused_until_it_is_allowed_explicitly():
    """成批移除不是「不可能发生」，是「不许悄悄发生」（spec §6.1）。

    10 节的片单，一次上限 `bulk_removal_limit(10)` = 5；这份假 YouTube 只剩 1 节，
    要移除 9 节，所以第一次拒绝、一个字节都不写。
    """
    def almost_all_gone(url):
        return _parsed(["yt:v1"])

    with Boot(seed=_seed_ten) as app:
        with patched(library_routes, "parse_url", almost_all_gone):
            status, resp = app.post("/api/library/sync",
                                    {"playlistId": PID, "dryRun": False})
            assert status == 409, (status, resp)
            assert "9 节" in str(resp), resp
            assert len(app.store()["library"]["playlists"][PID]["videoIds"]) == 10
            status, resp = app.post("/api/library/sync", {
                "playlistId": PID, "dryRun": False, "allowBulkRemovals": True})
            assert status == 200, (status, resp)
            assert app.store()["library"]["playlists"][PID]["videoIds"] == ["yt:v1"]


def test_sync_needs_a_playlist_id_and_404s_on_an_unknown_one():
    with Boot(seed=_seed_sync_store) as app:
        assert app.post("/api/library/sync", {})[0] == 400
        assert app.post("/api/library/sync", {"playlistId": "yt:PLnope"})[0] == 404


def test_the_manual_order_round_trips_through_the_patch_route():
    with Boot(seed=_seed_sync_store) as app:
        pid = "yt%3APL1"
        status, resp = app.request("PATCH", f"/api/playlists/{pid}",
                                   {"order": ["yt:v3", "yt:v1", "yt:v2"]})
        assert status == 200, resp
        store = app.store()
        assert playlist_sequence(store, PID) == ["yt:v3", "yt:v1", "yt:v2"]
        # 空数组 = 撤掉手动顺序，键直接删掉。
        status, _ = app.request("PATCH", f"/api/playlists/{pid}", {"order": []})
        assert status == 200
        store = app.store()
        assert "order" not in store["library"]["playlists"][PID]
        assert playlist_sequence(store, PID) == ["yt:v1", "yt:v2", "yt:v3"]


def test_import_now_stores_the_official_index():
    """spec §3.3 / §2.3 ①：解析结果一直有 `playlistIndex`，`_import_write` 漏了它。"""
    with Boot(seed=_seed_sync_store) as app:
        status, resp = app.post("/api/library/import", {
            "enrichDurations": False,
            "playlist": {"id": "yt:PL2", "title": "新片单"},
            "videos": [
                {"id": "yt:n1", "title": "N1", "playlistIndex": 1},
                {"id": "yt:n2", "title": "N2", "playlistIndex": 2},
            ],
        })
        assert status == 200, resp
        videos = app.store()["library"]["videos"]
    assert videos["yt:n1"]["playlistIndex"] == 1
    assert videos["yt:n2"]["playlistIndex"] == 2


def test_describe_never_stays_silent():
    """spec §3.5 ③：**绝不静默**。"""
    store = _store()
    plan = plan_sync(store, PID, _parsed(["yt:v1", "yt:v9"], title="新名"))
    text = describe(plan)
    for want in ("新增 1 节", "已经没有 2 节", "改了名"):
        assert want in text, text
