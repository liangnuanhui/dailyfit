"""会话与登录。

会话记的是**用户**，不是「登录过」这个布尔：一个 token 认到一个 `user_id`。

===========================================================================
# 多种登录方式，共用会话

站主口令只认 owner。用户名密码、短信及各第三方身份登录后由 issue_session
在同一个事务内记录 user_id、验证渠道和时间。后两项用于校验敏感操作，
训练数据始终仅按 user_id 隔离。

## 会话落库了，不再是进程内 dict

以前 `_SESSIONS` 是个进程内 dict：**每次部署把所有人登出**。今天一个人无感，
有了真实用户就不行了。现在写进 `sessions` 表。

**库里存的是 token 的 sha256，不是 token 本身**（`_token_hash`）。库泄露
——一次备份、一次快照、一次 `.dump`——不该顺带等于所有人的会话被接管。
校验时把来的 token 现算一次哈希再查表，明文那一串只在 cookie 里存在。

## 滑动过期是**懒**的

以前每次校验都把过期时间往后推。落库之后那等于**每个请求一次写**，白白和导入
之类的长写事务抢 SQLite 的写锁。所以改成：只有当这次续期能多推**至少一小时**
时才真的写。用户感知不到差别（TTL 是 14 天），写放大没了。
"""

from __future__ import annotations

import hashlib
import os
import secrets
import time
from pathlib import Path
from typing import Any

from app import db

SESSION_TTL_SEC = 60 * 60 * 24 * 14  # 14 days
COOKIE_NAME = "fb_session"

# 滑动续期的最小步长：这次续期至少要多推这么久，才值得为它写一次库。
SLIDE_MIN_SEC = 3600


def _token_hash(token: str) -> str:
    """存进库、拿去查表的都是这个；明文 token 只活在 cookie 里。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _conn():
    """连到当前的库。

    `from app import models` 写在函数体里而不是模块顶上：`app.models` 在 import
    时就会解析 `DB_PATH`，而测试是靠 monkeypatch 那个模块属性把 IO 挪进临时目录
    的——**调用时才取**才拿得到打过补丁的那一份。
    """
    from app import models

    return db.connect(Path(models.DB_PATH))


PUBLIC_MODE_ENV = "FORGEBOARD_PUBLIC_MODE"
REGISTRATION_MODE_ENV = "FORGEBOARD_REGISTRATION_MODE"
OWNER_LOGIN_ENABLED_ENV = "FORGEBOARD_OWNER_LOGIN_ENABLED"


def public_mode() -> bool:
    """是否处于公开运营模式。公开模式下始终要求有效会话，绝不回落成匿名站主。"""
    return os.environ.get(PUBLIC_MODE_ENV, "").strip() == "1"


def registration_mode() -> str:
    """新用户注册开关：``closed`` 或 ``open``（不使用邀请码）。

    * 显式设置了 `FORGEBOARD_REGISTRATION_MODE` 时按设置值生效（非法值按 `closed` 兜底）；
    * 公开运营模式（`FORGEBOARD_PUBLIC_MODE=1`）未显式设置时默认 `closed`；
    * 本地/非公开模式下未显式设置时保持历史默认 `open`，确保既有 OAuth 测试兼容。
    """
    raw = os.environ.get(REGISTRATION_MODE_ENV, "").strip().lower()
    if raw in ("closed", "open"):
        return raw
    if raw:
        return "closed"
    return "closed" if public_mode() else "open"


def password_configured() -> bool:
    return bool(os.environ.get("FORGEBOARD_PASSWORD", "").strip())


def get_password() -> str:
    return os.environ.get("FORGEBOARD_PASSWORD", "").strip()


def _owner_login_disabled() -> bool:
    return os.environ.get(OWNER_LOGIN_ENABLED_ENV, "").strip() == "0"


def owner_login_enabled() -> bool:
    return password_configured() and not _owner_login_disabled()


def password_login_enabled() -> bool:
    return os.environ.get("FORGEBOARD_PASSWORD_LOGIN_ENABLED", "1" if public_mode() else "0").strip() == "1"


def auth_required() -> bool:
    """这个实例要不要登录才能用？

    显式关闭站主密码登录时仍要求登录，避免退回匿名访问站主数据。
    """
    from app import oauth

    return password_login_enabled() or public_mode() or _owner_login_disabled() or password_configured() or oauth.any_provider_configured()


def owner_id() -> str:
    """口令认到的那个人：库的首个账号。"""
    from app import models

    return models.owner_user_id()


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------


def issue_session(conn, user_id: str, method: str) -> str:
    """在登录事务内签发，避免与解绑、改密交错。滑动续期不延长敏感操作时限。"""
    token = secrets.token_urlsafe(32)
    digest = _token_hash(token)
    now = time.time()
    db.purge_sessions(conn, now)
    db.create_session(conn, digest, user_id, now + SESSION_TTL_SEC)
    conn.execute("UPDATE sessions SET method=?, verified_at=? WHERE token_hash=?",
                 (method, now, digest))
    return token


def create_session(user_id: str, method: str = "owner") -> str:
    conn = _conn()
    try:
        with conn:
            return issue_session(conn, user_id, method)
    finally:
        conn.close()


def login(password: str) -> str | None:
    """口令登录。密码对 → 发会话（认成 owner）；不对 → None。

    没配口令时，看的是 `auth_required()`——它问的是**并集**：口令**或任一**第三方
    登录（P3-B 的 Google、P3-C 的 GitHub，以后还会有别的）配了就算配了。
    * 若任一 provider 配了（`auth_required()` 为真）→ 口令登录**不存在**，回 None。
      发一个不落库的 token 只会让前端以为登上了，然后每个请求 401。
    * 口令和所有 provider 都没配 → 开放模式，照旧发一个 token（谁也不会去校验它）。

    **别把这段注释写成「若 Google 配了」**：那正是 `auth_required()` 自己的 docstring
    警告过的坑，P3-C 加 GitHub 时这里就漏改了一次。
    """
    if _owner_login_disabled():
        return None
    expected = get_password()
    if not expected:
        if auth_required():
            return None
        return secrets.token_urlsafe(24)  # auth off: still issue token if called
    if not secrets.compare_digest(password, expected):
        return None
    return create_session(owner_id())


def logout(token: str | None) -> None:
    if not token:
        return
    conn = _conn()
    try:
        with conn:
            db.delete_session(conn, _token_hash(token))
    finally:
        conn.close()


def session_user(token: str | None) -> str | None:
    """这个 token 认到的 **user_id**；没登录就是 None。

    不需要登录的实例 = 直接放行，认成 owner —— 这是今天的行为，不许变。
    """
    if not auth_required():
        return owner_id()
    if not token:
        return None
    digest = _token_hash(token)
    conn = _conn()
    try:
        row = db.session_row(conn, digest)
        if row is None:
            return None
        user_id, exp = row
        now = time.time()
        if now > exp:
            with conn:
                db.delete_session(conn, digest)
            return None
        # 懒滑动：够不上一小时就不为它写库（见模块 docstring）。
        if exp - now < SESSION_TTL_SEC - SLIDE_MIN_SEC:
            with conn:
                db.touch_session(conn, digest, now + SESSION_TTL_SEC)
        return user_id
    finally:
        conn.close()


def valid_session(token: str | None) -> bool:
    if not auth_required():
        return True
    return session_user(token) is not None


def auth_status(token: str | None) -> dict[str, Any]:
    required = auth_required()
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
