"""OAuth 2.1 + PKCE (S256) + Dynamic Client Registration (RFC 7591) for DailyFit MCP.

Pure-stdlib implementation (no external OAuth libraries) designed to work seamlessly
with Gemini Cloud MCP, Claude, ChatGPT, Cursor, VS Code, and any RFC 9728 / RFC 8414
compliant MCP client.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

ACCESS_TOKEN_PREFIX = "df_oa_"
REFRESH_TOKEN_PREFIX = "df_or_"
AUTH_CODE_PREFIX = "df_oc_"

ACCESS_TOKEN_TTL_SEC = 3600           # 1 hour
REFRESH_TOKEN_TTL_SEC = 90 * 86400    # 90 days
AUTH_CODE_TTL_SEC = 300               # 5 minutes

SCOPE_READ = "dailyfit:read"
SCOPE_WRITE = "dailyfit:write"
VALID_SCOPES = (SCOPE_READ, SCOPE_WRITE)
DEFAULT_SCOPE = f"{SCOPE_READ} {SCOPE_WRITE}"

PUBLIC_URL_ENV = "FORGEBOARD_PUBLIC_URL"
STATIC_CLIENTS_ENV = "FORGEBOARD_MCP_OAUTH_CLIENTS"
REDIRECT_PREFIXES_ENV = "FORGEBOARD_MCP_OAUTH_REDIRECT_PREFIXES"

CSRF_COOKIE_NAME = "fb_mcp_csrf"
POST_LOGIN_NEXT_COOKIE = "fb_post_login_next"

MUSE_REDIRECT_URIS = frozenset({
    "https://agent.meta.ai/api/hatch/oauth/callback",
    "https://muse.ai/api/hatch/oauth/callback",
})

DEFAULT_REDIRECT_PREFIXES = (
    # Google / Gemini Cloud MCP
    "https://oauth-redirect.googleusercontent.com/",
    "https://vertexaisearch.cloud.google.com/oauth-redirect",
    "https://gemini.google.com/",
    "https://generativelanguage.googleapis.com/",
    # Anthropic / Claude
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    # OpenAI / ChatGPT
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://chat.openai.com/aip/",
    # Local / Desktop / IDE MCP clients
    "http://127.0.0.1",
    "http://localhost",
    "cursor://",
    "vscode://",
    "vscode-insiders://",
    "windsurf://",
)


class OAuthProtocolError(Exception):
    """Structured OAuth 2.1 error with RFC 6749 error code and HTTP status."""

    def __init__(self, error: str, description: str, status_code: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code

    def to_dict(self) -> dict[str, str]:
        return {"error": self.error, "error_description": self.description}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ensure_mcp_oauth_tables(conn: sqlite3.Connection) -> None:
    """Create MCP OAuth tables idempotently on the shared SQLite connection."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS mcp_oauth_clients (
            client_id                  TEXT PRIMARY KEY,
            client_name                TEXT NOT NULL,
            redirect_uris              TEXT NOT NULL,
            grant_types                TEXT NOT NULL,
            response_types             TEXT NOT NULL,
            token_endpoint_auth_method TEXT NOT NULL,
            client_secret_hash         TEXT,
            scope                      TEXT NOT NULL,
            created_at                 TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mcp_oauth_codes (
            code_hash             TEXT PRIMARY KEY,
            client_id             TEXT NOT NULL,
            user_id               TEXT NOT NULL,
            redirect_uri          TEXT NOT NULL,
            scope                 TEXT NOT NULL,
            code_challenge        TEXT NOT NULL,
            code_challenge_method TEXT NOT NULL,
            resource              TEXT,
            expires_at            REAL NOT NULL,
            consumed_at           REAL
        );

        CREATE TABLE IF NOT EXISTS mcp_oauth_grants (
            grant_id     TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            client_id    TEXT NOT NULL,
            client_name  TEXT NOT NULL,
            scope        TEXT NOT NULL,
            created_at   TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at   TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_mcp_oauth_grants_user
            ON mcp_oauth_grants (user_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS mcp_oauth_tokens (
            token_hash TEXT PRIMARY KEY,
            token_type TEXT NOT NULL,
            grant_id   TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            client_id  TEXT NOT NULL,
            scope      TEXT NOT NULL,
            expires_at REAL NOT NULL,
            revoked_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_grant
            ON mcp_oauth_tokens (grant_id);
        """
    )


def normalize_public_base(request_base_url: str) -> str:
    configured = os.environ.get(PUBLIC_URL_ENV, "").strip().rstrip("/")
    if configured:
        return configured
    return request_base_url.strip().rstrip("/")


def allowed_redirect_prefixes() -> tuple[str, ...]:
    extra = os.environ.get(REDIRECT_PREFIXES_ENV, "").strip()
    if not extra:
        return DEFAULT_REDIRECT_PREFIXES
    custom = tuple(p.strip() for p in extra.split(",") if p.strip())
    return DEFAULT_REDIRECT_PREFIXES + custom


def is_redirect_uri_allowed(uri: str) -> bool:
    if not isinstance(uri, str):
        return False
    cleaned = uri.strip()
    if not cleaned or len(cleaned) > 2048 or any(c in cleaned for c in ("\r", "\n", " ", "#")):
        return False
    parsed = urlsplit(cleaned)
    if not parsed.scheme:
        return False
    if parsed.scheme in ("http", "https") and not parsed.netloc:
        return False
    if cleaned in MUSE_REDIRECT_URIS:
        return True
    return any(cleaned.startswith(prefix) for prefix in allowed_redirect_prefixes())


def is_safe_post_login_next(path: str | None) -> bool:
    """Allow post-login redirect only back to our own /oauth/authorize endpoint."""
    if not path or not isinstance(path, str):
        return False
    if len(path) > 4096 or any(c in path for c in ("\r", "\n")):
        return False
    if not path.startswith("/oauth/authorize"):
        return False
    if path.startswith("//"):
        return False
    parsed = urlsplit(path)
    return not parsed.scheme and not parsed.netloc and parsed.path == "/oauth/authorize"


def normalize_requested_scope(raw_scope: str | None) -> str:
    """Normalize requested OAuth scope string into DailyFit scopes.

    MCP clients often omit `scope` or send generic values like `openid` or `mcp:tools`.
    We map empty/generic requests to full `dailyfit:read dailyfit:write` so the user
    can choose read-write or read-only on the consent screen.
    """
    if not raw_scope or not raw_scope.strip():
        return DEFAULT_SCOPE
    tokens = [tok.strip() for tok in raw_scope.split() if tok.strip()]
    matched = [s for s in VALID_SCOPES if s in tokens]
    if matched:
        if SCOPE_WRITE in matched and SCOPE_READ not in matched:
            matched.insert(0, SCOPE_READ)
        return " ".join(matched)
    # Fallback for generic scopes requested by MCP clients (e.g., "mcp", "read", "write")
    lowered = {t.lower() for t in tokens}
    if "read" in lowered and "write" not in lowered and "read_write" not in lowered:
        return SCOPE_READ
    return DEFAULT_SCOPE


def static_clients() -> dict[str, dict[str, Any]]:
    raw = os.environ.get(STATIC_CLIENTS_ENV, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for cid, cfg in parsed.items():
        if not isinstance(cid, str) or not cid.strip() or not isinstance(cfg, dict):
            continue
        uris = [u for u in (cfg.get("redirect_uris") or []) if isinstance(u, str) and u.strip()]
        if not uris:
            continue
        secret = cfg.get("client_secret")
        out[cid.strip()] = {
            "client_id": cid.strip(),
            "client_name": str(cfg.get("client_name") or cid.strip())[:80],
            "redirect_uris": uris,
            "grant_types": list(cfg.get("grant_types") or ["authorization_code", "refresh_token"]),
            "response_types": list(cfg.get("response_types") or ["code"]),
            "token_endpoint_auth_method": (
                "client_secret_post" if secret else "none"
            ),
            "client_secret_hash": _sha256_hex(secret) if isinstance(secret, str) and secret else None,
            "scope": normalize_requested_scope(cfg.get("scope")),
            "static": True,
        }
    return out


# ---------------------------------------------------------------------------
# Discovery metadata (RFC 9728 & RFC 8414)
# ---------------------------------------------------------------------------


def protected_resource_metadata(base_url: str) -> dict[str, Any]:
    base = base_url.rstrip("/")
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": list(VALID_SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "DailyFit MCP",
        "resource_documentation": f"{base}/api/agent/skill.md",
    }


def authorization_server_metadata(base_url: str) -> dict[str, Any]:
    base = base_url.rstrip("/")
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": list(VALID_SCOPES),
        "service_documentation": f"{base}/api/agent/skill.md",
    }


def www_authenticate_header(base_url: str, *, error: str | None = None, description: str | None = None) -> str:
    base = base_url.rstrip("/")
    parts = [
        'Bearer realm="DailyFit MCP"',
        f'resource_metadata="{base}/.well-known/oauth-protected-resource"',
        f'scope="{DEFAULT_SCOPE}"',
    ]
    if error:
        parts.append(f'error="{error}"')
    if description:
        safe_desc = description.replace('"', "'")
        parts.append(f'error_description="{safe_desc}"')
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Dynamic Client Registration (RFC 7591) & Client Lookup
# ---------------------------------------------------------------------------


def register_client(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    ensure_mcp_oauth_tables(conn)
    if not isinstance(payload, dict):
        raise OAuthProtocolError("invalid_client_metadata", "Registration body must be a JSON object")

    raw_uris = payload.get("redirect_uris")
    if not isinstance(raw_uris, list) or not raw_uris:
        raise OAuthProtocolError("invalid_redirect_uri", "redirect_uris must be a non-empty array")
    if len(raw_uris) > 10:
        raise OAuthProtocolError("invalid_redirect_uri", "Too many redirect_uris (max 10)")

    redirect_uris: list[str] = []
    for uri in raw_uris:
        if not isinstance(uri, str) or not is_redirect_uri_allowed(uri):
            raise OAuthProtocolError(
                "invalid_redirect_uri",
                f"Redirect URI is not allowed: {uri!r}",
            )
        cleaned = uri.strip()
        if cleaned not in redirect_uris:
            redirect_uris.append(cleaned)

    client_name = str(payload.get("client_name") or "").strip()[:80]
    if not client_name:
        host = urlsplit(redirect_uris[0]).hostname or "MCP Client"
        client_name = _friendly_client_name(host)

    auth_method = str(payload.get("token_endpoint_auth_method") or "none").strip()
    if auth_method not in ("none", "client_secret_post", "client_secret_basic"):
        auth_method = "none"

    grant_types = payload.get("grant_types")
    if not isinstance(grant_types, list) or not grant_types:
        grant_types = ["authorization_code", "refresh_token"]
    else:
        grant_types = [g for g in grant_types if g in ("authorization_code", "refresh_token")]
        if "authorization_code" not in grant_types:
            grant_types.insert(0, "authorization_code")

    response_types = ["code"]
    scope = normalize_requested_scope(payload.get("scope"))
    client_id = f"df_mc_{secrets.token_urlsafe(18)}"
    client_secret: str | None = None
    client_secret_hash: str | None = None
    if auth_method != "none":
        client_secret = f"df_ms_{secrets.token_urlsafe(24)}"
        client_secret_hash = _sha256_hex(client_secret)

    now = _now_iso()
    with conn:
        conn.execute(
            """
            INSERT INTO mcp_oauth_clients
                (client_id, client_name, redirect_uris, grant_types, response_types,
                 token_endpoint_auth_method, client_secret_hash, scope, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                client_id,
                client_name,
                json.dumps(redirect_uris),
                json.dumps(grant_types),
                json.dumps(response_types),
                auth_method,
                client_secret_hash,
                scope,
                now,
            ),
        )

    resp: dict[str, Any] = {
        "client_id": client_id,
        "client_name": client_name,
        "redirect_uris": redirect_uris,
        "grant_types": grant_types,
        "response_types": response_types,
        "token_endpoint_auth_method": auth_method,
        "scope": scope,
        "client_id_issued_at": int(time.time()),
    }
    if client_secret is not None:
        resp["client_secret"] = client_secret
        resp["client_secret_expires_at"] = 0
    return resp


def _friendly_client_name(host: str) -> str:
    low = host.lower()
    if "googleusercontent" in low or "google.com" in low:
        return "Google Gemini"
    if "claude.ai" in low or "claude.com" in low:
        return "Claude"
    if "chatgpt.com" in low or "openai.com" in low:
        return "ChatGPT"
    if low in ("127.0.0.1", "localhost"):
        return "Local MCP Client"
    return host[:60]


def get_client(conn: sqlite3.Connection, client_id: str) -> dict[str, Any] | None:
    if not client_id:
        return None
    sc = static_clients().get(client_id)
    if sc is not None:
        return sc
    ensure_mcp_oauth_tables(conn)
    row = conn.execute(
        """
        SELECT client_id, client_name, redirect_uris, grant_types, response_types,
               token_endpoint_auth_method, client_secret_hash, scope, created_at
        FROM mcp_oauth_clients
        WHERE client_id = ?
        """,
        (client_id,),
    ).fetchone()
    if row is None:
        return None
    (cid, cname, ruris, gtypes, rtypes, auth_m, sec_hash, sc_val, created) = row
    return {
        "client_id": cid,
        "client_name": cname,
        "redirect_uris": json.loads(ruris),
        "grant_types": json.loads(gtypes),
        "response_types": json.loads(rtypes),
        "token_endpoint_auth_method": auth_m,
        "client_secret_hash": sec_hash,
        "scope": sc_val,
        "created_at": created,
        "static": False,
    }


def validate_authorize_params(
    conn: sqlite3.Connection,
    *,
    client_id: str,
    redirect_uri: str,
    response_type: str,
    code_challenge: str,
    code_challenge_method: str,
    scope: str | None,
) -> tuple[dict[str, Any], str]:
    client = get_client(conn, client_id)
    if client is None:
        raise OAuthProtocolError("invalid_client", "Unknown OAuth client_id")
    if redirect_uri not in client["redirect_uris"]:
        raise OAuthProtocolError("invalid_redirect_uri", "redirect_uri is not registered for this client")
    if not client.get("static") and not is_redirect_uri_allowed(redirect_uri):
        raise OAuthProtocolError("invalid_redirect_uri", "redirect_uri is not allowed")
    if response_type != "code":
        raise OAuthProtocolError("unsupported_response_type", "Only response_type=code is supported")
    if not code_challenge or len(code_challenge) < 32 or len(code_challenge) > 128:
        raise OAuthProtocolError("invalid_request", "Valid PKCE code_challenge is required")
    if code_challenge_method != "S256":
        raise OAuthProtocolError("invalid_request", "Only code_challenge_method=S256 is supported")
    normalized_scope = normalize_requested_scope(scope)
    return client, normalized_scope


# ---------------------------------------------------------------------------
# PKCE, Authorization Codes, Tokens, Grants
# ---------------------------------------------------------------------------


def verify_pkce_s256(code_verifier: str, expected_challenge: str) -> bool:
    if not code_verifier or len(code_verifier) < 43 or len(code_verifier) > 128:
        return False
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(computed, expected_challenge)


def create_authorization_code(
    conn: sqlite3.Connection,
    *,
    client_id: str,
    user_id: str,
    redirect_uri: str,
    scope: str,
    code_challenge: str,
    code_challenge_method: str = "S256",
    resource: str | None = None,
) -> str:
    ensure_mcp_oauth_tables(conn)
    raw_code = f"{AUTH_CODE_PREFIX}{secrets.token_urlsafe(32)}"
    code_hash = _sha256_hex(raw_code)
    expires_at = time.time() + AUTH_CODE_TTL_SEC
    with conn:
        conn.execute(
            """
            INSERT INTO mcp_oauth_codes
                (code_hash, client_id, user_id, redirect_uri, scope,
                 code_challenge, code_challenge_method, resource, expires_at, consumed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                code_hash,
                client_id,
                user_id,
                redirect_uri,
                normalize_requested_scope(scope),
                code_challenge,
                code_challenge_method,
                resource or "",
                expires_at,
            ),
        )
    return raw_code


def _verify_client_secret(client: dict[str, Any], provided_secret: str | None) -> None:
    expected_hash = client.get("client_secret_hash")
    if not expected_hash:
        return
    if not provided_secret or not secrets.compare_digest(_sha256_hex(provided_secret), expected_hash):
        raise OAuthProtocolError("invalid_client", "Invalid client_secret", status_code=401)


def _issue_token_pair(
    conn: sqlite3.Connection,
    *,
    grant_id: str,
    user_id: str,
    client_id: str,
    scope: str,
) -> dict[str, Any]:
    now = time.time()
    now_iso = _now_iso()
    access_token = f"{ACCESS_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    refresh_token = f"{REFRESH_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    with conn:
        conn.execute(
            """
            INSERT INTO mcp_oauth_tokens
                (token_hash, token_type, grant_id, user_id, client_id, scope, expires_at, revoked_at, created_at)
            VALUES (?, 'access', ?, ?, ?, ?, ?, NULL, ?)
            """,
            (_sha256_hex(access_token), grant_id, user_id, client_id, scope, now + ACCESS_TOKEN_TTL_SEC, now_iso),
        )
        conn.execute(
            """
            INSERT INTO mcp_oauth_tokens
                (token_hash, token_type, grant_id, user_id, client_id, scope, expires_at, revoked_at, created_at)
            VALUES (?, 'refresh', ?, ?, ?, ?, ?, NULL, ?)
            """,
            (_sha256_hex(refresh_token), grant_id, user_id, client_id, scope, now + REFRESH_TOKEN_TTL_SEC, now_iso),
        )
    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL_SEC,
        "refresh_token": refresh_token,
        "scope": scope,
    }


def exchange_authorization_code(
    conn: sqlite3.Connection,
    *,
    code: str,
    redirect_uri: str,
    client_id: str,
    code_verifier: str,
    client_secret: str | None = None,
) -> dict[str, Any]:
    ensure_mcp_oauth_tables(conn)
    if not code or not redirect_uri or not client_id or not code_verifier:
        raise OAuthProtocolError("invalid_request", "Missing required token exchange parameters")

    client = get_client(conn, client_id)
    if client is None:
        raise OAuthProtocolError("invalid_client", "Unknown client_id", status_code=401)
    _verify_client_secret(client, client_secret)

    code_hash = _sha256_hex(code)
    now = time.time()
    with conn:
        row = conn.execute(
            """
            SELECT code_hash, client_id, user_id, redirect_uri, scope,
                   code_challenge, code_challenge_method, expires_at, consumed_at
            FROM mcp_oauth_codes
            WHERE code_hash = ?
            """,
            (code_hash,),
        ).fetchone()
        if row is None:
            raise OAuthProtocolError("invalid_grant", "Invalid authorization code")
        (_ch, r_cid, r_uid, r_uri, r_scope, r_challenge, _r_method, r_expires, r_consumed) = row
        if r_consumed is not None:
            raise OAuthProtocolError("invalid_grant", "Authorization code has already been used")
        if float(r_expires) < now:
            raise OAuthProtocolError("invalid_grant", "Authorization code has expired")
        if r_cid != client_id or r_uri != redirect_uri:
            raise OAuthProtocolError("invalid_grant", "Authorization code mismatch")
        if not verify_pkce_s256(code_verifier, r_challenge):
            raise OAuthProtocolError("invalid_grant", "PKCE code_verifier verification failed")

        cur = conn.execute(
            "UPDATE mcp_oauth_codes SET consumed_at = ? WHERE code_hash = ? AND consumed_at IS NULL",
            (now, code_hash),
        )
        if cur.rowcount != 1:
            raise OAuthProtocolError("invalid_grant", "Authorization code has already been used")

        grant_id = f"gr_{secrets.token_hex(12)}"
        now_iso = _now_iso()
        conn.execute(
            """
            INSERT INTO mcp_oauth_grants
                (grant_id, user_id, client_id, client_name, scope, created_at, last_used_at, revoked_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (grant_id, r_uid, client_id, client["client_name"], r_scope, now_iso, now_iso),
        )

    return _issue_token_pair(
        conn,
        grant_id=grant_id,
        user_id=r_uid,
        client_id=client_id,
        scope=r_scope,
    )


def exchange_refresh_token(
    conn: sqlite3.Connection,
    *,
    refresh_token: str,
    client_id: str | None = None,
    client_secret: str | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    ensure_mcp_oauth_tables(conn)
    if not refresh_token:
        raise OAuthProtocolError("invalid_request", "Missing refresh_token")

    token_hash = _sha256_hex(refresh_token)
    now = time.time()
    now_iso = _now_iso()

    row = conn.execute(
        """
        SELECT t.token_hash, t.grant_id, t.user_id, t.client_id, t.scope, t.expires_at, t.revoked_at,
               g.revoked_at AS grant_revoked_at
        FROM mcp_oauth_tokens t
        JOIN mcp_oauth_grants g ON g.grant_id = t.grant_id
        WHERE t.token_hash = ? AND t.token_type = 'refresh'
        """,
        (token_hash,),
    ).fetchone()
    if row is None:
        raise OAuthProtocolError("invalid_grant", "Invalid or revoked refresh_token")
    (_th, r_gid, r_uid, r_cid, r_scope, r_expires, r_revoked, r_grant_revoked) = row
    if r_revoked is not None or r_grant_revoked is not None:
        raise OAuthProtocolError("invalid_grant", "Invalid or revoked refresh_token")
    if float(r_expires) < now:
        raise OAuthProtocolError("invalid_grant", "Refresh token has expired")
    if client_id and r_cid != client_id:
        raise OAuthProtocolError("invalid_grant", "Refresh token does not belong to this client")

    client = get_client(conn, r_cid)
    if client is not None:
        _verify_client_secret(client, client_secret)

    # Requested scope can narrow the grant scope, never expand it.
    granted_scopes = set(r_scope.split())
    if scope and scope.strip():
        req_scopes = set(normalize_requested_scope(scope).split())
        effective = [s for s in VALID_SCOPES if s in granted_scopes and s in req_scopes]
        effective_scope = " ".join(effective) if effective else r_scope
    else:
        effective_scope = r_scope

    # Rotate refresh token atomically
    with conn:
        cur = conn.execute(
            "UPDATE mcp_oauth_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (now_iso, token_hash),
        )
        if cur.rowcount != 1:
            raise OAuthProtocolError("invalid_grant", "Refresh token already used")
        conn.execute(
            "UPDATE mcp_oauth_grants SET last_used_at = ? WHERE grant_id = ?",
            (now_iso, r_gid),
        )

    return _issue_token_pair(
        conn,
        grant_id=r_gid,
        user_id=r_uid,
        client_id=r_cid,
        scope=effective_scope,
    )


def resolve_access_token(conn: sqlite3.Connection, raw_token: str) -> dict[str, Any] | None:
    if not raw_token or not raw_token.startswith(ACCESS_TOKEN_PREFIX):
        return None
    ensure_mcp_oauth_tables(conn)
    token_hash = _sha256_hex(raw_token)
    now = time.time()
    row = conn.execute(
        """
        SELECT t.grant_id, t.user_id, t.client_id, t.scope, t.expires_at, t.revoked_at,
               g.client_name, g.revoked_at AS grant_revoked_at
        FROM mcp_oauth_tokens t
        JOIN mcp_oauth_grants g ON g.grant_id = t.grant_id
        WHERE t.token_hash = ? AND t.token_type = 'access'
        """,
        (token_hash,),
    ).fetchone()
    if row is None:
        return None
    (r_gid, r_uid, r_cid, r_scope, r_expires, r_revoked, r_cname, r_grant_revoked) = row
    if r_revoked is not None or r_grant_revoked is not None:
        return None
    if float(r_expires) < now:
        return None
    with conn:
        conn.execute(
            "UPDATE mcp_oauth_grants SET last_used_at = ? WHERE grant_id = ?",
            (_now_iso(), r_gid),
        )
    scopes = r_scope.split()
    return {
        "userId": r_uid,
        "grantId": r_gid,
        "clientId": r_cid,
        "clientName": r_cname,
        "scopes": scopes,
        "canWrite": SCOPE_WRITE in scopes,
        "authType": "oauth",
    }


def revoke_token(conn: sqlite3.Connection, raw_token: str) -> bool:
    if not raw_token:
        return False
    ensure_mcp_oauth_tables(conn)
    token_hash = _sha256_hex(raw_token)
    row = conn.execute(
        "SELECT grant_id FROM mcp_oauth_tokens WHERE token_hash = ?",
        (token_hash,),
    ).fetchone()
    if row is None:
        return False
    r_gid = row[0]
    now_iso = _now_iso()
    with conn:
        conn.execute(
            "UPDATE mcp_oauth_grants SET revoked_at = ? WHERE grant_id = ? AND revoked_at IS NULL",
            (now_iso, r_gid),
        )
        conn.execute(
            "UPDATE mcp_oauth_tokens SET revoked_at = ? WHERE grant_id = ? AND revoked_at IS NULL",
            (now_iso, r_gid),
        )
    return True


def list_user_grants(conn: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    ensure_mcp_oauth_tables(conn)
    rows = conn.execute(
        """
        SELECT grant_id, client_id, client_name, scope, created_at, last_used_at
        FROM mcp_oauth_grants
        WHERE user_id = ? AND revoked_at IS NULL
        ORDER BY created_at DESC
        """,
        (user_id,),
    ).fetchall()
    return [
        {
            "id": gid,
            "clientId": cid,
            "clientName": cname,
            "scope": sc,
            "canWrite": SCOPE_WRITE in sc.split(),
            "createdAt": created,
            "lastUsedAt": last_used,
        }
        for (gid, cid, cname, sc, created, last_used) in rows
    ]


def rename_user_grant(conn: sqlite3.Connection, user_id: str, grant_id: str, name: str) -> bool:
    ensure_mcp_oauth_tables(conn)
    with conn:
        cur = conn.execute(
            """
            UPDATE mcp_oauth_grants SET client_name = ?
            WHERE grant_id = ? AND user_id = ? AND revoked_at IS NULL
            """,
            (name, grant_id, user_id),
        )
    return cur.rowcount > 0


def revoke_user_grant(conn: sqlite3.Connection, user_id: str, grant_id: str) -> bool:
    ensure_mcp_oauth_tables(conn)
    now_iso = _now_iso()
    with conn:
        cur = conn.execute(
            """
            UPDATE mcp_oauth_grants
            SET revoked_at = ?
            WHERE grant_id = ? AND user_id = ? AND revoked_at IS NULL
            """,
            (now_iso, grant_id, user_id),
        )
        if cur.rowcount == 0:
            return False
        conn.execute(
            "UPDATE mcp_oauth_tokens SET revoked_at = ? WHERE grant_id = ? AND revoked_at IS NULL",
            (now_iso, grant_id),
        )
    return True


def build_redirect_url(redirect_uri: str, params: dict[str, str]) -> str:
    parsed = urlsplit(redirect_uri)
    existing = parsed.query
    encoded = urlencode({k: v for k, v in params.items() if v is not None and v != ""})
    query = f"{existing}&{encoded}" if existing and encoded else (encoded or existing)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))


# ---------------------------------------------------------------------------
# Bilingual HTML Pages (Consent, Inline Login, Friendly Error)
# ---------------------------------------------------------------------------


_BASE_STYLE = """
:root {
  --bg: #f6f7f5;
  --card: #ffffff;
  --text: #181a18;
  --muted: #626862;
  --border: #e3e6e1;
  --accent: #1f6f54;
  --accent-hover: #185943;
  --accent-soft: #ecf5f1;
  --danger: #b42318;
  --danger-bg: #fef3f2;
  --radius: 16px;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 16px;
  background: radial-gradient(circle at top, #eef4f0 0%, var(--bg) 55%);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC",
    "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  line-height: 1.5;
}
.card {
  width: 100%;
  max-width: 460px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: 0 12px 36px rgba(18, 28, 22, 0.08);
  padding: 28px 26px 24px;
}
.brand-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 18px;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 700;
  font-size: 16px;
  letter-spacing: -0.01em;
}
.brand-dot {
  width: 10px;
  height: 10px;
  border-radius: 999px;
  background: var(--accent);
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted);
  background: #f2f4f2;
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 3px 10px;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
h1 {
  margin: 0 0 8px;
  font-size: 21px;
  line-height: 1.3;
  letter-spacing: -0.02em;
}
.lead {
  margin: 0 0 18px;
  font-size: 14px;
  color: var(--muted);
}
.account-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  background: #f8faf8;
  border: 1px solid var(--border);
  border-radius: 12px;
  font-size: 13px;
  margin-bottom: 18px;
}
.account-bar strong { color: var(--text); }
.link-btn {
  background: none;
  border: none;
  color: var(--accent);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  padding: 2px 4px;
}
.link-btn:hover { text-decoration: underline; }
.scope-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 16px;
}
.scope-opt {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border: 1.5px solid var(--border);
  border-radius: 12px;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.scope-opt:has(input:checked) {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.scope-opt input {
  margin-top: 3px;
  accent-color: var(--accent);
}
.scope-title {
  font-size: 14px;
  font-weight: 600;
  display: block;
}
.scope-desc {
  font-size: 12.5px;
  color: var(--muted);
  display: block;
  margin-top: 2px;
}
.note {
  font-size: 12px;
  color: var(--muted);
  background: #f8faf8;
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 18px;
}
.actions {
  display: flex;
  gap: 10px;
}
.btn {
  flex: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 42px;
  padding: 0 16px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: #fff;
  color: var(--text);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  text-decoration: none;
  transition: background 0.15s, border-color 0.15s;
}
.btn:hover { background: #f4f6f4; }
.btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}
.btn-primary:hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.oauth-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 16px;
}
.divider {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 14px 0;
  color: var(--muted);
  font-size: 12px;
}
.divider::before, .divider::after {
  content: "";
  flex: 1;
  height: 1px;
  background: var(--border);
}
.field {
  margin-bottom: 12px;
}
.field label {
  display: block;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 5px;
}
.field input {
  width: 100%;
  height: 40px;
  padding: 0 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  font-size: 14px;
  outline: none;
}
.field input:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(31, 111, 84, 0.12);
}
.err {
  display: none;
  margin-bottom: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: 13px;
}
.err.show { display: block; }
.footer-link {
  margin-top: 14px;
  text-align: center;
  font-size: 12.5px;
  color: var(--muted);
}
.footer-link a {
  color: var(--accent);
  text-decoration: none;
  font-weight: 500;
}
.footer-link a:hover { text-decoration: underline; }
"""


def _redirect_host(redirect_uri: str) -> str:
    parsed = urlsplit(redirect_uri)
    if parsed.hostname:
        return parsed.hostname
    return parsed.scheme or redirect_uri[:40]


def render_login_page(
    *,
    locale: str,
    client_name: str,
    redirect_uri: str,
    providers: list[dict[str, str]],
    password_enabled: bool,
    owner_login_enabled: bool,
) -> str:
    is_zh = locale == "zh"
    title = f"登录 DailyFit 以授权 {client_name}" if is_zh else f"Sign in to DailyFit to connect {client_name}"
    lead = (
        f"「{client_name}」请求通过 MCP 协议接入你的 DailyFit 训练数据。请先登录你的账号，登录成功后将自动返回授权确认页。"
        if is_zh
        else f"{client_name} wants to connect to your DailyFit workouts via MCP. Sign in first and you will return here to approve access."
    )
    host = html.escape(_redirect_host(redirect_uri))
    safe_client = html.escape(client_name)

    provider_labels = {
        "google": ("使用 Google 账号继续", "Continue with Google"),
        "github": ("使用 GitHub 账号继续", "Continue with GitHub"),
        "wechat": ("使用微信扫码登录", "Continue with WeChat"),
    }
    oauth_buttons = []
    for provider in providers:
        labels = provider_labels.get(provider["id"])
        label = labels[0 if is_zh else 1] if labels else provider["label"]
        href = html.escape(provider["href"])
        oauth_buttons.append(f'<a class="btn" href="{href}">{html.escape(label)}</a>')

    oauth_html = f'<div class="oauth-stack">{"".join(oauth_buttons)}</div>' if oauth_buttons else ""

    form_html = ""
    if password_enabled:
        u_lbl = "用户名" if is_zh else "Username"
        p_lbl = "密码" if is_zh else "Password"
        btn_lbl = "登录并继续授权" if is_zh else "Sign in & Continue"
        div_html = f'<div class="divider">{"或使用账号密码" if is_zh else "or sign in with password"}</div>' if oauth_buttons else ""
        form_html = f"""
        {div_html}
        <form id="mcp-login-form" data-mode="password">
          <div class="field">
            <label for="login-user">{u_lbl}</label>
            <input id="login-user" name="username" type="text" autocomplete="username" required />
          </div>
          <div class="field">
            <label for="login-pass">{p_lbl}</label>
            <input id="login-pass" name="password" type="password" autocomplete="current-password" required />
          </div>
          <button class="btn btn-primary" type="submit" style="width:100%">{btn_lbl}</button>
        </form>
        """
    elif owner_login_enabled:
        p_lbl = "访问密码" if is_zh else "Password"
        btn_lbl = "登录并继续授权" if is_zh else "Sign in & Continue"
        div_html = f'<div class="divider">{"或输入站点密码" if is_zh else "or enter site password"}</div>' if oauth_buttons else ""
        form_html = f"""
        {div_html}
        <form id="mcp-login-form" data-mode="owner">
          <div class="field">
            <label for="login-pass">{p_lbl}</label>
            <input id="login-pass" name="password" type="password" autocomplete="current-password" required />
          </div>
          <button class="btn btn-primary" type="submit" style="width:100%">{btn_lbl}</button>
        </form>
        """

    fallback_hint = (
        '还没有账号或想用手机号登录？<a href="/" target="_blank" rel="noopener">打开 DailyFit 首页登录</a> 后刷新此页'
        if is_zh
        else 'Need to register or use another sign-in method? <a href="/" target="_blank" rel="noopener">Open DailyFit</a> and refresh this page.'
    )

    fail_msg = "登录失败，请检查账号或密码" if is_zh else "Sign-in failed. Please check your credentials."

    return f"""<!doctype html>
<html lang="{html.escape(locale)}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} · DailyFit</title>
  <style>{_BASE_STYLE}</style>
</head>
<body>
  <main class="card">
    <div class="brand-row">
      <div class="brand"><span class="brand-dot"></span>DailyFit</div>
      <span class="pill" title="{host}">{safe_client}</span>
    </div>
    <h1>{html.escape(title)}</h1>
    <p class="lead">{html.escape(lead)}</p>
    <div id="login-err" class="err" role="alert"></div>
    {oauth_html}
    {form_html}
    <p class="footer-link">{fallback_hint}</p>
  </main>
  <script>
  (function() {{
    const form = document.getElementById("mcp-login-form");
    const errEl = document.getElementById("login-err");
    if (!form) return;
    form.addEventListener("submit", async (e) => {{
      e.preventDefault();
      errEl.textContent = "";
      errEl.classList.remove("show");
      const mode = form.dataset.mode;
      const url = mode === "password" ? "/api/auth/password/login" : "/api/auth/login";
      const body = mode === "password"
        ? {{ username: form.username.value.trim(), password: form.password.value }}
        : {{ password: form.password.value }};
      const btn = form.querySelector("button[type=submit]");
      if (btn) btn.disabled = true;
      try {{
        const resp = await fetch(url, {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          credentials: "same-origin",
          body: JSON.stringify(body),
        }});
        const data = await resp.json().catch(() => ({{}}));
        if (!resp.ok) throw new Error(data.error || "{fail_msg}");
        window.location.reload();
      }} catch (err) {{
        errEl.textContent = err.message || "{fail_msg}";
        errEl.classList.add("show");
        if (btn) btn.disabled = false;
      }}
    }});
  }})();
  </script>
</body>
</html>"""


def render_consent_page(
    *,
    locale: str,
    client_name: str,
    redirect_uri: str,
    account_label: str,
    requested_scope: str,
    csrf_token: str,
    hidden_fields: dict[str, str],
) -> str:
    is_zh = locale == "zh"
    safe_client = html.escape(client_name)
    host = html.escape(_redirect_host(redirect_uri))
    safe_account = html.escape(account_label)
    default_write = SCOPE_WRITE in requested_scope.split()

    title = f"授权 {client_name} 接入 DailyFit" if is_zh else f"Authorize {client_name} for DailyFit"
    lead = (
        f"「{client_name}」请求通过标准 MCP 协议访问你的训练计划与进度。确认权限范围后点击允许即可完成接入。"
        if is_zh
        else f"{client_name} is requesting access to your DailyFit workouts via MCP. Choose a permission level to continue."
    )
    signed_in_lbl = "当前登录账号：" if is_zh else "Signed in as: "
    switch_lbl = "切换账号" if is_zh else "Switch account"
    rw_title = "读写权限（推荐）" if is_zh else "Read & Write (Recommended)"
    rw_desc = (
        "查看今日排课、片库、训练复盘与体测；并允许 AI 帮你打卡、设休息日、调换排课、导入入门片单或记录体重。"
        if is_zh
        else "Read your schedule, library, stats, and body metrics; also check in workouts, set rest days, adjust plans, import starters, and log metrics."
    )
    ro_title = "仅只读权限" if is_zh else "Read-only"
    ro_desc = (
        "仅允许查看训练计划、片库、进度统计和体测数据，不会修改任何排课或记录。"
        if is_zh
        else "View your schedule, library, stats, and metrics without making any changes."
    )
    safety_note = (
        "安全提示：AI 助手无法查看你的登录密码、绑定方式或其他集成密钥。你可以随时在 DailyFit「账号设置 → AI 助手接入」中一键撤销授权。"
        if is_zh
        else "Security note: Your password, linked accounts, and API keys are never shared. You can revoke access anytime in DailyFit Account Settings."
    )
    allow_lbl = "允许授权" if is_zh else "Allow Access"
    deny_lbl = "拒绝" if is_zh else "Deny"

    inputs_html = "\n".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}" />'
        for k, v in hidden_fields.items()
    )
    inputs_html += f'\n<input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}" />'

    return f"""<!doctype html>
<html lang="{html.escape(locale)}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} · DailyFit</title>
  <style>{_BASE_STYLE}</style>
</head>
<body>
  <main class="card">
    <div class="brand-row">
      <div class="brand"><span class="brand-dot"></span>DailyFit</div>
      <span class="pill" title="{host}">{host}</span>
    </div>
    <h1>{html.escape(title)}</h1>
    <p class="lead">{html.escape(lead)}</p>
    <div class="account-bar">
      <span>{signed_in_lbl}<strong>{safe_account}</strong></span>
      <button type="button" class="link-btn" id="switch-account-btn">{switch_lbl}</button>
    </div>
    <form method="post" action="/oauth/authorize">
      {inputs_html}
      <div class="scope-group">
        <label class="scope-opt">
          <input type="radio" name="approved_scope" value="{SCOPE_READ} {SCOPE_WRITE}" {"checked" if default_write else ""} />
          <span>
            <span class="scope-title">{rw_title}</span>
            <span class="scope-desc">{rw_desc}</span>
          </span>
        </label>
        <label class="scope-opt">
          <input type="radio" name="approved_scope" value="{SCOPE_READ}" {"" if default_write else "checked"} />
          <span>
            <span class="scope-title">{ro_title}</span>
            <span class="scope-desc">{ro_desc}</span>
          </span>
        </label>
      </div>
      <div class="note">{safety_note}</div>
      <div class="actions">
        <button class="btn" type="submit" name="decision" value="deny">{deny_lbl}</button>
        <button class="btn btn-primary" type="submit" name="decision" value="approve">{allow_lbl}</button>
      </div>
    </form>
  </main>
  <script>
  (function() {{
    const btn = document.getElementById("switch-account-btn");
    if (!btn) return;
    btn.addEventListener("click", async () => {{
      btn.disabled = true;
      await fetch("/api/auth/logout", {{ method: "POST", credentials: "same-origin" }}).catch(() => {{}});
      window.location.reload();
    }});
  }})();
  </script>
</body>
</html>"""


def render_error_page(*, locale: str, title: str, message: str) -> str:
    is_zh = locale == "zh"
    back_lbl = "返回 DailyFit 首页" if is_zh else "Back to DailyFit"
    return f"""<!doctype html>
<html lang="{html.escape(locale)}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} · DailyFit</title>
  <style>{_BASE_STYLE}</style>
</head>
<body>
  <main class="card">
    <div class="brand-row">
      <div class="brand"><span class="brand-dot"></span>DailyFit</div>
    </div>
    <h1>{html.escape(title)}</h1>
    <p class="lead">{html.escape(message)}</p>
    <div class="actions">
      <a class="btn btn-primary" href="/">{back_lbl}</a>
    </div>
  </main>
</body>
</html>"""
