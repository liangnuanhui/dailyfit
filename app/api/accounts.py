"""用户名、密码、第三方建号确认和登录方式管理。"""
import time
from contextlib import closing, contextmanager

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from starlette.responses import JSONResponse

from app import accounts, auth, avatars, db, models
from app.api.auth import PENDING_COOKIE, _bind_context, _client_ip, _set_cookie_header, _utm_from_request
from app.api.deps import unlocked, token_from
from app.api.schemas import AccountInput, CredentialsIn, UsernameIn, PasswordIn, ChangePasswordIn, UnlinkIn


def enabled(request: Request):
    if not auth.password_login_enabled():
        raise HTTPException(404, {"error": "not found"})
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, {"error": "请从本站发起请求"})


router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=[Depends(enabled)])


def limit(conn, request, action, count, *extra):
    if not accounts.throttle(conn, [(action, _client_ip(request), count), *extra]):
        raise HTTPException(429, {"error": "尝试过于频繁，请稍后重试"})


def signed_in(token):
    return JSONResponse({"ok": True, **auth.auth_status(token)},
                        headers={"Set-Cookie": _set_cookie_header(token)})


def open_registration():
    if auth.registration_mode() != "open":
        raise HTTPException(403, {"error": "当前暂未开放新用户注册"})


@router.post("/password/check-username")
@unlocked
def available(request: Request, body: UsernameIn, token: str | None = Depends(token_from)):
    uid = auth.session_user(token)
    if not uid:
        open_registration()
    with closing(db.connect(models.DB_PATH)) as conn:
        limit(conn, request, "check", 90)
        _, key = accounts.normalize_name(body.username)
        row = conn.execute("SELECT user_id FROM account_names WHERE name_key=?", (key,)).fetchone()
        return {"available": not row or row[0] == uid}


@router.post("/password/register")
@unlocked
def register(request: Request, body: CredentialsIn):
    open_registration()
    with closing(db.connect(models.DB_PATH)) as conn, conn:
        limit(conn, request, "register", 12)
        accounts.normalize_name(body.username)
        hashed = accounts.password_hash(body.password)
        conn.execute("BEGIN IMMEDIATE")
        uid = db.create_user(conn, db.new_user_id(), signup_method="password", utm_source=_utm_from_request(request))
        accounts.set_name(conn, uid, body.username)
        conn.execute("UPDATE account_names SET password_hash=? WHERE user_id=?", (hashed, uid))
        token = auth.issue_session(conn, uid, "password")
    return signed_in(token)


@router.post("/password/login")
@unlocked
def login(request: Request, body: CredentialsIn):
    error = HTTPException(401, {"error": "用户名或密码错误"})
    try:
        _, key = accounts.normalize_name(body.username)
    except ValueError:
        raise error from None
    with closing(db.connect(models.DB_PATH)) as conn, conn:
        limit(conn, request, "login", 60, ("name", key, 12))
        lookup = "SELECT user_id,password_hash FROM account_names WHERE name_key=?"
        row = conn.execute(lookup, (key,)).fetchone()
        if not accounts.verify(row and row[1], body.password):
            raise error
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(lookup, (key,)).fetchone() != row:
            raise error
        token = auth.issue_session(conn, row[0], "password")
        conn.execute("DELETE FROM auth_attempts WHERE bucket=?", (auth._token_hash("name:" + key),))
    return signed_in(token)


@router.post("/signup/confirm")
@unlocked
def confirm(request: Request, body: UsernameIn):
    open_registration()
    with closing(db.connect(models.DB_PATH)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        token = accounts.confirm_signup(conn, request.cookies.get(PENDING_COOKIE, ""), body.username, utm_source=_utm_from_request(request))
    return signed_in(token)


@router.post("/signup/cancel")
@unlocked
def cancel(request: Request, body: AccountInput):
    with closing(db.connect(models.DB_PATH)) as conn, conn:
        conn.execute("DELETE FROM pending_signups WHERE token_hash=?",
                     (auth._token_hash(request.cookies.get(PENDING_COOKIE, "")),))
    response = JSONResponse({"ok": True})
    response.delete_cookie(PENDING_COOKIE)
    return response


@contextmanager
def recent(token):
    uid, digest = _bind_context(token)
    with closing(db.connect(models.DB_PATH)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        method = accounts.require_recent(conn, uid, digest)
        yield conn, uid, digest, method


@router.post("/username")
@unlocked
def rename(body: UsernameIn, token: str | None = Depends(token_from)):
    with recent(token) as (conn, uid, _, _method):
        accounts.set_name(conn, uid, body.username)
        return {"ok": True, "remaining": accounts.remaining(accounts.profile(conn, uid))}


def revoke_others(conn, uid, digest):
    conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (uid, digest))


@router.post("/unlink")
@unlocked
def unlink(body: UnlinkIn, token: str | None = Depends(token_from)):
    with recent(token) as (conn, uid, digest, method):
        accounts.unlink(conn, uid, body.provider, digest, body.bindingId)
        revoke_others(conn, uid, digest)
        if method == body.provider:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (digest,))
        return {"ok": True, "signedOut": method == body.provider}


