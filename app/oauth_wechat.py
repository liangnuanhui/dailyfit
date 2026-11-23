"""微信开放平台网站应用扫码登录（D 阶段）。

遵循与 `app/oauth_github.py` 相同的套路：
* 三个环境变量（`WECHAT_OAUTH_APP_ID` / `WECHAT_OAUTH_APP_SECRET` / `WECHAT_OAUTH_REDIRECT_URI`）
  配齐才启用；未配齐时登录页不渲染按钮、路由返回 404。
* 复用 `app/oauth.py` 的一次性 `state`（按 provider 隔离，支持已登录绑定意图）。
* 身份键为 `AppID:OpenID`（`provider="wechat"`），不要求补填手机号。
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import oauth

PROVIDER = "wechat"

AUTH_ENDPOINT = "https://open.weixin.qq.com/connect/qrconnect"
TOKEN_ENDPOINT = "https://api.weixin.qq.com/sns/oauth2/access_token"
USERINFO_ENDPOINT = "https://api.weixin.qq.com/sns/userinfo"
SCOPE = "snsapi_login"

APP_ID_ENV = "WECHAT_OAUTH_APP_ID"
APP_SECRET_ENV = "WECHAT_OAUTH_APP_SECRET"
REDIRECT_URI_ENV = "WECHAT_OAUTH_REDIRECT_URI"

WECHAT_ENTRY = {
    "id": PROVIDER,
    "label": "使用微信扫码登录",
    "href": "/api/auth/oauth/wechat",
}


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def app_id() -> str:
    return _env(APP_ID_ENV)


def _app_secret() -> str:
    return _env(APP_SECRET_ENV)


def redirect_uri() -> str:
    value = _env(REDIRECT_URI_ENV)
    if not value:
        raise oauth.OAuthError(f"本站的微信登录没配好：缺少 {REDIRECT_URI_ENV}。请联系管理员。")
    return value


def wechat_configured() -> bool:
    return bool(app_id() and _app_secret() and _env(REDIRECT_URI_ENV))


def enabled_providers() -> list[dict[str, str]]:
    return [dict(WECHAT_ENTRY)] if wechat_configured() else []


def authorize_url(*, bind_user_id: str | None = None, session_hash: str | None = None) -> str:
    state, _ = oauth.new_state(
        PROVIDER, pkce=False, bind_user_id=bind_user_id, session_hash=session_hash
    )
    params = {
        "appid": app_id(),
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
    }
    return f"{AUTH_ENDPOINT}?{urlencode(params)}#wechat_redirect"


def fetch_token(code: str) -> dict[str, Any]:
    params = urlencode({
        "appid": app_id(),
        "secret": _app_secret(),
        "code": code,
        "grant_type": "authorization_code",
    })
    req = Request(
        f"{TOKEN_ENDPOINT}?{params}",
        headers={"Accept": "application/json", "User-Agent": "ForgeBoard/1.0"},
    )
    with urlopen(req, timeout=oauth.HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def fetch_userinfo(access_token: str, openid: str) -> dict[str, Any]:
    params = urlencode({"access_token": access_token, "openid": openid, "lang": "zh_CN"})
    req = Request(
        f"{USERINFO_ENDPOINT}?{params}",
        headers={"Accept": "application/json", "User-Agent": "ForgeBoard/1.0"},
    )
    with urlopen(req, timeout=oauth.HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def identity_from_token(token: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(token, dict) or token.get("errcode"):
        raise oauth.OAuthError("微信授权失败，请重新扫码")
    openid = str(token.get("openid") or "").strip()
    if not openid:
        raise oauth.OAuthError("微信没有返回账号标识，请重新扫码")
    name: str | None = None
    access_token = str(token.get("access_token") or "").strip()
    if access_token:
        try:
            info = fetch_userinfo(access_token, openid)
            if isinstance(info, dict) and not info.get("errcode"):
                nick = str(info.get("nickname") or "").strip()
                if nick:
                    name = nick
        except Exception:  # noqa: BLE001 - 昵称可选，不影响登录
            pass
    return {
        "sub": f"{app_id()}:{openid}",
        "email": None,
        "email_verified": False,
        "name": name or "微信用户",
    }
