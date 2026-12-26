"""鉴权路由：`GET /api/auth/status`、`POST /api/auth/{login,logout}`，
以及多渠道登录与已登录账号绑定路由（Google、GitHub、微信网站应用、小红书 Web 扫码、阿里云 PNVS 短信）。

所有路由均标为 `@unlocked`：它们不碰 store dict，只操作 `users` / `identities` / `sessions`
及短信限额/挑战表。未配置对应渠道环境变量时，该渠道路由一律返回 404。
"""

from __future__ import annotations

import base64
import os
import secrets
import time
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from app import accounts, auth, db, models, oauth, oauth_github, oauth_wechat, oauth_xiaohongshu, sms_auth
from app import analytics
from app.api.deps import token_from, unlocked
from app.api.schemas import LoginIn, SmsSendIn, SmsVerifyIn, XhsStartIn

router = APIRouter(tags=["auth"])

PENDING_COOKIE = "fb_signup"
UTM_COOKIE = "dailyfit_utm"


def _utm_from_request(request: Request) -> str | None:
    return db.normalize_utm_source(request.cookies.get(UTM_COOKIE))
_XHS_NONCE_COOKIE = "fb_xhs_nonce"


def _set_cookie_header(token: str) -> str:
    return (
        f"{auth.COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; "
        f"Max-Age={auth.SESSION_TTL_SEC}"
    )


def _clear_cookie_header() -> str:
    return f"{auth.COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


def _client_ip(request: Request) -> str:
    """仅在显式开启 `FORGEBOARD_TRUST_PROXY=1` 时信任反代头，否则取直连地址。"""
    if os.environ.get(sms_auth.TRUST_PROXY_ENV, "").strip() == "1":
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _bind_context(token: str | None) -> tuple[str, str]:
    """校验当前会话并返回 `(user_id, session_hash)`，供已登录绑定新身份使用。"""
    user_id = auth.session_user(token) if token else None
    if not user_id or not token:
        raise HTTPException(401, {"error": "请先登录后再绑定新的登录方式", "authRequired": True})
    digest = auth._token_hash(token)
    if auth.password_login_enabled():
        conn = db.connect(models.DB_PATH)
        try:
            accounts.require_recent(conn, user_id, digest)
        finally:
            conn.close()
    return user_id, digest


def _masked_identities(user_id: str, token: str | None) -> list[dict[str, str | None]]:
    conn = db.connect(models.DB_PATH)
    try:
        rows = db.user_identities(conn, user_id)
    finally:
        conn.close()
    out: list[dict[str, str | None]] = []
    for row in rows:
        provider = row["provider"]
        label = row["email"]
        if provider == sms_auth.PROVIDER and row["providerUserId"]:
            label = sms_auth.mask_phone(row["providerUserId"])
        out.append({
            **({"bindingId": accounts.binding_id(auth._token_hash(token), row)}
               if token and auth.password_login_enabled() else {}),
            "provider": provider,
            "label": label or "",
            "createdAt": row["createdAt"],
        })
    return out


@router.get("/api/auth/status")
@unlocked
def auth_status(request: Request, token: str | None = Depends(token_from)):
    base = auth.auth_status(token)
    identities: list[dict[str, str | None]] = []
    uid = auth.session_user(token) if base["authenticated"] else None
    if uid:
        identities = _masked_identities(uid, token)
    extra = {}
    if uid:
        next_path = _post_login_next(request)
        if next_path:
            extra["authorizationNext"] = next_path
    if token and analytics.is_owner(uid):
        extra["isOwner"] = True
    if auth.password_login_enabled():
        extra["passwordEnabled"] = True
        conn = db.connect(models.DB_PATH)
        try:
            if uid and token:
                row = accounts.profile(conn, uid)
                if row is None:
                    with conn:
                        conn.execute("BEGIN IMMEDIATE")
                        accounts.ensure_name(conn, uid)
                        row = accounts.profile(conn, uid)
                style, avatar = conn.execute(
                    "SELECT avatar_style, avatar FROM account_names WHERE user_id=?", (uid,)).fetchone()
                extra.update(avatarStyle=style, autoName=bool(row[4]),
                             avatar=base64.b64encode(avatar).decode("ascii") if avatar else None)
                method = accounts.session_method(conn, uid, auth._token_hash(token))
                extra.update(username=row[0], hasPassword=bool(row[1]),
                             changesLeft=accounts.remaining(row), recentLogin=bool(method),
                             canReset=method in accounts.enabled_external())
            elif request.cookies.get(PENDING_COOKIE):
                pending = conn.execute("SELECT provider FROM pending_signups "
                                       "WHERE token_hash=? AND expires>?",
                                       (auth._token_hash(request.cookies[PENDING_COOKIE]), time.time())).fetchone()
                if pending:
                    extra["pendingProvider"] = pending[0]
        finally:
            conn.close()
    return {
        **extra,
        **base,
        "providers": oauth.enabled_providers(),
        "ownerLoginEnabled": auth.owner_login_enabled(),
        "registrationMode": auth.registration_mode(),
        "smsEnabled": sms_auth.sms_configured() and not sms_auth.sms_paused(),
        "smsPaused": sms_auth.sms_configured() and sms_auth.sms_paused(),
        "xhsEnabled": oauth_xiaohongshu.xhs_configured(),
        "identities": identities,
    }


