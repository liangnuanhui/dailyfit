"""视频库三条 POST：`/api/parse`、`/api/library/{import,enrich-durations}`。

spec §5 第 13-16 行原本是四条（第 16 行 `/api/export/md` 已随 Markdown 导出一起
删除，P3-0）：**剩下三条路由三种锁形态**，一条都不许改：

| 路由 | 鉴权 | 锁 |
| --- | --- | --- |
| `POST /api/parse` | **是**（spec 说否，spec 错了，见下） | **无锁**（`@unlocked`） |
| `POST /api/library/import` | 是 | **自管锁**（`@self_locked`，函数体里自己取） |
| `POST /api/library/enrich-durations` | 是 | **自管锁** |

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

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends

from app import auth
from app.api.deps import require_auth, self_locked, token_from, unlocked
from app.api.schemas import EnrichIn, ImportIn, ParseIn
from app.models import load_store, save_store, store_lock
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
from app.schedule import (
    consumed_total,
    drop_slots,
    materialize_rounds,
    open_round,
    set_track_order,
    upcoming_slots,
)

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
    action = body.action or "library_only"
    track_id = body.trackId
    playlist = body.playlist.model_dump(exclude_unset=True)
    # default enrich all durations on import
    if body.enrichDurations:
        videos = enrich_durations(videos, limit=None)

    with store_lock():
        return _import_write(videos, action, track_id, playlist, user_id, token)


def new_track_id(store: dict[str, Any]) -> str:
    """一个**服务端生成**的、不透明的轨道 id。

    以前这是前端的活：`app/static/app.js` 的 `derivedTrackId()` 拿
    `playlistId || title || url` 做种子跑 DJB2，得 `pl-<slug>-<hash36>`。**服务端
    没有任何对应物**，于是「这条轨道来自哪个片单」后端根本答不出来，全靠两边各算
    一次哈希碰巧相等。而且那套约定等于断言「轨道 ≡ 片单」，这个断言早就是假的——
    真实库里轨道 A 有 3 节课片单里没有。来源现在显式存成 `track.playlistId`，
    id 退回它本来的身份：一个不承载语义的键。
    """
    tracks = store.get("tracks") or {}
    while True:
        tid = "t-" + uuid.uuid4().hex[:12]
        if tid not in tracks:
            return tid


def find_track_by_playlist(store: dict[str, Any], playlist_id: Any) -> str | None:
    """哪条**在用的**轨道是从这个片单来的。归档的不算（它已经不在排期里了）。"""
    if not playlist_id:
        return None
    for tid, track in (store.get("tracks") or {}).items():
        if track.get("playlistId") == playlist_id and not track.get("archived"):
            return tid
    return None


def ensure_track(
    store: dict[str, Any],
    track_id: str | None = None,
    name: str | None = None,
    *,
    playlist_id: Any = None,
) -> dict[str, Any]:
    """取出这条轨道，没有就建——**并且同时把它加进 `trackOrder`**。

    `track_id` 没给时按 `playlist_id` 查：**「重新导入同一个片单 = 追加到同一条
    轨道」这个性质靠这里保住**，判断依据从「两边各算一次哈希碰巧相等」换成了
    存在轨道上的事实。查不到才建新的，id 由 `new_track_id()` 给。

    这两件事**必须是一件事**，不能是两句话。不在 `settings.trackOrder` 里的轨道
    是一条**幽灵轨道**：

        tracks: ['A','B','C']   trackOrder: ['B','A']
        排期里的课: ['a1','a2']          ← C 的 c1/c2 一条都没有

    `build_schedule`（`app/schedule.py:460-461`）是 `for tid in order` 取游标和
    队列的，`tracks` 里有而 `order` 里没有的轨道它**看都不看**。而
    `track_progress` 遍历的是 `tracks`——于是轨道存在、队列有货、片库页面和进度条
    都看得见它，**日历上却永远不出现，而且没有任何报错**。这是最难查的一类 bug：
    没有异常、没有日志、只有「我导入的东西去哪了」。

    所以「建轨道」这个动作在代码里只有这一个入口，而这个入口两件事一起做。
    `tests/test_tracks_from_playlists.py` 从两头钉死它：一头验导入建的轨道必然在 order 里，
    另一头验一条不在 order 里的轨道确实会被排期静默丢掉——证明这个不变量不是
    可有可无的洁癖。

    轨道**已经存在**时名字和 `playlistId` 都不动：用户后来可能改过名，也可能自己
    往里接了别的片单（真实库的轨道 B 就叫「Level Up → HIIT Hard」），重新导入不该
    把这些改回去。

    **进 order 走 `set_track_order()`**（P4-C）。以前这里是 `order.append(track_id)`
    一句话，而 order 一长，`order[workout_i % len(order)]` 就给**过去每一格**换了
    归属——真实库实测：导入一个新片单，64 个已过去的日子里 39 天的主课换掉了，
    不报错、没痕迹。`set_track_order` 先把已经发出去的那截轮转钉下来再改。
    """
    tracks = store.setdefault("tracks", {})
    track = tracks.get(track_id) if track_id else None
    if track is None and not track_id:
        track_id = find_track_by_playlist(store, playlist_id)
        track = tracks.get(track_id) if track_id else None
    if track is None:
        track_id = track_id or new_track_id(store)
        track = {
            "id": track_id,
            "name": (name or "").strip() or track_id,
            "playlistId": playlist_id or None,
            "rounds": [{"n": 1, "queue": [], "cursor": 0,
                        "done": False, "finishedAt": None}],
            "archived": False,
        }
        tracks[track_id] = track
    order = store.setdefault("settings", {}).setdefault("trackOrder", [])
    if track_id not in order:
        set_track_order(store, list(order) + [track_id])
    return track


def start_new_round(track: dict[str, Any]) -> dict[str, Any]:
    """封存现在这一遍，开下一遍。封存的遍照样排期，只是不再往里加课。"""
    rounds = materialize_rounds(track)
    today = date.today().isoformat()
    for rnd in rounds:
        if not rnd.get("done"):
            rnd["done"] = True
            rnd["finishedAt"] = today
    fresh = {"n": (rounds[-1].get("n") or len(rounds)) + 1 if rounds else 1,
             "queue": [], "cursor": 0, "done": False, "finishedAt": None}
    rounds.append(fresh)
    return fresh


def append_to_track(track: dict[str, Any], ids: list[str]) -> dict[str, Any]:
    """把这批课接到当前这一遍后面；整批都已经在里面了就**开新一遍**。

    老代码在这里对整条队列去重，于是「再导入一次 FORGE 开第 3 遍」是条**死路**：
    页面提示导入成功，队列纹丝不动（spec §2.2，第 2 遍是用户手工一节一节推出来的）。
    分了遍之后「又是同一批课」有了确切的意思——那就是新的一遍，不再是要去掉的重复。
    去重仍然留在**一遍之内**：同一遍里出现两次同一节课是切遍规则的断点，不能有。
    """
    materialize_rounds(track)
    current = open_round(track) or start_new_round(track)
    queue = current.setdefault("queue", [])
    seen = set(queue)
    fresh = []
    for vid in ids:
        if vid not in seen:
            fresh.append(vid)
            seen.add(vid)
    if ids and not fresh:
        current = start_new_round(track)
        queue = current["queue"]
        seen = set()
        for vid in ids:
            if vid not in seen:
                queue.append(vid)
                seen.add(vid)
        return current
    queue.extend(fresh)
    return current


def replace_track_remaining(
    store: dict[str, Any], track: dict[str, Any], ids: list[str]
) -> dict[str, Any]:
    """把这条轨道**还没发出去的那截**换成 `ids`。已经发出去的那截一格不动。

    名字里的 remaining 以前是假的。到 P4-C 为止这里是

        current["queue"] = list(ids)
        current["cursor"] = 0

    ——**整遍换掉**，包括这一遍里已经排到日历上的那几格。日历每次都从 `startDate`
    重算、没有任何东西钉在日期上，所以换掉的不只是未来：真实库上对轨道 B 用一次，
    7 月 24 日以来 B 的每一天都变成别的课，不报错、没痕迹（handoff §8、spec §13.1）。
    P4-D 顺手还掉它——否则页面上会多两个安全的编辑入口，而导入这条老路照旧能把
    记录冲掉。

    **「剩下的」是跨遍的。** 真实库的轨道 A 第 1 遍已封存却还剩一格没发出去，
    那一格同样属于「剩下的」；只清当前这一遍会让它在替换之后从中间冒出来。
    `upcoming_slots()` 给的正是整条流水线上 `>= consumed_total` 的那些格子。

    **`cursor` 一格不动**，理由同「跳到下一遍」：它是这一遍喂给模拟的起点，
    抬高或归零都会把已经发出去的课从流水线里抽走，整条日历往前塌。
    """
    materialize_rounds(track)
    tid = track.get("id")
    eaten = consumed_total(store, tid) if tid else 0
    drop_slots(upcoming_slots(track, eaten))
    current = open_round(track) or start_new_round(track)
    current.setdefault("queue", []).extend(ids)
    return current


def _import_write(
    videos: list[dict[str, Any]],
    action: str,
    track_id: Any,
    playlist: dict[str, Any],
    user_id: str,
    token: str | None,
) -> dict[str, Any]:
    """The read-modify-write half of an import. Call with the lock held.

    The store is loaded here, after the enrich, not before it: however long
    the network took, this is the store as it is right now.

    （`app/server.py:525-607` 原样搬，多收一个 `user_id`（store 的作用域）和一个
    `token`（填 `payload["auth"]`；老壳在这里读的是 `self._token()`）。）
    """
    store = load_store(user_id)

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

    if action == "append_track":
        # `track_id` 现在可以是空的：「导入为新片单」不再由前端派生 id，服务端按
        # `playlistId` 找回同一条轨道，找不到才建新的。
        tr = ensure_track(store, track_id, playlist.get("title"),
                          playlist_id=playlist.get("id"))
        append_to_track(tr, ids)

    if action == "replace_track_remaining" and track_id:
        # 走同一个 `ensure_track`：这条分支以前是 `store["tracks"][track_id]`，
        # 未知 id 直接 KeyError → 500。更要紧的是，就算它自己建轨道，也一样得
        # 进 `trackOrder`，否则同样是一条幽灵。
        tr = ensure_track(store, track_id, playlist.get("title"),
                          playlist_id=playlist.get("id"))
        replace_track_remaining(store, tr, ids)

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
