"""账号名、密码与已验证身份。写操作由调用方持有短暂的 SQLite 写事务。"""
from __future__ import annotations

import hmac
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app import auth, db, oauth

CHINA = timezone(timedelta(hours=8))
FRESH_SECONDS = 600
HAN = r"\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002ee5f\U00030000-\U0003347f"
NAME = re.compile(fr"[A-Za-z{HAN}][A-Za-z0-9_{HAN}]{{1,23}}")
RESERVED = {"admin", "administrator", "root", "owner", "dailyfit", "forgeboard", "system",
            "管理员", "官方", "站主", "系统", "dailyfit官方"}
HASHER = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)
# 单 worker，限制并发内存占用。未知用户名也执行一次相同开销的验证。
_HASH_SLOTS = threading.BoundedSemaphore(3)
_DUMMY = HASHER.hash(secrets.token_urlsafe(32))


class NameTaken(ValueError):
    pass


class RecentLoginRequired(ValueError):
    pass


def normalize_name(raw: str) -> tuple[str, str]:
    name = unicodedata.normalize("NFKC", raw.strip())
    if len(name) < 2:
        raise ValueError("用户名至少 2 个字符，不含中文时至少 4 个字符")
    if not NAME.fullmatch(name) or any(unicodedata.category(c) == "Cn" for c in name):
        raise ValueError("用户名须以汉字或英文字母开头，仅含中文、英文、数字和下划线，最多 24 个字符")
    if name.isascii() and len(name) < 4:
        raise ValueError("不含中文时，用户名至少 4 个字符")
    key = name.lower()
    if key in RESERVED:
        raise NameTaken("这个用户名已保留，请换一个")
    return name, key


def month() -> str:
    return datetime.now(CHINA).strftime("%Y-%m")


def profile(conn, uid):
    return conn.execute(
        "SELECT u.display_name, a.password_hash, a.month, a.changes, a.auto_name FROM account_names a "
        "JOIN users u ON u.id=a.user_id WHERE a.user_id=?", (uid,)
    ).fetchone()


def remaining(row):
    return 3 - row[3] if row and row[2] == month() else 3


DEFAULT_NAMES = (
    "坚持运动吧", "好好锻炼", "每天都来运动", "今天也打卡", "再来一组", "跑向朝阳",
    "深蹲小能手", "平板撑一下", "自律小达人", "一起来拉伸", "元气满格", "日行一万步",
    "今天练点啥", "慢慢变强", "汗水闪闪", "早睡早起", "热身完毕", "骑风去兜圈",
    "走路带风", "跳绳小旋风", "运动不缺席", "睡饱再开练", "举铁小熊", "爱跑步的猫",
)
AVATAR_STYLES = 6


def ensure_name(conn, uid):
    """仅在写事务内调用。多设备并发首次登录只分配一次，不从第三方名称推断昵称。"""
    if profile(conn, uid):
        return
    for attempt in range(24):
        digits = 4 if attempt < 8 else 8
        name = f"{secrets.choice(DEFAULT_NAMES)}_{secrets.randbelow(10**digits):0{digits}d}"
        try:
            set_name(conn, uid, name, generated=True)
            return
        except NameTaken:
            continue
    raise ValueError("分配昵称失败，请重试")


def set_name(conn, uid, raw, *, generated=False):
    name, key = normalize_name(raw)
    old = profile(conn, uid)
    if old and name == old[0]:
        return
    current = month()
    count = old[3] if old and current == old[2] else 0
    if count >= 3:
        raise ValueError("本月改名次数已用完，下月 1 日可再次修改")
    try:
        conn.execute(
            "INSERT INTO account_names(user_id,name_key,month,changes,auto_name,avatar_style) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET name_key=excluded.name_key, "
            "month=excluded.month, changes=excluded.changes, auto_name=excluded.auto_name",
            (uid, key, current, count + int(bool(old and not old[4])), int(generated),
             secrets.randbelow(AVATAR_STYLES)))
    except sqlite3.IntegrityError:
        raise NameTaken("用户名已被使用，请换一个") from None
    conn.execute("UPDATE users SET display_name=? WHERE id=?", (name, uid))


def password_hash(password):
    if not 8 <= len(password) <= 128 or not password.strip() or password.strip().isdigit():
        raise ValueError("密码须为 8～128 个字符，不能全是数字或空白")
    with _HASH_SLOTS:
        return HASHER.hash(password)


def verify(stored, password):
    with _HASH_SLOTS:
        try:
            return HASHER.verify(stored or _DUMMY, password) and bool(stored)
        except VerifyMismatchError:
            return False


def throttle(conn, limits):
    """每个桶是 (用途、键、十分钟上限)。独立提交，失败的登录也占额度。"""
    now = time.time()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM auth_attempts WHERE ts<=?", (now - 600,))
        for purpose, key, limit in limits:
            bucket = auth._token_hash(f"{purpose}:{key}")
            n = conn.execute("SELECT count(*) FROM auth_attempts WHERE bucket=?", (bucket,)).fetchone()[0]
            if n >= limit:
                return False
            conn.execute("INSERT INTO auth_attempts VALUES(?,?)", (bucket, now))
    return True


