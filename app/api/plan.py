"""编排：`PATCH /api/settings` 和 `PATCH /api/playlists/{pid}`（P6）。

| 路由 | 鉴权 | 锁 | 用途 |
| --- | --- | --- | --- |
| `PATCH /api/settings` | 是 | **全程锁** | `startDate`、`playlistOrder`、`scheduleMode` |
| `PATCH /api/playlists/{pid}` | 是 | **全程锁** | 跟练开关、取消勾选的节（P6 spec §8） |

两条都是纯本地「读—改—写」、一个网络调用都不做，所以是 `@store_guard`。
**不要**改成 `@self_locked`：那是给「先慢调用、后短写」的两段式路由的
（`/api/library/import`），自管锁只会多一份丢失更新的机会（`app/api/deps.py`）。

P4-C 到 P5-A3 这里还有五条轨道路由（`POST /api/tracks`、`PATCH/DELETE /api/tracks/{tid}`、
`POST /api/tracks/{tid}/rounds`、`PATCH /api/tracks/{tid}/rounds/current`），外加一整套
「只许改还没发出去的那截」的闸（冻结前缀、`consumed_total`、专用入口）。P6 删了轨道，
它们一起删了：

* 过去的日子是固定记录（P5-A），改排列、换模式、开关跟练都够不着它们——守着这条的是
  `tests/test_settled_leak_table.py`，不再是这里的闸；
* 排课没有自己的状态，下一节只看练过的记录（P6 spec §4.2），所以也没有「课表」可编辑。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.agent_service import TrainingError
from app.api.deps import require_auth, store_guard, token_from
from app.api.schemas import PlaylistPatch, SettingsPatch
from app.metrics import normalize_modules
from app.models import load_store, save_store
from app.payloads import authenticated_state
from app.schedule import hydrate_store_extras, playlist_courses, set_following
from app.settle import settled_days_in_use, unsettle_all

router = APIRouter(tags=["plan"], dependencies=[Depends(require_auth)])

# 片单短名字的上限。够写「力量」「HIIT」「帕梅拉 30 天」这种，又放不下一整个
# YouTube 标题——再长就不是短名字了，卡片和日历格子也放不下。
MAX_DISPLAY_NAME = 40


def _save_updated_store(store: dict[str, Any], user_id: str) -> dict[str, Any]:
    hydrate_store_extras(store)
    save_store(store, user_id)
    return store


def start_date_lock(store: dict[str, Any]) -> str | None:
    """挪开练日会打乱什么 —— 没有就是 None。理由只有一个，一句话，给人看。

    已经过去的日子是记录（P5-A 的 `settled`）：挪开练日会让模拟从另一天起步，和这些
    记录对不上——排出过课的，引擎会大声报错（`SettledHistoryError`）；自定义主课、
    休息这类不占课的，会被挪到开练日之前、从日历上消失。P5-B 会把开练日改成「未来从
    哪天开始排」，那时再解锁（P5 §7.2）。过去什么都没有（新账号、全是空壳）的照旧
    随便改。

    **这里曾经先判「打过卡」**，理由是「先把那些完成标记取消」。P5-A 之后那句是
    假话：开练日之后已经过去的日子，打没打卡都已经定下来了，取消打卡解不了锁，
    照做只会抹掉真实的训练记录。「这个日期是整张日历的起点」也不对了：v6 之前，
    开练日之前还有补录的日子。两条都删了，只留真的那一条。
    """
    if settled_days_in_use(store):
        return "已经过去的日子不会再变了，挪开练日会把它们打乱，所以现在改不了。"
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
    """开练日 + 片单排列 + 排课模式。**部分更新**，没传的字段一个都不许碰。

    `playlistOrder` 允许重复元素：`[A, A, B]` = 两天 A 一天 B（P6 spec §4.3）。里面每个
    片单都必须在片库里、并且开着跟练——跟练和在排列里是同一件事，开关只有一个入口
    （`PATCH /api/playlists/{pid}`）。

    改排列、换模式都是直接赋值：已经过去的日子是固定记录，引擎不重算它们（P5-A）。
    今天还没打卡的话，今天的课会跟着变——没练的课不算历史（P5 §5.3）。
    """
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    return authenticated_state(apply_settings_patch(user_id, data), user_id, token)


def apply_settings_patch(user_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Apply the partial update with the store lock held."""
    store = load_store(user_id)
    settings = store.setdefault("settings", {})

    if "startDate" in data:
        if not data["startDate"]:
            raise ValueError("开练日不能为空")
        reason = start_date_lock(store)
        if reason:
            raise TrainingError(409, reason)
        # 走到这里说明固定下来的日子全是空壳；清掉它们，让下一次读取按新的开练日
        # 重新固定——否则新开练日之前 / 之后的固定记录会和推算的起点对不上。
        unsettle_all(store)
        settings["startDate"] = data["startDate"]

    if "playlistOrder" in data:
        order = list(data["playlistOrder"] or [])
        playlists = (store.get("library") or {}).get("playlists") or {}
        for pid in order:
            if pid not in playlists:
                raise ValueError(f"片库里没有这个片单: {pid}")
            if not playlists[pid].get("following"):
                raise ValueError(f"「{playlists[pid].get('title') or pid}」没有打开跟练，"
                                 "先在片库里打开跟练")
        missing = [pid for pid, pl in playlists.items()
                   if pl.get("following") and pid not in order]
        if missing:
            raise ValueError(f"「{playlists[missing[0]].get('title') or missing[0]}」开着跟练，"
                             "排列里至少要有它一次；不想练它就在片库里关掉跟练")
        settings["playlistOrder"] = order

    if "scheduleMode" in data:
        if not data["scheduleMode"]:
            raise ValueError("排课模式不能为空")
        settings["scheduleMode"] = data["scheduleMode"]

    if "rotationHintSeen" in data:
        # 「怎么轮着来」已经主动展开过一次（P6-B，spec §6.1）。纯记号，排课一格不变。
        settings["rotationHintSeen"] = bool(data["rotationHintSeen"])

    if "modules" in data and data["modules"] is not None:
        settings["modules"] = normalize_modules(
            settings.get("modules"),
            data["modules"],
            strict=True,
        )

    return _save_updated_store(store, user_id)


