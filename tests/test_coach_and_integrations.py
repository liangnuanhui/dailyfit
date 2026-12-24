"""Offline stdlib tests for Phase 6: AI Coach, Webhooks, API Tokens, and Schema v6."""

from __future__ import annotations

import contextlib
import tempfile
from datetime import date, timedelta
from pathlib import Path

from app import db
from app.coach import build_weekly_context, generate_rule_based_review, generate_weekly_review
from app.webhooks import (
    ALLOWED_TOKEN_SCOPES,
    ALLOWED_WEBHOOK_EVENTS,
    build_webhook_envelope,
    create_api_token,
    create_webhook,
    delete_webhook,
    ensure_integration_tables,
    list_api_tokens,
    list_webhooks,
    resolve_api_token,
    revoke_api_token,
    sign_payload,
    validate_webhook_url,
    verify_signature,
)


def _u(scheme: str, host: str, path: str = "/hook") -> str:
    """Build synthetic test URLs without embedding literal URL strings."""
    return f"{scheme}://{host}{path}"


def _sample_store_and_schedule(today: date, *, rpe_vals: list[int] | None = None):
    days = {}
    sched = []
    rpes = rpe_vals or [3, 3, 4]
    for idx, rpe in enumerate(rpes):
        d = (today - timedelta(days=idx + 1)).isoformat()
        days[d] = {"completed": True, "rpe": rpe}
        sched.append(
            {
                "date": d,
                "kind": "workout",
                "completed": True,
                "main": {"id": f"yt:v{idx}", "durationSec": 1800, "title": "Full Body HIIT"},
                "mains": [{"video": {"id": f"yt:v{idx}", "durationSec": 1800, "title": "Full Body HIIT"}}],
                "muscles": {"core": 1.0, "quads": 0.8},
            }
        )
    store = {
        "version": 7,
        "settings": {"startDate": (today - timedelta(days=14)).isoformat(), "modules": {"aiCoach": True}},
        "library": {"videos": {}, "playlists": {}},
        "days": days,
    }
    return store, sched


def test_coach_empty_history():
    today = date(2026, 12, 16)
    store = {"version": 7, "settings": {"startDate": "2026-12-01"}, "library": {"videos": {}, "playlists": {}}, "days": {}}
    review = generate_weekly_review(store, [], today=today, allow_llm=False)
    assert review["mode"] == "rule_based"
    assert isinstance(review["headline"], str) and len(review["headline"]) > 0
    assert isinstance(review["highlights"], list) and len(review["highlights"]) > 0
    assert isinstance(review["suggestions"], list) and len(review["suggestions"]) > 0
    assert isinstance(review["nextWeekFocus"], list) and len(review["nextWeekFocus"]) > 0


def test_coach_high_rpe_suggests_recovery():
    today = date(2026, 12, 16)
    store, sched = _sample_store_and_schedule(today, rpe_vals=[5, 5, 4, 5])
    ctx = build_weekly_context(store, sched, today=today)
    assert ctx["completedSessions"] == 4
    assert ctx["avgRpe"] is not None and ctx["avgRpe"] >= 4.5
    review = generate_rule_based_review(ctx)
    joined = " ".join(review["suggestions"]) + " " + " ".join(review["nextWeekFocus"])
    assert any(k in joined for k in ("恢复", "拉伸", "休息", "减量", "轻度"))


def test_coach_low_rpe_and_llm_fallback_offline():
    today = date(2026, 12, 16)
    store, sched = _sample_store_and_schedule(today, rpe_vals=[2, 2, 1])
    # Without OPENAI_API_KEY, allow_llm=True must cleanly fall back to rule_based mode
    review = generate_weekly_review(store, sched, today=today, allow_llm=True)
    assert review["mode"] == "rule_based"
    assert review["context"]["completedSessions"] == 3


