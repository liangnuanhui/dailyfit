"""视频库四条 POST：`/api/parse`、`/api/library/{import,enrich-durations,sync}`。

spec §5 第 13-16 行原本是四条（第 16 行 `/api/export/md` 已随 Markdown 导出一起
删除，P3-0），P7-A 又加回一条 `sync`：**四条路由两种锁形态**，一条都不许改：

| 路由 | 鉴权 | 锁 |
| --- | --- | --- |
| `POST /api/parse` | **是**（spec 说否，spec 错了，见下） | **无锁**（`@unlocked`） |
| `POST /api/library/import` | 是 | **自管锁**（`@self_locked`，函数体里自己取） |
| `POST /api/library/enrich-durations` | 是 | **自管锁** |
| `POST /api/library/sync`（P7-A） | 是 | **自管锁** |

**⚠️ 给自管锁那两条打 `@store_guard`，就等于把 P2b-0.5 白做**：锁会重新罩住整个
请求，一次导入又能冻住整站——而且测试全绿、页面正常、`/docs` 里一条不少，只有
真去导一个大 playlist 才会发现（spec §5 的警告、`app/api/deps.py` 的模块注释）。
它们要的形状是：**慢调用在锁外做完，再进锁重新 `load_store()` 并按 id 合并**。

--------------------------------------------------------------------------
## ⚠️ `POST /api/parse` 的「鉴权」列：spec §5 第 13 行和 §6 与代码对不上

spec §5 第 13 行写「鉴权 = 否」，§6 写「第 5/11/12/13 条路由不挂 `require_auth`」。
**照那么写会把一个未登录就能触发 yt-dlp / YouTube API 的接口敞在公网上。**

老壳的实际行为（实测，`FORGEBOARD_PASSWORD` 已设、无 cookie）：

    POST /api/parse -> 401 {"error": "未登录", "authRequired": true}

因为豁免表 `PUBLIC_PREFIXES`（`app/server.py:65-68`）只有
`/api/auth/status` 和 `/api/auth/login` 两条，`/api/parse` 不在里面，
`_handle_post` 在 `:311` 照常拦它。（`/api/auth/logout` 确实是公开的，但不是靠
豁免表——它在 `:305` 就返回了，压根走不到那次检查。）

spec 多半是把「无锁集合」`UNLOCKED_API`（`app/server.py:86-88`，里面确实有
`/api/parse`）当成了「公开集合」。**锁形态和鉴权是两回事**：`/api/parse` 是
「不写 store 所以不要锁」，不是「谁都能用」。

这里按 **D1「同样行为、新外壳」** 保留今天的行为：`/api/parse` **挂
`require_auth`**。锁形态照 spec，仍然是 `@unlocked`。这处偏差请求人拍板。

--------------------------------------------------------------------------
上半段写这些时老壳还在，两份并存；下半段删掉 `app/server.py` 之后，**这里是
唯一的一份**。下文的 `app/server.py:NNN` 是搬过来时的出处，不是活代码。

`enrich_durations` / `parse_or_library` 都绑成**本模块的模块级属性**：
`tests/test_lock_hoisting.py` 那套「把慢调用换成假的，在里面探锁」的测试打的
就是这个属性。
"""

from __future__ import annotations

import logging
import re
import secrets
from threading import Lock
from time import monotonic
from typing import Any, NamedTuple
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends

from app import auth
from app.agent_service import TrainingError
from app.api.deps import require_auth, self_locked, token_from, unlocked
from app.api.schemas import BiliImportIn, EnrichIn, ImportIn, ManualBiliVideo, ParseIn, SyncIn
from app.keywords import extract_day_label, extract_keywords
from app.models import load_store, save_store, store_lock
from app.payloads import authenticated_state
from app.providers import (
    ParseError,
    bilibili,
    enrich_durations,
    merge_enriched_durations,
    parse_or_library,
    parse_url,
    playlist_url,
    select_library_batch,
    split_id,
    video_id_from_url,
    watch_url,
)
from app.schedule import hydrate_store_extras, playlist_sequence
from app.sync_playlists import (
    SyncError,
    bili_auto_enabled,
    bulk_removal_limit,
    checked_bili_source,
    describe,
    fetch_bili_source,
    plan_sync,
    record_failure,
    sync_playlist,
)

