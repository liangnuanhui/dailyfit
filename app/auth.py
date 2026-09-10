"""Optional password session auth.

P3-A 之后会话记的是**用户**，不再只是「登录过」这个布尔：
``_SESSIONS`` 从 ``token -> 过期时间`` 变成 ``token -> (user_id, 过期时间)``。

**这一期不加任何新登录方式。** 唯一的登录方式仍然是环境变量口令
``FORGEBOARD_PASSWORD``，登录成功 = 认成 owner 用户；**没配口令**时（
``password_configured()`` 为假，本地开发的常态）照旧直接放行，也认成 owner。
注册页 / OAuth / 邮箱口令留给 P3-B、P3-C。

会话仍然只活在进程内存里，**不持久化**（重启即掉线，和今天一样）。
"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

# token -> (user_id, expiry epoch)
_SESSIONS: dict[str, tuple[str, float]] = {}
SESSION_TTL_SEC = 60 * 60 * 24 * 14  # 14 days
COOKIE_NAME = "fb_session"


def password_configured() -> bool:
    return bool(os.environ.get("FORGEBOARD_PASSWORD", "").strip())


def get_password() -> str:
    return os.environ.get("FORGEBOARD_PASSWORD", "").strip()


def owner_id() -> str:
    """这一期口令认到的那个人：库的首个账号。

    ``from app import models`` 写在函数体里而不是模块顶上：``app.models`` 在
    import 时就会解析 ``DB_PATH``，而测试是靠 monkeypatch 那个模块属性把 IO 挪
    进临时目录的——**调用时才取**才拿得到打过补丁的那一份。
    """
    from app import models

    return models.owner_user_id()


def login(password: str) -> str | None:
    expected = get_password()
    if not expected:
        return secrets.token_urlsafe(24)  # auth off: still issue token if called
    if not secrets.compare_digest(password, expected):
        return None
    token = secrets.token_urlsafe(32)
    _SESSIONS[token] = (owner_id(), time.time() + SESSION_TTL_SEC)
    _purge()
    return token


def logout(token: str | None) -> None:
    if token and token in _SESSIONS:
        del _SESSIONS[token]


def session_user(token: str | None) -> str | None:
    """这个 token 认到的 **user_id**；没登录就是 None。

    没配口令 = 直接放行，认成 owner —— 这是今天的行为，不许变。
    """
    if not password_configured():
        return owner_id()
    if not token:
        return None
    entry = _SESSIONS.get(token)
    if entry is None:
        return None
    user_id, exp = entry
    if time.time() > exp:
        del _SESSIONS[token]
        return None
    # sliding expiry
    _SESSIONS[token] = (user_id, time.time() + SESSION_TTL_SEC)
    return user_id


def valid_session(token: str | None) -> bool:
    if not password_configured():
        return True
    if not token:
        return False
    entry = _SESSIONS.get(token)
    if entry is None:
        return False
    _user_id, exp = entry
    if time.time() > exp:
        del _SESSIONS[token]
        return False
    # sliding expiry
    _SESSIONS[token] = (_user_id, time.time() + SESSION_TTL_SEC)
    return True


def auth_status(token: str | None) -> dict[str, Any]:
    required = password_configured()
    return {
        "authRequired": required,
        "authenticated": valid_session(token) if required else True,
    }


def parse_cookie(header: str | None) -> str | None:
    if not header:
        return None
    for part in header.split(";"):
        part = part.strip()
        if part.startswith(COOKIE_NAME + "="):
            return part[len(COOKIE_NAME) + 1 :].strip()
    return None


def _purge() -> None:
    now = time.time()
    dead = [k for k, (_uid, exp) in _SESSIONS.items() if exp < now]
    for k in dead:
        del _SESSIONS[k]