@router.patch("/api/playlists/{pid}")
@store_guard
def patch_playlist(
    pid: str,
    patch: PlaylistPatch | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """跟练开关、取消勾选（P6 spec §4.3、§5）。

    * **打开跟练**：加到排列末尾；**关掉**：从排列里去掉它的所有位置。练过的记录不动，
      再打开从上次练到的地方接着排（排课只看练过的记录）。
    * **`excluded`**：取消勾选的节。不参与排课、不算进「一遍」的总节数；练过的记录照样在。
      全部取消勾选是 400——一节都不剩的片单没有「下一节」。
    * **`displayName`**：用户起的短名字（P6-B）。**只影响显示**——进度卡、日历、今日页、
      片库卡都用它，排课、进度、已固定的日子一个字节都不碰。空串 = 不起名，显示回退到
      YouTube 全名的截断。
    * **`order`**：用户自己排的顺序（P7-A，spec §3.3）。**整份**，不是逐条插队；
      里面的 id 必须是这个片单的节、不许重复。**空数组 = 撤掉手动顺序**，回到按标题
      里的 Day 数字排。这条改的是**未来**：已经过去的日子是固定记录，排课不重算它们
      （守着这条的是 `tests/test_settled_leak_table.py`）。

    片单 id 形如 `yt:PL…`，前端用 `encodeURIComponent` 发过来。
    """
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    return authenticated_state(apply_playlist_patch(user_id, pid, data), user_id, token)


def apply_playlist_patch(user_id: str, pid: str, data: dict[str, Any]) -> dict[str, Any]:
    """Apply the partial update with the store lock held."""
    store = load_store(user_id)
    playlists = (store.get("library") or {}).get("playlists") or {}
    playlist = playlists.get(pid)
    if playlist is None:
        raise TrainingError(404, "not found")

    if "excluded" in data:
        courses = playlist_courses(playlist)
        excluded = list(dict.fromkeys(data["excluded"] or []))
        unknown = [v for v in excluded if v not in courses]
        if unknown:
            raise ValueError(f"这些课不在这个片单里：{'、'.join(unknown[:5])}")
        if courses and len(excluded) >= len(courses):
            raise ValueError("至少要留一节课")
        playlist["excluded"] = excluded

    if "displayName" in data:
        name = str(data["displayName"] or "").strip()
        if len(name) > MAX_DISPLAY_NAME:
            raise ValueError(f"名字最多 {MAX_DISPLAY_NAME} 个字")
        playlist["displayName"] = name

    if "order" in data:
        courses = playlist_courses(playlist)
        order = list(data["order"] or [])
        dupes = [v for v in dict.fromkeys(order) if order.count(v) > 1]
        if dupes:
            raise ValueError(f"顺序里有重复的课：{'、'.join(dupes[:5])}")
        unknown = [v for v in order if v not in courses]
        if unknown:
            raise ValueError(f"这些课不在这个片单里：{'、'.join(unknown[:5])}")
        # 空数组 = 撤掉手动顺序（回到按 Day 数字排），所以键直接删掉而不是存 `[]`：
        # `manual_order()` 的判据是「这个列表空不空」，两种写法等价，但删掉之后
        # store 里不会留一个看起来像「排过、只是排空了」的痕迹。
        if order:
            playlist["order"] = order
        else:
            playlist.pop("order", None)

    if "following" in data:
        if data["following"] is None:
            raise ValueError("following 要么 true 要么 false")
        set_following(store, pid, bool(data["following"]))

    return _save_updated_store(store, user_id)
