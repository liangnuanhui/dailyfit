"""只读的四条 GET：`/api/{state,schedule,review/weeks,store/export}`。

spec §5 第 6-10 行原本是五条（第 9 行 `/api/sync/status` 已随云同步一起删除，
P3-0）：**剩下四条都要鉴权、都是全程锁**。
全程锁 = handler 上打 `@store_guard`，锁罩住整个 handler
（对应今天 `app/server.py:209` 那一支）。

--------------------------------------------------------------------------
上半段写这些时老壳还在，两份并存；下半段删掉 `app/server.py` 之后，**这里是
唯一的一份**。下文的 `app/server.py:NNN` 是搬过来时的出处，不是活代码。

`load_store` 用 `from app.models import load_store` 绑成**本模块的模块级属性**，
测试要能 `patched(state, "load_store", ...)`（`tests/test_lock_hoisting.py:119`
那个小工具的用法）。路径全局 `models.DB_PATH` / `models.STORE_PATH` 反过来必须
走 `models.` 前缀取——那是 `app/models.py` 自己的事，这里不碰。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app import auth
from app.api.deps import require_auth, store_guard, token_from
from app.models import load_store
from app.payloads import schedule_payload, state_payload
from app.schedule import review_weeks

# 四条全要鉴权，所以挂在 router 上（spec §6：**鉴权是依赖，锁是装饰器**）。
# 需要 token 值的 handler 再自己 `Depends(require_auth)` 拿一次——FastAPI 对同一
# 个依赖有请求级缓存，只会真的跑一次。
router = APIRouter(tags=["state"], dependencies=[Depends(require_auth)])


@router.get("/api/state")
@store_guard
def get_state(user_id: str = Depends(require_auth),
              token: str | None = Depends(token_from)):
    """`app/server.py:274-277`。

    `require_auth` 给的是**作用域**（user_id），`token_from` 给的是**会话**标识。
    `state_payload` 里填的 `auth` 是 `auth_status(None)` 占位，handler 必须用
    **真实 token** 覆盖掉它（`app/server.py:276`），否则登录状态永远是「未登录」。
    """
    store = load_store(user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    return payload


@router.get("/api/schedule")
@store_guard
def get_schedule(user_id: str = Depends(require_auth)):
    """`app/server.py:278-279`。"""
    store = load_store(user_id)
    return {"schedule": schedule_payload(store)}


@router.get("/api/review/weeks")
@store_guard
def get_review_weeks(n: int = 12, user_id: str = Depends(require_auth)):
    """`app/server.py:280-282`：`?n=` 缺省 12。"""
    store = load_store(user_id)
    return {"weeks": review_weeks(store, n)}


@router.get("/api/store/export")
@store_guard
def get_store_export(user_id: str = Depends(require_auth)):
    """`app/server.py:285-286`。"""
    store = load_store(user_id)
    return {"store": store}
