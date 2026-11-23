"""小红书开放平台 Web 扫码登录（Device Grant, RFC 8628 + basic_info，D2 阶段）。

设计要点：
* 遵循小红书开放平台 Web 扫码设备授权流程，无浏览器 302 回调、无需 `redirect_uri`。
* 默认 Secret 模式，`XHS_OAUTH_APP_ID` 与 `XHS_OAUTH_APP_SECRET` 仅存服务端；未配置时
  前端不渲染入口、路由返回 404。支持通过 `XHS_OAUTH_BASE_URL` 切换 Beta / 生产环境。
* 身份键为 `app_id:open_id`（`provider="xiaohongshu"`）；服务端维护一次性设备授权会话，
  绑定发起浏览器 nonce 与用途（login / bind），并执行轮询节流与过期清理。
"""

from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import oauth

PROVIDER = "xiaohongshu"

APP_ID_ENV = "XHS_OAUTH_APP_ID"
APP_SECRET_ENV = "XHS_OAUTH_APP_SECRET"
BASE_URL_ENV = "XHS_OAUTH_BASE_URL"
DEFAULT_BASE_URL = "https://openaccount.xiaohongshu.com"

SCOPE = "basic_info"
_MAX_SESSIONS = 512
DEFAULT_EXPIRES_IN = 300
DEFAULT_INTERVAL_SEC = 3


@dataclass
class _DeviceSession:
    device_code: str
    browser_nonce: str
    purpose: str  # "login" | "bind"
    bind_user_id: str | None
    session_hash: str | None
    expires_at: float
    interval_sec: float
    last_poll_at: float = 0.0


_DEVICE_SESSIONS: dict[str, _DeviceSession] = {}


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def app_id() -> str:
    return _env(APP_ID_ENV)


def _app_secret() -> str:
    return _env(APP_SECRET_ENV)


def base_url() -> str:
    return (_env(BASE_URL_ENV) or DEFAULT_BASE_URL).rstrip("/")


def xhs_configured() -> bool:
    return bool(app_id() and _app_secret())


def _purge_sessions(now: float | None = None) -> None:
    ts = time.time() if now is None else now
    for key in [k for k, s in _DEVICE_SESSIONS.items() if s.expires_at < ts]:
        _DEVICE_SESSIONS.pop(key, None)


