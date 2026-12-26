"""Phase 6 HMAC-SHA256 webhooks & read-only API token management."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any, Sequence
from urllib.parse import urlsplit

ALLOWED_WEBHOOK_EVENTS: tuple[str, ...] = (
    "workout.completed",
    "streak.milestone",
    "round.completed",
)

ALLOWED_TOKEN_SCOPES: tuple[str, ...] = ("read", "read_write")

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.goog",
        "0.0.0.0",
        "::1",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mask_secret(secret: str) -> str:
    if secret.startswith("whsec_"):
        return "whsec_****"
    if len(secret) >= 4:
        return f"{secret[:4]}****"
    return "****"


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def ensure_integration_tables(conn: sqlite3.Connection) -> None:
    """Create Phase 6 integration tables safely inside BEGIN IMMEDIATE transactions."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_webhooks (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            url TEXT NOT NULL,
            secret TEXT NOT NULL,
            events_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            last_status INTEGER,
            last_error TEXT,
            last_fired_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_tokens (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            prefix TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'read',
            created_at TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at TEXT
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_user_webhooks_user_id ON user_webhooks (user_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_api_tokens_user_id ON api_tokens (user_id)"
    )


def validate_webhook_url(url: str) -> str:
    if not isinstance(url, str):
        raise ValueError("Webhook URL 必须为字符串")
    cleaned = url.strip()
    if not cleaned or len(cleaned) > 2048:
        raise ValueError("Webhook URL 不能为空且长度不得超过 2048 字符")
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme != "https":
        raise ValueError("Webhook URL 仅支持 https 协议")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Webhook URL 不允许包含用户名或密码")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Webhook URL 缺少有效主机名")
    _ = parsed.port

    normalized_host = hostname.lower().rstrip(".")
    if (
        normalized_host in _BLOCKED_HOSTNAMES
        or normalized_host.endswith(".localhost")
        or normalized_host.endswith(".local")
        or normalized_host.endswith(".internal")
    ):
        raise ValueError(f"不允许的 Webhook 主机: {hostname}")

    try:
        ip_obj = ipaddress.ip_address(normalized_host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_unspecified
            or ip_obj.is_multicast
            or ip_obj.is_reserved
        ):
            raise ValueError(f"不允许的内网或保留 Webhook IP 地址: {hostname}")
    return cleaned


def sign_payload(secret: str, timestamp: str, body_bytes: bytes) -> str:
    message = f"{timestamp}.".encode("utf-8") + body_bytes
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signature(secret: str, timestamp: str, body_bytes: bytes, signature: str) -> bool:
    if not secret or not timestamp or not isinstance(signature, str) or not signature:
        return False
    expected = sign_payload(secret, timestamp, body_bytes)
    return hmac.compare_digest(expected, signature)