@router.get("/api/owner/analytics")
@router.post("/api/owner/analytics")
@unlocked
def owner_analytics(request: Request, token: str | None = Depends(token_from)):
    uid = auth.session_user(token) if token and auth.auth_required() else None
    if not uid:
        return JSONResponse({"error": "未登录", "authRequired": True}, status_code=401)
    if not analytics.is_owner(uid):
        return JSONResponse({"error": "仅站主可查看"}, status_code=403)
    if request.method == "POST":
        try:
            analytics.refresh()
        except OSError:
            return JSONResponse({"error": "暂时无法刷新，请稍后重试或等待定时更新。"}, status_code=503)
    return analytics.snapshot()


@router.post("/api/auth/login")
@unlocked
def login(body: LoginIn | None = None) -> Response:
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
    auth.logout(token)
    return JSONResponse(
        {"ok": True, **auth.auth_status(None)},
        headers={"Set-Cookie": _clear_cookie_header()},
    )


# ---------------------------------------------------------------------------
# 第三方 OAuth 登录 / 绑定共用收尾
# ---------------------------------------------------------------------------


def _not_found() -> HTTPException:
    return HTTPException(404, {"error": "not found"})


def _start_redirect(url: str) -> Response:
    response = RedirectResponse(url, status_code=302)
    if auth.password_login_enabled():
        state = parse_qs(urlsplit(url).query)["state"][0]
        response.set_cookie("fb_oauth", state, httponly=True, samesite="lax", max_age=600)
    return response


def _check_browser(request, state):
    if auth.password_login_enabled() and (not state or request.cookies.get("fb_oauth") != state):
        raise oauth.OAuthError("请在发起登录的浏览器中重新验证")


def _post_login_next(request: Request | None) -> str | None:
    if request is None:
        return None
    from app import mcp_oauth
    candidate = request.cookies.get(mcp_oauth.POST_LOGIN_NEXT_COOKIE)
    return candidate if mcp_oauth.is_safe_post_login_next(candidate) else None


def _external_response(session, pending, *, redirect=False, next_path: str | None = None):
    if pending:
        response = (RedirectResponse("/#signup", status_code=302) if redirect
                    else JSONResponse({"ok": True, "state": "authorized", "pending": True}))
        response.set_cookie(PENDING_COOKIE, pending, httponly=True, samesite="lax", max_age=600)
        return response
    headers = {"Set-Cookie": _set_cookie_header(session)}
    if redirect:
        target = next_path or "/"
        response = RedirectResponse(target, status_code=302, headers=headers)
        if next_path:
            from app import mcp_oauth
            response.delete_cookie(mcp_oauth.POST_LOGIN_NEXT_COOKIE, path="/")
        return response
    return JSONResponse({"ok": True, "state": "authorized", **auth.auth_status(session)}, headers=headers)


