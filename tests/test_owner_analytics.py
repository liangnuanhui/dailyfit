import json
import tempfile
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
            server.request("POST", "/api/auth/logout", {}, headers=headers)
            assert server.request("GET", endpoint, headers=headers)[0] == 401
