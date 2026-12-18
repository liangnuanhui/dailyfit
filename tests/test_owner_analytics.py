import json
import socket
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app import analytics, auth, db, models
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
