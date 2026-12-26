"""`/api/state` 那份响应体。从 `app/server.py:144` 原样搬来，逻辑一个字没改。

--------------------------------------------------------------------------
第一段建这个文件时 `server.py` 里那份还在，两份并存；第二段（下）删掉老壳之后，
**这里是唯一的一份**（spec §4 的符号去向表：`state_payload` → `app/payloads.py`）。

--------------------------------------------------------------------------
`from app.models import save_store` 这行是**约束，不是风格**：

`state_payload` 里 `if hydrate_store_extras(store) and persist_extra_repairs: save_store(store, user_id)` 这次写是
**真的会发生的**，而 `tests/test_extras.py` 的
`test_state_payload_does_not_network_repair_extras` 靠
`patch("app.payloads.save_store")` 挡着它——它 patch 的就是**本模块的模块级
属性**，所以 `save_store` 必须在这里被 `from ... import` 绑成模块级名字，
函数体里直接用裸名字调用。

**反例，不许这么写**：`from app import models` 之后写 `models.save_store(store, user_id)`。
那样 patch 就没人读了，真的 `save_store` 会跑起来，**测试照样绿**却往真实训练
记录里写。（`d5b2ab8` 已经给那条测试补了路径重定向兜底，所以即便补丁失效也不会
写坏真实数据——但那是安全带，不是许可。）同理 §13.2、`app/boot.py` 的模块注释。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app import auth
from app.models import save_store
from app.muscles import (
    attach_schedule_muscles,
    review_heatmap,
    review_muscles,
)
from app.schedule import (
    build_schedule,
    find_day,
    hydrate_store_extras,
    playlist_progress,
    review_months,
    review_stats,
    review_weeks,
    today_stats,
)


def schedule_payload(store: dict[str, Any]) -> list[dict[str, Any]]:
    """让独立课表和完整状态返回同一组展示字段。"""
    return attach_schedule_muscles(
        build_schedule(store), (store.get("library") or {}).get("videos")
    )


def authenticated_state(store: dict[str, Any], user_id: str, token: str | None) -> dict[str, Any]:
    """Build a REST state response after the operation has handled persistence."""
    payload = state_payload(store, user_id, persist_extra_repairs=False)
    payload["auth"] = auth.auth_status(token)
    return payload


def state_payload(store: dict[str, Any], user_id: str, *,
                  persist_extra_repairs: bool = True) -> dict[str, Any]:
    """`user_id` 是**必需参数**：里面那次 `save_store` 必须落回**同一个人**的
    作用域。给它默认值 = 修好的 extras 静默写进别人的库（见 `app/models.py`）。"""
    if hydrate_store_extras(store) and persist_extra_repairs:
        save_store(store, user_id)
    schedule = schedule_payload(store)
    today_date = date.today()
    today = today_date.isoformat()
    today_row = find_day(schedule, today)
    return {
        "store": store,
        "schedule": schedule,
        # 每个片单练到第几遍（P5-A3），带 `following`：今日页只显示跟练中的，片库页全显示。
        # P6 之前这里还有一个按轨道的 `progress`（计划页的课表状态），随轨道删了。
        "playlistProgress": playlist_progress(store, schedule),
        # 首页那三个数（P6-B）：这一遍还剩多少节、练过多少节课、做过多少次加练。
        # 在这里算而不是在页面上算：它们和进度卡、下一节共用「练过」的口径，
        # 三份实现就是三个会各自漂走的数。
        "todayStats": today_stats(store, schedule),
        "today": today,
        "todayRow": today_row,
        # Reuse schedule — avoid a second full simulation on every /api/state
        "reviewWeeks": review_weeks(store, 12, schedule),
        "reviewMonths": review_months(store, 12, schedule),
        # 回顾页新加的四样（P7-B）：连着练了几天、每个片单练了多少、一遍用了多久、
        # 哪几段断了。**服务端算好**——前端再算一份就是第二套口径，这个项目在
        # `PROVIDERS` 表和短名字映射表上各漂开过一次。同样复用上面这份 schedule。
        "reviewStats": review_stats(store, schedule, today_date),
        "reviewMuscles": review_muscles(store, schedule, today_date),
        "reviewHeatmap": review_heatmap(store, schedule, today_date),
        "auth": auth.auth_status(None),  # filled by handler with real token
    }
