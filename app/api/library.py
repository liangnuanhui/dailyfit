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
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app import auth
from app.api.deps import require_auth, self_locked, token_from, unlocked
from app.api.schemas import EnrichIn, ImportIn, ParseIn, SyncIn
from app.models import load_store, save_store, store_lock
from app.payloads import state_payload
from app.providers import (
    ParseError,
    enrich_durations,
    merge_enriched_durations,
    parse_or_library,
    parse_url,
    playlist_url,
    select_library_batch,
    split_id,
    watch_url,
)
from app.sync_playlists import (
    SyncError,
    bulk_removal_limit,
    describe,
    plan_sync,
    record_failure,
    sync_playlist,
)

log = logging.getLogger("forgeboard.sync")
# 三条都要鉴权（`/api/parse` 也要——见上面那段警告），所以挂在 router 上。
router = APIRouter(tags=["library"], dependencies=[Depends(require_auth)])


@router.post("/api/parse")
@unlocked
def parse(body: ParseIn | None = None, user_id: str = Depends(require_auth)):
    """`app/server.py:332-338`。**无锁，而且必须保持无锁。**

    它 shell out 给 yt-dlp，可以跑几分钟，而且从头到尾不写 store。一旦让它去等
    锁，「导入的时候页面还能用」就没了（`tests/test_lock_hoisting.py:372` 守着
    这条）。这里的 `load_store()` 同样在锁外——老壳 `app/server.py:329` 对
    `UNLOCKED_API` 走的就是 `nullcontext()`。
    """
    body = body or ParseIn()
    store = load_store(user_id)
    url = (body.url or "").strip()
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
    """`app/server.py:340-341` → `_import`。两段式的入口，形状见 `_import`。"""
    return _import(body or ImportIn(), user_id, token)


def _import(body: ImportIn, user_id: str, token: str | None) -> dict[str, Any]:
    """Self-locked: enrich first with no lock held, then write under one.

    The enrich is the only slow part and it needs nothing from the store —
    `videos` comes straight off the request body and `enrich_durations`
    returns a brand-new list. So it runs first, outside the lock, and the
    store is not even loaded until the write loop is ready to run.

    （`app/server.py:506-523` 原样搬。**这个两段式必须保住**：合成一个函数、
    或者把 `load_store()` 提到 enrich 之前，都等于把 P2b-0.5 白做。）
    """
    videos = [v.model_dump(exclude_unset=True) for v in body.videos]
    playlist = body.playlist.model_dump(exclude_unset=True) if body.playlist else {}
    # default enrich all durations on import
    if body.enrichDurations:
        videos = enrich_durations(videos, limit=None)

    with store_lock():
        return _import_write(videos, playlist, user_id, token)


def _import_write(
    videos: list[dict[str, Any]],
    playlist: dict[str, Any],
    user_id: str,
    token: str | None,
) -> dict[str, Any]:
    """The read-modify-write half of an import. Call with the lock held.

    The store is loaded here, after the enrich, not before it: however long
    the network took, this is the store as it is right now.

    （`app/server.py:525-607` 原样搬，多收一个 `user_id`（store 的作用域）和一个
    `token`（填 `payload["auth"]`；老壳在这里读的是 `self._token()`）。）

    （P6）导入只做一件事：**放进片库**（P6 spec §6.4）。不再建轨道、不再有「接到哪条」。
    重新导入同一个片单：新增的视频接到末尾，已有的顺序、跟练开关、取消勾选都不动——
    预览里没勾的那几节不会因此从片单里消失。新片单默认**不跟练**：跟练只由用户手动打开
    （P6 spec §2）。
    """
    store = load_store(user_id)

    if playlist.get("id"):
        playlists = store["library"]["playlists"]
        prev = playlists.get(playlist["id"]) or {}
        incoming = [v["id"] for v in videos if v.get("id")]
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

    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    payload["importStats"] = {
        "count": len(ids),
        "withDuration": sum(
            1
            for i in ids
            if store["library"]["videos"].get(i, {}).get("durationSec") is not None
        ),
    }
    return payload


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
    body = body or EnrichIn()
    # 老壳的 `app/server.py:329-330`：自管锁的路由，这次 `load_store()` 是它
    # **唯一**一次持锁，而且在慢调用之前就放掉。
    with store_lock():
        store = load_store(user_id)

    ids = body.videoIds  # optional subset
    batch = select_library_batch(store["library"]["videos"], ids)
    enriched = enrich_durations(batch, limit=None)
    with store_lock():
        store = load_store(user_id)
        filled = merge_enriched_durations(store["library"]["videos"], enriched)
        save_store(store, user_id)
        payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    payload["enrichStats"] = {
        "requested": len(batch),
        "withDuration": filled,
    }
    return payload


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
    body = body or SyncIn()
    pid = (body.playlistId or "").strip()
    if not pid:
        raise HTTPException(400, {"error": "要同步哪个片单？"})

    # 锁外：先确认这个片单在片库里、拿到它的 URL。**这次 load_store 是唯一的一次
    # 持锁读，而且在慢调用之前就放掉**（和 `enrich` 那条一样）。
    with store_lock():
        store = load_store(user_id)
    playlist = ((store.get("library") or {}).get("playlists") or {}).get(pid)
    if playlist is None:
        raise HTTPException(404, {"error": "片库里没有这个片单"})
    url = playlist.get("url") or playlist_url(pid)
    if not url:
        raise HTTPException(400, {"error": "这个片单没有可以再打开的链接，同步不了"})

    # 锁外的慢调用。
    try:
        parsed = parse_url(url)
    except ParseError as e:
        message = str(e) or "解析失败"
        log.warning("同步失败 %s: %s", pid, message)
        with store_lock():
            store = load_store(user_id)
            row = record_failure(store, pid, message)
            if row is not None:
                save_store(store, user_id)
        raise HTTPException(502, {"error": f"同步失败：{message}"}) from None

    with store_lock():
        store = load_store(user_id)
        try:
            plan = plan_sync(store, pid, parsed)
        except SyncError as e:
            message = str(e)
            log.warning("同步失败 %s: %s", pid, message)
            if record_failure(store, pid, message) is not None:
                save_store(store, user_id)
            raise HTTPException(502, {"error": f"同步失败：{message}"}) from None

        plan["dryRun"] = bool(body.dryRun)
        plan["message"] = describe(plan)
        plan["bulkRemovalLimit"] = bulk_removal_limit(
            len(playlist.get("videoIds") or []))
        if not body.dryRun:
            if plan["bulkRemoval"] and not body.allowBulkRemovals:
                raise HTTPException(409, {
                    "error": f"这次要移除 {len(plan['removed'])} 节，超过了一次"
                             f" {plan['bulkRemovalLimit']} 节的上限。"
                             "多半是 YouTube 那边出了岔子，先看看再决定。"})
            plan = {**plan, **sync_playlist(store, pid, parsed)}
            plan["dryRun"] = False
            plan["message"] = describe(plan)
            save_store(store, user_id)
            log.info("同步 %s: %s", pid, plan["message"])
        payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    payload["syncPlan"] = plan
    return payload
