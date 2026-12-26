"""日期上的四条写路由：`PATCH /api/days/<date>`、`POST /api/days/{swap,insert,complete}`。

spec §5 第 17/18/22 行：**都要鉴权、都是全程锁**。P5-A 加过的另一条
`POST /api/days/restore`（补回错过的课）随 P6 删了：下一节只看练过的记录，没打卡的课
第二天自己会排回来（P6 spec §4.2、§8）。

## P5-A：已经过去的日子（`settled`）能改什么

`load_store` 读出来的 store 已经把过去固定好了。已固定的日子上：打卡 / 取消打卡、
备注、加练照旧；改主课视频**只改那一天的记录**；休息 / 取消休息 / 并课 / 拆课 / 交换
一律 409（`SettledDayError`，P5 spec §6）。P8 只对已打卡的今天新增例外：训练日可改
`courseCount`，真正过去的日子仍按原规则处理。P9 起这些都改的是 `plan`，见
`app/days_ops.py`。

第 22 行的 `addExtra` 分支 P2b-0.5 **明确没有**挪出锁（只给它加了时间上限），
这里也不许挪（spec §5 表下的说明、附录 A.2）。

--------------------------------------------------------------------------
上半段写这些时老壳还在，两份并存；下半段删掉 `app/server.py` 之后，**这里是
唯一的一份**。下文的 `app/server.py:NNN` 是搬过来时的出处，不是活代码。

`load_store` / `save_store` / `ensure_day` 都绑成**本模块的模块级属性**，
测试要能按属性打补丁（`tests/test_lock_hoisting.py` 那条
`test_a_route_outside_both_sets_still_holds_the_lock_end_to_end` 打的就是
`save_store`）。
"""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends

from app.api.deps import require_auth, store_guard, token_from
from app.api.schemas import CompleteIn, DayPatch, InsertIn, SwapIn, parse_iso_date
from app.days_ops import (
    add_day_extra,
    clear_override,
    clear_rest,
    insert_day,
    override_day_course,
    remove_day_extra,
    replace_day_extras,
    restore_auto,
    set_course_count,
    set_rest,
    set_rest_reason,
    swap_days,
    train_with_previous_day,
)
from app.models import ensure_day, load_store, save_store
from app.payloads import authenticated_state
from app.plan import plan_of, plan_slots
from app.schedule import hydrate_store_extras
from app.settle import PLAN_KEYS, SettledDayError, settle_past

router = APIRouter(tags=["days"], dependencies=[Depends(require_auth)])


@router.post("/api/days/swap")
@store_guard
def swap(body: SwapIn,
         user_id: str = Depends(require_auth),
         token: str | None = Depends(token_from)):
    """`app/server.py:370-377`。

    `dateA` / `date_a` 两种写法都收（`SwapIn` 的 `AliasChoices`），日期由模型的
    `parse_iso_date` 校验器把非法值挡在 400。
    """
    return authenticated_state(apply_swap(user_id, body.dateA, body.dateB), user_id, token)


def apply_swap(user_id: str, date_a: str, date_b: str) -> dict:
    """Apply and persist the operation with the store lock held."""
    store = load_store(user_id)
    swap_days(store, date_a, date_b)
    return _save_updated_store(store, user_id)


@router.post("/api/days/insert")
@store_guard
def insert(body: InsertIn,
           user_id: str = Depends(require_auth),
           token: str | None = Depends(token_from)):
    """把 `from` 那天的课插到 `to`，中间那一段依次让一格（P9 spec §3.2）。

    和 `/api/days/swap` 同一套：鉴权、全程锁、返回整份 state。已经过去的日子 409，
    不在日历上的 400（`days_ops.insert_day`）。
    """
    return authenticated_state(apply_insert(user_id, body.from_, body.to), user_id, token)


def apply_insert(user_id: str, source: str, destination: str) -> dict:
    """Apply and persist the operation with the store lock held."""
    store = load_store(user_id)
    insert_day(store, source, destination)
    return _save_updated_store(store, user_id)


@router.post("/api/days/complete")
@store_guard
def complete(body: CompleteIn,
             user_id: str = Depends(require_auth),
             token: str | None = Depends(token_from)):
    """`app/server.py:379-389`。"""
    return authenticated_state(apply_complete(user_id, body.date), user_id, token)


