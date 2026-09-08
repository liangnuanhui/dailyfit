"""视频库四条 POST：`/api/parse`、`/api/library/{import,enrich-durations}`、`/api/export/md`。

spec §5 第 13-16 行，**四条路由三种锁形态**，一条都不许改：

| 路由 | 鉴权 | 锁 |
| --- | --- | --- |
| `POST /api/parse` | **是**（spec 说否，spec 错了，见下） | **无锁**（`@unlocked`） |
| `POST /api/library/import` | 是 | **自管锁**（`@self_locked`，函数体里自己取） |
| `POST /api/library/enrich-durations` | 是 | **自管锁** |
| `POST /api/export/md` | 是 | 全程锁（`@store_guard`） |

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
**是的，这些 handler 现在有两份**（`app/server.py:332-341`、`:343-368`、
`:506-607` 一份，这里一份），这是**有意的**：第二段上半段纯增量，老壳照常跑、
老测试一条不改。去重在下半段删 `server.py` 时做。

`enrich_durations` / `parse_or_library` 都绑成**本模块的模块级属性**：
`tests/test_lock_hoisting.py` 那套「把慢调用换成假的，在里面探锁」的测试打的
就是这个属性。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app import auth
from app.api.deps import require_auth, self_locked, store_guard, unlocked
from app.api.schemas import EnrichIn, ExportMdIn, ImportIn, ParseIn
from app.export_md import export_markdown
from app.models import ROOT, load_store, save_store, store_lock
from app.payloads import state_payload
from app.providers import (
    enrich_durations,
    merge_enriched_durations,
    parse_or_library,
    playlist_url,
    select_library_batch,
    split_id,
    watch_url,
)

# 四条都要鉴权（`/api/parse` 也要——见上面那段警告），所以挂在 router 上。
router = APIRouter(tags=["library"], dependencies=[Depends(require_auth)])


@router.post("/api/parse")
@unlocked
def parse(body: ParseIn | None = None):
    """`app/server.py:332-338`。**无锁，而且必须保持无锁。**

    它 shell out 给 yt-dlp，可以跑几分钟，而且从头到尾不写 store。一旦让它去等
    锁，「导入的时候页面还能用」就没了（`tests/test_lock_hoisting.py:372` 守着
    这条）。这里的 `load_store()` 同样在锁外——老壳 `app/server.py:329` 对
    `UNLOCKED_API` 走的就是 `nullcontext()`。
    """
    body = body or ParseIn()
    store = load_store()
    url = (body.url or "").strip()
    result = parse_or_library(url, store.get("library", {}).get("videos"))
    # default: enrich ALL durations unless explicitly false
    if body.enrichDurations:
        result["videos"] = enrich_durations(result["videos"], limit=None)
    return result


@router.post("/api/library/import")
@self_locked
def library_import(
    body: ImportIn | None = None, token: str | None = Depends(require_auth)
):
    """`app/server.py:340-341` → `_import`。两段式的入口，形状见 `_import`。"""
    return _import(body or ImportIn(), token)


def _import(body: ImportIn, token: str | None) -> dict[str, Any]:
    """Self-locked: enrich first with no lock held, then write under one.

    The enrich is the only slow part and it needs nothing from the store —
    `videos` comes straight off the request body and `enrich_durations`
    returns a brand-new list. So it runs first, outside the lock, and the
    store is not even loaded until the write loop is ready to run.

    （`app/server.py:506-523` 原样搬。**这个两段式必须保住**：合成一个函数、
    或者把 `load_store()` 提到 enrich 之前，都等于把 P2b-0.5 白做。）
    """
    videos = [v.model_dump(exclude_unset=True) for v in body.videos]
    action = body.action or "library_only"
    track_id = body.trackId
    playlist = body.playlist.model_dump(exclude_unset=True)
    # default enrich all durations on import
    if body.enrichDurations:
        videos = enrich_durations(videos, limit=None)

    with store_lock():
        return _import_write(videos, action, track_id, playlist, token)


def _import_write(
    videos: list[dict[str, Any]],
    action: str,
    track_id: Any,
    playlist: dict[str, Any],
    token: str | None,
) -> dict[str, Any]:
    """The read-modify-write half of an import. Call with the lock held.

    The store is loaded here, after the enrich, not before it: however long
    the network took, this is the store as it is right now.

    （`app/server.py:525-607` 原样搬，只多收一个 `token` —— 老壳在这里读的是
    `self._token()`。）
    """
    store = load_store()

    if playlist.get("id"):
        store["library"]["playlists"][playlist["id"]] = {
            "id": playlist["id"],
            "title": playlist.get("title") or playlist["id"],
            "url": playlist.get("url") or playlist_url(playlist["id"]),
            "videoIds": [v["id"] for v in videos if v.get("id")],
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
        }
        ids.append(vid)

    if action == "append_track" and track_id:
        tr = store["tracks"].setdefault(
            track_id,
            {"id": track_id, "name": track_id, "queue": [], "cursor": 0},
        )
        existing = set(tr.get("queue") or [])
        for vid in ids:
            if vid not in existing:
                tr.setdefault("queue", []).append(vid)
                existing.add(vid)

    if action == "replace_track_remaining" and track_id:
        tr = store["tracks"][track_id]
        tr["queue"] = ids
        tr["cursor"] = 0

    save_store(store)
    payload = state_payload(store)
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
def enrich(body: EnrichIn | None = None, token: str | None = Depends(require_auth)):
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
        store = load_store()

    ids = body.videoIds  # optional subset
    batch = select_library_batch(store["library"]["videos"], ids)
    enriched = enrich_durations(batch, limit=None)
    with store_lock():
        store = load_store()
        filled = merge_enriched_durations(store["library"]["videos"], enriched)
        save_store(store)
        payload = state_payload(store)
    payload["auth"] = auth.auth_status(token)
    payload["enrichStats"] = {
        "requested": len(batch),
        "withDuration": filled,
    }
    return payload


@router.post("/api/export/md", dependencies=[Depends(require_auth)])
@store_guard
def export_md(body: ExportMdIn | None = None):
    """`app/server.py:364-368`。全程锁，请求体一个字段都不读。"""
    store = load_store()
    text = export_markdown(store)
    return {"path": str(ROOT / "workout.md"), "content": text}
