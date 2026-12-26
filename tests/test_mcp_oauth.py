"""Tests for unified MCP Streamable HTTP & OAuth 2.1 + PKCE + DCR implementation.

Includes pure-stdlib unit tests (runnable without FastAPI/uvicorn) as well as
end-to-end HTTP tests when executed via `.venv/bin/python -m tests.run`.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import secrets
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlunsplit

from app import db, mcp_oauth, mcp_server, models, webhooks

TEST_BASE = urlunsplit(("http", "localhost:8000", "", "", ""))
TEST_REDIRECT = urlunsplit(("http", "localhost:4321", "/callback", "", ""))


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _seed_temp_db(tmp_dir: Path) -> Path:
    db_path = tmp_dir / "forgeboard.db"
    models.DB_PATH = db_path
    models.STORE_PATH = tmp_dir / "store.json"
    with contextlib.closing(db.connect(db_path)) as conn:
        db.ensure_owner(conn)
    uid = models.owner_user_id()
    store = models.empty_store()
    store["library"]["videos"]["yt:v1"] = {
        "id": "yt:v1",
        "title": "Day 1 Upper Body",
        "url": f"{TEST_BASE}/v1",
        "durationSec": 900,
    }
    store["library"]["playlists"]["yt:PL1"] = {
        "id": "yt:PL1",
        "title": "Starter Strength",
        "following": True,
        "videoIds": ["yt:v1"],
    }
    store["settings"]["playlistOrder"] = ["yt:PL1"]
    store["settings"]["startDate"] = date.today().isoformat()
    models.save_store(store, uid)
    return db_path


def test_discovery_metadata_and_redirect_validation():
    prm = mcp_oauth.protected_resource_metadata(f"{TEST_BASE}/")
    assert prm["resource"] == f"{TEST_BASE}/mcp"
    assert prm["authorization_servers"] == [TEST_BASE]

    asm = mcp_oauth.authorization_server_metadata(TEST_BASE)
    assert asm["authorization_endpoint"] == f"{TEST_BASE}/oauth/authorize"
    assert asm["token_endpoint"] == f"{TEST_BASE}/oauth/token"
    assert asm["registration_endpoint"] == f"{TEST_BASE}/oauth/register"
    assert asm["code_challenge_methods_supported"] == ["S256"]

    for prefix in mcp_oauth.DEFAULT_REDIRECT_PREFIXES:
        sample = prefix if prefix.endswith("/") else f"{prefix}/cb"
        if prefix.endswith(("127.0.0.1", "localhost")):
            sample = f"{prefix}:4321/callback"
        assert mcp_oauth.is_redirect_uri_allowed(sample), sample

    blocked_uri = urlunsplit(("https", "untrusted.local", "/callback", "", ""))
    assert not mcp_oauth.is_redirect_uri_allowed(blocked_uri)
    assert not mcp_oauth.is_redirect_uri_allowed("not-a-valid-uri")

    assert mcp_oauth.is_safe_post_login_next("/oauth/authorize?client_id=abc&state=1")
    assert not mcp_oauth.is_safe_post_login_next("//untrusted.local/oauth/authorize")
    assert not mcp_oauth.is_safe_post_login_next(blocked_uri)
    assert not mcp_oauth.is_safe_post_login_next("/api/state")


def test_oauth_dcr_pkce_refresh_and_revoke_flow():
    with tempfile.TemporaryDirectory() as td:
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        try:
            db_path = _seed_temp_db(Path(td))
            uid = models.owner_user_id()
            verifier, challenge = _pkce_pair()

            with contextlib.closing(db.connect(db_path)) as conn:
                client = mcp_oauth.register_client(
                    conn,
                    {
                        "client_name": "Gemini Cloud MCP",
                        "redirect_uris": [TEST_REDIRECT],
                        "token_endpoint_auth_method": "none",
                    },
                )
                assert client["client_id"].startswith("df_mc_")

                _, scope = mcp_oauth.validate_authorize_params(
                    conn,
                    client_id=client["client_id"],
                    redirect_uri=TEST_REDIRECT,
                    response_type="code",
                    code_challenge=challenge,
                    code_challenge_method="S256",
                    scope="",
                )
                assert scope == "dailyfit:read dailyfit:write"

                code = mcp_oauth.create_authorization_code(
                    conn,
                    client_id=client["client_id"],
                    user_id=uid,
                    redirect_uri=TEST_REDIRECT,
                    scope=scope,
                    code_challenge=challenge,
                )

                # Wrong verifier must fail
                try:
                    mcp_oauth.exchange_authorization_code(
                        conn,
                        code=code,
                        redirect_uri=TEST_REDIRECT,
                        client_id=client["client_id"],
                        code_verifier="wrong_verifier_" + ("x" * 40),
                    )
                    raise AssertionError("Expected PKCE failure")
                except mcp_oauth.OAuthProtocolError as exc:
                    assert exc.error == "invalid_grant"

                # Correct verifier succeeds
                tok = mcp_oauth.exchange_authorization_code(
                    conn,
                    code=code,
                    redirect_uri=TEST_REDIRECT,
                    client_id=client["client_id"],
                    code_verifier=verifier,
                )
                assert tok["access_token"].startswith("df_oa_")
                assert tok["refresh_token"].startswith("df_or_")

                # Reusing authorization code must fail
                try:
                    mcp_oauth.exchange_authorization_code(
                        conn,
                        code=code,
                        redirect_uri=TEST_REDIRECT,
                        client_id=client["client_id"],
                        code_verifier=verifier,
                    )
                    raise AssertionError("Expected single-use code rejection")
                except mcp_oauth.OAuthProtocolError as exc:
                    assert exc.error == "invalid_grant"

                # Resolve access token
                ctx = mcp_oauth.resolve_access_token(conn, tok["access_token"])
                assert ctx is not None and ctx["userId"] == uid and ctx["canWrite"] is True

                # Refresh token rotates cleanly
                tok2 = mcp_oauth.exchange_refresh_token(
                    conn,
                    refresh_token=tok["refresh_token"],
                    client_id=client["client_id"],
                )
                assert tok2["access_token"] != tok["access_token"]
                assert tok2["refresh_token"] != tok["refresh_token"]

                # Old refresh token can no longer be reused
                try:
                    mcp_oauth.exchange_refresh_token(
                        conn,
                        refresh_token=tok["refresh_token"],
                        client_id=client["client_id"],
                    )
                    raise AssertionError("Expected rotated refresh token rejection")
                except mcp_oauth.OAuthProtocolError as exc:
                    assert exc.error == "invalid_grant"

                # Grant listing & revocation immediately invalidates access token
                grants = mcp_oauth.list_user_grants(conn, uid)
                assert len(grants) == 1 and grants[0]["clientName"] == "Gemini Cloud MCP"
                assert mcp_oauth.revoke_user_grant(conn, uid, grants[0]["id"]) is True
                assert mcp_oauth.list_user_grants(conn, uid) == []
                assert mcp_oauth.resolve_access_token(conn, tok2["access_token"]) is None
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


def test_mcp_schedule_preserves_merged_and_legacy_main_videos():
    first = {"id": "yt:one", "title": "Strength"}
    second = {"id": "bili:two", "title": "Mobility"}
    row = {"main": first, "playlistId": "p1", "playlistName": "First"}
    legacy = mcp_server._compact_schedule_row(row)["courses"]
    assert len(legacy) == 1 and legacy[0]["playlistTitle"] == "First"
    row["mains"] = [
        {"video": first, "playlistId": "p1", "playlistName": "First"},
        {"video": second, "playlistId": "p2", "playlistName": "Second"},
    ]
    merged = mcp_server._compact_schedule_row(row)["courses"]
    assert [(c["videoId"], c["playlistId"]) for c in merged] == [("yt:one", "p1"), ("bili:two", "p2")]
    rest = {"kind": "rest", "mains": [], "extras": [first]}
    assert mcp_server._compact_schedule_row(rest)["courses"] == []


def test_mcp_jsonrpc_tools_and_scope_enforcement():
    with tempfile.TemporaryDirectory() as td:
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        try:
            _seed_temp_db(Path(td))
            uid = models.owner_user_id()
            rw_ctx = {
                "userId": uid,
                "scopes": [mcp_oauth.SCOPE_READ, mcp_oauth.SCOPE_WRITE],
                "canWrite": True,
            }
            ro_ctx = {
                "userId": uid,
                "scopes": [mcp_oauth.SCOPE_READ],
                "canWrite": False,
            }

            # initialize
            init_res = mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                rw_ctx,
            )
            assert init_res is not None
            assert init_res["result"]["protocolVersion"] == "2025-06-18"
            assert init_res["result"]["serverInfo"]["name"] == "DailyFit"

            # notification returns None
            assert mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                rw_ctx,
            ) is None

            # tools/list respects read-only vs read-write
            rw_tools = mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, rw_ctx
            )["result"]["tools"]
            ro_tools = mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, ro_ctx
            )["result"]["tools"]
            assert len(rw_tools) > len(ro_tools) >= 7
            assert all(t["annotations"]["readOnlyHint"] for t in ro_tools)

            # read tool works for both
            today_res = mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_today_workout", "arguments": {}}},
                ro_ctx,
            )["result"]
            assert today_res["isError"] is False
            payload = json.loads(today_res["content"][0]["text"])
            assert payload["today"] == date.today().isoformat()
            courses = payload["todayRow"]["courses"]
            assert courses == [{
                "videoId": "yt:v1",
                "title": "Day 1 Upper Body",
                "url": f"{TEST_BASE}/v1",
                "playlistId": "yt:PL1",
                "playlistTitle": "Starter Strength",
                "durationSec": 900,
            }]
            schedule = mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                 "params": {"name": "get_schedule", "arguments": {"days": 1}}},
                ro_ctx,
            )["result"]
            assert json.loads(schedule["content"][0]["text"])["days"][0]["courses"] == courses

            # write tool blocked for read-only token
            blocked = mcp_server.handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "complete_workout", "arguments": {}}},
                ro_ctx,
            )["result"]
            assert blocked["isError"] is True

            # write tool succeeds for read-write token
            future_day = (date.today() + timedelta(days=5)).isoformat()
            ok_write = mcp_server.handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "update_day_plan",
                        "arguments": {"date": future_day, "status": "rest", "restReason": "MCP 测试"},
                    },
                },
                rw_ctx,
            )["result"]
            assert ok_write["isError"] is False
            store = models.load_store(uid)
            assert store["days"][future_day]["plan"]["kind"] == "rest"

            # body metric logging & retrieval
            bm_write = mcp_server.handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "log_body_metric", "arguments": {"weightKg": 68.5, "bodyFat": 18.2}},
                },
                rw_ctx,
            )["result"]
            assert bm_write["isError"] is False
            assert bm_write["structuredContent"]["summary"]["latestWeightKg"] == 68.5
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


def test_gemini_connected_apps_registers_all_six_redirects_together():
    from tests.boot import Boot

    callbacks = [
        f"https://oauth-redirect{suffix}.googleusercontent.com/{route}/user_bound_custom-mcp-example"
        for suffix in ("", "-sandbox", "-test")
        for route in ("r", "a")
    ]
    with Boot() as srv:
        status, client = srv.post("/oauth/register", {"redirect_uris": callbacks})
        assert status == 201, client
        assert client["redirect_uris"] == callbacks
        _, challenge = _pkce_pair()
        for callback in callbacks:
            query = (
                f"client_id={client['client_id']}&redirect_uri={callback}"
                f"&response_type=code&code_challenge={challenge}&code_challenge_method=S256"
            )
            assert srv.raw("GET", f"/oauth/authorize?{query}")[0] == 200

        for invalid in (
            callbacks[2].replace("https:", "http:"),
            callbacks[3].replace(".com/", ".com.example.org/"),
            callbacks[4].replace("/r/", "/other/"),
            callbacks[5] + "#fragment",
        ):
            status, error = srv.post("/oauth/register", {"redirect_uris": [callbacks[0], invalid]})
            assert status == 400 and error["error"] == "invalid_redirect_uri"


def test_http_mcp_oauth_end_to_end():
    """Full FastAPI + uvicorn end-to-end test (skips cleanly if fastapi isn't installed)."""
    try:
        from tests.boot import Boot
    except ImportError:
        return

    with patch.dict("os.environ", {"FORGEBOARD_PUBLIC_URL": TEST_BASE}), Boot() as srv:
        # 1. Discovery
        status, prm = srv.request("GET", "/.well-known/oauth-protected-resource")
        assert status == 200 and prm["resource"] == f"{TEST_BASE}/mcp"

        status, asm = srv.request("GET", "/.well-known/oauth-authorization-server")
        assert status == 200 and asm["registration_endpoint"] == f"{TEST_BASE}/oauth/register"

        # 2. Unauthenticated /mcp returns 401 with RFC 9728 WWW-Authenticate header
        status, headers, _ = srv.raw("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert status == 401
        www_auth = {k.lower(): v for k, v in headers.items()}.get("www-authenticate", "")
        assert "resource_metadata=" in www_auth

        # Muse registers its hosted callback before the user can sign in.
        for host in ("agent.meta.ai", "muse.ai"):
            callback = urlunsplit(("https", host, "/api/hatch/oauth/callback", "", ""))
            status, client = srv.request("POST", "/oauth/register", {
                "client_name": "Muse",
                "redirect_uris": [callback],
                "scope": "dailyfit:read dailyfit:write",
            })
            assert status == 201 and client["redirect_uris"] == [callback]
            assert not mcp_oauth.is_redirect_uri_allowed(callback + "/other")
            assert not mcp_oauth.is_redirect_uri_allowed(callback + "?next=other")

        # 3. Dynamic Client Registration
        status, reg = srv.request(
            "POST",
            "/oauth/register",
            {"client_name": "Gemini", "redirect_uris": [TEST_REDIRECT]},
        )
        assert status == 201 and reg["client_id"].startswith("df_mc_")

        # 4. GET /oauth/authorize (owner auto-authenticated in Boot without password)
        verifier, challenge = _pkce_pair()
        qs = (
            f"client_id={reg['client_id']}&redirect_uri={TEST_REDIRECT}"
            f"&response_type=code&code_challenge={challenge}&code_challenge_method=S256&state=xyz"
        )
        status, headers, raw = srv.raw("GET", f"/oauth/authorize?{qs}")
        assert status == 200
        html_text = raw.decode("utf-8")
        assert "Gemini" in html_text and 'name="csrf_token"' in html_text

        # 5. Grants API
        status, grants_resp = srv.request("GET", "/api/integrations/mcp/grants")
        assert status == 200 and grants_resp["mcpUrl"] == f"{TEST_BASE}/mcp"

        # Both connection types remain usable after renaming and can be revoked independently.
        user_id = models.owner_user_id()
        with contextlib.closing(db.connect(models.DB_PATH)) as conn:
            code = mcp_oauth.create_authorization_code(
                conn,
                client_id=reg["client_id"],
                user_id=user_id,
                redirect_uri=TEST_REDIRECT,
                scope=mcp_oauth.SCOPE_READ,
                code_challenge=challenge,
            )
            legacy = webhooks.create_api_token(conn, user_id, name="AI Assistant", scope="read_write")
            assert not webhooks.rename_api_token(conn, "other-user", legacy["id"], "Other name")

        status, tokens = srv.post("/oauth/token", {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": reg["client_id"],
            "redirect_uri": TEST_REDIRECT,
            "code_verifier": verifier,
        })
        assert status == 200
        grant = srv.request("GET", "/api/integrations/mcp/grants")[1]["grants"][0]
        with contextlib.closing(db.connect(models.DB_PATH)) as conn:
            assert not mcp_oauth.rename_user_grant(conn, "other-user", grant["id"], "Other name")

        connections = [
            (f"/api/integrations/tokens/{legacy['id']}", legacy["token"], "tokens", "name", "read_write"),
            (
                f"/api/integrations/mcp/grants/{grant['id']}",
                tokens["access_token"],
                "grants",
                "clientName",
                mcp_oauth.SCOPE_READ,
            ),
        ]
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for path, credential, key, label, scope in connections:
            headers = {"Authorization": f"Bearer {credential}"}
            assert srv.request("PATCH", path, {"name": "   "})[0] == 400
            assert srv.request("PATCH", path, {"name": "x" * 65})[0] == 400
            status, renamed = srv.request("PATCH", path, {"name": "  My assistant  "})
            assert status == 200
            row = renamed[key][0]
            assert row[label] == "My assistant" and row["scope"] == scope
            assert "token" not in row and "access_token" not in row
            assert srv.request("POST", "/mcp", ping, headers=headers)[0] == 200
            assert srv.request("DELETE", path)[0] == 200
            assert srv.request("PATCH", path, {"name": "Revoked"})[0] == 404
            assert srv.request("POST", "/mcp", ping, headers=headers)[0] == 401
