"""Optional single-user password session auth."""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

# token -> expiry epoch
_SESSIONS: dict[str, float] = {}
SESSION_TTL_SEC = 60 * 60 * 24 * 14  # 14 days
COOKIE_NAME = "fb_session"


def password_configured() -> bool:
    return bool(os.environ.get("FORGEBOARD_PASSWORD", "").strip())


def get_password() -> str:
    return os.environ.get("FORGEBOARD_PASSWORD", "").strip()


def login(password: str) -> str | None:
    expected = get_password()
    if not expected:
        return secrets.token_urlsafe(24)  # auth off: still issue token if called
    if not secrets.compare_digest(password, expected):
        return None
    token = secrets.token_urlsafe(32)
    _SESSIONS[token] = time.time() + SESSION_TTL_SEC
    _purge()
    return token


def logout(token: str | None) -> None:
    if token and token in _SESSIONS:
        del _SESSIONS[token]


def valid_session(token: str | None) -> bool:
    if not password_configured():
        return True
    if not token:
        return False
    exp = _SESSIONS.get(token)
    if exp is None:
        return False
    if time.time() > exp:
        del _SESSIONS[token]
        return False
    # sliding expiry
    _SESSIONS[token] = time.time() + SESSION_TTL_SEC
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
    dead = [k for k, exp in _SESSIONS.items() if exp < now]
    for k in dead:
        del _SESSIONS[k]
