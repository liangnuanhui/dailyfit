"""The provider layer: id namespacing, URL dispatch, and the parse contract."""

from unittest.mock import patch

from app.providers import (
    ParseError,
    enrich_durations,
    looks_like_url,
    make_id,
    parse_url,
    playlist_url,
    provider_name,
    split_id,
    video_id_from_url,
    watch_url,
)


def test_split_id_round_trips():
    assert split_id(make_id("yt", "dQw4w9WgXcQ")) == ("yt", "dQw4w9WgXcQ")
    assert split_id("bili:BV1MB4y1r7fu") == ("bili", "BV1MB4y1r7fu")


def test_bare_id_still_means_youtube():
    """A pre-v3 store held bare ids. Reading one must not silently lose the video."""
    assert split_id("dQw4w9WgXcQ") == ("yt", "dQw4w9WgXcQ")
    assert watch_url("dQw4w9WgXcQ") == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_split_id_survives_junk():
    assert split_id(None) == ("yt", "")
    assert split_id("") == ("yt", "")
    assert split_id("yt:") == ("yt", "yt:")  # no native part -> treat the whole thing as bare


def test_video_id_from_url_is_namespaced():
    assert video_id_from_url("https://youtu.be/abc123") == "yt:abc123"
    assert video_id_from_url("https://www.youtube.com/watch?v=abc123&list=PLx") == "yt:abc123"
    assert video_id_from_url("https://www.youtube.com/shorts/abc123") == "yt:abc123"


def test_unknown_host_is_not_claimed():
    assert video_id_from_url("https://vimeo.com/12345") is None
    assert watch_url(None) is None


def test_watch_url_drops_timestamps_and_playlists():
    vid = video_id_from_url("https://www.youtube.com/watch?v=abc123&list=PLx&t=568s")
    assert watch_url(vid) == "https://www.youtube.com/watch?v=abc123"


def test_playlist_url_is_namespaced():
    assert playlist_url("yt:PLx") == "https://www.youtube.com/playlist?list=PLx"
    assert playlist_url(None) is None


def test_provider_name():
    assert provider_name("yt:abc") == "YouTube"


def test_looks_like_url():
    assert looks_like_url("https://youtu.be/x")
    assert looks_like_url("youtu.be/x")
    assert not looks_like_url("核心训练")
    assert not looks_like_url(None)


def test_unsupported_url_names_what_is_supported():
    try:
        parse_url("https://vimeo.com/12345")
    except ParseError as e:
        assert "YouTube" in str(e)
    else:
        raise AssertionError("vimeo should not parse")


def test_parse_namespaces_ids_and_playlist():
    flat = {
        "title": "My List",
        "entries": [
            {"id": "v1", "title": "One", "duration": 60},
            {"id": "v2", "title": "Two", "duration": 90},
        ],
    }
    import json

    with patch("app.providers.youtube._run_yt_dlp", return_value=json.dumps(flat)):
        result = parse_url("https://www.youtube.com/playlist?list=PLx")

    assert result["playlistId"] == "yt:PLx"
    assert [v["id"] for v in result["videos"]] == ["yt:v1", "yt:v2"]
    assert all(v["provider"] == "yt" for v in result["videos"])
    assert [v["playlistId"] for v in result["videos"]] == ["yt:PLx", "yt:PLx"]


def test_enrich_dispatches_per_provider_and_keeps_order():
    """A mixed list must not send bilibili ids to yt-dlp, or reorder anything."""
    videos = [
        {"id": "yt:v1", "title": "One", "durationSec": None},
        {"id": "bili:BV1x", "title": "Two", "durationSec": 120},
        {"id": "yt:v2", "title": "Three", "durationSec": None},
    ]
    seen = {}

    def fake(batch, limit=None):
        seen["ids"] = [v["id"] for v in batch]
        return [{**v, "durationSec": 300} for v in batch]

    with patch("app.providers.youtube.enrich_durations", side_effect=fake):
        out = enrich_durations(videos)

    assert seen["ids"] == ["yt:v1", "yt:v2"]  # bilibili one was not handed to yt-dlp
    assert [v["id"] for v in out] == ["yt:v1", "bili:BV1x", "yt:v2"]
    assert [v["durationSec"] for v in out] == [300, 120, 300]
