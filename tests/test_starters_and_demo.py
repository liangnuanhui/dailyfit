"""Pure stdlib tests for Phase 3 starter playlists and in-memory Demo state."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

from app.demo import (
    build_demo_state,
    build_demo_store,
    get_starter_playlist,
    import_starter_into_store,
    load_starter_playlists,
)
from app.models import empty_store
from app.muscles import keywords_to_muscles


def test_starter_playlists_structure_and_muscles() -> None:
    starters = load_starter_playlists()
    assert len(starters) == 4, f"expected 4 starters, got {len(starters)}"
    seen_ids: set[str] = set()
    for pl in starters:
        pid = pl["id"]
        assert pid.startswith("starter:")
        assert pid not in seen_ids
        seen_ids.add(pid)
        assert pl["title"] and pl["displayName"]
        assert pl["level"] in {"零基础", "进阶", "减脂", "拉伸"}
        assert pl["equipment"]
        assert pl["avgMinutes"] > 0
        videos = pl["videos"]
        assert 5 <= len(videos) <= 7
        for v in videos:
            assert v["id"].startswith("local:")
            assert v["title"]
            assert int(v["durationSec"]) > 0
            assert isinstance(v["dayLabel"], int)
            assert v["url"].startswith("https://")
            muscles = keywords_to_muscles(v.get("keywords"), v.get("title", ""))
            assert muscles, f"video {v['id']} produced empty muscle map"


def test_get_starter_playlist_lookup() -> None:
    found = get_starter_playlist("starter:home-beginner-7d")
    assert found is not None
    assert found["id"] == "starter:home-beginner-7d"
    assert get_starter_playlist("starter:does-not-exist") is None
    assert get_starter_playlist("") is None


def test_import_starter_idempotent_and_following() -> None:
    store = empty_store()
    s1 = import_starter_into_store(store, "starter:home-beginner-7d", follow=True)
    assert s1["createdPlaylist"] is True
    assert s1["addedVideos"] == 6
    assert s1["existingVideos"] == 0
    assert s1["following"] is True
    assert "starter:home-beginner-7d" in store["settings"]["playlistOrder"]

    # Second import must be idempotent without duplicating playlistOrder or videos
    s2 = import_starter_into_store(store, "starter:home-beginner-7d", follow=True)
    assert s2["createdPlaylist"] is False
    assert s2["addedVideos"] == 0
    assert s2["existingVideos"] == 6
    assert store["settings"]["playlistOrder"].count("starter:home-beginner-7d") == 1


def test_import_unknown_starter_raises() -> None:
    store = empty_store()
    try:
        import_starter_into_store(store, "starter:nonexistent")
    except KeyError:
        pass
    else:
        raise AssertionError("expected KeyError for unknown starter_id")


def test_build_demo_store_relative_dates_and_no_disk_write() -> None:
    ref = date(2026, 12, 16)
    with patch("app.models.save_store", side_effect=AssertionError("must not write disk")):
        store = build_demo_store(today=ref)

    assert store["settings"]["startDate"] == (ref - timedelta(days=28)).isoformat()
    assert len(store["settings"]["playlistOrder"]) == 2
    assert len(store["days"]) == 28
    yesterday = (ref - timedelta(days=1)).isoformat()
    assert store["days"][yesterday]["completed"] is True
    assert store["days"][yesterday]["plan"]["settled"] is True
    assert ref.isoformat() not in store["days"]


def test_build_demo_state_complete_payload() -> None:
    ref = date(2026, 12, 16)
    with patch("app.models.save_store", side_effect=AssertionError("must not write disk")):
        payload = build_demo_state(today=ref)

    assert payload["demo"] is True
    assert payload["auth"]["demo"] is True
    assert payload["auth"]["authenticated"] is False
    assert payload["today"] == ref.isoformat()
    assert payload["todayRow"] is not None
    assert payload["todayRow"]["date"] == ref.isoformat()
    assert payload["todayRow"]["completed"] is False
    assert payload["todayRow"].get("muscles") is not None
    assert len(payload["schedule"]) > 28
    assert payload["reviewStats"]["streaks"]["current"]["days"] >= 5
    assert sum(payload["reviewMuscles"]["volume30d"].values()) > 0
    assert len(payload["reviewHeatmap"]) == 365