log = logging.getLogger("forgeboard.sync")
# 三条都要鉴权（`/api/parse` 也要——见上面那段警告），所以挂在 router 上。
router = APIRouter(tags=["library"], dependencies=[Depends(require_auth)])


class _Preview(NamedTuple):
    token: str
    expires: float
    parsed: dict


# Single-worker application. The store never contains tokens or unconfirmed imports.
_PREVIEW_TTL = 600
_PREVIEW_CAPACITY = 128
_PREVIEW_RATE = 6
_preview_lock = Lock()
_previews: dict[tuple[str, str, str], _Preview] = {}
_attempts: dict[str, list[float]] = {}
_in_flight: set[str] = set()


def _require_bili_auto(user_id: str) -> None:
    if not bili_auto_enabled(user_id, auth.owner_id()):
        raise TrainingError(403, "此账号暂未开放 B 站自动导入，可以手动添加视频链接")


def _read_preview(url: str) -> dict:
    parsed = bilibili.preview_url(url)
    if parsed.get("type") == "playlist":
        return checked_bili_source(parsed)
    videos = parsed.get("videos") or []
    if (parsed.get("type") != "video" or len(videos) != 1
            or not (videos[0].get("id") or "").startswith("bili:")):
        raise ParseError("无法确认当前视频，请重新预览或手动添加")
    if parsed.get("collection") is not None:
        collection = checked_bili_source(parsed["collection"])
        members = {video["id"] for video in collection["videos"]}
        vid = videos[0]["id"]
        if vid not in members and vid.partition("?")[0] not in members:
            raise ParseError("当前视频不在返回的片单里，请重新预览")
        parsed = {**parsed, "collection": collection}
    return parsed


def _library_preview(url: str, user_id: str) -> dict:
    _require_bili_auto(user_id)
    if len(url) > 4096:
        raise ValueError("分享链接太长，请直接粘贴视频或列表链接")
    key = (user_id, "bili", url)
    with _preview_lock:
        now = monotonic()
        cached = _previews.get(key)
        if cached and cached.expires > now:
            return {**cached.parsed, "previewToken": cached.token}
        recent = [t for t in _attempts.get(user_id, []) if t > now - 60]
        if user_id in _in_flight or len(recent) >= _PREVIEW_RATE:
            raise TrainingError(429, "B 站查询过于频繁，请稍后重试或手动添加")
        _attempts[user_id] = [*recent, now]
        _in_flight.add(user_id)
    try:
        parsed = _read_preview(url)
        with _preview_lock:
            return _remember_preview(key, parsed)
    finally:
        with _preview_lock:
            _in_flight.discard(user_id)


def _remember_preview(key: tuple[str, str, str], parsed: dict) -> dict:
    """Store a confirmation snapshot with the preview lock held."""
    if key not in _previews and len(_previews) >= _PREVIEW_CAPACITY:
        del _previews[min(_previews, key=lambda k: _previews[k].expires)]
    entry = _Preview(secrets.token_urlsafe(32), monotonic() + _PREVIEW_TTL, parsed)
    _previews[key] = entry
    return {**parsed, "previewToken": entry.token}


def _saved_preview(user_id: str, token: str | None, *, source: str = "bili") -> dict:
    if source == "bili":
        _require_bili_auto(user_id)
    with _preview_lock:
        now = monotonic()
        for (owner, kind, _), entry in _previews.items():
            if owner == user_id and kind == source and entry.expires > now and entry.token == token:
                return entry.parsed
    raise TrainingError(400, "预览无效或已过期，请重新预览")