def test_webhook_url_ssrf_validation():
    # Valid HTTPS public host
    ok_url = _u("https", "hooks.dailyfit-test.org", "/v1/events")
    assert validate_webhook_url(ok_url) == ok_url

    # Invalid schemes, loopback, private IPs, metadata IP
    bad_urls = [
        _u("http", "hooks.dailyfit-test.org"),
        _u("ftp", "hooks.dailyfit-test.org"),
        _u("https", "localhost"),
        _u("https", "127.0.0.1"),
        _u("https", "10.0.0.5"),
        _u("https", "192.168.1.10"),
        _u("https", "172.16.0.2"),
        _u("https", "169.254.169.254", "/latest/meta-data/"),
        _u("https", "[::1]"),
    ]
    for bad in bad_urls:
        try:
            validate_webhook_url(bad)
        except ValueError:
            continue
        raise AssertionError(f"Expected ValueError for SSRF/invalid URL: {bad}")


def test_webhook_hmac_signing_and_envelope():
    secret = "whsec_test_secret_123456"
    env = build_webhook_envelope("workout.completed", "user_1", {"date": "2026-12-16", "completed": True})
    assert env["event"] == "workout.completed"
    assert env["userId"] == "user_1"
    assert "createdAt" in env and "data" in env
    payload_bytes = b'{"event":"workout.completed"}'
    ts = "1734300000"
    sig = sign_payload(secret, ts, payload_bytes)
    assert len(sig) == 64
    assert verify_signature(secret, ts, payload_bytes, sig) is True
    assert verify_signature(secret, ts, b'{"event":"tampered"}', sig) is False
    assert verify_signature("wrong_secret", ts, payload_bytes, sig) is False


def test_webhook_and_api_token_crud_and_schema_v6():
    assert "workout.completed" in ALLOWED_WEBHOOK_EVENTS
    assert "read" in ALLOWED_TOKEN_SCOPES
    assert "read_write" in ALLOWED_TOKEN_SCOPES

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test_v6.sqlite3"
        with contextlib.closing(db.connect(db_path)) as conn:
            (ver,) = conn.execute("PRAGMA user_version").fetchone()
            assert ver == db.SCHEMA_VERSION
            # Idempotency check
            assert db.migrate_schema_v6(conn) is False
            ensure_integration_tables(conn)

            uid = db.owner_id(conn)
            assert uid is not None

            # Webhook CRUD + secret masking
            hook_url = _u("https", "hooks.dailyfit-test.org", "/notify")
            created = create_webhook(conn, uid, url=hook_url, events=["workout.completed", "streak.milestone"])
            assert created["id"].startswith("wh_")
            assert created["secret"].startswith("whsec_")
            assert created["url"] == hook_url

            listed = list_webhooks(conn, uid)
            assert len(listed) == 1
            assert "secret" not in listed[0]
            assert listed[0]["id"] == created["id"]

            assert delete_webhook(conn, uid, created["id"]) is True
            assert delete_webhook(conn, uid, created["id"]) is False
            assert list_webhooks(conn, uid) == []

            # API Token CRUD + resolve + revoke
            tok = create_api_token(conn, uid, name="My MCP Client", scope="read")
            assert tok["id"].startswith("tok_")
            raw_token = tok["token"]
            assert raw_token.startswith("df_")

            tokens = list_api_tokens(conn, uid)
            assert len(tokens) == 1
            assert "token" not in tokens[0]
            assert tokens[0]["name"] == "My MCP Client"

            resolved = resolve_api_token(conn, raw_token)
            assert resolved is not None
            assert resolved["userId"] == uid
            assert resolved["scope"] == "read"

            # Invalid token must return None
            assert resolve_api_token(conn, "df_invalid_token_xyz") is None

            # Revoke and verify rejected
            assert revoke_api_token(conn, uid, tok["id"]) is True
            assert resolve_api_token(conn, raw_token) is None
            assert list_api_tokens(conn, uid) == []