def apply_complete(user_id: str, target: str) -> dict:
    """Apply and persist the operation with the store lock held."""
    store = load_store(user_id)
    day = ensure_day(store, target)
    day["completed"] = True
    day["completedAt"] = datetime.now().isoformat(timespec="seconds")
    settle_past(store)          # 打了卡的今天也固定（P5 spec §3）；别的日子是空操作
    return _save_updated_store(store, user_id)


@router.patch("/api/days/{date_str}")
@store_guard
def patch_day(
    date_str: str,
    patch: DayPatch | None = None,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
):
    """`app/server.py:420-504`，**逐字段、逐次序照抄**。

    ## 作用域

    `date_str` 是路径参数，也就是这条路由里**唯一**一个「客户端指名的资源」。
    它被解出来之后只用在 `load_store(user_id)` 拿到的那份 store 上——别人的
    `2026-09-01` 从这里根本不可达，不需要（也不能）再去查一次「这天是不是别人
    的」：那次查询本身就是泄露。作用域外的请求（会话指向一个库里不存在的用户）
    由 `app/asgi.py` 统一变成 **404**，不是 403。

    ## 两条不许动的东西

    1. **`model_dump(exclude_unset=True)`**（spec §7.1）。「没传」和「传了 null」是两件事：
       直接读 `patch.note` 会把「没传」也读成 `None`，一次只改备注的 PATCH 就会清空当天的
       `extras`、清掉改主课视频——不报错、没痕迹。**这是整次迁移最容易静默毁数据的一处。**
    2. **字段的处理次序**：`status` 先落、`completed` 可以再覆盖它。这是一份有序的部分
       更新文档，不是一组互不相干的赋值。**照抄，别整理。**

    P6 删掉了 `shiftSchedule`（「跳过」）和 `consumeTrack`（「占不占课表」）两个字段：
    跳过和休息效果一样，课表不存在了（P6 spec §9 第 1 条、§7.2）。改主课视频只剩一种意思，
    见 `days_ops.override_day_course`。

    没有请求体时（`patch is None`）等价于 `data = {}`：照样 200。
    """
    # 非法日期要 400。凭空造出来的 `days[]` 键日历永远不读，那是看不见的垃圾，
    # 不是看得见的错误（`app/server.py:427-429`）。
    date_str = parse_iso_date(date_str)
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    return authenticated_state(apply_day_patch(user_id, date_str, data), user_id, token)


