"""`playlistIndex` 到底走到哪一步，以及它为什么不能当排课顺序用。

交接文档 §8 原本写的是「走 Data API 导入的视频 `playlistIndex` 是正确的 1-based
序号，而在那之前导入的 71 条全是 `None`」。**2026-09-22 在线上核对，这句话是错的**：
线上 81 个视频，**一条都没有真值**——78 条连这个键都没有，3 条是显式 `null`。
原因是两条写库路径的写法不一样：导入把要落库的键一条条列着（漏了它），而
`PATCH /api/days/{date}` 的 `overrideVideo` 是整份展开（所以抄进来了，值是 `null`）。

**更要紧的是另一条**：这个字段是 YouTube 的官方序号，而线上 FORGE 片单在
YouTube 上是倒序的，实测 `playlistIndex` 1…24 对应 Day 24…1，**完全反过来**。
所以它不只是「一半是空的」，是**填满了也不能拿来排课**。P6 改用标题里的 Day
数字（§4「片单的排课顺序按标题里的 Day 数字」）不是将就，是唯一正确的那个。

**「导入路径把它丢掉」这一半已经在 P7-A 还掉了**（`_import_write` 补上了这个键，
同步也写），断言搬到了 `tests/test_sync_playlists.py`。本文件原来有一条
`test_import_never_persists_playlist_index` 把那个行为钉成债务，和 P7-A 正面冲突：
两个 PR 文件不重叠、语义相反，合在一起才发现（CI 的测试门拦住了，没部署出去）。
**留下的这几条钉的是没变的那一半**：官方序号是真的、单集那条路径会整份抄、
以及序号和练的顺序相反。
"""

from __future__ import annotations

from app.providers.base import normalize_video
from tests.boot import Boot, seed_empty

# 线上实测（2026-09-22，容器内 `parse_url` 打的那个片单）：官方序号 → 标题里的 Day。
# 24 节，序号 1…24，Day 24…1。
PLAYLIST_INDEX_TO_DAY = [(i, 25 - i) for i in range(1, 25)]


def test_overriding_a_day_course_does_persist_unknown_keys():
    """`PATCH /api/days/{date}` 的 `overrideVideo` 分支是整份展开，所以它会落库。

    `app/api/days.py:163` 是 `{**prev, **v, "id": vid}`。线上那 3 条带
    `playlistIndex: null` 的记录就是这么来的——它们 `playlistId` 是 `null`、
    `sourceName` 是 `""`，是**单个视频**的解析结果（`normalize_video` 对单集
    写 `playlist_index=None`），被用户设成某一天的主课时原样抄进了片库。
    """
    from datetime import date, timedelta

    day = (date.today() + timedelta(days=40)).isoformat()
    with Boot(seed=seed_empty) as app:
        status, body = app.request(
            "PATCH",
            f"/api/days/{day}",
            {
                "overrideVideo": {
                    "id": "yt:solo",
                    "title": "单个视频",
                    "url": "https://www.youtube.com/watch?v=solo",
                    "durationSec": 100,
                    "playlistIndex": None,
                }
            },
        )
        assert status == 200, body
        v = app.store()["library"]["videos"]["yt:solo"]
        assert "playlistIndex" in v and v["playlistIndex"] is None, v


def test_parse_still_reports_the_real_index():
    """解析响应里那个序号是真的，别为了「统一成 None」把它删掉。

    P2b-0.3 的裁定（§5）是保留正确值。P7-A 之后它也能落库了，但**排课仍然不读它**
    （`schedule.playlist_sequence` 按标题里的 Day 数字排，理由见最后一条断言）。
    """
    v = normalize_video("yt", "abc", title="t", url="u", duration_sec=1, playlist_index=7)
    assert v["playlistIndex"] == 7


def test_official_index_is_the_reverse_of_the_practice_order():
    """官方序号 ≠ 练的顺序。这是 P6 为什么不用它的那一句话，钉成断言。

    线上实测的 24 组 (序号, Day) 里，序号从小到大排出来的 Day 是
    **严格递减**的。谁想拿 `playlistIndex` 替掉 `schedule.playlist_sequence`
    的 Day 数字排序，先看这条：那会让整个片单倒着练。
    """
    days = [day for _, day in sorted(PLAYLIST_INDEX_TO_DAY)]
    assert days == sorted(days, reverse=True), days
    assert days[0] == 24 and days[-1] == 1
