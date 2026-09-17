"""日期上的四条写路由：`PATCH /api/days/<date>`、`POST /api/days/{swap,complete,restore}`。

spec §5 第 17/18/22 行：**都要鉴权、都是全程锁**。第四条 `restore` 是 P5-A 加的
（补回错过的课，P5 spec §6.1），同样是纯本地读—改—写，同样全程锁。

## P5-A：已经过去的日子（`settled`）能改什么

`load_store` 读出来的 store 已经把过去固定好了。已固定的日子上：打卡 / 取消打卡、
备注、加练照旧；改主课视频**只改那一天的记录**、不动课表；休息 / 顺延 / 跳过 /
取消休息 / 并课 / 拆课 / 交换一律 409（`SettledDayError`，P5 spec §6）。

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
from app.api.schemas import CompleteIn, DayPatch, RestoreIn, SwapIn, parse_iso_date
from app.days_ops import add_day_extra, normalize_day_pin, replace_day_extras, swap_days
from app.models import ensure_day, load_store, save_store
from app.payloads import state_payload
from app.schedule import settled_of
from app.settle import PLAN_KEYS, SettledDayError, restore_missed, settle_past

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

    1. **`model_dump(exclude_unset=True)`**（spec §7.1）。现有代码靠
       `"consumeTrack" in data` 区分「没传」和「传了 null」，而 `null` 是有意义的
       值。直接读 `patch.consumeTrack` 会把「没传」也读成 `None`，一次只改备注的
       PATCH 就会清空当天的 `extras`、抹掉 `status`——不报错、没痕迹。
       **这是整次迁移最容易静默毁数据的一处。**
    2. **字段的处理次序**：`status` 先落、`completed` 可以再覆盖它、
       `overrideVideo` 分支还会回头重设 `consumeTrack`。这是一份有序的部分更新
       文档，不是一组互不相干的赋值。**照抄，别整理。**

    没有请求体时（`patch is None`）等价于 `data = {}`：老壳 `read_json` 对空 body
    返回 `{}`，照样 200（走一遍 `normalize_day_pin` + 保存）。
    """
    # 非法日期要 400。凭空造出来的 `days[]` 键日历永远不读，那是看不见的垃圾，
    # 不是看得见的错误（`app/server.py:427-429`）。
    date_str = parse_iso_date(date_str)
    data = patch.model_dump(exclude_unset=True) if patch is not None else {}
    store = load_store(user_id)
    settled = settled_of((store.get("days") or {}).get(date_str))
    if settled is not None:
        _refuse_planning_a_settled_day(date_str, data)
    day = ensure_day(store, date_str)

    if "status" in data:
        day["status"] = data["status"]
        if data["status"] == "rest":
            day["completed"] = False
    if "restReason" in data:
        day["restReason"] = data["restReason"]
    if "shiftSchedule" in data:
        day["shiftSchedule"] = bool(data["shiftSchedule"])
    if "mainOverrideVideoId" in data:
        day["mainOverrideVideoId"] = data["mainOverrideVideoId"]
    if "consumeTrack" in data:
        ct = data["consumeTrack"]
        day["consumeTrack"] = None if ct is None else bool(ct)
    if "courseCount" in data:
        # 并课: how many courses this date pulls. The mirror of 休息, which pulls
        # none — raising it moves the rest of the plan earlier.
        # 「是整数」和「1–10」两道检查现在由 `DayPatch.courseCount` 的
        # `Field(ge=1, le=MAX_COURSE_COUNT)` 做，越界照样是 400 + 中文
        # （`app/asgi.py` 的 `RequestValidationError` handler），只是文案换了。
        day["courseCount"] = data["courseCount"]
    if "note" in data:
        day["note"] = data["note"]
    if "extras" in data:
        day["extras"] = replace_day_extras(store, data["extras"] or [])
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
                _override_open_day(day, data, vid)

    if data.get("addExtra"):
        # `DuplicateExtra` 照常往外抛：`app/asgi.py` 的处理器把它变成 409
        # `{"error": ...}`，和老壳 `app/server.py:495-496` 一致，而且和那时一样
        # **不会走到下面的 save_store**。
        add_day_extra(store, date_str, data["addExtra"])

    # 改主课 · 推进 Track edits the program, not the date — see normalize_day_pin.
    # （已固定的日子它不碰：那天的课在它自己的记录上。）
    normalize_day_pin(store, date_str)

    # 今天打卡 → 固定今天；今天取消打卡 → 撤销今天的固定（P5 spec §3）。
    # 撤销只对今天成立：已经过去的日子取消打卡仍然是固定的。
    # 固定今天放在这次改动**之后**是对的：过去早在 load 时固定好了，这里只多出今天
    # 这一行，而今天打卡时用户看到、并且练了的，正是改完之后的这一行。
    if date_str == date.today().isoformat():
        if day.get("completed"):
            settle_past(store)
        else:
            day.pop("settled", None)

    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload


