"""阿里云号码认证服务（PNVS）短信认证与数据库原子限额（C 阶段）。

设计要点：
1. 默认关闭：必须同时配齐 `ALIYUN_PNVS_ACCESS_KEY_ID`、`ALIYUN_PNVS_ACCESS_KEY_SECRET`、
   `ALIYUN_PNVS_SIGN_NAME`、`ALIYUN_PNVS_TEMPLATE_CODE` 才启用；未配齐时路由 404。
2. 原子限额先落库再外呼：使用 SQLite `BEGIN IMMEDIATE` 事务记录配额事件，确保
   同号 60 秒 1 次、同号北京时间每日 3 次、全站每日 50 次、全站每月 500 次、
   同来源 IP 10 分钟 5 次在并发与重启下都不可突破；上游超时也保留计数。
3. 验证码与完整手机号不入日志；挑战表只存手机号哈希与掩码，单次挑战最多核验 5 次，
   核验成功后一次性消费。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from app import accounts, auth, db

PROVIDER = "phone"
_BJ_TZ = timezone(timedelta(hours=8))

ACCESS_KEY_ID_ENV = "ALIYUN_PNVS_ACCESS_KEY_ID"
ACCESS_KEY_SECRET_ENV = "ALIYUN_PNVS_ACCESS_KEY_SECRET"
SIGN_NAME_ENV = "ALIYUN_PNVS_SIGN_NAME"
TEMPLATE_CODE_ENV = "ALIYUN_PNVS_TEMPLATE_CODE"
PAUSED_ENV = "FORGEBOARD_SMS_PAUSED"
DAILY_LIMIT_ENV = "FORGEBOARD_SMS_DAILY_LIMIT"
MONTHLY_LIMIT_ENV = "FORGEBOARD_SMS_MONTHLY_LIMIT"
TRUST_PROXY_ENV = "FORGEBOARD_TRUST_PROXY"

PNVS_ENDPOINT = "https://dypnsapi.aliyuncs.com/"
PNVS_VERSION = "2017-05-25"
HTTP_TIMEOUT = 15

PHONE_COOLDOWN_SEC = 60
PHONE_DAILY_LIMIT = 3
IP_WINDOW_SEC = 600
IP_WINDOW_LIMIT = 5
DEFAULT_SITE_DAILY_LIMIT = 50
DEFAULT_SITE_MONTHLY_LIMIT = 500
CHALLENGE_TTL_SEC = 300
MAX_VERIFY_ATTEMPTS = 5

_CN_MOBILE_RE = re.compile(r"^1[3-9]\d{9}$")

_SMS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sms_quota_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    phone_hash  TEXT NOT NULL,
    ip_hash     TEXT NOT NULL,
    purpose     TEXT NOT NULL,
    bj_day      TEXT NOT NULL,
    bj_month    TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sms_quota_phone_day ON sms_quota_events(phone_hash, bj_day);
CREATE INDEX IF NOT EXISTS idx_sms_quota_day ON sms_quota_events(bj_day);
CREATE INDEX IF NOT EXISTS idx_sms_quota_month ON sms_quota_events(bj_month);
CREATE INDEX IF NOT EXISTS idx_sms_quota_ip_time ON sms_quota_events(ip_hash, created_at);

CREATE TABLE IF NOT EXISTS sms_challenges (
    challenge_id TEXT PRIMARY KEY,
    phone_hash   TEXT NOT NULL,
    phone_mask   TEXT NOT NULL,
    purpose      TEXT NOT NULL,
    user_id      TEXT,
    session_hash TEXT,
    out_id       TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    consumed     INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    expires_at   REAL NOT NULL
);
"""


