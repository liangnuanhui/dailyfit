"""同步一个片单：让片库反映 YouTube 上现在的样子（P7 spec §3）。

这是 P7-A 唯一会**删线上数据**的地方，所以整个模块按一条规矩写：

> **联网和写库分开。** 这里一行网络代码都没有。调用方在锁外把 YouTube 的内容拿全
> （`app/providers.parse_url`），再进锁、重新 `load_store()`、把结果交给
> `sync_playlist()`。形状和 `app/api/library.py` 的 `_import` / `_import_write`
> 逐字相同（两段式），理由也一样：交接文档 §8 记着一次「50 个视频握着锁 200 秒、
> 整站冻结三分半」。

--------------------------------------------------------------------------
## 四种差异怎么处理（spec §3.2 那张表）

| YouTube 上 | 片库里 | 怎么办 |
| --- | --- | --- |
| 有，片库没有 | — | 接到 `videoIds` 末尾 |
| 两边都有，标题 / 时长变了 | 旧值 | 用新值覆盖，**并重新抽一次 `dayLabel`** |
| 两边都有，顺序变了 | 旧序 | 存下 `playlistIndex`，**不拿它排课**（用户裁定官方序号没有意义） |
| **YouTube 上没有了** | 有 | 从 `videoIds` 里移除；`library.videos` 那条记录**保留** |

## 三条只有真删数据的代码才需要的护栏

1. **空结果一律当失败。** `videos` 是空的就抛 `SyncError`，绝不把它解释成
   「YouTube 上这个片单被清空了，把 29 节全删掉」。配额用完、网络抖动、
   `playlistItems` 翻页翻了一半——这些都不该长得像「用户删了整个片单」。
2. **「查不到详情」不等于「不在片单里」。** `youtube._api_playlist` 对
   `playlistItems` 列出来、而 `videos.list` 不肯给详情的条目（私享 / 已删除），
   仍然会产出一条视频，只是 `title` 退化成裸 id、`durationSec` 是 `None`。
   所以**是否移除只看 `playlistItems` 的成员资格**，而覆盖标题 / 时长时必须挡住
   这种退化值（`_better_title` / 时长的 `is not None`），否则一次同步就能把 81 条
   好标题换成 81 串 id。这条是实测出来的：线上 `yt:ptjqXKyhOwY` 正是这种形状的
   反例——它**还在 YouTube 上**，只是片库里没有记录。
3. **成批移除要被看见。** 移除超过 `bulk_removal_limit()` 就在计划上打
   `bulkRemoval`。手动同步的界面会把数目写在确认里；cron 脚本默认**拒绝**写这种
   计划，要显式 `--allow-bulk-removals`。它不是「不可能发生」，是「不许悄悄发生」。

## 结果要说话（spec §3.5 ③）

每次同步（成功或失败）都往 `playlists[pid].lastSync` 写一行事实，片库卡上显示
「上次检查：… · 移除 1 节 · 更新 3 节」。**失败也写**——静默跳过一个月是这一期
明确要避免的事。
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any

from app.keywords import extract_day_label
from app.providers import ParseError, bilibili, playlist_url, split_id, watch_url


class SyncError(Exception):
    """这次同步没法安全地做。**一个字节都没写**，调用方负责记账和报错。"""


def bili_auto_enabled(user_id: str, owner_id: str) -> bool:
    if os.environ.get("FORGEBOARD_BILI_AUTO_IMPORT", "").strip() != "1":
        return False
    pilots = os.environ.get("FORGEBOARD_BILI_PILOT_USER_IDS", "").split(",")
    return bool(user_id) and (user_id == owner_id or user_id in {s.strip() for s in pilots})


def checked_bili_source(parsed: dict[str, Any], expected_pid: str | None = None) -> dict:
    """The provider verifies upstream totals and ownership before returning a playlist.

    Verify its identity and members again at the storage boundary. A cached video,
    even one carrying a playlistId, cannot stand in for a complete source.
    """
    pid = str(parsed.get("playlistId") or "").removeprefix("bili:")
    if (parsed.get("type") != "playlist"
            or not re.fullmatch(r"(?:(?:season|series|fav):[1-9][0-9]*|pages:BV[A-Za-z0-9]{10})", pid)
            or (expected_pid is not None and expected_pid != f"bili:{pid}")):
        raise ParseError("B 站返回的片单来源不匹配，请重新预览")
    source_id = f"bili:{pid}"
    videos = parsed.get("videos") or []
    if (not videos or parsed.get("complete") is False
            or parsed.get("total", len(videos)) != len(videos)):
        raise ParseError("没有读到完整的 B 站片单，请重试或手动添加")
    ids = set()
    for video in videos:
        vid = video.get("id") or ""
        if (not re.fullmatch(r"bili:BV[A-Za-z0-9]{10}(?:\?p=[1-9][0-9]*)?", vid)
                or vid in ids or video.get("playlistId") not in (None, pid, source_id)):
            raise ParseError("B 站片单含重复视频或来源不匹配，请重新预览")
        ids.add(vid)
    return {**parsed, "playlistId": source_id,
            "videos": [{**video, "playlistId": source_id} for video in videos]}


def fetch_bili_source(pid: str, url: str) -> dict:
    """Read a fresh, complete source for sync, bypassing the per-user preview cache."""
    if not bilibili.matches(url):
        raise ParseError("B 站片单的来源链接无效")
    parsed = bilibili.preview_url(url)
    source = parsed if parsed.get("type") == "playlist" else parsed.get("collection")
    return checked_bili_source(source or {}, expected_pid=pid)


def bulk_removal_limit(count: int) -> int:
    """一次同步最多移除几节还算「正常」。超过就要人点头（见模块注释第 3 条）。

    `max(3, 一半)`：小片单删两三节是日常（作者撤了一节课），删掉一半以上不是。
    """
    return max(3, count // 2)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _better_title(new: Any, video_id: str) -> str:
    """新标题值不值得覆盖旧的——退化成 id 的不算（见模块注释第 2 条）。"""
    title = str(new or "").strip()
    if not title:
        return ""
    _provider, native = split_id(video_id)
    if title in (video_id, native):
        return ""
    return title


def _duration(value: Any) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def plan_sync(store: dict[str, Any], pid: str, parsed: dict[str, Any]) -> dict[str, Any]:
    """**纯函数**：比一遍，返回「会改什么」。一个字节都不写。

    dry-run 就是「只调它」。手动同步的界面先拿它给用户看，cron 默认也只跑它。
    """
    playlists = ((store.get("library") or {}).get("playlists") or {})
    playlist = playlists.get(pid)
    if playlist is None:
        raise SyncError(f"片库里没有这个片单：{pid}")

    videos = [v for v in (parsed.get("videos") or []) if v.get("id")]
    if not videos:
        # 空结果绝不解释成「片单被清空了」（模块注释第 1 条）。
        raise SyncError("YouTube 上这个片单一条视频都没返回，这次什么都不改")

    incoming = list(dict.fromkeys(str(v["id"]) for v in videos))
    by_id = {str(v["id"]): v for v in videos}
    have = list(dict.fromkeys(str(v) for v in (playlist.get("videoIds") or []) if v))
    library = (store.get("library") or {}).get("videos") or {}

    added = [vid for vid in incoming if vid not in have]
    removed = [vid for vid in have if vid not in by_id]
    kept = [vid for vid in have if vid in by_id]

    updated: list[dict[str, Any]] = []
    recorded: list[dict[str, Any]] = []
    for vid in kept:
        old = library.get(vid)
        fresh = by_id[vid]
        title = _better_title(fresh.get("title"), vid)
        duration = _duration(fresh.get("durationSec"))
        if old is None:
            # 在 `videoIds` 里、片库里没有记录。**这不是「YouTube 上没了」**——
            # 它就在刚拿回来的结果里。补一条记录，日历上那串裸 id 才有标题。
            recorded.append({"id": vid, "title": title or vid, "durationSec": duration})
            continue
        change: dict[str, Any] = {"id": vid}
        if title and title != str(old.get("title") or ""):
            change["titleFrom"] = str(old.get("title") or "")
            change["titleTo"] = title
            change["dayLabelTo"] = extract_day_label(title)
        if duration is not None and duration != _duration(old.get("durationSec")):
            change["durationFrom"] = old.get("durationSec")
            change["durationTo"] = duration
        if len(change) > 1:
            updated.append(change)

    new_title = str(parsed.get("title") or "").strip()
    old_title = str(playlist.get("title") or "")

    return {
        "playlistId": pid,
        "name": playlist.get("displayName") or old_title or pid,
        "title": new_title or old_title,
        "titleFrom": old_title,
        "titleChanged": bool(new_title) and new_title != old_title,
        "added": [{"id": v, "title": _better_title(by_id[v].get("title"), v) or v}
                  for v in added],
        "updated": updated,
        "removed": [{"id": v, "title": str((library.get(v) or {}).get("title") or v)}
                    for v in removed],
        "recorded": recorded,
        # 这一次会给几条视频写上 / 改掉官方序号。**存下来但不拿它排课**（spec §3.3）。
        "reindexed": sum(
            1 for i, v in enumerate(incoming, start=1)
            if (library.get(v) or {}).get("playlistIndex") != i
        ),
        "total": len(kept) + len(added),
        "bulkRemoval": len(removed) > bulk_removal_limit(len(have)),
        # `changed` = **内容**和 YouTube 不一样（加 / 改 / 没了 / 片单改名）。
        # 官方序号故意不算进来：它不是内容，用户在页面上看不见它，而且第一次同步
        # 必然全都要补（线上 81 条里 0 条有值）。要不要写由调用方看
        # `changed or reindexed`，要不要跟用户说由 `describe()` 决定。
        "changed": bool(added or removed or updated or recorded)
        or (bool(new_title) and new_title != old_title),
    }


def sync_playlist(store: dict[str, Any], pid: str, parsed: dict[str, Any]) -> dict[str, Any]:
    """按 `plan_sync` 的计划**写进** store。**进锁、重新 `load_store()` 之后才调它。**

    计划在这里再算一次，算的是刚读出来的这份 store——不是联网之前那份快照。
    这正是 `merge_enriched_durations` 那条 TOCTOU 硬规矩的同一件事：上网那几秒里
    用户可能取消了勾选、改了名字、删了一节，那些改动一个都不许被陈旧快照盖掉。
    """
    plan = plan_sync(store, pid, parsed)
    playlist = store["library"]["playlists"][pid]
    library = store["library"].setdefault("videos", {})
    by_id = {str(v["id"]): v for v in (parsed.get("videos") or []) if v.get("id")}
    incoming = list(dict.fromkeys(str(v["id"]) for v in (parsed.get("videos") or [])
                                  if v.get("id")))
    gone = {row["id"] for row in plan["removed"]}

    # 保留的节**保持片库里原来的先后**，新增的接到末尾。少了这一条，
    # 「没手动排过的片单排课逐日不变」就守不住：`playlist_sequence` 的同数字
    # tiebreak 和「没有 Day 数字」的兜底都是这份顺序。
    kept = [v for v in (playlist.get("videoIds") or []) if v in by_id]
    playlist["videoIds"] = list(dict.fromkeys(
        [*kept, *[row["id"] for row in plan["added"]]]))

    if plan["titleChanged"]:
        playlist["title"] = plan["title"]
    if not playlist.get("url"):
        playlist["url"] = playlist_url(pid) or ""

    # 移除的节从「取消勾选」和「手动顺序」里一起摘掉：它们记的是「这个片单的第几节」，
    # 而它已经不是这个片单的节了。**`library.videos` 那条记录不动**——已固定的日子
    # 要靠它显示标题和时长（spec §3.2.1）。
    if gone:
        playlist["excluded"] = [v for v in (playlist.get("excluded") or []) if v not in gone]
        if playlist.get("order"):
            playlist["order"] = [v for v in playlist["order"] if v not in gone]

    for index, vid in enumerate(incoming, start=1):
        if vid in gone:
            continue
        fresh = by_id[vid]
        old = library.get(vid) or {}
        provider, native = split_id(vid)
        title = _better_title(fresh.get("title"), vid) or str(old.get("title") or "")
        duration = _duration(fresh.get("durationSec"))
        merged = {
            **old,
            "id": vid,
            "provider": provider,
            "nativeId": native,
            "title": title or vid,
            "url": old.get("url") or fresh.get("url") or watch_url(vid),
            "durationSec": duration if duration is not None else old.get("durationSec"),
            "keywords": old.get("keywords") or fresh.get("keywords") or [],
            # 标题变了就重新抽一次 Day 数字（spec §3.2 第二行）。标题没变的
            # 一个字不碰——`dayLabel` 是排课键，凭空重算等于拿显示逻辑改排课。
            "dayLabel": extract_day_label(title) if title and title != str(
                old.get("title") or "") else old.get("dayLabel"),
            # 官方序号：存下来（spec §3.3）。排课**不读它**。
            "playlistIndex": index,
        }
        # 一个视频理论上能属于多个片单，所以只在缺的时候认领它，绝不抢。
        merged["playlistId"] = old.get("playlistId") or pid
        merged["sourceName"] = old.get("sourceName") or plan["title"] or ""
        library[vid] = merged

    playlist["lastSync"] = {
        "at": _now(),
        "ok": True,
        "added": len(plan["added"]),
        "updated": len(plan["updated"]),
        "removed": len(plan["removed"]),
        "recorded": len(plan["recorded"]),
        "removedIds": [row["id"] for row in plan["removed"]],
        "error": "",
    }
    plan["applied"] = True
    return plan


def record_failure(store: dict[str, Any], pid: str, message: str) -> dict[str, Any] | None:
    """同步失败也要在片库里留痕（spec §3.5：**不能静默跳过一个月**）。

    只写 `lastSync`，片单和片库的内容一个字节不动。返回写下去的那一行，片单不在
    片库里就什么都不做。
    """
    playlist = ((store.get("library") or {}).get("playlists") or {}).get(pid)
    if playlist is None:
        return None
    row = {
        "at": _now(),
        "ok": False,
        "added": 0,
        "updated": 0,
        "removed": 0,
        "recorded": 0,
        "removedIds": [],
        "error": str(message or "同步失败")[:300],
    }
    playlist["lastSync"] = row
    return row


def describe(plan: dict[str, Any]) -> str:
    """一句人话的同步结果（spec §3.5 ③：**绝不静默**）。"""
    bits = []
    if plan.get("added"):
        bits.append(f"新增 {len(plan['added'])} 节")
    if plan.get("updated"):
        bits.append(f"标题 / 时长更新 {len(plan['updated'])} 节")
    if plan.get("recorded"):
        bits.append(f"补上 {len(plan['recorded'])} 节以前取不到标题的课")
    if plan.get("removed"):
        bits.append(f"YouTube 上已经没有 {len(plan['removed'])} 节，从片单里移除")
    if plan.get("titleChanged"):
        bits.append("片单在 YouTube 上改了名")
    if not bits:
        if plan.get("reindexed"):
            # 内容一模一样，只是补上了官方序号。也要说一句——「绝不静默」包括
            # 「别让一次真的写库看起来像什么都没做」。
            return (f"和 YouTube 上一模一样，顺手补上 {plan['reindexed']} 条官方序号"
                    "（不影响排课顺序）")
        return "和 YouTube 上一模一样，没什么要改的"
    return "、".join(bits)