def _refuse_planning_a_settled_day(date_str: str, data: dict) -> None:
    """已固定的日子上，计划类字段一个都不许碰（P5 spec §6）。

    例外只有「改主课视频」：前端把它发成 `{overrideVideo, mainOverrideVideoId,
    consumeTrack}` 三个键一起，后两个是这个动作的一部分，不是单独的计划改动。
    """
    touched = [k for k in PLAN_KEYS if k in data]
    video = data.get("overrideVideo") or {}
    if video.get("id"):
        touched = [k for k in touched if not (
            k == "consumeTrack"
            or (k == "mainOverrideVideoId" and data[k] == video.get("id")))]
    if touched:
        raise SettledDayError(
            f"{date_str} 已经过去了，不能再改成休息、跳过或并课"
            "（错过的课可以在计划页「补回错过的课」）")


def _override_settled_day(day: dict, settled: dict, date_str: str, vid: str) -> None:
    """已固定的日子改主课：**只改这一天的记录**，不动课表、不还格子（P5 spec §6）。

    两种「改主课」（占不占课表）在这里是同一件事：意思都是「那天实际练的是这个」。
    spec §1.3 那 41 天，是因为「不占课表」会把那一格还回去；固定之后不还了。

    训练日改 `settled.slots[0].videoId`（并课那天改第一节，和 `set_day_course`
    一致）；自定义主课那天改 `mainOverrideVideoId`，它本来就只属于那一天。
    **不往日记录上写 `mainOverrideVideoId` / `consumeTrack`**：回滚到 P5-A 之前的
    代码时，旧代码会把那两个键当成「这天不占课表」，把格子还回去，重算过去。
    """
    kind = settled.get("kind")
    if kind == "workout" and settled.get("slots"):
        settled["slots"][0]["videoId"] = vid
    elif kind == "custom":
        day["mainOverrideVideoId"] = vid
    else:
        raise SettledDayError(f"{date_str} 那天没有主课，没有可改的")


def _override_open_day(day: dict, data: dict, vid: str) -> None:
    """还没固定的日子改主课：P5-A 之前的原样行为，次序一字未改。"""
    day["mainOverrideVideoId"] = vid
    # Default: freestyle — do not burn the Track program. consumeTrack=true
    # is normalized below into an edit of the queue item itself.
    if "consumeTrack" in data:
        ct = data["consumeTrack"]
        day["consumeTrack"] = None if ct is None else bool(ct)
    elif day.get("consumeTrack") is None:
        day["consumeTrack"] = False


@router.post("/api/days/restore")
@store_guard
def restore(body: RestoreIn,
            user_id: str = Depends(require_auth),
            token: str | None = Depends(token_from)):
    """补回错过的课（P5 spec §6.1）。

    替代的是「回头把那天改成休息·顺延」那个绕路：P5-A 之前那是唯一能把错过的课要回
    来的办法，代价是其他过去日子里 41 天被改写。现在过去一格不动，课插回各自轨道
    还没发出去那段的最前面，那几天标上 `restored`，清单里不再出现。
    """
    store = load_store(user_id)
    stats = restore_missed(store, body.dates)
    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    payload["restoreStats"] = stats
    return payload
