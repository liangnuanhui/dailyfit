"""`/api/state` 那份响应体。从 `app/server.py:144` 原样搬来，逻辑一个字没改。

--------------------------------------------------------------------------
**是的，`state_payload` 现在有两份**（`server.py` 一份、这里一份），这是**有意的**，
不是复制粘贴的疏忽。P2b-1 切成三段，第一段纯增量：老壳照常跑、老测试一条不改，
新骨架可以独立验证、独立回滚。第二段抄路由、删旧壳时把 `server.py` 那份删掉，
去重在那时候做。（spec §4 的符号去向表：`state_payload` → `app/payloads.py`。）

--------------------------------------------------------------------------
`from app.models import save_store` 这行是**约束，不是风格**：

`state_payload` 里 `if hydrate_store_extras(store): save_store(store)` 这次写是
**真的会发生的**，而 `tests/test_extras.py:236` 靠 `patch("app.server.save_store")`
挡着它。第二段把那条测试指到 `app.payloads.save_store` 之后，它 patch 的就是
**本模块的模块级属性**——所以 `save_store` 必须在这里被 `from ... import` 绑成
模块级名字，函数体里直接用裸名字调用。

**反例，不许这么写**：`from app import models` 之后写 `models.save_store(store)`。
那样 patch 就没人读了，真的 `save_store` 会跑起来，**测试照样绿**却往真实训练
记录里写。（`d5b2ab8` 已经给那条测试补了路径重定向兜底，所以即便补丁失效也不会
写坏真实数据——但那是安全带，不是许可。）同理 §13.2、`app/boot.py` 的模块注释。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app import auth
from app.models import save_store
from app.schedule import (
    build_schedule,
    find_day,
    hydrate_store_extras,
    review_months,
    review_weeks,
    track_progress,
)
from app.sync_github import status as sync_status


def state_payload(store: dict[str, Any]) -> dict[str, Any]:
    if hydrate_store_extras(store):
        save_store(store)
    schedule = build_schedule(store)
    today = date.today().isoformat()
    today_row = find_day(schedule, today)
    return {
        "store": store,
        "schedule": schedule,
        "progress": track_progress(store, schedule),
        "today": today,
        "todayRow": today_row,
        # Reuse schedule — avoid a second full simulation on every /api/state
        "reviewWeeks": review_weeks(store, 12, schedule),
        "reviewMonths": review_months(store, 12, schedule),
        "auth": auth.auth_status(None),  # filled by handler with real token
        "sync": sync_status(),
    }
