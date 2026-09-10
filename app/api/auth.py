"""鉴权路由：`GET /api/auth/status`、`POST /api/auth/{login,logout}`，
外加 P3-B 的两条 Google 登录路由。

spec §5 第 5/11/12 行：**三条都不鉴权、三条都是无锁**。P3-B 加的两条同样
**不鉴权、无锁**——它们正是给没登录的人走的，而且从头到尾不碰 store dict
（只写 `users` / `identities` / `sessions`），所以 `@unlocked` 在这里是名副其实
的，不是偷懒。

--------------------------------------------------------------------------
上半段写这三条时老壳还在，两份并存；下半段删掉 `app/server.py` 之后，**这里是
唯一的一份**。下文的 `app/server.py:NNN` 是搬过来时的出处，不是活代码。

`from app import auth` 拿到的是**会话实现** `app/auth.py`，和本模块同名不同物：
前者是会话逻辑，后者是路由。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from starlette.responses import JSONResponse, RedirectResponse, Response

from app import auth, db, models, oauth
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
    `require_auth` —— 未登录的人正是靠它知道自己该登录。

    P3-B 多下发一个 `providers`：服务端配了哪几种第三方登录。**前端照着渲染，
    不许把按钮写死**——没配 Google 时这里是空列表，登录页就不该出现那个按钮。
    `providers` 只加在这一条上，不加进 `auth.auth_status()`：后者被塞进每一份
    state 响应的 `payload["auth"]` 里，那里没人需要这份清单。
    """
    return {**auth.auth_status(token), "providers": oauth.enabled_providers()}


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


# ---------------------------------------------------------------------------
# P3-B：Google 登录
# ---------------------------------------------------------------------------
#
# 两条路径**逐字符**就是下面这两个字面量 —— 已经登记在 Google 控制台里，改一个
# 字符线上就登不进来了。


def _not_found() -> HTTPException:
    """和别处的 404 逐字相同的那一句，不多透露一个字。"""
    return HTTPException(404, {"error": "not found"})


@router.get("/api/auth/oauth/google")
@unlocked
def oauth_google_start() -> Response:
    """302 到 Google 授权页。没配 Google 环境变量 → **404**。

    404 而不是 503/400：没配的时候这条路由在外面看就该和「压根没有这个功能」
    完全一样，和 `YOUTUBE_API_KEY` 那套是同一个套路。
    """
    if not oauth.google_configured():
        raise _not_found()
    return RedirectResponse(oauth.authorize_url(), status_code=302)


@router.get("/api/auth/callback/google")
@unlocked
def oauth_google_callback(code: str | None = None, state: str | None = None,
                          error: str | None = None) -> Response:
    """换 token、认亲、建会话、302 回 `/`。

    **第一件事就是核 `state`**，在碰 `code` 之前：`take_state()` 校验并当场
    作废（一次性）。缺失 / 不认识 / 过期 / 重放 → 一律 400，**不建任何会话**。
    少了这一步就是 CSRF：攻击者能把自己的授权码塞进受害者的浏览器，之后受害者
    记的每一条训练都写进攻击者的库里。

    `error=access_denied`（用户在授权页点了取消）也走同一条 400 —— 但仍然先把
    state 作废掉，不给它留在表里被重放的机会。
    """
    if not oauth.google_configured():
        raise _not_found()

    verifier = oauth.take_state(state)
    if verifier is None:
        raise oauth.OAuthError("登录状态已失效，请重新点一次登录")
    if error:
        raise oauth.OAuthError("Google 侧没有完成授权，请重试")
    if not code:
        raise oauth.OAuthError("Google 没有返回授权码，请重试")

    token = oauth.fetch_token(code, verifier)
    ident = oauth.identity_from_token(token)

    conn = db.connect(models.DB_PATH)
    try:
        with conn:
            user_id = oauth.resolve_identity(
                conn, ident["sub"], ident["email"],
                ident["email_verified"], ident.get("name"))
    finally:
        conn.close()

    session_token = auth.create_session(user_id)
    return RedirectResponse(
        "/", status_code=302,
        headers={"Set-Cookie": _set_cookie_header(session_token)})
