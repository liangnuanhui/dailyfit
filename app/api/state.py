"""只读的五条 GET：`/api/{state,schedule,review/weeks,sync/status,store/export}`。

spec §5 第 6-10 行：**五条都要鉴权、五条都是全程锁**。
全程锁 = handler 上打 `@store_guard`，锁罩住整个 handler
（对应今天 `app/server.py:209` 那一支）。

--------------------------------------------------------------------------
**是的，这些 handler 现在有两份**（`app/server.py:266-287` 一份、这里一份），
这是**有意的**：P2b-1 第二段的上半段纯增量，老壳照常跑、老测试一条不改。
去重在下半段删 `server.py` 时做。

`load_store` 用 `from app.models import load_store` 绑成**本模块的模块级属性**，
测试要能 `patched(state, "load_store", ...)`（`tests/test_lock_hoisting.py:119`
那个小工具的用法）。路径全局 `models.DB_PATH` / `models.STORE_PATH` 反过来必须
走 `models.` 前缀取——那是 `app/models.py` 自己的事，这里不碰。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app import auth
from app.api.deps import require_auth, store_guard
from app.models import load_store
from app.payloads import state_payload
from app.schedule import build_schedule, review_weeks
from app.sync_github import status as sync_status

# 五条全要鉴权，所以挂在 router 上（spec §6：**鉴权是依赖，锁是装饰器**）。
# 需要 token 值的 handler 再自己 `Depends(require_auth)` 拿一次——FastAPI 对同一
# 个依赖有请求级缓存，只会真的跑一次。
router = APIRouter(tags=["state"], dependencies=[Depends(require_auth)])


@router.get("/api/state")
@store_guard
def get_state(token: str | None = Depends(require_auth)):
    """`app/server.py:274-277`。

    `state_payload` 里填的 `auth` 是 `auth_status(None)` 占位，handler 必须用
    **真实 token** 覆盖掉它（`app/server.py:276`），否则登录状态永远是「未登录」。
    """
    store = load_store()
    payload = state_payload(store)
    payload["auth"] = auth.auth_status(token)
    return payload


@router.get("/api/schedule")
@store_guard
def get_schedule():
    """`app/server.py:278-279`。"""
    store = load_store()
    return {"schedule": build_schedule(store)}


@router.get("/api/review/weeks")
@store_guard
def get_review_weeks(n: int = 12):
    """`app/server.py:280-282`：`?n=` 缺省 12。"""
    store = load_store()
    return {"weeks": review_weeks(store, n)}


@router.get("/api/sync/status")
@store_guard
def get_sync_status():
    """`app/server.py:283-284`。

    这条用不上 `store`，但 `load_store()` 照旧无条件跑一次：它**不是纯读**
    （空库时会导入遗留 JSON、跑迁移、补写镜像），跳过它就改变了这个请求做的事。
    `app/server.py:314-318` 的注释解释的是同一件事。
    """
    load_store()
    return sync_status()


@router.get("/api/store/export")
@store_guard
def get_store_export():
    """`app/server.py:285-286`。"""
    store = load_store()
    return {"store": store}