def _post_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """唯一的外网出口；测试直接 monkeypatch 本函数。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        f"{base_url()}{path}",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ForgeBoard/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=oauth.HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            parsed = json.loads(raw or "{}")
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
        raise oauth.OAuthError("小红书授权服务暂时不可用，请稍后重试") from None
    except Exception as exc:  # noqa: BLE001
        raise oauth.OAuthError("小红书授权服务暂时不可用，请稍后重试") from exc


def start_device_auth(
    *,
    browser_nonce: str,
    purpose: str = "login",
    bind_user_id: str | None = None,
    session_hash: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """发起小红书 Web 扫码设备授权，返回二维码链接与一次性轮询 ID。"""
    if purpose not in ("login", "bind"):
        raise oauth.OAuthError("不支持的授权用途")
    if purpose == "bind" and (not bind_user_id or not session_hash):
        raise oauth.OAuthError("请先登录后再绑定小红书账号")

    ts = time.time() if now is None else now
    _purge_sessions(ts)
    while len(_DEVICE_SESSIONS) >= _MAX_SESSIONS:
        oldest = min(_DEVICE_SESSIONS, key=lambda k: _DEVICE_SESSIONS[k].expires_at)
        _DEVICE_SESSIONS.pop(oldest, None)

    resp = _post_json(
        "/oauth2/device/authorize",
        {"app_id": app_id(), "scope": SCOPE},
    )
    device_code = str(resp.get("device_code") or "").strip()
    qr_url = str(resp.get("verification_uri_complete") or resp.get("verification_uri") or "").strip()
    if not device_code or not qr_url:
        raise oauth.OAuthError("无法获取小红书扫码二维码，请稍后重试")

    expires_in = max(30, int(resp.get("expires_in") or DEFAULT_EXPIRES_IN))
    interval = max(1, int(resp.get("interval") or DEFAULT_INTERVAL_SEC))
    poll_id = secrets.token_urlsafe(24)
    _DEVICE_SESSIONS[poll_id] = _DeviceSession(
        device_code=device_code,
        browser_nonce=browser_nonce,
        purpose=purpose,
        bind_user_id=bind_user_id,
        session_hash=session_hash,
        expires_at=ts + expires_in,
        interval_sec=float(interval),
    )
    return {
        "pollId": poll_id,
        "qrUrl": qr_url,
        "userCode": str(resp.get("user_code") or ""),
        "expiresIn": expires_in,
        "intervalSec": interval,
    }


def fetch_userinfo(access_token: str, open_id: str) -> dict[str, Any]:
    return _post_json(
        "/oauth2/batch_get_min_user_info",
        {"app_id": app_id(), "access_token": access_token, "open_ids": [open_id]},
    )


def poll_device_auth(
    poll_id: str,
    *,
    browser_nonce: str,
    session_hash: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """服务端轮询小红书设备授权状态。

    返回形态：
    * `{"state": "pending", "intervalSec": ...}`
    * `{"state": "expired"}` / `{"state": "denied"}`
    * `{"state": "authorized", "purpose": ..., "bindUserId": ..., "identity": {...}}`
      （授权成功时一次性消费并移除该设备会话）
    """
    ts = time.time() if now is None else now
    sess = _DEVICE_SESSIONS.get(poll_id)
    if sess is None or sess.browser_nonce != browser_nonce:
        return {"state": "expired"}
    if ts > sess.expires_at:
        _DEVICE_SESSIONS.pop(poll_id, None)
        return {"state": "expired"}
    if sess.purpose == "bind" and sess.session_hash != session_hash:
        _DEVICE_SESSIONS.pop(poll_id, None)
        raise oauth.OAuthError("绑定会话已失效，请重新发起扫码")
    if sess.last_poll_at and (ts - sess.last_poll_at) < max(1.0, sess.interval_sec * 0.5):
        return {"state": "pending", "intervalSec": int(sess.interval_sec)}
    sess.last_poll_at = ts

    resp = _post_json(
        "/oauth2/access_token",
        {
            "app_id": app_id(),
            "app_secret": _app_secret(),
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": sess.device_code,
        },
    )
    err = str(resp.get("error") or "").strip().lower()
    if err in ("authorization_pending", "slow_down"):
        if err == "slow_down":
            sess.interval_sec = min(15.0, sess.interval_sec + 2.0)
        return {"state": "pending", "intervalSec": int(sess.interval_sec)}
    if err in ("expired_token", "invalid_grant"):
        _DEVICE_SESSIONS.pop(poll_id, None)
        return {"state": "expired"}
    if err == "access_denied":
        _DEVICE_SESSIONS.pop(poll_id, None)
        return {"state": "denied"}

    open_id = str(resp.get("open_id") or "").strip()
    access_token = str(resp.get("access_token") or "").strip()
    if not open_id:
        _DEVICE_SESSIONS.pop(poll_id, None)
        raise oauth.OAuthError("小红书没有返回账号标识，请重新扫码")

    # 一次性消费，防止重复轮询重放。
    _DEVICE_SESSIONS.pop(poll_id, None)

    name: str | None = None
    if access_token:
        try:
            info = fetch_userinfo(access_token, open_id)
            users = info.get("users") or info.get("data") or []
            if isinstance(users, list) and users and isinstance(users[0], dict):
                nick = str(users[0].get("nickname") or users[0].get("name") or "").strip()
                if nick:
                    name = nick
        except Exception:  # noqa: BLE001
            pass

    return {
        "state": "authorized",
        "purpose": sess.purpose,
        "bindUserId": sess.bind_user_id,
        "identity": {
            "sub": f"{app_id()}:{open_id}",
            "email": None,
            "email_verified": False,
            "name": name or "小红书用户",
        },
    }
