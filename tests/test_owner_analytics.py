import json
import socket
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app import analytics, auth, db, models, oauth
from tests.boot import Boot


def test_analytics_requires_authenticated_owner():
    endpoint = "/api/owner/analytics"
    with Boot() as server:
        assert server.request("GET", endpoint, headers={"Cookie": "fb_session=fake"})[0] == 401
        assert server.request("POST", endpoint, headers={"Cookie": "fb_session=fake"})[0] == 401
    with (Boot(password="test-only") as server, tempfile.TemporaryDirectory() as folder,
          patch.object(analytics, "ARCHIVE", Path(folder))):
        assert server.request("GET", endpoint)[0] == 401
        owner = auth.owner_id()
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            other = db.create_user(conn, db.new_user_id())
        for user in (other, owner):
            token = auth.create_session(user)
            headers = {"Cookie": f"fb_session={token}"}
            status = server.request("GET", "/api/auth/status", headers=headers)[1]
            assert bool(status.get("isOwner")) == (user == owner)
            if user == other:
                assert server.request("GET", endpoint, headers=headers)[0] == 403
                assert server.request("POST", endpoint, headers=headers)[0] == 403
                continue
            today = datetime.now(analytics.ZONE).date().isoformat()
            row = dict(date=today, pages={"首页": 3}, sources={"Google": 2},
                       demo=1, bots=0, source_ip="private")
            yesterday = (datetime.now(analytics.ZONE).date() - timedelta(days=1)).isoformat()
            Path(folder, "current.json").write_text(json.dumps(dict(row, date=yesterday)))
            assert server.request("GET", endpoint, headers=headers)[1]["rows"] == []
            Path(folder, f"{yesterday}.json").write_text(json.dumps(dict(row, bots=4)))
            Path(folder, "current.json").write_text(json.dumps(dict(row, utm={"微信": 1})))
            code, metadata, body = server.raw("GET", endpoint, headers=headers)
            assert code == 200 and metadata["cache-control"] == "no-store"
            old, current = json.loads(body)["rows"]
            assert old["utm"] == {} and current["utm"] == {"微信": 1}
            assert old["crawlers"] == {"未分类": 4} and old["date"] == yesterday
            assert current["demo"] == 1 and current["date"] == today and b"private" not in body
            with patch.object(analytics, "refresh") as refresh:
                assert server.request("GET", endpoint, headers=headers)[0] == 200
                assert refresh.call_count == 0
            with patch.object(analytics, "refresh") as refresh:
                code, metadata, body = server.raw("POST", endpoint, headers=headers)
                assert code == 200 and refresh.call_count == 1
                assert json.loads(body)["rows"][-1]["date"] == today
            with patch.object(analytics, "refresh", side_effect=OSError("private")):
                code, metadata, body = server.raw("POST", endpoint, headers=headers)
                assert code == 503 and metadata["cache-control"] == "no-store"
                assert b"private" not in body
            server.request("POST", "/api/auth/logout", {}, headers=headers)
            assert server.request("GET", endpoint, headers=headers)[0] == 401


def test_registrations_without_traffic_reports():
    from tests.test_accounts import password, server

    with server() as srv, tempfile.TemporaryDirectory() as folder, patch.object(analytics, "ARCHIVE", Path(folder)):
        password(srv, "register")
        today = datetime.now(analytics.ZONE).date().isoformat()
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            uid = oauth.resolve_identity(conn, "first", None, False, provider="phone")
            db.bind_identity(conn, "google", "second", uid)
            conn.execute("DELETE FROM identities WHERE provider='phone'")
            conn.execute("UPDATE users SET created_at=?", (today,))
            old = db.create_user(conn, db.new_user_id())
            conn.execute("UPDATE users SET created_at='2020-01-01' WHERE id=?", (old,))
        data = analytics.snapshot()
        assert data["rows"] == []
        assert data["registrations"] == {
            "total": 3, "methods": {"phone": 1, "password": 1, "unknown": 1},
            "daily": {today: {"phone": 1, "password": 1}},
        }


def test_signup_method_backfill_runs_once():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "old.db"
        with closing(db.connect(path)) as conn, conn:
            conn.execute("ALTER TABLE users DROP COLUMN signup_method")
            conn.execute("PRAGMA user_version=6")
            db.create_user(conn, "external")
            db.create_user(conn, "local")
            db.link_identity(conn, "github", "first", "external", None)
            conn.execute("INSERT INTO account_names(user_id,name_key,password_hash,month) "
                         "VALUES('local','runner','test','2026-01')")
        with closing(db.connect(path)) as conn, conn:
            conn.execute("DELETE FROM identities")
        with closing(db.connect(path)) as conn:
            assert dict(conn.execute("SELECT id, signup_method FROM users WHERE id != ?", (db.owner_id(conn),))) == {
                "external": "github", "local": "password",
            }


def test_analytics_refresh_protocol():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "refresh.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            server.listen(1)

            def reply():
                conn, _ = server.accept()
                with conn:
                    conn.sendall(b"1")

            thread = threading.Thread(target=reply)
            thread.start()
            with patch.object(analytics, "ARCHIVE", Path(folder)):
                analytics.refresh()
            thread.join(timeout=2)
            assert not thread.is_alive()

            def reject():
                conn, _ = server.accept()
                conn.close()

            thread = threading.Thread(target=reject)
            thread.start()
            try:
                with patch.object(analytics, "ARCHIVE", Path(folder)):
                    analytics.refresh()
            except OSError:
                pass
            else:
                raise AssertionError("empty socket response should fail refresh")
            thread.join(timeout=2)
            assert not thread.is_alive()
