"""鉴权三条路由：`GET /api/auth/status`、`POST /api/auth/{login,logout}`。

spec §5 第 5/11/12 行：**三条都不鉴权、三条都是无锁**。

--------------------------------------------------------------------------
**是的，这三条 handler 现在有两份**（`app/server.py:267/294/305` 一份、这里一份），
这是**有意的**，不是复制粘贴的疏忽。P2b-1 第二段切成上下两半，上半段纯增量：
老壳 `app/server.py` 照常跑、老测试一条不改，新 router 可以独立验证、独立回滚。
入口切换、删 `server.py`、去重，都在下半段。

`from app import auth` 拿到的是**会话实现** `app/auth.py`，和本模块同名不同物：
前者是会话逻辑，后者是路由。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse, Response

from app import auth
from app.api.deps import token_from, unlocked
from app.api.schemas import LoginIn

router = APIRouter(tags=["auth"])


def _set_cookie_header(token: str) -> str:
    """照抄 `app/server.py:123-126` 那串 Set-Cookie，一个字节都不变。"""
    return (
        f"{auth.COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; "
        f"Max-Age={auth.SESSION_TTL_SEC}"
    )


def _clear_cookie_header() -> str:
    """`app/server.py:128-131`。"""
    return f"{auth.COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


# handler 一律普通 `def`，不写 `async def`（spec §10）。返回值也**不写返回标注**：
# 有标注 FastAPI 会拿它当 `response_model` 再过一遍序列化，而这些响应体是原样要
# 上 wire 的 store dict，不能被模型过滤。
@router.get("/api/auth/status")
@unlocked
def auth_status(token: str | None = Depends(token_from)):
    """`app/server.py:267-268`。这条在 `_api_get` 里排在鉴权**之前**，所以不挂
    `require_auth` —— 未登录的人正是靠它知道自己该登录。"""
    return auth.auth_status(token)


@router.post("/api/auth/login")
@unlocked
def login(body: LoginIn | None = None) -> Response:
    """`app/server.py:294-303`。密码错 → 401 `{"error": "密码错误"}`（不带
    `authRequired`，照旧）。"""
    body = body or LoginIn()
    token = auth.login(body.password or "")
    if token is None:
        return JSONResponse({"error": "密码错误"}, status_code=401)
    return JSONResponse(
        {"ok": True, **auth.auth_status(token)},
        headers={"Set-Cookie": _set_cookie_header(token)},
    )


@router.post("/api/auth/logout")
@unlocked
def logout(token: str | None = Depends(token_from)) -> Response:
    """`app/server.py:305-309`。请求体照旧不读（前端发的是 `"{}"`）。"""
    auth.logout(token)
    return JSONResponse(
        {"ok": True, **auth.auth_status(None)},
        headers={"Set-Cookie": _clear_cookie_header()},
    )
