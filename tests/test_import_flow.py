"""Importing a playlist through the HTTP API, for both sources.

The library is keyed by namespaced id, so this is where a provider mix-up
would show up: two sources landing on the same key, or a queue entry that no
longer resolves to a video.

P2b-1 第二段（下）：本地那份 `Boot`（`ThreadingHTTPServer(..., server.Handler)`）
换成 `tests/boot.py` 里共用的 uvicorn 版（spec §13.1）。断言一条没动。
"""

from __future__ import annotations

from tests.boot import Boot, seed_empty, track_queue_of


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
    with Boot(seed=seed_empty) as app:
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
        assert track_queue_of(store, "A") == ["bili:BV1MB4y1r7fu", "bili:BV1xK4y1R7fZ"]
        assert list(store["library"]["playlists"]) == ["bili:season:1783342"]


def test_both_sources_coexist_in_one_track():
    """The point of namespacing: a mixed queue, and no key can collide."""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import", _payload("bili", "season:1", ["BV1MB4y1r7fu"], [183]))
        app.post("/api/library/import", _payload("yt", "PLxxx", ["dQw4w9WgXcQ"], [212]))

        store = app.store()
        assert track_queue_of(store, "A") == ["bili:BV1MB4y1r7fu", "yt:dQw4w9WgXcQ"]
        assert sorted(store["library"]["videos"]) == ["bili:BV1MB4y1r7fu", "yt:dQw4w9WgXcQ"]
        assert sorted(store["library"]["playlists"]) == ["bili:season:1", "yt:PLxxx"]


def test_schedule_renders_a_mixed_queue():
    """A bilibili course must render with its real title, not a bare id."""
    from app.schedule import build_schedule

    with Boot(seed=seed_empty) as app:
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
