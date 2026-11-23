"""鉴权路由：`GET /api/auth/status`、`POST /api/auth/{login,logout}`，
以及多渠道登录与已登录账号绑定路由（Google、GitHub、微信网站应用、小红书 Web 扫码、阿里云 PNVS 短信）。

所有路由均标为 `@unlocked`：它们不碰 store dict，只操作 `users` / `identities` / `sessions`
及短信限额/挑战表。未配置对应渠道环境变量时，该渠道路由一律返回 404。
"""

from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from app import auth, db, models, oauth, oauth_github, oauth_wechat, oauth_xiaohongshu, sms_auth
from app.api.deps import token_from, unlocked
from app.api.schemas import LoginIn, SmsSendIn, SmsVerifyIn, XhsStartIn

router = APIRouter(tags=["auth"])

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
    return user_id, auth._token_hash(token)


def _masked_identities(user_id: str) -> list[dict[str, str | None]]:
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
            "provider": provider,
            "label": label or "",
            "createdAt": row["createdAt"],
        })
    return out


@router.get("/api/auth/status")
@unlocked
def auth_status(token: str | None = Depends(token_from)):
    base = auth.auth_status(token)
    identities: list[dict[str, str | None]] = []
    if base["authenticated"]:
        uid = auth.session_user(token)
        if uid:
            identities = _masked_identities(uid)
    return {
        **base,
        "providers": oauth.enabled_providers(),
        "ownerLoginEnabled": auth.owner_login_enabled(),
        "registrationMode": auth.registration_mode(),
        "smsEnabled": sms_auth.sms_configured() and not sms_auth.sms_paused(),
        "smsPaused": sms_auth.sms_configured() and sms_auth.sms_paused(),
        "xhsEnabled": oauth_xiaohongshu.xhs_configured(),
        "identities": identities,
    }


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


def _finish_oauth(
    provider: str,
    ident: dict,
    *,
    bind_user_id: str | None = None,
    expected_session_hash: str | None = None,
    current_token: str | None = None,
) -> Response:
    """登录认亲或已登录绑定 → 302 回 `/`（登录时发新会话 cookie）。"""
    conn = db.connect(models.DB_PATH)
    try:
        if bind_user_id is not None:
            current_uid = auth.session_user(current_token) if current_token else None
            if (
                not current_token
                or current_uid != bind_user_id
                or auth._token_hash(current_token) != expected_session_hash
            ):
                raise oauth.OAuthError("绑定会话已失效，请重新在账号页发起绑定")
            conn.execute("BEGIN IMMEDIATE")
            try:
                db.bind_identity(conn, provider, ident["sub"], bind_user_id, ident.get("email"))
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            return RedirectResponse("/#account", status_code=302)

        with conn:
            user_id = oauth.resolve_identity(
                conn, ident["sub"], ident["email"],
                ident["email_verified"], ident.get("name"), provider=provider,
            )
    finally:
        conn.close()

    session_token = auth.create_session(user_id)
    return RedirectResponse(
        "/", status_code=302,
        headers={"Set-Cookie": _set_cookie_header(session_token)},
    )


# ---------------------------------------------------------------------------
# P3-B：Google 登录 / 绑定
# ---------------------------------------------------------------------------


@router.get("/api/auth/oauth/google")
@unlocked
def oauth_google_start(bind: int = 0, token: str | None = Depends(token_from)) -> Response:
    if not oauth.google_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if bind else (None, None)
    return RedirectResponse(
        oauth.authorize_url(bind_user_id=bind_uid, session_hash=shash), status_code=302
    )


@router.get("/api/auth/callback/google")
@unlocked
def oauth_google_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    current_token: str | None = Depends(token_from),
) -> Response:
    if not oauth.google_configured():
        raise _not_found()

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
    return RedirectResponse(
        oauth_github.authorize_url(bind_user_id=bind_uid, session_hash=shash), status_code=302
    )


@router.get("/api/auth/callback/github")
@unlocked
def oauth_github_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    current_token: str | None = Depends(token_from),
) -> Response:
    if not oauth_github.github_configured():
        raise _not_found()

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
    return RedirectResponse(
        oauth_wechat.authorize_url(bind_user_id=bind_uid, session_hash=shash), status_code=302
    )


@router.get("/api/auth/callback/wechat")
@unlocked
def oauth_wechat_callback(
    code: str | None = None,
    state: str | None = None,
    current_token: str | None = Depends(token_from),
) -> Response:
    if not oauth_wechat.wechat_configured():
        raise _not_found()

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

    ident = result["identity"]
    purpose = result["purpose"]
    bind_uid = result["bindUserId"]
    conn = db.connect(models.DB_PATH)
    try:
        if purpose == "bind":
            current_uid = auth.session_user(token) if token else None
            if not current_uid or current_uid != bind_uid:
                raise oauth.OAuthError("绑定会话已失效，请重新发起扫码")
            conn.execute("BEGIN IMMEDIATE")
            try:
                db.bind_identity(conn, oauth_xiaohongshu.PROVIDER, ident["sub"], bind_uid, None)
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            return JSONResponse({"state": "authorized", "bound": True})

        with conn:
            user_id = oauth.resolve_identity(
                conn, ident["sub"], None, False, ident.get("name"),
                provider=oauth_xiaohongshu.PROVIDER,
            )
    finally:
        conn.close()

    session_token = auth.create_session(user_id)
    return JSONResponse(
        {"state": "authorized", "ok": True, **auth.auth_status(session_token)},
        headers={"Set-Cookie": _set_cookie_header(session_token)},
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
    body: SmsVerifyIn,
    token: str | None = Depends(token_from),
) -> Response:
    if not sms_auth.sms_configured():
        raise _not_found()
    bind_uid, shash = _bind_context(token) if body.purpose == "bind" else (None, None)
    conn = db.connect(models.DB_PATH)
    try:
        user_id = sms_auth.verify_code(
            conn,
            body.challengeId,
            body.phone,
            body.code,
            purpose=body.purpose,
            user_id=bind_uid,
            session_hash=shash,
        )
    except sms_auth.SmsAuthError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status_code)
    finally:
        conn.close()

    if body.purpose == "bind":
        return JSONResponse({"ok": True, "bound": True})
    session_token = auth.create_session(user_id)
    return JSONResponse(
        {"ok": True, **auth.auth_status(session_token)},
        headers={"Set-Cookie": _set_cookie_header(session_token)},
    )