def preview_library_link(body: ParseIn, user_id: str) -> dict:
    parsed = parse_link(body, user_id)
    if "previewToken" in parsed:
        return parsed
    with _preview_lock:
        return _remember_preview((user_id, "generic", body.url.strip()), parsed)


def import_library_preview(user_id: str, preview_token: str,
                           video_ids: list[str] | None) -> tuple[dict, dict]:
    parsed = _saved_preview(user_id, preview_token, source="generic")
    videos = parsed["videos"]
    if video_ids is not None:
        selected = set(video_ids)
        if not selected or len(selected) != len(video_ids) or not selected <= {v["id"] for v in videos}:
            raise ValueError("请选择预览中的视频，每节只能选一次")
        videos = [video for video in videos if video["id"] in selected]
    playlist = None
    if parsed.get("type") == "playlist":
        playlist = {"id": parsed["playlistId"], "title": parsed["title"], "url": parsed["url"]}
    return import_library(ImportIn(videos=videos, playlist=playlist, enrichDurations=False), user_id)


@router.post("/api/parse")
@unlocked
def parse(body: ParseIn | None = None, user_id: str = Depends(require_auth)):
    """`app/server.py:332-338`。**无锁，而且必须保持无锁。**

    它 shell out 给 yt-dlp，可以跑几分钟，而且从头到尾不写 store。一旦让它去等
    锁，「导入的时候页面还能用」就没了（`tests/test_lock_hoisting.py:372` 守着
    这条）。这里的 `load_store()` 同样在锁外——老壳 `app/server.py:329` 对
    `UNLOCKED_API` 走的就是 `nullcontext()`。
    """
    return parse_link(body or ParseIn(), user_id)


def parse_link(body: ParseIn, user_id: str) -> dict:
    url = (body.url or "").strip()
    if bilibili.matches(url):
        if body.intent == "library":
            return _library_preview(url, user_id)
        # Extras and course replacement use the exact episode, including its part.
        try:
            return bilibili.parse_video_url(url)
        except ParseError:
            vid = video_id_from_url(url)
            video = load_store(user_id)["library"]["videos"].get(vid)
            if not video:
                raise
            return {"type": "video", "playlistId": None, "title": video.get("title"),
                    "url": video.get("url") or url, "videos": [video]}
    store = load_store(user_id)
    result = parse_or_library(url, store.get("library", {}).get("videos"))
    # default: enrich ALL durations unless explicitly false
    if body.enrichDurations:
        result["videos"] = enrich_durations(result["videos"], limit=None)
    return result


@router.post("/api/library/import")
@self_locked
def library_import(
    body: ImportIn | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """Import into the authenticated user’s library."""
    store, stats = import_library(body or ImportIn(), user_id)
    return {**authenticated_state(store, user_id, token), "importStats": stats}


def import_library(body: ImportIn, user_id: str) -> tuple[dict, dict]:
    """Enrich off-lock and verify the affected rows before merging."""
    videos = [v.model_dump(exclude_unset=True) for v in body.videos]
    playlist = body.playlist.model_dump(exclude_unset=True) if body.playlist else {}
    for row in (playlist, *videos):
        if (str(row.get("id") or "").startswith(("bili:", "custom:"))
                or str(row.get("playlistId") or "").startswith(("bili:", "custom:"))
                or row.get("provider") == "bili" or bilibili.matches(row.get("url") or "")):
            raise ValueError("B 站视频请先预览或使用手动添加，再确认保存")
    if not body.enrichDurations:
        with store_lock():
            return _import_write(load_store(user_id), videos, playlist, user_id)

    pid = playlist.get("id")
    with store_lock():
        before = load_store(user_id)["library"]
    videos = enrich_durations(videos, limit=None)
    with store_lock():
        store = load_store(user_id)
        current = store["library"]
        if pid in before["playlists"] and pid not in current["playlists"]:
            raise TrainingError(409, "目标片单已删除，请重新预览")
        if any(current["videos"].get(video.get("id")) != before["videos"].get(video.get("id"))
               for video in videos):
            raise TrainingError(409, "选择的视频已变更，请重新预览")
        return _import_write(store, videos, playlist, user_id)


def _manual_video(row: ManualBiliVideo) -> dict:
    url = row.url.strip()
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https")
            or parts.netloc.lower() not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
            or not re.fullmatch(r"/video/BV[A-Za-z0-9]{10}/?", parts.path)
            or re.search(r"[\s\\\x00-\x1f\x7f]", url)):
        raise ValueError("手动添加需要 B 站 BV 视频直达链接，可带 ?p=分集号")
    native = bilibili.native_id_from_url(url)
    if not native:
        raise ValueError("视频链接或分集号无效")
    title = row.title.strip()
    if not title:
        raise ValueError("请填写视频标题")
    return {"id": f"bili:{native}", "url": bilibili.watch_url(native), "title": title,
            "durationSec": row.durationSec, "dayLabel": extract_day_label(title),
            "keywords": extract_keywords(title)}


