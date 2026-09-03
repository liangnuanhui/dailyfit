"""HTTP-level guards: path traversal, date validation, concurrent writes.

Unlike the other suites these boot a real ThreadingHTTPServer, because every bug
here lives in the request shell rather than in the schedule logic.
"""

from __future__ import annotations

import json
import socket
import tempfile
import threading
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from app import models, server


def _free_port() -> int:
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _seed_store(path: Path) -> None:
    store = models.empty_store()
    store["library"]["videos"]["yt:a1"] = {
        "id": "yt:a1",
        "title": "A1",
        "url": "https://youtu.be/a1",
        "durationSec": 600,
        "keywords": [],
        "dayLabel": 1,
        "sourceName": "A",
    }
    store["tracks"]["A"]["queue"] = ["yt:a1"]
    models.save_store(store, path)


class Boot:
    """Run the real handler against a throwaway store on an ephemeral port."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store_path = Path(self._tmp.name) / "store.json"
        self.db_path = Path(self._tmp.name) / "forgeboard.db"
        # 事实源是 DB：两个路径都得改道，否则这一整套会写进真实的 data/。
        self._saved_path, self._saved_db = models.STORE_PATH, models.DB_PATH
        models.STORE_PATH = self.store_path
        models.DB_PATH = self.db_path
        _seed_store(self.db_path)
        self.port = _free_port()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        models.STORE_PATH, models.DB_PATH = self._saved_path, self._saved_db
        self._tmp.cleanup()
        return False

    def request(self, method: str, path: str, body: dict | None = None):
        """Send `path` verbatim — no client-side normalization of `..` segments."""
        conn = HTTPConnection("127.0.0.1", self.port, timeout=30)
        raw = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if raw else {}
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, payload

    def store(self) -> dict:
        return json.loads(self.store_path.read_text(encoding="utf-8"))


def test_traversal_cannot_escape_static_dir():
    with Boot() as app:
        for path in (
            "/../../README.md",
            "/../../data/store.json",
            "/../../.env.example",
            "/static/../../README.md",
        ):
            status, body = app.request("GET", path)
            assert status in (403, 404), f"{path} leaked: {status} {body[:120]!r}"


def test_static_assets_still_served():
    with Boot() as app:
        status, body = app.request("GET", "/static/app.js")
        assert status == 200, status
        assert b"forgeboard" in body.lower() or len(body) > 1000

        status, _ = app.request("GET", "/")
        assert status == 200, status


def test_bad_date_rejected():
    with Boot() as app:
        for bad in ("not-a-date", "2026-13-01", "2026-02-30", "2026-08", "x/../y"):
            status, _ = app.request("PATCH", f"/api/days/{bad}", {"note": "x"})
            assert status == 400, f"{bad} accepted with {status}"
        assert app.store()["days"] == {}, app.store()["days"]


def test_compact_date_is_normalized():
    """Python accepts basic ISO (20260101); it must land under the canonical key."""
    with Boot() as app:
        status, _ = app.request("PATCH", "/api/days/20260101", {"note": "compact"})
        assert status == 200, status
        days = app.store()["days"]
        assert list(days) == ["2026-01-01"], list(days)


def test_good_date_accepted():
    with Boot() as app:
        status, _ = app.request("PATCH", "/api/days/2026-08-01", {"note": "hi"})
        assert status == 200, status
        assert app.store()["days"]["2026-08-01"]["note"] == "hi"


def test_course_count_is_clamped():
    with Boot() as app:
        status, _ = app.request("PATCH", "/api/days/2026-08-01", {"courseCount": 99999})
        assert status == 400, f"absurd courseCount accepted: {status}"

        status, _ = app.request("PATCH", "/api/days/2026-08-01", {"courseCount": 3})
        assert status == 200, status
        assert app.store()["days"]["2026-08-01"]["courseCount"] == 3


def test_complete_rejects_bad_date():
    with Boot() as app:
        status, _ = app.request("POST", "/api/days/complete", {"date": "nope"})
        assert status == 400, status


def test_concurrent_writes_do_not_lose_updates():
    """Ten dates patched at once must all survive — the read-modify-write race."""
    with Boot() as app:
        dates = [f"2026-08-{d:02d}" for d in range(1, 11)]
        errors: list[str] = []

        def patch(date_str: str) -> None:
            status, body = app.request("PATCH", f"/api/days/{date_str}", {"note": date_str})
            if status != 200:
                errors.append(f"{date_str} -> {status} {body[:80]!r}")

        threads = [threading.Thread(target=patch, args=(d,)) for d in dates]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert not errors, errors
        days = app.store()["days"]
        missing = [d for d in dates if days.get(d, {}).get("note") != d]
        assert not missing, f"lost updates: {missing}"
