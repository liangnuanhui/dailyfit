"""日期上的三条写路由：`PATCH /api/days/<date>`、`POST /api/days/{swap,complete}`。

spec §5 第 17/18/22 行：**三条都要鉴权、三条都是全程锁**。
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

from datetime import datetime

from fastapi import APIRouter, Depends

from app import auth
from app.api.deps import require_auth, store_guard, token_from
from app.api.schemas import CompleteIn, DayPatch, SwapIn, parse_iso_date
from app.days_ops import add_day_extra, normalize_day_pin, replace_day_extras, swap_days
from app.models import ensure_day, load_store, save_store
from app.payloads import state_payload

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
            day["mainOverrideVideoId"] = vid
            # Default: freestyle — do not burn the Track program. consumeTrack=true
            # is normalized below into an edit of the queue item itself.
            if "consumeTrack" in data:
                ct = data["consumeTrack"]
                day["consumeTrack"] = None if ct is None else bool(ct)
            elif day.get("consumeTrack") is None:
                day["consumeTrack"] = False

    if data.get("addExtra"):
        # `DuplicateExtra` 照常往外抛：`app/asgi.py` 的处理器把它变成 409
        # `{"error": ...}`，和老壳 `app/server.py:495-496` 一致，而且和那时一样
        # **不会走到下面的 save_store**。
        add_day_extra(store, date_str, data["addExtra"])

    # 改主课 · 推进 Track edits the program, not the date — see normalize_day_pin.
    normalize_day_pin(store, date_str)

    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload
