"""FastAPI router for DailyFit unified MCP Streamable HTTP & OAuth 2.1 endpoints."""

from __future__ import annotations

import base64
import contextlib
import json
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app import accounts, auth, db, i18n, mcp_oauth, mcp_server, models, webhooks
from app.api.deps import bearer_token_from, require_auth, self_locked, store_guard, token_from, unlocked

router = APIRouter(tags=["mcp"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


async def _raw_body(request: Request) -> bytes:
    return await request.body()


def _base_url(request: Request) -> str:
    return mcp_oauth.normalize_public_base(str(request.base_url))


def _locale(request: Request) -> str:
    return i18n.extract_headers_locale(request.headers, request.cookies)


def _parse_form_or_json(request: Request, raw: bytes) -> dict[str, str]:
    ctype = (request.headers.get("content-type") or "").lower()
    if not raw:
        return {}
    if "application/json" in ctype:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {str(k): "" if v is None else str(v) for k, v in parsed.items()}
    try:
        qs = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError:
        return {}
    return {k: (vals[0] if vals else "") for k, vals in qs.items()}


def _extract_basic_client_auth(request: Request) -> tuple[str | None, str | None]:
    header = (request.headers.get("authorization") or "").strip()
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return None, None
    try:
        decoded = base64.b64decode(encoded.strip()).decode("utf-8")
    except Exception:
        return None, None
    cid, sep, secret = decoded.partition(":")
    if not sep:
        return None, None
    return cid, secret


def _account_display_label(conn, user_id: str) -> str:
    if auth.password_login_enabled():
        row = accounts.profile(conn, user_id)
        if row and row[0]:
            return str(row[0])
    user = conn.execute("SELECT email, display_name FROM users WHERE id = ?", (user_id,)).fetchone()
    if user:
        email, display_name = user[0], user[1]
        if display_name:
            return str(display_name)
        if email:
            return str(email)
    return "Owner" if user_id == models.owner_user_id() else user_id[:12]


def _resolve_mcp_auth(request: Request) -> dict[str, Any] | None:
    raw = bearer_token_from(request)
    if not raw:
        return None
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        oauth_ctx = mcp_oauth.resolve_access_token(conn, raw)
        if oauth_ctx is not None:
            return oauth_ctx
        legacy = webhooks.resolve_api_token(conn, raw)
        if legacy is not None:
            can_write = legacy.get("scope") == "read_write"
            scopes = (
                [mcp_oauth.SCOPE_READ, mcp_oauth.SCOPE_WRITE]
                if can_write
                else [mcp_oauth.SCOPE_READ]
            )
            return {
                "userId": str(legacy["userId"]),
                "grantId": legacy.get("id"),
                "clientId": "api_token",
                "clientName": legacy.get("name") or "API Token",
                "scopes": scopes,
                "canWrite": can_write,
                "authType": "api_token",
            }
    return None


def _mcp_unauthorized(request: Request, *, error: str | None = None, description: str | None = None) -> JSONResponse:
    base = _base_url(request)
    headers = {
        **_NO_STORE,
        "WWW-Authenticate": mcp_oauth.www_authenticate_header(
            base, error=error, description=description
        ),
    }
    return JSONResponse(
        {"error": "unauthorized", "error_description": description or "Bearer token required"},
        status_code=401,
        headers=headers,
    )


# ---------------------------------------------------------------------------
# OAuth 2.1 Discovery (RFC 9728 & RFC 8414)
# ---------------------------------------------------------------------------


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
@unlocked
def oauth_protected_resource(request: Request) -> JSONResponse:
    return JSONResponse(
        mcp_oauth.protected_resource_metadata(_base_url(request)),
        headers=_NO_STORE,
    )


@router.get("/.well-known/oauth-authorization-server")
@router.get("/.well-known/openid-configuration")
@unlocked
def oauth_authorization_server(request: Request) -> JSONResponse:
    return JSONResponse(
        mcp_oauth.authorization_server_metadata(_base_url(request)),
        headers=_NO_STORE,
    )


# ---------------------------------------------------------------------------
# OAuth 2.1 Dynamic Client Registration (RFC 7591)
# ---------------------------------------------------------------------------


@router.post("/oauth/register")
@unlocked
def oauth_register(raw: bytes = Depends(_raw_body)) -> JSONResponse:
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JSONResponse(
            {"error": "invalid_client_metadata", "error_description": "Invalid JSON body"},
            status_code=400,
            headers=_NO_STORE,
        )
    try:
        with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
            created = mcp_oauth.register_client(conn, payload)
        return JSONResponse(created, status_code=201, headers=_NO_STORE)
    except mcp_oauth.OAuthProtocolError as exc:
        return JSONResponse(exc.to_dict(), status_code=exc.status_code, headers=_NO_STORE)


# ---------------------------------------------------------------------------
# OAuth 2.1 Authorization & Consent UI
# ---------------------------------------------------------------------------


@router.get("/oauth/authorize")
@unlocked
def oauth_authorize_get(
    request: Request,
    client_id: str = "",
    redirect_uri: str = "",
    response_type: str = "code",
    scope: str = "",
    state: str = "",
    code_challenge: str = "",
    code_challenge_method: str = "",
    resource: str = "",
    token: str | None = Depends(token_from),
) -> Response:
    locale = _locale(request)
    is_zh = locale == "zh"
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        try:
            client, normalized_scope = mcp_oauth.validate_authorize_params(
                conn,
                client_id=client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                scope=scope,
            )
        except mcp_oauth.OAuthProtocolError as exc:
            err_title = "授权请求无效" if is_zh else "Invalid Authorization Request"
            response = HTMLResponse(
                mcp_oauth.render_error_page(locale=locale, title=err_title, message=exc.description),
                status_code=400,
                headers=_NO_STORE,
            )
            if mcp_oauth.POST_LOGIN_NEXT_COOKIE in request.cookies:
                response.delete_cookie(mcp_oauth.POST_LOGIN_NEXT_COOKIE, path="/")
            return response

        user_id = auth.session_user(token)
        if not user_id:
            next_path = request.url.path
            if request.url.query:
                next_path = f"{next_path}?{request.url.query}"
            if not mcp_oauth.is_safe_post_login_next(next_path):
                title = "授权请求无效" if is_zh else "Invalid Authorization Request"
                message = "请从 AI 助手重新发起连接。" if is_zh else "Start the connection again from your AI assistant."
                return HTMLResponse(
                    mcp_oauth.render_error_page(locale=locale, title=title, message=message),
                    status_code=400,
                    headers=_NO_STORE,
                )
            resp = RedirectResponse(f"/{locale}/", status_code=303, headers=_NO_STORE)
            resp.set_cookie(
                mcp_oauth.POST_LOGIN_NEXT_COOKIE,
                next_path,
                httponly=True,
                samesite="lax",
                max_age=600,
                path="/",
            )
            return resp

        account_label = _account_display_label(conn, user_id)

    csrf_token = secrets.token_urlsafe(24)
    html_body = mcp_oauth.render_consent_page(
        locale=locale,
        client_name=client["client_name"],
        redirect_uri=redirect_uri,
        account_label=account_label,
        requested_scope=normalized_scope,
        csrf_token=csrf_token,
        hidden_fields={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": response_type,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "resource": resource,
        },
    )
    resp = HTMLResponse(html_body, status_code=200, headers=_NO_STORE)
    if mcp_oauth.POST_LOGIN_NEXT_COOKIE in request.cookies:
        resp.delete_cookie(mcp_oauth.POST_LOGIN_NEXT_COOKIE, path="/")
    resp.set_cookie(
        mcp_oauth.CSRF_COOKIE_NAME,
        csrf_token,
        httponly=True,
        samesite="lax",
        max_age=600,
        path="/oauth",
    )
    return resp


@router.post("/oauth/authorize")
@unlocked
def oauth_authorize_post(
    request: Request,
    raw: bytes = Depends(_raw_body),
    token: str | None = Depends(token_from),
) -> Response:
    locale = _locale(request)
    is_zh = locale == "zh"
    form = _parse_form_or_json(request, raw)

    client_id = form.get("client_id", "")
    redirect_uri = form.get("redirect_uri", "")
    response_type = form.get("response_type", "code")
    state = form.get("state", "")
    code_challenge = form.get("code_challenge", "")
    code_challenge_method = form.get("code_challenge_method", "")
    resource = form.get("resource", "")
    decision = form.get("decision", "deny")
    approved_scope = form.get("approved_scope", mcp_oauth.DEFAULT_SCOPE)
    csrf_form = form.get("csrf_token", "")
    csrf_cookie = request.cookies.get(mcp_oauth.CSRF_COOKIE_NAME, "")

    if not csrf_cookie or not csrf_form or not secrets.compare_digest(csrf_cookie, csrf_form):
        title = "授权会话已过期" if is_zh else "Authorization Session Expired"
        msg = "请返回 AI 助手重新发起授权连接。" if is_zh else "Please restart the connection from your AI assistant."
        return HTMLResponse(
            mcp_oauth.render_error_page(locale=locale, title=title, message=msg),
            status_code=400,
            headers=_NO_STORE,
        )

    user_id = auth.session_user(token)
    if not user_id:
        title = "尚未登录" if is_zh else "Not Signed In"
        msg = "你的登录状态已失效，请重新登录后再授权。" if is_zh else "Your session expired. Please sign in and try again."
        return HTMLResponse(
            mcp_oauth.render_error_page(locale=locale, title=title, message=msg),
            status_code=401,
            headers=_NO_STORE,
        )

    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        try:
            _client, normalized_scope = mcp_oauth.validate_authorize_params(
                conn,
                client_id=client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                scope=approved_scope,
            )
        except mcp_oauth.OAuthProtocolError as exc:
            title = "授权请求无效" if is_zh else "Invalid Authorization Request"
            return HTMLResponse(
                mcp_oauth.render_error_page(locale=locale, title=title, message=exc.description),
                status_code=400,
                headers=_NO_STORE,
            )

        if decision != "approve":
            target = mcp_oauth.build_redirect_url(
                redirect_uri,
                {
                    "error": "access_denied",
                    "error_description": "User denied authorization",
                    "state": state,
                },
            )
            resp = RedirectResponse(target, status_code=302, headers=_NO_STORE)
            resp.delete_cookie(mcp_oauth.CSRF_COOKIE_NAME, path="/oauth")
            return resp

        code = mcp_oauth.create_authorization_code(
            conn,
            client_id=client_id,
            user_id=user_id,
            redirect_uri=redirect_uri,
            scope=normalized_scope,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            resource=resource,
        )

    target = mcp_oauth.build_redirect_url(redirect_uri, {"code": code, "state": state})
    resp = RedirectResponse(target, status_code=302, headers=_NO_STORE)
    resp.delete_cookie(mcp_oauth.CSRF_COOKIE_NAME, path="/oauth")
    return resp


# ---------------------------------------------------------------------------
# OAuth 2.1 Token Exchange & Revocation
# ---------------------------------------------------------------------------


@router.post("/oauth/token")
@unlocked
def oauth_token(request: Request, raw: bytes = Depends(_raw_body)) -> JSONResponse:
    form = _parse_form_or_json(request, raw)
    basic_id, basic_secret = _extract_basic_client_auth(request)
    grant_type = form.get("grant_type", "").strip()
    client_id = form.get("client_id", "").strip() or (basic_id or "")
    client_secret = form.get("client_secret") or basic_secret

    try:
        with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
            if grant_type == "authorization_code":
                tokens = mcp_oauth.exchange_authorization_code(
                    conn,
                    code=form.get("code", "").strip(),
                    redirect_uri=form.get("redirect_uri", "").strip(),
                    client_id=client_id,
                    code_verifier=form.get("code_verifier", "").strip(),
                    client_secret=client_secret,
                )
            elif grant_type == "refresh_token":
                tokens = mcp_oauth.exchange_refresh_token(
                    conn,
                    refresh_token=form.get("refresh_token", "").strip(),
                    client_id=client_id or None,
                    client_secret=client_secret,
                    scope=form.get("scope"),
                )
            else:
                raise mcp_oauth.OAuthProtocolError(
                    "unsupported_grant_type",
                    f"Unsupported grant_type: {grant_type or '(empty)'}",
                )
        return JSONResponse(tokens, status_code=200, headers=_NO_STORE)
    except mcp_oauth.OAuthProtocolError as exc:
        return JSONResponse(exc.to_dict(), status_code=exc.status_code, headers=_NO_STORE)


@router.post("/oauth/revoke")
@unlocked
def oauth_revoke(request: Request, raw: bytes = Depends(_raw_body)) -> JSONResponse:
    form = _parse_form_or_json(request, raw)
    raw_token = form.get("token", "").strip()
    if raw_token:
        with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
            mcp_oauth.revoke_token(conn, raw_token)
    return JSONResponse({"revoked": True}, status_code=200, headers=_NO_STORE)


# ---------------------------------------------------------------------------
# MCP Streamable HTTP Endpoint (/mcp)
# ---------------------------------------------------------------------------


@router.post("/mcp")
@self_locked
def mcp_post(request: Request, raw: bytes = Depends(_raw_body)) -> Response:
    auth_ctx = _resolve_mcp_auth(request)
    if auth_ctx is None:
        return _mcp_unauthorized(request, error="invalid_token", description="Valid OAuth access token required")

    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
            headers=_NO_STORE,
        )

    if isinstance(payload, list):
        if not payload:
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty batch"}},
                status_code=400,
                headers=_NO_STORE,
            )
        responses = []
        for item in payload:
            res = mcp_server.handle_jsonrpc_message(item, auth_ctx)
            if res is not None:
                responses.append(res)
        if not responses:
            return Response(status_code=202, headers=_NO_STORE)
        return JSONResponse(responses, status_code=200, headers=_NO_STORE)

    result = mcp_server.handle_jsonrpc_message(payload, auth_ctx)
    if result is None:
        return Response(status_code=202, headers=_NO_STORE)
    return JSONResponse(result, status_code=200, headers=_NO_STORE)


@router.get("/mcp")
@unlocked
def mcp_get(request: Request) -> Response:
    auth_ctx = _resolve_mcp_auth(request)
    if auth_ctx is None:
        return _mcp_unauthorized(request, description="OAuth authorization required for DailyFit MCP")
    return JSONResponse(
        {"error": "Use HTTP POST for MCP Streamable HTTP JSON-RPC requests"},
        status_code=405,
        headers={**_NO_STORE, "Allow": "POST, DELETE"},
    )


@router.delete("/mcp")
@unlocked
def mcp_delete(request: Request) -> Response:
    auth_ctx = _resolve_mcp_auth(request)
    if auth_ctx is None:
        return _mcp_unauthorized(request)
    return Response(status_code=204, headers=_NO_STORE)


# ---------------------------------------------------------------------------
# User Account UI: Authorized MCP Clients Management
# ---------------------------------------------------------------------------


@router.get("/api/integrations/mcp/grants")
@store_guard
def get_mcp_grants(
    request: Request,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        grants = mcp_oauth.list_user_grants(conn, user_id)
    return {
        "mcpUrl": f"{_base_url(request)}/mcp",
        "grants": grants,
    }


@router.delete("/api/integrations/mcp/grants/{grant_id}")
@store_guard
def delete_mcp_grant(
    grant_id: str,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        revoked = mcp_oauth.revoke_user_grant(conn, user_id, grant_id)
        if not revoked:
            raise HTTPException(404, {"error": "未找到该 MCP 授权记录或已撤销"})
        return {
            "revoked": True,
            "grants": mcp_oauth.list_user_grants(conn, user_id),
        }
