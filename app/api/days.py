"""日期上的三条写路由：`PATCH /api/days/<date>`、`POST /api/days/{swap,complete}`。

spec §5 第 17/18/22 行：**都要鉴权、都是全程锁**。P5-A 加过的第四条
`POST /api/days/restore`（补回错过的课）随 P6 删了：下一节只看练过的记录，没打卡的课
第二天自己会排回来（P6 spec §4.2、§8）。

## P5-A：已经过去的日子（`settled`）能改什么

`load_store` 读出来的 store 已经把过去固定好了。已固定的日子上：打卡 / 取消打卡、
备注、加练照旧；改主课视频**只改那一天的记录**；休息 / 取消休息 / 并课 / 拆课 / 交换
一律 409（`SettledDayError`，P5 spec §6）。P8 只对已打卡的今天新增例外：训练日可改
`courseCount`，真正过去的日子仍按原规则处理。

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

from app import auth
from app.api.deps import require_auth, store_guard, token_from
from app.api.schemas import CompleteIn, DayPatch, SwapIn, parse_iso_date
from app.days_ops import (
    add_day_extra,
    give_back_extra_turns,
    override_day_course,
    replace_day_extras,
    swap_days,
    train_with_previous_day,
)
from app.models import ensure_day, load_store, save_store
from app.payloads import state_payload
from app.schedule import build_schedule, find_day
from app.legacy_schedule import settled_of  # 临时：Task 7 删掉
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
    store = load_store(user_id)
    swap_days(store, body.dateA, body.dateB)
    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload


@router.post("/api/days/complete")
@store_guard
def complete(body: CompleteIn,
             user_id: str = Depends(require_auth),
             token: str | None = Depends(token_from)):
    """`app/server.py:379-389`。"""
    store = load_store(user_id)
    day = ensure_day(store, body.date)
    day["completed"] = True
    day["completedAt"] = datetime.now().isoformat(timespec="seconds")
    if day.get("status") != "rest":
        day["status"] = "completed"
    settle_past(store)          # 打了卡的今天也固定（P5 spec §3）；别的日子是空操作
    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload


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
       `extras`、抹掉 `status`——不报错、没痕迹。**这是整次迁移最容易静默毁数据的一处。**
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
    store = load_store(user_id)
    settled = settled_of((store.get("days") or {}).get(date_str))
    if settled is not None:
        _refuse_planning_a_settled_day(date_str, settled, data)
    day = ensure_day(store, date_str)

    if "status" in data:
        day["status"] = data["status"]
        if data["status"] == "rest":
            day["completed"] = False
    if "restReason" in data:
        day["restReason"] = data["restReason"]
    if "mainOverrideVideoId" in data and not data.get("overrideVideo"):
        # 单独清掉改主课视频（传 null）：这天回到按轮转排课。带着 `overrideVideo` 时由
        # 下面那个分支处理。
        if data["mainOverrideVideoId"]:
            override_day_course(store, date_str, data["mainOverrideVideoId"])
        else:
            day["mainOverrideVideoId"] = None
            day.pop("takesTurn", None)
    carried_slots: list | None = None
    if "courseCount" in data:
        # 并课: how many courses this date takes. The mirror of 休息, which takes
        # none — raising it moves the rest of the plan earlier.
        # 「是整数」和「1–10」两道检查现在由 `DayPatch.courseCount` 的
        # `Field(ge=1, le=MAX_COURSE_COUNT)` 做，越界照样是 400 + 中文
        # （`app/asgi.py` 的 `RequestValidationError` handler），只是文案换了。
        if _can_recount(date_str, settled):
            # P8 §4.2：摘掉今天的固定记录，让函数尾部那句 `settle_past` 按新的
            # `courseCount` 重推一遍。`settle_past` 只补没固定的日子，不摘它就不会重算。
            carried_slots = list(settled.get("slots") or [])
            day.pop("settled", None)
        day["courseCount"] = data["courseCount"]
    merged_into_today: tuple[dict, list] | None = None
    if data.get("trainWithPreviousDay"):
        today_rec = (store.get("days") or {}).get(date.today().isoformat())
        today_settled = settled_of(today_rec)
        # 并进已打卡的今天时，多出来的那一节就是这一天此刻显示的那节课——按钮说的就是它。
        # 先记下来：重推今天不一定排得出它（今天打卡之后队列可能变过）。
        pulled = _first_slot(store, date_str) if today_settled is not None else None
        train_with_previous_day(store, date_str)
        if today_settled is not None and settled_of(today_rec) is None:
            # 队列课并进了已打卡的今天：`train_with_previous_day` 摘掉了今天的固定记录、
            # 改了 `courseCount`。和上面 `courseCount` 那支同一套 recount（P8 spec §4.2），
            # 只是打的日子是明天，所以尾部「今天打卡就固定」那句管不到，下面单独补。
            merged_into_today = (today_rec, list(today_settled.get("slots") or []), pulled)
    if "note" in data:
        day["note"] = data["note"]
    if "extras" in data:
        previous_extras = day.get("extras") or []
        day["extras"] = replace_day_extras(store, data["extras"] or [])
        # 删掉一条「放在前一天训练」挪来的加练 = 撤销那次挪动：它带走的轮转位还回去
        # （真正过去的日子不还，P5「过去不许改写」）。
        give_back_extra_turns(day, previous_extras, date_str)
    if "completed" in data:
        day["completed"] = bool(data["completed"])
        if day["completed"]:
            day["completedAt"] = datetime.now().isoformat(timespec="seconds")
            if day.get("status") != "rest":
                day["status"] = "completed"
        else:
            day["completedAt"] = None
            if day.get("status") == "completed":
                day["status"] = "planned"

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
        if day.get("completed"):
            settle_past(store)
        else:
            day.pop("settled", None)

    if carried_slots is not None:
        _keep_recorded_slots(day, carried_slots, data["courseCount"])

    if merged_into_today is not None:
        today_rec, carried, pulled = merged_into_today
        settle_past(store)
        _keep_recorded_slots(today_rec, carried, today_rec["courseCount"],
                             pulled=[pulled] if pulled else None)

    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload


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


def _first_slot(store: dict, date_str: str) -> dict | None:
    """这一天此刻排的第一节课，写成固定记录里一格的样子。"""
    row = find_day(build_schedule(store), date_str)
    mains = (row or {}).get("mains") or []
    if not mains:
        return None
    return {"playlistId": mains[0].get("playlistId"),
            "videoId": (mains[0].get("video") or {}).get("id")}


def _keep_recorded_slots(day: dict, carried: list, wanted: int,
                         pulled: list | None = None) -> None:
    """重推之后，把原来记着的那几节原样贴回去（P8 spec §4.3）。

    **这是本期唯一一处会静默毁数据的地方。**「已固定的日子改主课视频」改的是
    `settled["slots"][0]["videoId"]`，日记录上不留任何痕迹（`_override_settled_day`）。
    重推一遍会把它变回队列里那一节——上午那次修正就无声没了。所以加和减都只吸收
    多出来 / 少掉的那几格，原有的一格不动。

    同一次请求里又取消了打卡的话，尾部已经把 `settled` 摘掉了，这里没得贴，直接回来。

    ``pulled``：多出来的那几格**是哪几节已经知道了**（「放在前一天训练」并进今天：就是被点
    的那天的课）。这时不用重推出来的那几格——重推假设它排出来的前几格正是记录里的那几格，
    今天打卡之后队列变过（清掉一个钉子、加一条占位的加练……）就不成立，贴回原有几格之后
    多出来的那格可能和第一格是同一节，被点的那节反而不见了。重推照样跑：它定 `kind`、
    `turns`，排空时照样 409。
    """
    fresh = day.get("settled")
    if not isinstance(fresh, dict):
        return
    slots = list(fresh.get("slots") or [])
    if wanted > len(carried) and len(slots) <= len(carried):
        # 队列排空了：重推出来的没变长，这一次并课什么都没挪到（P8 spec §4.4）。
        # `raise` 走在 `save_store` 之前，这次请求一个字节都不落库。
        raise SettledDayError("后面没有课可以挪过来了")
    keep = min(len(slots), len(carried))
    slots[:keep] = carried[:keep]
    if pulled and wanted == len(carried) + len(pulled) and len(slots) == wanted:
        slots = list(carried) + list(pulled)
    fresh["slots"] = slots


def _override_settled_day(day: dict, settled: dict, date_str: str, vid: str) -> None:
    """已固定的日子改主课：**只改这一天的记录**（P5 spec §6）。

    意思是「那天实际练的是这个」。训练日改 `settled.slots[0].videoId`（并课那天改第一节）；
    自选视频的日子改 `mainOverrideVideoId`，它本来就只属于那一天。
    """
    kind = settled.get("kind")
    if kind == "workout" and settled.get("slots"):
        settled["slots"][0]["videoId"] = vid
    elif kind == "custom":
        day["mainOverrideVideoId"] = vid
    else:
        raise SettledDayError(f"{date_str} 那天没有主课，没有可改的")
