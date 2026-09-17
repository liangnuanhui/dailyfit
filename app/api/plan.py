"""编排：`/api/settings` 和 `/api/tracks*`（P4-C/D/E，spec §8.1 全部六条）。

| 路由 | 鉴权 | 锁 | 用途 |
| --- | --- | --- | --- |
| `PATCH /api/settings` | 是 | **全程锁** | `startDate`、`trackOrder`、`scheduleMode` |
| `POST /api/tracks` | 是 | **全程锁** | 新建空轨道 |
| `PATCH /api/tracks/{tid}` | 是 | **全程锁** | 重命名、归档 / 取消归档 |
| `DELETE /api/tracks/{tid}` | 是 | **全程锁** | 真删（仅无历史时） |
| `POST /api/tracks/{tid}/rounds` | 是 | **全程锁** | 开新一遍 / 跳到下一遍 |
| `PATCH /api/tracks/{tid}/rounds/current` | 是 | **全程锁** | 改当前这遍的队列（P4-D） |

六条都是纯本地「读—改—写」、一个网络调用都不做，所以是 `@store_guard`。
**不要**改成 `@self_locked`：那是给「先慢调用、后短写」的两段式路由的
（`/api/library/import`），这六条里没有慢调用，自管锁只会多一份丢失更新的机会
（`app/api/deps.py` 的两条警告）。

===========================================================================
# 这个模块只有一条不变量，六条路由都在守它

    任何编排动作都只许改「还没发出去的那截」。已经排过去的日子逐字节不动。

难点在于**日历里没有任何东西钉在日期上**（`days_ops.normalize_day_pin`）：每次
请求都从 `startDate` 重新模拟，轨道轮转是 `order[workout_i % len(order)]`。于是

* 改 `trackOrder`、
* 归档一条轨道（= 把它从 `trackOrder` 里拿掉）、
* 新建 / 导入一条轨道（= 让 `trackOrder` 长一格）、
* 换 `scheduleMode`（= 换掉「这一格取哪条」这条规则本身，P4-E），

**每一件都会把过去每一格的归属换掉**，不报错、不留痕。真实库副本实测
（2026-09-16，64 个已过去的日子）：43 / 42 / 39 天的主课会变。

所以本模块**从不直接给 `settings["trackOrder"]` / `settings["scheduleMode"]`
赋值**，一律走 `schedule.set_track_order()` / `schedule.set_schedule_mode()`：
它们先把已经发出去的那截轮转冻进
`settings.trackOrderPrefix`，再落新值。这是「改顺序从明天生效」（spec §7 第一行）
唯一能兑现的方式——spec 写的「已消耗格子不回头重算」在现有引擎上不成立，因为
根本没有「已消耗格子」这个东西，只有每次重算的一整条模拟。

同理，队列侧的动作（跳到下一遍 / 标记为已练 / P4-D 的队列编辑器）只碰
`>= consumed_total` 的格子，`cursor` **一格都不动**：`cursor` 是模拟的**起点**，
抬高它等于把已经发出去的课从流水线里抽走，整条日历往前塌一格。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app import auth
from app.api.deps import require_auth, store_guard, token_from
from app.api.library import ensure_track, start_new_round
from app.api.schemas import (
    RoundIn,
    RoundQueuePatch,
    SettingsPatch,
    TrackIn,
    TrackPatch,
)
from app.models import load_store, save_store
from app.payloads import state_payload
from app.settle import settled_slot_days, unsettle_all
from app.schedule import (
    consumed_index,
    consumed_total,
    current_round,
    drop_slots,
    materialize_rounds,
    open_round,
    set_schedule_mode,
    set_track_order,
    upcoming_slots,
)

router = APIRouter(tags=["plan"], dependencies=[Depends(require_auth)])


# ---------------------------------------------------------------------------
# 共用零件
# ---------------------------------------------------------------------------


def _saved(store: dict[str, Any], user_id: str, token: str | None) -> dict[str, Any]:
    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload


def _track_or_404(store: dict[str, Any], tid: str) -> dict[str, Any]:
    track = (store.get("tracks") or {}).get(tid)
    if track is None:
        raise HTTPException(404, {"error": "not found"})
    return track


def start_date_lock(store: dict[str, Any]) -> str | None:
    """挪开练日会毁掉什么 —— 没有就是 None。

    改 `startDate` 等于把整条模拟平移，**没有只影响未来的改法**：每一天取的还是
    同一条流水线上的同一格，只是落在别的日期上。所以 spec §7 的裁定是「有任何一天
    打过卡之后锁死，界面要给出理由」，理由由这里给。

    判据是**打过卡**（`days[*].completed`），不是「有没有 days 记录」：只排过没练过
    的日子没什么可毁的，新账号因此照样随便改。
    """
    done = sorted(d for d, rec in (store.get("days") or {}).items()
                  if rec.get("completed"))
    if done:
        return (f"已经有 {len(done)} 天打过卡（最早 {done[0]}）。改开练日会把这些日子"
                f"整体重算成别的课，没法只影响以后。要改的话，先把那些完成标记取消。")
    # P5-A：已经过去、并且真的排出过课的日子是**记录**（`settled`）。挪开练日会让
    # 模拟从另一天起步，和这些记录对不上——引擎会大声报错（`SettledHistoryError`），
    # 而不是悄悄重算。P5-B 会把开练日改成「未来从哪天开始排」，那时再解锁（P5 §7.2）。
    # 一格课都没排出过的过去（新账号、全是空日子）没什么可毁的，照旧随便改。
    settled = settled_slot_days(store)
    if settled:
        return (f"开练日之后已经过去的 {len(settled)} 天排出过课（最早 {settled[0]}），"
                "那些日子已经固定下来了，挪开练日会和它们对不上。")
    return None


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.patch("/api/settings")
@store_guard
def patch_settings(
    patch: SettingsPatch | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """开练日 + 轨道顺序 + 排课模式。**部分更新**，没传的字段一个都不许碰。

    `trackOrder` 允许重复元素：`["A","A","B"]` = 两天 A 一天 B（spec §7.1）。
    引擎按**位置**索引 order，本来就支持任意条，缺的一直是这个入口。

    `scheduleMode`（P4-E）是**另一个轴**：`trackOrder` 说的是「有哪些片单、
    按什么先后」，模式说的是「逐格轮流还是一条练完再下一条」。顺序执行 P4-D
    就能表达（把一条轨道重复到它的队列长度），但那要求把队列长度硬编码进
    `trackOrder`，而队列长度在 P4-D 之后是用户随时能改的——改一次顺序就散架。
    所以它是一个存下来的字段，不是又一种 order 摆法。

    **两个字段都要走各自的单一入口**（`set_track_order` / `set_schedule_mode`），
    它们都会先冻 `trackOrderPrefix`。两个都传时冻两次也没关系：
    `freeze_order_prefix()` 是幂等的，第二次拿到的还是同一串（前缀本身对
    `workout_i < len(prefix)` 的槽位有优先权，新的 order / 模式够不着它们）。
    """
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    store = load_store(user_id)

    if "startDate" in data:
        if not data["startDate"]:
            raise ValueError("开练日不能为空")
        reason = start_date_lock(store)
        if reason:
            raise HTTPException(409, {"error": reason})
        # 走到这里说明固定下来的日子一格课都没有；清掉它们，让下一次读取按新的开练日
        # 重新固定——否则新开练日之前 / 之后的固定记录会和模拟的起点对不上。
        unsettle_all(store)
        store.setdefault("settings", {})["startDate"] = data["startDate"]

    if "trackOrder" in data:
        order = list(data["trackOrder"] or [])
        tracks = store.get("tracks") or {}
        for tid in order:
            if tid not in tracks:
                raise ValueError(f"没有这条轨道: {tid}")
            if tracks[tid].get("archived"):
                raise ValueError(f"「{tracks[tid].get('name') or tid}」已归档，"
                                 "先取消归档再放回顺序里")
        set_track_order(store, order)

    if "scheduleMode" in data:
        if not data["scheduleMode"]:
            raise ValueError("排课模式不能为空")
        set_schedule_mode(store, data["scheduleMode"])

    return _saved(store, user_id, token)


@router.post("/api/tracks")
@store_guard
def create_track(
    body: TrackIn | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """新建一条空轨道。

    走的还是 `ensure_track()` 那唯一一道门——建轨道和进 `trackOrder` 必须是同一个
    动作，否则就是一条日历上永远不出现、却在进度条里看得见的**幽灵轨道**
    （`app/api/library.py` 的长注释）。
    """
    name = ((body or TrackIn()).name or "").strip()
    if not name:
        raise ValueError("轨道要有名字")
    store = load_store(user_id)
    ensure_track(store, None, name)
    return _saved(store, user_id, token)


@router.patch("/api/tracks/{tid}")
@store_guard
def patch_track(
    tid: str,
    patch: TrackPatch | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """重命名、归档 / 取消归档。

    **归档要把 `trackOrder` 里的全部出现位置都摘掉**，不是第一个——order 现在允许
    重复元素，残留一个位置就是一条「已归档却还在出课」的轨道。这是 `ensure_track`
    那条幽灵轨道不变量的镜像，`tests/test_plan_editing.py` 两头都钉了。

    队列和各遍一个字节都不动：归档是「不再排期」，不是「删掉」——硬删会让历史上
    那几天算不出课来（spec §7）。
    """
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    store = load_store(user_id)
    track = _track_or_404(store, tid)

    if "name" in data:
        name = (data["name"] or "").strip()
        if not name:
            raise ValueError("轨道要有名字")
        track["name"] = name

    if "archived" in data:
        archived = bool(data["archived"])
        track["archived"] = archived
        order = list((store.get("settings") or {}).get("trackOrder") or [])
        if archived:
            set_track_order(store, [t for t in order if t != tid])
        elif tid not in order:
            set_track_order(store, order + [tid])

    return _saved(store, user_id, token)


@router.delete("/api/tracks/{tid}")
@store_guard
def delete_track(
    tid: str,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """真删 —— **只在这条轨道一格都没发出去过的时候**。

    判据是 `consumed_total() == 0`（外加没有 `history` 那套 `startDate` 之前的
    老记录），不是「没打过卡」：已经在日历上露过面的轨道一删，那些天就算不出课来，
    历史被静默改写。练过的轨道走归档（spec §7）。

    这条判据顺带保证了删除不会留下悬空的冻结前缀：前缀记的是**真的被取用过**的
    轨道，一格都没发出去过的轨道不可能出现在里面。
    """
    store = load_store(user_id)
    track = _track_or_404(store, tid)
    name = track.get("name") or tid

    if track.get("history") or consumed_total(store, tid):
        raise HTTPException(409, {"error": (
            f"「{name}」已经排进过日历，删掉的话那几天就算不出课来了。"
            "改用「归档」：它会退出排期，已有的记录留着。")})

    order = list((store.get("settings") or {}).get("trackOrder") or [])
    set_track_order(store, [t for t in order if t != tid])
    store["tracks"].pop(tid, None)
    return _saved(store, user_id, token)


@router.post("/api/tracks/{tid}/rounds")
@store_guard
def post_round(
    tid: str,
    body: RoundIn | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """把这条轨道往前推一步：开新一遍 / 跳到下一遍 / 标记为已练。

    后两个是 spec §5.3 从迁移里挪出来的那个动作。迁移**故意没做**它：该退几格
    取决于模拟今天走到哪，而那个位置每天在动，迁移的产物会随运行日期漂移；更要紧
    的是「我这几节早练过了」是用户知情才该做的决定。

    ## 为什么跳过是「删掉未来的格子」，不是「抬高 cursor」

    `cursor` 是**这一遍喂给模拟的起点**，它前面的格子压根不在流水线上。抬高它
    等于把已经发出去的课从流水线里抽走，后面所有课整体前移一格——日历上每一个
    过去的日子都换一节课。删 `>= consumed_total` 的格子则只动未来。

    ## 「当前这一遍」不是 `open_round()`

    真实库轨道 A：第 1 遍 22 格、迁移时封存，模拟走到第 21 格；`open_round()` 给的
    是第 2 遍，而用户要跳过的那一格在第 1 遍里。所以跳过用的是
    `current_round()`——模拟此刻站着的那一遍。**封存保护的是已经发出去的那截，
    不是整条队列**：跳过只删未来的格子，`done` 仍然挡着「往里加课」和 P4-D 的
    队列编辑器。（这一条是 spec §5.3 与 §7「改已封存的遍 → 不提供入口」打架处的
    裁定，见测试同名用例。）
    """
    body = body or RoundIn()
    store = load_store(user_id)
    track = _track_or_404(store, tid)
    materialize_rounds(track)
    eaten = consumed_total(store, tid)

    if body.skipRemaining:
        standing = current_round(track, eaten)
        ahead = [(rnd, i) for rnd, i in upcoming_slots(track, eaten) if rnd is standing]
        drop_slots(ahead)
        if standing is open_round(track):
            start_new_round(track)
        return _saved(store, user_id, token)

    if body.skipCourses:
        drop_slots(upcoming_slots(track, eaten)[: body.skipCourses])
        return _saved(store, user_id, token)

    template: list[str] = []
    playlist_id = body.playlistId or track.get("playlistId")
    if playlist_id:
        playlist = (store.get("library") or {}).get("playlists", {}).get(playlist_id)
        if playlist is None:
            if body.playlistId:
                raise ValueError(f"片库里没有这个片单: {playlist_id}")
        else:
            template = [v for v in (playlist.get("videoIds") or [])]

    current = open_round(track)
    if current is not None and not (current.get("queue") or []):
        # 连点两次「开新一遍」不该攒出一叠空遍：空的那一遍就地用掉。
        fresh = current
    else:
        fresh = start_new_round(track)
    if template:
        fresh["queue"] = list(template)
    return _saved(store, user_id, token)


@router.patch("/api/tracks/{tid}/rounds/current")
@store_guard
def patch_current_round(
    tid: str,
    patch: RoundQueuePatch | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """当前这一遍的队列：插课、删课、重排（spec §8.1 第六条，P4-D）。

    ## 只许动 `>= consumed_total` 的部分

    这是本期唯一的硬约束（spec §7 第二行）。边界**不是** `round.cursor`——
    cursor 是这一遍喂给模拟的起点，真实库里轨道 A 的 cursor 是 0 而模拟已经
    吃掉 21 格。算出「这一遍里已经发出去几格」的是 `consumed_index()`，它复用
    模拟自己的游标，休息 / 顺延 / 并课把队列整体滑动时它跟着滑。

    前 `consumed_index` 格是**只读**的：请求要原样把它们带回来，差一格就是 409。
    为什么不让服务端自己拼后半截，见 `RoundQueuePatch` 的 docstring——一句话，
    服务端拼出来的东西客户端没见过，而这个接口改的正是「用户在屏幕上看到的
    那个列表」。

    ## 「当前这一遍」= `open_round()`，不是 `current_round()`

    两者在真实库上不是同一遍：轨道 A 第 1 遍已封存（22 格）而模拟才走到第 21 格，
    站着的是第 1 遍，**能编辑的是第 2 遍**。封存的那一遍按 spec §7 不提供编辑
    入口；它还没发出去的那几格只能走「跳到下一遍」删掉（§7.2 的裁定），不能在
    这里改内容——那已经不是「改未来」，而是改一份说好了不再动的东西。

    ## `cursor` 一格都不动

    同「跳到下一遍」：抬高 cursor 等于把已经发出去的课从流水线里抽走，
    后面所有课整体前移，每一个过去的日子都换一节课。
    """
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    if data.get("queue") is None:
        raise ValueError("要给一份新的队列（queue）")

    store = load_store(user_id)
    track = _track_or_404(store, tid)
    materialize_rounds(track)

    current = open_round(track)
    if current is None:
        raise HTTPException(409, {"error": (
            f"「{track.get('name') or tid}」现在这一遍已经封存，不能再编排了。"
            "先「开新一遍」，再往里排课。")})

    queue = [str(v) for v in data["queue"]]
    videos = (store.get("library") or {}).get("videos") or {}
    unknown = [v for v in queue if v not in videos]
    if unknown:
        # 片库里没有的 id 会在日历上排出一行**没有视频**的课：不报错、点不开、
        # 也查不出它是哪来的。在入口拦住比事后去认领一行空课便宜得多。
        raise ValueError(
            f"片库里没有这些课，先导入再排：{'、'.join(unknown[:5])}"
            + ("…" if len(unknown) > 5 else ""))

    frozen = consumed_index(store, tid)
    old = list(current.get("queue") or [])
    if queue[:frozen] != old[:frozen]:
        raise HTTPException(409, {"error": (
            f"这一遍的前 {frozen} 节已经排到日历上了，改不得——那会把已经过去的"
            "日子重算成别的课。刷新页面拿到最新的队列，再改后面的部分。")})

    current["queue"] = queue
    return _saved(store, user_id, token)