def _bili_selection(body: BiliImportIn, user_id: str) -> tuple[list[dict], dict]:
    """Select exclusively from the signed-in user's server-side preview or offline rows."""
    if body.scope == "manual":
        if not body.videos or body.previewToken is not None or body.videoIds is not None:
            raise ValueError("手动添加只接受确认过的视频链接和标题")
        videos = [_manual_video(row) for row in body.videos]
        if len({v["id"] for v in videos}) != len(videos):
            raise ValueError("手动添加的链接里有重复的视频或分 P")
        return videos, {}

    preview = _saved_preview(user_id, body.previewToken)
    if body.videos is not None:
        raise ValueError("自动导入只接受预览里选中的视频 ID")
    ids = body.videoIds
    if body.scope == "single":
        videos = preview["videos"]
        if preview["type"] != "video" or (ids is not None and ids != [videos[0]["id"]]):
            raise ValueError("请先预览要保存的单集")
        return videos, {}

    source = preview if preview["type"] == "playlist" else preview.get("collection")
    if not source:
        raise ValueError("此预览没有完整片单，请粘贴合集或系列页链接")
    videos = source["videos"]
    members = {v["id"] for v in videos}
    if body.scope == "full":
        if body.destinationId is not None or (
                ids is not None and (set(ids) != members or len(ids) != len(members))):
            raise ValueError("整套导入须保存完整的来源片单")
        return videos, {"id": source["playlistId"], "title": source["title"], "url": source["url"]}
    selected = set(ids or [])
    if not selected or len(selected) != len(ids) or not selected <= members:
        raise ValueError("请选择预览中的视频，每节只能选一次")
    return [v for v in videos if v["id"] in selected], {}


@router.post("/api/library/bili-import")
@self_locked
def bili_import(body: BiliImportIn, user_id: str = Depends(require_auth),
                token: str | None = Depends(token_from)):
    store, stats = import_bili_library(body, user_id)
    return {**authenticated_state(store, user_id, token), "importStats": stats}


def import_bili_library(body: BiliImportIn, user_id: str) -> tuple[dict, dict]:
    videos, playlist = _bili_selection(body, user_id)
    with store_lock():
        store = load_store(user_id)
        playlists = store["library"]["playlists"]
        title = (body.title or "").strip()
        if body.scope == "full":
            prev_title = (playlists.get(playlist["id"]) or {}).get("title")
            playlist["title"] = prev_title or title or playlist["title"]
        else:
            pid = body.destinationId
            if pid is not None:
                if not pid.startswith("custom:") or pid not in playlists:
                    raise ValueError("请选择自己已有的自建片单")
            elif body.scope == "single" and not title:
                pid = "custom:default"
            else:
                pid = f"custom:{uuid4().hex}"
            playlist = {"id": pid, "title": (playlists.get(pid) or {}).get("title")
                        or title or "我的片单"}
            # A video record is shared across playlists. Retain any existing association.
            videos = [{**v, "playlistId": (store["library"]["videos"].get(v["id"]) or {})
                       .get("playlistId") or pid} for v in videos]
        return _import_write(store, videos, playlist, user_id,
                             manual_order=body.scope == "manual")


