"""End-to-end tests for Agent skill doc and read/write bearer token permissions."""

from __future__ import annotations

import os
from contextlib import contextmanager

from tests.boot import Boot


def _login(srv: Boot) -> dict[str, str]:
    status, headers, raw = srv.raw("POST", "/api/auth/login", {"password": "hunter2"})
    assert status == 200, raw.decode()
    cookie = {k.lower(): v for k, v in headers.items()}["set-cookie"].split(";", 1)[0]
    return {"Cookie": cookie}


def _create_token(srv: Boot, cookie: dict[str, str], scope: str) -> dict:
    status, body = srv.request(
        "POST",
        "/api/integrations/tokens",
        {"name": f"test-{scope}", "scope": scope},
        headers=cookie,
    )
    assert status == 200, (status, body)
    return body["token"]


def test_agent_skill_doc_is_public_and_covers_real_routes():
    with Boot(password="hunter2") as srv:
        status, headers, raw = srv.raw("GET", "/api/agent/skill.md")
        assert status == 200
        text = raw.decode("utf-8")
        assert "/api/agent/today" in text
        assert "/api/library/starters" in text
        assert "/api/settings" in text
        assert "/api/days/swap" in text
        assert "/api/integrations/" not in text
        assert "Authorization: Bearer" in text


@contextmanager
def _public_url(value: str | None):
    key = "FORGEBOARD_PUBLIC_URL"
    old = os.environ.get(key)
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old


def test_agent_skill_doc_prefers_configured_https_public_url():
    with _public_url("https://dailyfit.cc/"), Boot(password="hunter2") as srv:
        status, _, raw = srv.raw("GET", "/api/agent/skill.md")
        assert status == 200
        text = raw.decode("utf-8")
        assert "服务地址：`https://dailyfit.cc`" in text
        assert "http://dailyfit.cc" not in text


def test_agent_skill_doc_falls_back_to_request_origin_when_unconfigured():
    with _public_url(None), Boot(password="hunter2") as srv:
        status, _, raw = srv.raw("GET", "/api/agent/skill.md")
        assert status == 200
        text = raw.decode("utf-8")
        assert f"服务地址：`http://127.0.0.1:{srv.port}`" in text


def test_read_token_cannot_write_and_read_write_token_can_manage_plan():
    with Boot(password="hunter2") as srv:
        cookie = _login(srv)
        read_token = _create_token(srv, cookie, "read")
        rw_token = _create_token(srv, cookie, "read_write")

        bad = {"Authorization": "Bearer df_invalid_token"}
        assert srv.request("GET", "/api/agent/today", headers=bad)[0] == 401

        read_headers = {"Authorization": f"Bearer {read_token['token']}"}
        assert srv.request("GET", "/api/agent/today", headers=read_headers)[0] == 200
        assert srv.request("GET", "/api/state", headers=read_headers)[0] == 200
        duplicate_prefix = {"Authorization": f"Bearer bEaReR {read_token['token']}"}
        assert srv.request("GET", "/api/agent/today", headers=duplicate_prefix)[0] == 200
        assert srv.request("GET", "/api/state", headers=duplicate_prefix)[0] == 200

        status, body = srv.request(
            "PATCH", "/api/settings", {"scheduleMode": "sequential"}, headers=read_headers
        )
        assert status == 403, (status, body)
        assert srv.request(
            "PATCH", "/api/settings", {"scheduleMode": "sequential"}, headers=duplicate_prefix
        )[0] == 403
        invalid = {"Authorization": "Bearer Bearer df_invalid_token"}
        assert srv.request("GET", "/api/agent/today", headers=invalid)[0] == 401
        assert srv.request("GET", "/api/state", headers=invalid)[0] == 401

        rw_headers = {"Authorization": f"Bearer {rw_token['token']}"}
        status, body = srv.request(
            "PATCH", "/api/settings", {"scheduleMode": "sequential"}, headers=rw_headers
        )
        assert status == 200, (status, body)
        assert srv.store()["settings"]["scheduleMode"] == "sequential"

        status, body = srv.request(
            "POST",
            "/api/library/starters/starter:home-beginner-7d/import",
            {},
            headers=rw_headers,
        )
        assert status == 200, (status, body)
        assert "starter:home-beginner-7d" in srv.store()["library"]["playlists"]

        # Agent tokens cannot use the account integration management routes.
        assert srv.request("GET", "/api/integrations/tokens", headers=rw_headers)[0] == 401


def test_rotating_token_revokes_old_token_for_same_user():
    with Boot(password="hunter2") as srv:
        cookie = _login(srv)
        first = _create_token(srv, cookie, "read_write")
        second = _create_token(srv, cookie, "read_write")
        assert first["token"] != second["token"]

        first_headers = {"Authorization": f"Bearer {first['token']}"}
        second_headers = {"Authorization": f"Bearer {second['token']}"}
        assert srv.request("GET", "/api/agent/today", headers=first_headers)[0] == 200

        status, _ = srv.request(
            "DELETE",
            f"/api/integrations/tokens/{first['id']}",
            headers=cookie,
        )
        assert status == 200
        assert srv.request("GET", "/api/agent/today", headers=first_headers)[0] == 401
        assert srv.request("GET", "/api/agent/today", headers=second_headers)[0] == 200
