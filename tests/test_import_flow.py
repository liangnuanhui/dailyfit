"""Importing a playlist through the HTTP API, for both sources.

The library is keyed by namespaced id, so this is where a provider mix-up
would show up: two sources landing on the same key, or a queue entry that no
longer resolves to a video.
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


class Boot:
    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        # SQLite is the source of truth now: redirect both module-level paths
        # into the tempdir, or this suite would write into real data/.
        self._old_db, self._old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = tmp / "forgeboard.db"
        models.STORE_PATH = tmp / "store.json"   # mirror also into the tempdir
        models.save_store(models.empty_store())
        self.port = _free_port()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        models.DB_PATH, models.STORE_PATH = self._old_db, self._old_store
        self._tmp.cleanup()
        return False

    def post(self, path: str, body: dict):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("POST", path, body=json.dumps(body).encode(),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, json.loads(payload or b"{}")

    def store(self) -> dict:
        return models.load_store()


def _payload(provider: str, playlist_id: str, native_ids: list[str], durations: list[int]):
    from app.providers import PROVIDERS

    mod = PROVIDERS[provider]
    return {
        "action": "append_track",
        "trackId": "A",
        "enrichDurations": False,  # durations are already known; keep the test offline
        "playlist": {"id": f"{provider}:{playlist_id}", "title": "程序"},
        "videos": [
            {
                "id": f"{provider}:{n}",
                "title": f"课 {i + 1}",
                "url": mod.watch_url(n),
                "durationSec": d,
                "keywords": [],
                "dayLabel": None,
                "sourceName": "UP",
            }
            for i, (n, d) in enumerate(zip(native_ids, durations))
        ],
    }


def test_bilibili_playlist_imports_into_a_track():
    with Boot() as app:
        status, body = app.post(
            "/api/library/import",
            _payload("bili", "season:1783342", ["BV1MB4y1r7fu", "BV1xK4y1R7fZ"], [183, 149]),
        )
        assert status == 200, body
        assert body["importStats"] == {"count": 2, "withDuration": 2}

        store = app.store()
        assert sorted(store["library"]["videos"]) == ["bili:BV1MB4y1r7fu", "bili:BV1xK4y1R7fZ"]
        v = store["library"]["videos"]["bili:BV1MB4y1r7fu"]
        assert v["provider"] == "bili"
        assert v["nativeId"] == "BV1MB4y1r7fu"
        assert v["url"] == "https://www.bilibili.com/video/BV1MB4y1r7fu"
        assert store["tracks"]["A"]["queue"] == ["bili:BV1MB4y1r7fu", "bili:BV1xK4y1R7fZ"]
        assert list(store["library"]["playlists"]) == ["bili:season:1783342"]


def test_both_sources_coexist_in_one_track():
    """The point of namespacing: a mixed queue, and no key can collide."""
    with Boot() as app:
        app.post("/api/library/import", _payload("bili", "season:1", ["BV1MB4y1r7fu"], [183]))
        app.post("/api/library/import", _payload("yt", "PLxxx", ["dQw4w9WgXcQ"], [212]))

        store = app.store()
        assert store["tracks"]["A"]["queue"] == ["bili:BV1MB4y1r7fu", "yt:dQw4w9WgXcQ"]
        assert sorted(store["library"]["videos"]) == ["bili:BV1MB4y1r7fu", "yt:dQw4w9WgXcQ"]
        assert sorted(store["library"]["playlists"]) == ["bili:season:1", "yt:PLxxx"]


def test_schedule_renders_a_mixed_queue():
    """A bilibili course must render with its real title, not a bare id."""
    from app.schedule import build_schedule

    with Boot() as app:
        app.post("/api/library/import", _payload("bili", "season:1", ["BV1MB4y1r7fu"], [183]))
        app.post("/api/library/import", _payload("yt", "PLxxx", ["dQw4w9WgXcQ"], [212]))

        store = app.store()
        store["settings"]["trackOrder"] = ["A"]
        titles = []
        for row in build_schedule(store):
            for m in row.get("mains") or ([row["main"]] if row.get("main") else []):
                video = m.get("video") or {}
                if video.get("id"):
                    titles.append((video["id"], video["title"], video["url"]))
        assert titles[:2] == [
            ("bili:BV1MB4y1r7fu", "课 1", "https://www.bilibili.com/video/BV1MB4y1r7fu"),
            ("yt:dQw4w9WgXcQ", "课 1", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ], titles[:2]