def _import_write(
    store: dict,
    videos: list[dict[str, Any]],
    playlist: dict[str, Any],
    user_id: str,
    *,
    manual_order: bool = False,
) -> tuple[dict, dict]:
    """The read-modify-write half of an import. Call with the lock held.

    The caller supplies a freshly loaded store, including edits made during enrichment.

    （P6）导入只做一件事：**放进片库**（P6 spec §6.4）。不再建轨道、不再有「接到哪条」。
    重新导入同一个片单：新增的视频接到末尾，已有的顺序、跟练开关、取消勾选都不动——
    预览里没勾的那几节不会因此从片单里消失。新片单默认**不跟练**：跟练只由用户手动打开
    （P6 spec §2）。
    """
    if playlist.get("id"):
        playlists = store["library"]["playlists"]
        prev = playlists.get(playlist["id"]) or {}
        incoming = [v["id"] for v in videos if v.get("id")]
        if manual_order:
            order = playlist_sequence(store, playlist["id"], include_excluded=True)
            prev = {**prev, "order": list(dict.fromkeys([*order, *incoming]))}
        playlists[playlist["id"]] = {
            **prev,
            "id": playlist["id"],
            "title": playlist.get("title") or prev.get("title") or playlist["id"],
            "url": playlist.get("url") or prev.get("url") or playlist_url(playlist["id"]),
            "videoIds": list(dict.fromkeys([*(prev.get("videoIds") or []), *incoming])),
            "following": bool(prev.get("following")),
            "excluded": list(prev.get("excluded") or []),
            # 用户起的短名字：重新导入不覆盖它（YouTube 标题变了也一样，spec §6.4）。
            "displayName": str(prev.get("displayName") or ""),
        }

    ids = []
    for v in videos:
        vid = v.get("id")
        if not vid:
            continue
        prev = store["library"]["videos"].get(vid, {})
        # prefer new duration if present
        provider, native = split_id(vid)
        store["library"]["videos"][vid] = {
            **prev,
            "id": vid,
            "provider": provider,
            "nativeId": native,
            "title": v.get("title") or prev.get("title") or vid,
            "url": v.get("url") or prev.get("url") or watch_url(vid),
            "durationSec": v.get("durationSec")
            if v.get("durationSec") is not None
            else prev.get("durationSec"),
            "keywords": v.get("keywords") or prev.get("keywords") or [],
            "dayLabel": v.get("dayLabel")
            if v.get("dayLabel") is not None
            else prev.get("dayLabel"),
            "playlistId": v.get("playlistId") or playlist.get("id") or prev.get("playlistId"),
            "sourceName": v.get("sourceName")
            or playlist.get("title")
            or prev.get("sourceName")
            or "",
            # P7-A（spec §3.3）：官方序号解析时一直拿到了，写库时被漏掉——线上 81 条
            # 里 0 条有值，而交接文档 §8 那条债写的是「走 Data API 导入的视频
            # `playlistIndex` 是正确的 1-based 序号」，对解析结果成立、对库里的数据
            # 是假话。补上这一个键。**排课不读它**：线上 FORGE 的官方第 1 条是
            # Day 24（这个片单在 YouTube 上是倒序的），用户已经裁定官方序号没有意义。
            "playlistIndex": v.get("playlistIndex")
            if v.get("playlistIndex") is not None
            else prev.get("playlistIndex"),
        }
        ids.append(vid)

    hydrate_store_extras(store)
    save_store(store, user_id)
    return store, {
        "count": len(ids),
        "withDuration": sum(
            1
            for i in ids
            if store["library"]["videos"].get(i, {}).get("durationSec") is not None
        ),
    }