def apply_day_patch(user_id: str, date_str: str, data: dict) -> dict:
    """Apply the ordered partial update with the store lock held."""
    store = load_store(user_id)
    settled = plan_of((store.get("days") or {}).get(date_str))
    if settled is not None and not settled.get("settled"):
        settled = None
    if settled is not None:
        _refuse_planning_a_settled_day(date_str, settled, data)
    day = ensure_day(store, date_str)

    if data.get("restoreAuto"):
        # 「恢复自动排课」（P9-C）：先删掉这一天的 plan，同一次请求里的别的字段再照常落。
        restore_auto(store, date_str)
    if "status" in data:
        if data["status"] == "rest":
            set_rest(store, date_str, data.get("restReason"))
        elif data["status"] == "planned":
            clear_rest(store, date_str)
    if "restReason" in data and data.get("status") != "rest":
        set_rest_reason(store, date_str, data["restReason"] or "")
    if "mainOverrideVideoId" in data and not data.get("overrideVideo"):
        # 单独清掉改主课视频（传 null）：这天回到自动排课。带着 `overrideVideo` 时由
        # 下面那个分支处理。
        if data["mainOverrideVideoId"]:
            override_day_course(store, date_str, data["mainOverrideVideoId"])
        else:
            clear_override(store, date_str)
    if "courseCount" in data:
        # 这一天练几节：拆开（变少）和 P8 已打卡的今天加一节（变多）。
        # 越界由 `DayPatch.courseCount` 的 `Field(ge=1, le=MAX_COURSE_COUNT)` 挡成 400。
        set_course_count(store, date_str, data["courseCount"])
    if data.get("trainWithPreviousDay"):
        train_with_previous_day(store, date_str)
    if "note" in data:
        day["note"] = data["note"]
    if "extras" in data:
        day["extras"] = replace_day_extras(store, data["extras"] or [])
    if data.get("removeExtra") is not None:
        remove_day_extra(store, day, data["removeExtra"])
    if "completed" in data:
        day["completed"] = bool(data["completed"])
        day["completedAt"] = (datetime.now().isoformat(timespec="seconds")
                              if day["completed"] else None)
    if "rpe" in data:
        if data["rpe"] is None:
            day.pop("rpe", None)
        else:
            day["rpe"] = int(data["rpe"])

    if data.get("overrideVideo"):
        v = data["overrideVideo"]
        vid = v.get("id")
        if vid:
            store["library"]["videos"][vid] = {
                **store["library"]["videos"].get(vid, {}),
                **v,
                "id": vid,
            }
            if settled is not None:
                _override_settled_day(day, settled, date_str, vid)
            else:
                override_day_course(store, date_str, vid)

    if data.get("addExtra"):
        # `DuplicateExtra` 照常往外抛：`app/asgi.py` 的处理器把它变成 409
        # `{"error": ...}`，和老壳 `app/server.py:495-496` 一致，而且和那时一样
        # **不会走到下面的 save_store**。
        add_day_extra(store, date_str, data["addExtra"])

    # 今天打卡 → 固定今天；今天取消打卡 → 撤销今天的固定（P5 spec §3）。
    # 撤销只对今天成立：已经过去的日子取消打卡仍然是固定的。
    # 固定今天放在这次改动**之后**是对的：过去早在 load 时固定好了，这里只多出今天
    # 这一行，而今天打卡时用户看到、并且练了的，正是改完之后的这一行。
    if date_str == date.today().isoformat():
        settle_past(store)

    return _save_updated_store(store, user_id)


def _save_updated_store(store: dict, user_id: str) -> dict:
    hydrate_store_extras(store)
    save_store(store, user_id)
    return store


def _refuse_planning_a_settled_day(date_str: str, settled: dict, data: dict) -> None:
    """已固定的日子上，计划类字段一个都不许碰（P5 spec §6）。

    两个例外：

    1. **改主课视频**：前端把它发成 `{overrideVideo, mainOverrideVideoId}` 两个键
       一起，后一个是这个动作的一部分，不是单独的计划改动。
    2. **今天改「练了几节」**（P8 spec §4.1）：见 `_can_recount`。
    """
    touched = [k for k in PLAN_KEYS if k in data]
    video = data.get("overrideVideo") or {}
    if video.get("id"):
        touched = [k for k in touched
                   if not (k == "mainOverrideVideoId" and data[k] == video.get("id"))]
    if _can_recount(date_str, settled):
        touched = [k for k in touched if k != "courseCount"]
    if touched:
        raise SettledDayError(f"{date_str} 已经过去了，不能再改成休息或并课")


def _can_recount(date_str: str, settled: dict | None) -> bool:
    """这一天已经固定了，还能不能改「练了几节」（P8 spec §4.1）。

    只有**今天**，而且只有**训练日**。今天在明天到来之前都还在发生：下午又练了一节要
    记得进去，说错了也要拿得回来。真正过去的日子一律不行——P5-A 保护的是过去，不是今天。

    休息日和自选视频日（`custom`）没有队列位可加减，和 `_override_settled_day` 里
    「那天没有主课，没有可改的」是同一条判据。
    """
    return (settled is not None
            and settled.get("kind") == "workout"
            and date_str == date.today().isoformat())


def _override_settled_day(day: dict, settled: dict, date_str: str, vid: str) -> None:
    """已固定的日子改主课：**只改这一天的记录**（P5 spec §6）。

    意思是「那天实际练的是这个」。改第一节的视频（并课那天改第一节），它从哪个片单
    排出来的不变；自选视频的日子本来就没有片单。
    """
    slots = plan_slots(settled)
    if settled.get("kind") in ("workout", "custom") and slots:
        slots[0]["videoId"] = vid
        settled["slots"] = slots
    elif settled.get("kind") == "custom":
        settled["slots"] = [{"playlistId": None, "videoId": vid}]
    else:
        raise SettledDayError(f"{date_str} 那天没有主课，没有可改的")