def build_webhook_envelope(event: str, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
    if event not in ALLOWED_WEBHOOK_EVENTS:
        raise ValueError(f"不支持的 Webhook 事件: {event}")
    return {
        "id": f"evt_{secrets.token_hex(12)}",
        "event": event,
        "userId": user_id,
        "createdAt": _utc_now_iso(),
        "data": data,
    }


def _normalize_events(events: Sequence[str]) -> list[str]:
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        raise ValueError("events 必须为事件名称列表")
    deduped: list[str] = []
    for item in events:
        if not isinstance(item, str) or item not in ALLOWED_WEBHOOK_EVENTS:
            raise ValueError(f"不支持的 Webhook 事件: {item!r}")
        if item not in deduped:
            deduped.append(item)
    if not deduped:
        raise ValueError("至少需要订阅一个事件")
    return deduped


def create_webhook(
    conn: sqlite3.Connection,
    user_id: str,
    url: str,
    events: Sequence[str],
    secret: str | None = None,
) -> dict[str, Any]:
    ensure_integration_tables(conn)
    clean_url = validate_webhook_url(url)
    clean_events = _normalize_events(events)
    wh_id = f"wh_{secrets.token_hex(8)}"
    wh_secret = (secret or "").strip() or f"whsec_{secrets.token_hex(24)}"
    if len(wh_secret) < 8:
        raise ValueError("Webhook secret 长度至少为 8 位")
    now = _utc_now_iso()
    conn.execute(
        """
        INSERT INTO user_webhooks (id, user_id, url, secret, events_json, enabled, created_at)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        """,
        (wh_id, user_id, clean_url, wh_secret, json.dumps(clean_events), now),
    )
    conn.commit()
    return {
        "id": wh_id,
        "url": clean_url,
        "events": clean_events,
        "enabled": True,
        "secret": wh_secret,
        "secretPreview": _mask_secret(wh_secret),
        "createdAt": now,
    }


def list_webhooks(conn: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    ensure_integration_tables(conn)
    rows = conn.execute(
        """
        SELECT id, url, secret, events_json, enabled, created_at, last_status, last_error, last_fired_at
        FROM user_webhooks
        WHERE user_id = ?
        ORDER BY created_at DESC
        """,
        (user_id,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        try:
            events = json.loads(row[3])
        except ValueError:
            events = []
        result.append(
            {
                "id": row[0],
                "url": row[1],
                "secretPreview": _mask_secret(row[2]),
                "events": events,
                "enabled": bool(row[4]),
                "createdAt": row[5],
                "lastStatus": row[6],
                "lastError": row[7],
                "lastFiredAt": row[8],
            }
        )
    return result


def delete_webhook(conn: sqlite3.Connection, user_id: str, webhook_id: str) -> bool:
    ensure_integration_tables(conn)
    cur = conn.execute(
        "DELETE FROM user_webhooks WHERE id = ? AND user_id = ?",
        (webhook_id, user_id),
    )
    conn.commit()
    return cur.rowcount > 0


def create_api_token(
    conn: sqlite3.Connection,
    user_id: str,
    name: str,
    scope: str = "read",
) -> dict[str, Any]:
    ensure_integration_tables(conn)
    clean_name = (name or "").strip()
    if not clean_name or len(clean_name) > 64:
        raise ValueError("令牌名称不能为空且不超过 64 字符")
    if scope not in ALLOWED_TOKEN_SCOPES:
        raise ValueError(f"不支持的令牌权限范围: {scope}")
    token_id = f"tok_{secrets.token_hex(8)}"
    raw_token = f"df_{secrets.token_urlsafe(32)}"
    token_hash = _hash_token(raw_token)
    prefix = raw_token[:10]
    now = _utc_now_iso()
    conn.execute(
        """
        INSERT INTO api_tokens (id, user_id, name, token_hash, prefix, scope, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (token_id, user_id, clean_name, token_hash, prefix, scope, now),
    )
    conn.commit()
    return {
        "id": token_id,
        "name": clean_name,
        "prefix": prefix,
        "scope": scope,
        "token": raw_token,
        "createdAt": now,
    }


def list_api_tokens(conn: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    ensure_integration_tables(conn)
    rows = conn.execute(
        """
        SELECT id, name, prefix, scope, created_at, last_used_at, revoked_at
        FROM api_tokens
        WHERE user_id = ? AND revoked_at IS NULL
        ORDER BY created_at DESC
        """,
        (user_id,),
    ).fetchall()
    return [
        {
            "id": row[0],
            "name": row[1],
            "prefix": row[2],
            "scope": row[3],
            "createdAt": row[4],
            "lastUsedAt": row[5],
        }
        for row in rows
    ]


def rename_api_token(conn: sqlite3.Connection, user_id: str, token_id: str, name: str) -> bool:
    ensure_integration_tables(conn)
    with conn:
        cur = conn.execute(
            "UPDATE api_tokens SET name = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (name, token_id, user_id),
        )
    return cur.rowcount > 0


def revoke_api_token(conn: sqlite3.Connection, user_id: str, token_id: str) -> bool:
    ensure_integration_tables(conn)
    now = _utc_now_iso()
    cur = conn.execute(
        """
        UPDATE api_tokens
        SET revoked_at = ?
        WHERE id = ? AND user_id = ? AND revoked_at IS NULL
        """,
        (now, token_id, user_id),
    )
    conn.commit()
    return cur.rowcount > 0


def resolve_api_token(conn: sqlite3.Connection, raw_token: str) -> dict[str, Any] | None:
    if not isinstance(raw_token, str) or not raw_token.startswith("df_"):
        return None
    ensure_integration_tables(conn)
    token_hash = _hash_token(raw_token.strip())
    row = conn.execute(
        """
        SELECT id, user_id, name, scope
        FROM api_tokens
        WHERE token_hash = ? AND revoked_at IS NULL
        """,
        (token_hash,),
    ).fetchone()
    if row is None:
        return None
    now = _utc_now_iso()
    conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (now, row[0]))
    conn.commit()
    return {"id": row[0], "userId": row[1], "name": row[2], "scope": row[3]}