def _finish_oauth(
    provider: str, ident: dict, *, bind_user_id=None, expected_session_hash=None,
    current_token=None, redirect=True, utm_source=None, next_path: str | None = None,
) -> Response:
    conn = db.connect(models.DB_PATH)
    try:
        if bind_user_id is not None:
            uid, digest = _bind_context(current_token)
            if uid != bind_user_id or digest != expected_session_hash:
                raise oauth.OAuthError("绑定会话已失效，请重新在账号页发起绑定")
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    accounts.bind(conn, uid, digest, provider, ident["sub"], ident.get("email"))
            except db.IdentityConflictError:
                if redirect and auth.password_login_enabled():
                    return RedirectResponse("/#bind-conflict", status_code=302)
                raise
            if redirect:
                return RedirectResponse("/#account", status_code=302)
            return JSONResponse({"state": "authorized", "bound": True})
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            result = accounts.external_login(conn, provider, ident["sub"], ident.get("email"),
                                             ident.get("email_verified", False), ident.get("name"),
                                             utm_source=utm_source)
    finally:
        conn.close()
    return _external_response(*result, redirect=redirect, next_path=next_path)


# ---------------------------------------------------------------------------
# P3-B：Google 登录 / 绑定
# ---------------------------------------------------------------------------


@router.get("/api/auth/oauth/google")
@unlocked
def oauth_google_start(bind: int = 0, token: str | None = Depends(token_from)) -> Response:
    if not oauth.google_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if bind else (None, None)
    return _start_redirect(oauth.authorize_url(bind_user_id=bind_uid, session_hash=shash))


@router.get("/api/auth/callback/google")
@unlocked
def oauth_google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    current_token: str | None = Depends(token_from),
) -> Response:
    if not oauth.google_configured():
        raise _not_found()

    _check_browser(request, state)
    detail = oauth.take_state_detail(state, provider=oauth.PROVIDER)
    if detail is None:
        raise oauth.OAuthError("登录状态已失效，请重新点一次登录")
    verifier, bind_uid, shash = detail
    if error:
        raise oauth.OAuthError("Google 侧没有完成授权，请重试")
    if not code:
        raise oauth.OAuthError("Google 没有返回授权码，请重试")

    token = oauth.fetch_token(code, verifier)
    ident = oauth.identity_from_token(token)
    return _finish_oauth(
        oauth.PROVIDER, ident,
        bind_user_id=bind_uid, expected_session_hash=shash, current_token=current_token,
        utm_source=_utm_from_request(request), next_path=_post_login_next(request),
    )


# ---------------------------------------------------------------------------
# P3-C：GitHub 登录 / 绑定
# ---------------------------------------------------------------------------


@router.get("/api/auth/oauth/github")
@unlocked
def oauth_github_start(bind: int = 0, token: str | None = Depends(token_from)) -> Response:
    if not oauth_github.github_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if bind else (None, None)
    return _start_redirect(oauth_github.authorize_url(bind_user_id=bind_uid, session_hash=shash))


@router.get("/api/auth/callback/github")
@unlocked
def oauth_github_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    current_token: str | None = Depends(token_from),
) -> Response:
    if not oauth_github.github_configured():
        raise _not_found()

    _check_browser(request, state)
    detail = oauth.take_state_detail(state, provider=oauth_github.PROVIDER)
    if detail is None:
        raise oauth.OAuthError("登录状态已失效，请重新点一次登录")
    _verifier, bind_uid, shash = detail
    if error:
        raise oauth.OAuthError("GitHub 侧没有完成授权，请重试")
    if not code:
        raise oauth.OAuthError("GitHub 没有返回授权码，请重试")

    token = oauth_github.fetch_token(code)
    ident = oauth_github.identity_from_token(token)
    return _finish_oauth(
        oauth_github.PROVIDER, ident,
        bind_user_id=bind_uid, expected_session_hash=shash, current_token=current_token,
        utm_source=_utm_from_request(request), next_path=_post_login_next(request),
    )


# ---------------------------------------------------------------------------
# D 阶段：微信网站应用扫码登录 / 绑定
# ---------------------------------------------------------------------------


@router.get("/api/auth/oauth/wechat")
@unlocked
def oauth_wechat_start(bind: int = 0, token: str | None = Depends(token_from)) -> Response:
    if not oauth_wechat.wechat_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if bind else (None, None)
    return _start_redirect(oauth_wechat.authorize_url(bind_user_id=bind_uid, session_hash=shash))


