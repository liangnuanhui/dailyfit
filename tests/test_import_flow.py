"""Importing a playlist through the HTTP API, for both sources.

The library is keyed by namespaced id, so this is where a provider mix-up
would show up: two sources landing on the same key, or a playlist entry that no
longer resolves to a video.

P6：导入只放进片库，不再建轨道（P6 spec §6.4）。「混在一条轨道里」换成「两个片单都
打开跟练，轮流排出来」。
"""

from __future__ import annotations

from tests.boot import Boot, seed_empty


def _payload(provider: str, playlist_id: str, native_ids: list[str], durations: list[int]):
    from app.providers import PROVIDERS

    mod = PROVIDERS[provider]
    return {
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


def test_bilibili_playlist_imports_into_the_library():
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
        playlist = store["library"]["playlists"]["bili:season:1783342"]
        assert playlist["videoIds"] == ["bili:BV1MB4y1r7fu", "bili:BV1xK4y1R7fZ"]
        assert list(store["library"]["playlists"]) == ["bili:season:1783342"]


def test_both_sources_coexist_in_the_library():
    """The point of namespacing: no key can collide."""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import", _payload("bili", "season:1", ["BV1MB4y1r7fu"], [183]))
        app.post("/api/library/import", _payload("yt", "PLxxx", ["dQw4w9WgXcQ"], [212]))

        store = app.store()
        assert sorted(store["library"]["videos"]) == ["bili:BV1MB4y1r7fu", "yt:dQw4w9WgXcQ"]
        assert sorted(store["library"]["playlists"]) == ["bili:season:1", "yt:PLxxx"]


def test_schedule_renders_courses_from_both_sources():
    """A bilibili course must render with its real title, not a bare id."""
    with Boot(seed=seed_empty) as app:
        app.post("/api/library/import", _payload("bili", "season:1", ["BV1MB4y1r7fu"], [183]))
        app.post("/api/library/import", _payload("yt", "PLxxx", ["dQw4w9WgXcQ"], [212]))
        for pid in ("bili%3Aseason%3A1", "yt%3APLxxx"):
            status, body = app.request("PATCH", f"/api/playlists/{pid}", {"following": True})
            assert status == 200, body

        titles = []
        for row in body["schedule"]:
            for m in row.get("mains") or []:
                video = m.get("video") or {}
                if video.get("id"):
                    titles.append((video["id"], video["title"], video["url"]))
        assert titles[:2] == [
            ("bili:BV1MB4y1r7fu", "课 1", "https://www.bilibili.com/video/BV1MB4y1r7fu"),
            ("yt:dQw4w9WgXcQ", "课 1", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ], titles[:2]