def save_password(request, token, body, action):
    uid, digest = _bind_context(token)
    with closing(db.connect(models.DB_PATH)) as conn:
        method = accounts.require_recent(conn, uid, digest)
        limit(conn, request, "password", 30, ("manage", uid, 10))
        old = accounts.profile(conn, uid)
        if action == "bind":
            if old and old[1]:
                raise ValueError("已设置密码，请使用修改密码")
            name, _ = accounts.normalize_name(body.username)
            if old and not old[4] and name != old[0]:
                raise ValueError("设置密码请使用当前用户名，改名请单独操作")
        else:
            if not old or not old[1]:
                raise ValueError("请先设置密码")
            if action == "change" and not accounts.verify(old[1], body.currentPassword):
                raise ValueError("当前密码错误")
            if action == "reset" and method not in accounts.enabled_external():
                raise ValueError("请先使用已绑定的手机号或第三方账号重新登录")
        hashed = accounts.password_hash(body.password)
    # 哈希计算在写锁外。提交前再次核对会话与凭据，避免覆盖并发变更。
    with recent(token) as (conn, uid, digest, _method):
        if accounts.profile(conn, uid) != old:
            raise ValueError("账号信息已变更，请刷新后重试")
        if not old or (action == "bind" and old[4]):
            accounts.set_name(conn, uid, body.username)
        conn.execute("UPDATE account_names SET password_hash=? WHERE user_id=?", (hashed, uid))
        revoke_others(conn, uid, digest)
        if action == "reset":
            conn.execute("UPDATE sessions SET verified_at=NULL WHERE token_hash=?", (digest,))
    return {"ok": True}


@router.post("/password/bind")
@unlocked
def bind_password(request: Request, body: CredentialsIn, token: str | None = Depends(token_from)):
    return save_password(request, token, body, "bind")


@router.post("/password/change")
@unlocked
def change_password(request: Request, body: ChangePasswordIn, token: str | None = Depends(token_from)):
    return save_password(request, token, body, "change")


@router.post("/password/reset")
@unlocked
def reset_password(request: Request, body: PasswordIn, token: str | None = Depends(token_from)):
    return save_password(request, token, body, "reset")


def avatar_user(token):
    uid = auth.session_user(token)
    if not uid or not token:
        raise HTTPException(401, {"error": "未登录", "authRequired": True})
    return uid


def store_avatar(token, image):
    # 头像是普通资料修改，沿用有效会话。图片解码不占 SQLite 写锁。
    uid = avatar_user(token)
    with closing(db.connect(models.DB_PATH)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        session = db.session_row(conn, auth._token_hash(token))
        if not session or session[0] != uid or session[1] <= time.time():
            raise HTTPException(401, {"error": "未登录", "authRequired": True})
        accounts.ensure_name(conn, uid)
        conn.execute("UPDATE account_names SET avatar=? WHERE user_id=?", (image, uid))
    return {"ok": True}


@router.post("/avatar")
@unlocked
def upload_avatar(request: Request, image: bytes = Body(media_type="application/octet-stream"),
                  token: str | None = Depends(token_from)):
    uid = avatar_user(token)
    with closing(db.connect(models.DB_PATH)) as conn:
        limit(conn, request, "avatar", 50, ("upload", uid, 12))
    return store_avatar(token, avatars.thumbnail(image))


@router.post("/avatar/reset")
@unlocked
def reset_avatar(body: AccountInput, token: str | None = Depends(token_from)):
    return store_avatar(token, None)