@router.get("/api/auth/callback/wechat")
@unlocked
def oauth_wechat_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    current_token: str | None = Depends(token_from),
) -> Response:
    if not oauth_wechat.wechat_configured():
        raise _not_found()

    _check_browser(request, state)
    detail = oauth.take_state_detail(state, provider=oauth_wechat.PROVIDER)
    if detail is None:
        raise oauth.OAuthError("登录状态已失效，请重新扫码")
    _verifier, bind_uid, shash = detail
    if not code:
        raise oauth.OAuthError("微信没有返回授权码，请重新扫码")

    token = oauth_wechat.fetch_token(code)
    ident = oauth_wechat.identity_from_token(token)
    return _finish_oauth(
        oauth_wechat.PROVIDER, ident,
        bind_user_id=bind_uid, expected_session_hash=shash, current_token=current_token,
        utm_source=_utm_from_request(request), next_path=_post_login_next(request),
    )


# ---------------------------------------------------------------------------
# D2 阶段：小红书 Web 扫码登录 / 绑定（Device Grant）
# ---------------------------------------------------------------------------


@router.post("/api/auth/oauth/xiaohongshu/start")
@unlocked
def oauth_xhs_start(
    request: Request,
    body: XhsStartIn | None = None,
    token: str | None = Depends(token_from),
) -> Response:
    if not oauth_xiaohongshu.xhs_configured():
        raise _not_found()
    body = body or XhsStartIn()
    bind_uid, shash = _bind_context(token) if body.purpose == "bind" else (None, None)
    nonce = (request.cookies.get(_XHS_NONCE_COOKIE) or "").strip() or secrets.token_urlsafe(24)
    data = oauth_xiaohongshu.start_device_auth(
        browser_nonce=nonce,
        purpose=body.purpose,
        bind_user_id=bind_uid,
        session_hash=shash,
    )
    resp = JSONResponse({"ok": True, **data})
    resp.set_cookie(_XHS_NONCE_COOKIE, nonce, max_age=600, httponly=True, samesite="lax", path="/")
    return resp


@router.get("/api/auth/oauth/xiaohongshu/poll")
@unlocked
def oauth_xhs_poll(
    request: Request,
    pollId: str = "",
    token: str | None = Depends(token_from),
) -> Response:
    if not oauth_xiaohongshu.xhs_configured():
        raise _not_found()
    nonce = (request.cookies.get(_XHS_NONCE_COOKIE) or "").strip()
    if not pollId or not nonce:
        return JSONResponse({"state": "expired"})
    shash = auth._token_hash(token) if token else None
    result = oauth_xiaohongshu.poll_device_auth(pollId, browser_nonce=nonce, session_hash=shash)
    if result["state"] != "authorized":
        return JSONResponse(result)

    return _finish_oauth(
        oauth_xiaohongshu.PROVIDER, result["identity"], redirect=False,
        bind_user_id=result["bindUserId"] if result["purpose"] == "bind" else None,
        expected_session_hash=shash, current_token=token,
        utm_source=_utm_from_request(request),
    )


# ---------------------------------------------------------------------------
# C 阶段：阿里云 PNVS 短信登录 / 绑定
# ---------------------------------------------------------------------------


@router.post("/api/auth/sms/send")
@unlocked
def sms_send(
    request: Request,
    body: SmsSendIn,
    token: str | None = Depends(token_from),
) -> Response:
    if not sms_auth.sms_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if body.purpose == "bind" else (None, None)
    conn = db.connect(models.DB_PATH)
    try:
        data = sms_auth.send_code(
            conn,
            body.phone,
            purpose=body.purpose,
            client_ip=_client_ip(request),
            user_id=bind_uid,
            session_hash=shash,
        )
        return JSONResponse(data)
    except sms_auth.SmsAuthError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status_code)
    finally:
        conn.close()


@router.post("/api/auth/sms/verify")
@unlocked
def sms_verify(
    request: Request,
    body: SmsVerifyIn,
    token: str | None = Depends(token_from),
) -> Response:
    if not sms_auth.sms_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if body.purpose == "bind" else (None, None)
    conn = db.connect(models.DB_PATH)
    try:
        result = sms_auth.verify_code(
            conn,
            body.challengeId,
            body.phone,
            body.code,
            purpose=body.purpose,
            user_id=bind_uid,
            session_hash=shash,
            utm_source=_utm_from_request(request),
        )
    except sms_auth.SmsAuthError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status_code)
    finally:
        conn.close()

    if body.purpose == "bind":
        return JSONResponse({"ok": True, "bound": True})
    return _external_response(*result)