def session_method(conn, uid, digest):
    now = time.time()
    row = conn.execute(
        "SELECT method FROM sessions WHERE user_id=? AND token_hash=? AND expires_at>? "
        "AND verified_at>=?", (uid, digest, now, now - FRESH_SECONDS)).fetchone()
    return row[0] if row else None


def require_recent(conn, uid, digest):
    method = session_method(conn, uid, digest)
    if not method:
        raise RecentLoginRequired("为保护账号，请重新登录后在 10 分钟内操作")
    return method


def bind(conn, uid, digest, provider, sub, email=None):
    if auth.password_login_enabled():
        require_recent(conn, uid, digest)
    if conn.execute("SELECT 1 FROM identities WHERE user_id=? AND provider=? AND provider_user_id<>?",
                    (uid, provider, sub)).fetchone():
        raise db.IdentityConflictError("该渠道已绑定其他身份，请先解绑")
    db.bind_identity(conn, provider, sub, uid, email)


def external_login(conn, provider, sub, email=None, verified=False, name=None, utm_source=None):
    """返回 (session, pending)。已验证的新身份在确认前不创建用户。"""
    try:
        uid = oauth.resolve_identity(conn, sub, email, verified, name, provider=provider,
                                     allow_create=False if auth.password_login_enabled() else None,
                                     utm_source=utm_source)
    except oauth.RegistrationClosedError:
        if auth.registration_mode() != "open":
            raise
        ticket = secrets.token_urlsafe(32)
        now = time.time()
        conn.execute("DELETE FROM pending_signups WHERE expires<=? OR (provider=? AND subject=?)",
                     (now, provider, sub))
        conn.execute("INSERT INTO pending_signups VALUES(?,?,?,?,?,?)",
                     (auth._token_hash(ticket), provider, sub, email, int(verified), now + 600))
        return None, ticket
    if auth.password_login_enabled():
        ensure_name(conn, uid)
    return auth.issue_session(conn, uid, provider), None


def confirm_signup(conn, ticket, raw, utm_source=None):
    if auth.registration_mode() != "open":
        raise ValueError("当前暂未开放新用户注册")
    digest = auth._token_hash(ticket)
    row = conn.execute("SELECT provider,subject,email,verified FROM pending_signups "
                       "WHERE token_hash=? AND expires>?", (digest, time.time())).fetchone()
    if not row:
        raise ValueError("验证已过期，请返回登录页重新验证")
    provider, sub, email, verified = row
    if db.identity_user(conn, provider, sub) or oauth.match_email(conn, email, verified):
        raise ValueError("该身份已关联账号，请返回重新登录")
    uid = oauth.resolve_identity(conn, sub, email, verified, provider=provider, utm_source=utm_source)
    if raw.strip():
        set_name(conn, uid, raw)
    else:
        ensure_name(conn, uid)
    conn.execute("DELETE FROM pending_signups WHERE token_hash=?", (digest,))
    return auth.issue_session(conn, uid, provider)


def enabled_external():
    from app import sms_auth, oauth_xiaohongshu

    channels = {p["id"] for p in oauth.enabled_providers()}
    if sms_auth.sms_configured() and not sms_auth.sms_paused():
        channels.add(sms_auth.PROVIDER)
    if oauth_xiaohongshu.xhs_configured():
        channels.add(oauth_xiaohongshu.PROVIDER)
    return channels


def binding_id(digest, row):
    """供页面精确选择一条绑定；不把手机号或第三方标识交给客户端。"""
    key = f"{row['provider']}:{row['providerUserId']}:{row['createdAt']}"
    return hmac.new(digest.encode(), key.encode(), "sha256").hexdigest()


def unlink(conn, uid, provider, digest, target=None):
    rows = db.user_identities(conn, uid)
    active = enabled_external()
    data = profile(conn, uid)
    password = bool(data and data[1])
    selected = None
    if provider == "password":
        if not password:
            raise ValueError("该登录方式尚未绑定")
    else:
        choices = [r for r in rows if r["provider"] == provider
                   and (not target or binding_id(digest, r) == target)]
        if len(choices) != 1:
            raise ValueError("绑定信息已变化，请刷新后重新选择")
        selected = choices[0]
    other = any(r is not selected and r["provider"] in active for r in rows)
    if not other and not (password and provider != "password"):
        raise ValueError("请先绑定另一种可用的登录方式，再解绑")
    if selected is None:
        conn.execute("UPDATE account_names SET password_hash=NULL WHERE user_id=?", (uid,))
    else:
        conn.execute("DELETE FROM identities WHERE user_id=? AND provider=? AND provider_user_id=?",
                     (uid, provider, selected["providerUserId"]))
        # 解绑后，其他提供商也不能凭已移除的邮箱取得这个账号。
        if provider in ("google", "github"):
            conn.execute("INSERT OR IGNORE INTO unlinked_providers VALUES(?,?)", (uid, provider))