class SmsAuthError(ValueError):
    """短信认证面向用户的错误（由 FastAPI 转成 400 或调用方转 429/503）。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _int_env(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def sms_configured() -> bool:
    return bool(
        _env(ACCESS_KEY_ID_ENV)
        and _env(ACCESS_KEY_SECRET_ENV)
        and _env(SIGN_NAME_ENV)
        and _env(TEMPLATE_CODE_ENV)
    )


def sms_paused() -> bool:
    return _env(PAUSED_ENV) == "1"


def site_daily_limit() -> int:
    return _int_env(DAILY_LIMIT_ENV, DEFAULT_SITE_DAILY_LIMIT)


def site_monthly_limit() -> int:
    return _int_env(MONTHLY_LIMIT_ENV, DEFAULT_SITE_MONTHLY_LIMIT)


def normalize_cn_phone(raw: str | None) -> str:
    """规范化中国大陆手机号为 `+86` + 11 位数字，不合法抛 `SmsAuthError`。"""
    text = re.sub(r"[\s\-()]+", "", str(raw or "").strip())
    if text.startswith("+86"):
        digits = text[3:]
    elif text.startswith("0086"):
        digits = text[4:]
    elif text.startswith("86") and len(text) == 13:
        digits = text[2:]
    else:
        digits = text
    if not _CN_MOBILE_RE.fullmatch(digits):
        raise SmsAuthError("请输入有效的中国大陆 11 位手机号")
    return f"+86{digits}"


def mask_phone(e164: str) -> str:
    digits = e164.removeprefix("+86")
    if len(digits) == 11:
        return f"{digits[:3]}****{digits[-4:]}"
    return "***"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(_SMS_SCHEMA)


def _bj_keys(now: float) -> tuple[str, str]:
    dt = datetime.fromtimestamp(now, tz=_BJ_TZ)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%Y-%m")


def _aliyun_percent_encode(text: str) -> str:
    return quote(str(text), safe="-_.~")


def _signed_rpc_body(action: str, params: dict[str, Any]) -> bytes:
    """阿里云 RPC (2017-05-25) HMAC-SHA1 签名表单体。"""
    ak_id = _env(ACCESS_KEY_ID_ENV)
    ak_secret = _env(ACCESS_KEY_SECRET_ENV)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    query: dict[str, str] = {
        "Action": action,
        "Version": PNVS_VERSION,
        "Format": "JSON",
        "AccessKeyId": ak_id,
        "SignatureMethod": "HMAC-SHA1",
        "SignatureVersion": "1.0",
        "SignatureNonce": uuid.uuid4().hex,
        "Timestamp": ts,
    }
    for k, v in params.items():
        if v is not None:
            query[k] = str(v)
    canonical = "&".join(
        f"{_aliyun_percent_encode(k)}={_aliyun_percent_encode(query[k])}"
        for k in sorted(query)
    )
    string_to_sign = f"POST&%2F&{_aliyun_percent_encode(canonical)}"
    sig = base64.b64encode(
        hmac.new((ak_secret + "&").encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    query["Signature"] = sig
    return urlencode(query).encode("utf-8")


def _call_pnvs(action: str, params: dict[str, Any]) -> dict[str, Any]:
    """唯一的外网出口；测试直接 monkeypatch 本函数。"""
    body = _signed_rpc_body(action, params)
    req = Request(
        PNVS_ENDPOINT,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "ForgeBoard/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001
        raise SmsAuthError("短信服务暂时不可用，请稍后重试", status_code=502) from exc


def send_code(
    conn: sqlite3.Connection,
    raw_phone: str,
    *,
    purpose: str = "login",
    client_ip: str = "unknown",
    user_id: str | None = None,
    session_hash: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """校验策略、原子扣减额度并调用 PNVS 发送短信验证码。"""
    if purpose not in ("login", "bind"):
        raise SmsAuthError("不支持的短信用途")
    if sms_paused():
        raise SmsAuthError("短信验证码当前已暂停发送，请稍后重试或使用其他登录方式", status_code=503)

    phone = normalize_cn_phone(raw_phone)
    phone_hash = _hash(phone)
    ip_hash = _hash(client_ip or "unknown")
    ts = time.time() if now is None else now
    bj_day, bj_month = _bj_keys(ts)

    ensure_tables(conn)

    # 业务前置检查：bind 必须有登录用户且号码未归属他人；login 在 closed 模式下只放行已绑定号码。
    existing_holder = db.identity_user(conn, PROVIDER, phone)
    if purpose == "bind":
        if not user_id or not session_hash:
            raise SmsAuthError("请先登录后再绑定手机号", status_code=401)
        if existing_holder is not None and existing_holder != user_id and db.user_exists(conn, existing_holder):
            raise db.IdentityConflictError("该手机号已绑定到其他账号，无法重复绑定")
    else:
        if (existing_holder is None or not db.user_exists(conn, existing_holder)) and auth.registration_mode() != "open":
            raise SmsAuthError("当前暂未开放新用户注册", status_code=403)

    challenge_id = secrets.token_urlsafe(24)
    out_id = uuid.uuid4().hex
    daily_cap = site_daily_limit()
    monthly_cap = site_monthly_limit()

    # 原子校验并先提交计数，再外呼云端，避免并发或超时重试突破上限。
    conn.execute("BEGIN IMMEDIATE")
    try:
        last_phone = conn.execute(
            "SELECT MAX(created_at) FROM sms_quota_events WHERE phone_hash=?",
            (phone_hash,),
        ).fetchone()[0]
        if last_phone is not None and ts - float(last_phone) < PHONE_COOLDOWN_SEC:
            raise SmsAuthError("发送过于频繁，请 60 秒后再试", status_code=429)

        phone_today = conn.execute(
            "SELECT COUNT(*) FROM sms_quota_events WHERE phone_hash=? AND bj_day=?",
            (phone_hash, bj_day),
        ).fetchone()[0]
        if phone_today >= PHONE_DAILY_LIMIT:
            raise SmsAuthError("该手机号今日验证码次数已达上限，请明天再试", status_code=429)

        ip_recent = conn.execute(
            "SELECT COUNT(*) FROM sms_quota_events WHERE ip_hash=? AND created_at > ?",
            (ip_hash, ts - IP_WINDOW_SEC),
        ).fetchone()[0]
        if ip_recent >= IP_WINDOW_LIMIT:
            raise SmsAuthError("当前网络请求过于频繁，请 10 分钟后再试", status_code=429)

        site_today = conn.execute(
            "SELECT COUNT(*) FROM sms_quota_events WHERE bj_day=?",
            (bj_day,),
        ).fetchone()[0]
        if site_today >= daily_cap:
            raise SmsAuthError("今日短信发送额度已用完，请明日再试或使用其他登录方式", status_code=429)

        site_month = conn.execute(
            "SELECT COUNT(*) FROM sms_quota_events WHERE bj_month=?",
            (bj_month,),
        ).fetchone()[0]
        if site_month >= monthly_cap:
            raise SmsAuthError("本月短信发送额度已用完，请使用其他登录方式", status_code=429)

        conn.execute(
            "INSERT INTO sms_quota_events(phone_hash, ip_hash, purpose, bj_day, bj_month, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (phone_hash, ip_hash, purpose, bj_day, bj_month, ts),
        )
        conn.execute(
            "INSERT INTO sms_challenges(challenge_id, phone_hash, phone_mask, purpose, user_id, "
            "session_hash, out_id, attempts, consumed, created_at, expires_at) "
            "VALUES(?,?,?,?,?,?,?,0,0,?,?)",
            (challenge_id, phone_hash, mask_phone(phone), purpose, user_id, session_hash,
             out_id, ts, ts + CHALLENGE_TTL_SEC),
        )
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise

    # 事务外调用云端；失败或超时也不回退额度计数，防刷上限。
    resp = _call_pnvs(
        "SendSmsVerifyCode",
        {
            "PhoneNumber": phone.removeprefix("+86"),
            "SignName": _env(SIGN_NAME_ENV),
            "TemplateCode": _env(TEMPLATE_CODE_ENV),
            "TemplateParam": json.dumps({"code": "##code##", "min": "5"}, ensure_ascii=False),
            "CodeType": 1,
            "CodeLength": 6,
            "ReturnVerifyCode": False,
            "ValidTime": CHALLENGE_TTL_SEC,
            "DuplicatePolicy": 1,
            "OutId": out_id,
        },
    )
    if str(resp.get("Code") or "").upper() != "OK":
        raise SmsAuthError("验证码发送失败，请稍后重试", status_code=502)

    return {
        "ok": True,
        "challengeId": challenge_id,
        "phoneMask": mask_phone(phone),
        "expiresIn": CHALLENGE_TTL_SEC,
        "cooldownSec": PHONE_COOLDOWN_SEC,
    }


def verify_code(
    conn: sqlite3.Connection,
    challenge_id: str,
    raw_phone: str,
    code: str,
    *,
    purpose: str = "login",
    user_id: str | None = None,
    session_hash: str | None = None,
    now: float | None = None,
    utm_source: str | None = None,
) -> tuple[str | None, str | None]:
    """一次性消费挑战并绑定或签发会话、待确认凭证。"""
    if purpose not in ("login", "bind"):
        raise SmsAuthError("不支持的短信用途")
    clean_code = (code or "").strip()
    if not re.fullmatch(r"\d{4,8}", clean_code):
        raise SmsAuthError("请输入正确的数字验证码")
    phone = normalize_cn_phone(raw_phone)
    phone_hash = _hash(phone)
    ts = time.time() if now is None else now

    ensure_tables(conn)

    # 先在事务里校验挑战状态并累加尝试次数（最多 5 次）。
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT phone_hash, purpose, user_id, session_hash, out_id, attempts, consumed, expires_at "
            "FROM sms_challenges WHERE challenge_id=?",
            (challenge_id,),
        ).fetchone()
        if row is None:
            raise SmsAuthError("验证码会话无效，请重新获取")
        c_phone_hash, c_purpose, c_uid, c_shash, out_id, attempts, consumed, expires_at = row
        if consumed:
            raise SmsAuthError("验证码已使用，请重新获取")
        if ts > float(expires_at):
            raise SmsAuthError("验证码已过期，请重新获取")
        if c_phone_hash != phone_hash or c_purpose != purpose:
            raise SmsAuthError("手机号或验证用途不匹配，请重新获取")
        if purpose == "bind" and (not user_id or c_uid != user_id or c_shash != session_hash):
            raise SmsAuthError("绑定会话已失效，请重新获取验证码", status_code=401)
        if attempts >= MAX_VERIFY_ATTEMPTS:
            raise SmsAuthError("验证码错误次数过多，请重新获取")
        conn.execute(
            "UPDATE sms_challenges SET attempts = attempts + 1 WHERE challenge_id=?",
            (challenge_id,),
        )
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise

    # 锁外调用云端核验。
    resp = _call_pnvs(
        "CheckSmsVerifyCode",
        {
            "PhoneNumber": phone.removeprefix("+86"),
            "VerifyCode": clean_code,
            "OutId": out_id,
        },
    )
    model = resp.get("Model") if isinstance(resp.get("Model"), dict) else {}
    passed = (
        str(resp.get("Code") or "").upper() == "OK"
        and str(model.get("VerifyResult") or "").upper() == "PASS"
    )
    if not passed:
        raise SmsAuthError("验证码错误或已失效，请重试")

    # 原子一次性消费挑战，并完成登录建号或绑定。
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "UPDATE sms_challenges SET consumed=1 WHERE challenge_id=? AND consumed=0",
            (challenge_id,),
        )
        if cur.rowcount != 1:
            raise SmsAuthError("验证码已使用，请重新获取")

        if purpose == "bind":
            assert user_id is not None
            accounts.bind(conn, user_id, session_hash, PROVIDER, phone)
            result = (None, None)
        else:
            result = accounts.external_login(conn, PROVIDER, phone, name=mask_phone(phone), utm_source=utm_source)
        conn.execute("COMMIT")
        return result
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