@router.post("/api/library/enrich-durations")
@self_locked
def enrich(body: EnrichIn | None = None,
           user_id: str = Depends(require_auth),
           token: str | None = Depends(token_from)):
    """`app/server.py:343-362`。**自管锁，三段，次序就是它的全部意义。**

    锁内取快照（谁缺时长）→ **放锁** → `enrich_durations` 上网 → **重新进锁、
    重新 `load_store()`** → 按 id 字段级合并 → 保存。

    把锁外那份陈旧快照整个写回去，会抹掉上网这几分钟里别人做的每一次修改
    （spec §9 的 TOCTOU 硬规矩、`tests/test_lock_hoisting.py:213`）。
    """
    store, stats = enrich_library(body or EnrichIn(), user_id)
    return {**authenticated_state(store, user_id, token), "enrichStats": stats}


def enrich_library(body: EnrichIn, user_id: str) -> tuple[dict, dict]:
    # 老壳的 `app/server.py:329-330`：自管锁的路由，这次 `load_store()` 是它
    # **唯一**一次持锁，而且在慢调用之前就放掉。
    with store_lock():
        store = load_store(user_id)

    ids = body.videoIds  # optional subset
    batch = select_library_batch(store["library"]["videos"], ids)
    if (any(v["id"].startswith("bili:") for v in batch)
            and not bili_auto_enabled(user_id, auth.owner_id())):
        batch = [v for v in batch if not v["id"].startswith("bili:")]
    enriched = enrich_durations(batch, limit=None)
    with store_lock():
        store = load_store(user_id)
        library = store["library"]["videos"]
        original = {video["id"]: video for video in batch}
        fresh = [
            video for video in enriched
            if video.get("id") in library
            and video["id"] in original
            and all(library[video["id"]].get(key) == original[video["id"]].get(key)
                    for key in ("url", "durationSec"))
        ]
        merge_enriched_durations(library, fresh)
        hydrate_store_extras(store)
        save_store(store, user_id)
    return store, {
        "requested": len(batch),
        "withDuration": sum(video.get("durationSec") is not None for video in enriched),
    }


@router.post("/api/library/sync")
@self_locked
def library_sync(body: SyncIn | None = None,
                 user_id: str = Depends(require_auth),
                 token: str | None = Depends(token_from)):
    """同步一个片单：让片库反映 YouTube 上现在的样子（P7-A，spec §3.2 / §3.5 ②）。

    **自管锁，和 `/api/library/import` 逐字同一个两段式**，理由也一样：`parse_url`
    要上网，一个 29 节的片单在 Data API 上 0.6 秒、在 yt-dlp 回退路径上可以几分钟。
    把它罩进 `@store_guard` 就等于把 P2b-0.5 白做（交接文档 §8 那次「50 个视频握着
    锁 200 秒、整站冻结三分半」）。形状是：

        联网（锁外，一次 `parse_url`）→ 进锁 → **重新** `load_store()` → 写一次

    进锁之后计划要在**刚读出来的**那份 store 上重算（`sync_playlist` 自己做这件
    事），不许拿联网之前的快照去写：上网那几秒里用户可能取消了勾选、改了名字。

    --------------------------------------------------------------------
    ## `dryRun` 缺省 True，而且这是承重的

    这是整个仓库里唯一会从 `videoIds` 里**删东西**的写路径（spec §6.1）。默认只
    报告，页面拿这份报告给用户看清「这次会改什么」，用户点头之后再发一次
    `dryRun: false`。`dryRun` 的那一趟**一个字节都不写**——连 `lastSync` 都不写。

    成批移除（超过 `bulk_removal_limit()`）要 `allowBulkRemovals: true` 才会写。
    「YouTube 上忽然少了一半」更像是上游出了岔子，不该由一个后台任务自己拍板。

    失败（网络不通、配额用完）会往 `playlists[pid].lastSync` 写一行、往日志打一行，
    再抛 502。**不能静默跳过**（spec §3.5）。
    """
    store, plan = sync_library(body or SyncIn(), user_id, record_preview_failure=True)
    return {**authenticated_state(store, user_id, token), "syncPlan": plan}


def sync_library(body: SyncIn, user_id: str, *,
                 record_preview_failure: bool = False) -> tuple[dict, dict]:
    pid = (body.playlistId or "").strip()
    if not pid:
        raise TrainingError(400, "要同步哪个片单？")

    # 锁外：先确认这个片单在片库里、拿到它的 URL。**这次 load_store 是唯一的一次
    # 持锁读，而且在慢调用之前就放掉**（和 `enrich` 那条一样）。
    with store_lock():
        store = load_store(user_id)
    before = store["library"]
    playlist = before["playlists"].get(pid)
    if playlist is None:
        raise TrainingError(404, "片库里没有这个片单")
    if pid.startswith("custom:"):
        raise ValueError("自建片单保留手动选择的视频，无需同步")
    bili_source = pid.startswith("bili:")
    if bili_source:
        _require_bili_auto(user_id)
    url = playlist.get("url") or playlist_url(pid)
    if not url:
        raise TrainingError(400, "这个片单没有可以再打开的链接，同步不了")

    # 锁外的慢调用。
    try:
        if not bili_source and bilibili.matches(url):
            raise ParseError("片单 ID 与 B 站来源链接不匹配")
        parsed = fetch_bili_source(pid, url) if bili_source else parse_url(url)
    except ParseError as e:
        message = str(e) or "解析失败"
        log.warning("同步失败 %s: %s", pid, message)
        if not body.dryRun or record_preview_failure:
            with store_lock():
                store = load_store(user_id)
                if _same_sync_source(store, pid, url) and record_failure(store, pid, message):
                    save_store(store, user_id)
        raise TrainingError(502, f"同步失败：{message}") from None

    with store_lock():
        store = load_store(user_id)
        current = _same_sync_source(store, pid, url)
        if current is None:
            if pid not in store["library"]["playlists"]:
                raise TrainingError(404, "片库里没有这个片单")
            raise TrainingError(409, "片单来源已变更，请重新预览")
        if not body.dryRun:
            current_videos = store["library"]["videos"]
            changed = any(
                current_videos.get(video.get("id")) != before["videos"].get(video.get("id"))
                for video in parsed.get("videos") or []
            )
            if current.get("videoIds") != playlist.get("videoIds") or changed:
                raise TrainingError(409, "片单内容已变更，请重新预览")
        try:
            plan = plan_sync(store, pid, parsed)
        except SyncError as e:
            message = str(e)
            log.warning("同步失败 %s: %s", pid, message)
            if (not body.dryRun or record_preview_failure) and record_failure(store, pid, message):
                save_store(store, user_id)
            raise TrainingError(502, f"同步失败：{message}") from None

        plan["dryRun"] = bool(body.dryRun)
        plan["message"] = describe(plan)
        plan["bulkRemovalLimit"] = bulk_removal_limit(
            len(current.get("videoIds") or []))
        if not body.dryRun:
            if plan["bulkRemoval"] and not body.allowBulkRemovals:
                raise TrainingError(409,
                    f"这次要移除 {len(plan['removed'])} 节，超过了一次"
                             f" {plan['bulkRemovalLimit']} 节的上限。"
                             "多半是 YouTube 那边出了岔子，先看看再决定。")
            plan = {**plan, **sync_playlist(store, pid, parsed)}
            plan["dryRun"] = False
            plan["message"] = describe(plan)
            hydrate_store_extras(store)
            save_store(store, user_id)
            log.info("同步 %s: %s", pid, plan["message"])
    return store, plan


def _same_sync_source(store: dict, pid: str, url: str) -> dict | None:
    playlist = store["library"]["playlists"].get(pid)
    if playlist is not None and (playlist.get("url") or playlist_url(pid)) == url:
        return playlist
    return None
