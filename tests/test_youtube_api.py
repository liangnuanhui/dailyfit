"""Offline tests for the YouTube Data API path of the youtube provider.

Every fixture is a trimmed recording of a real ``googleapis.com/youtube/v3``
response — only the fields the provider reads survive. The suite must never
touch the network (CI gates the deploy on it, and a real key does not exist on
a developer laptop), so the single seam ``youtube._api_get`` is patched, or
``youtube.urlopen`` when the point of the test is the error mapping itself.

``YOUTUBE_API_KEY`` is set and cleared through ``patch.dict(os.environ, …)``:
tests/run.py runs every suite in one process, so a leaked env var would decide
the branch for whatever runs next.
"""

import email.message
import io
import json
import os
from contextlib import contextmanager
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from app.providers import youtube as y
from app.providers.base import ParseError

FAKE_KEY = "AIzaTESTKEY-not-a-real-one-0000"

# --------------------------------------------------------------------- fixtures

PLAYLIST_PAGE_1 = {
    "nextPageToken": "EAAaBlBUOkNESQ",
    "items": [
        {"contentDetails": {"videoId": "v1"}},
        {"contentDetails": {"videoId": "v2"}},
    ],
}
PLAYLIST_PAGE_2 = {
    "items": [
        {"contentDetails": {"videoId": "v3"}},
    ],
}
PLAYLIST_META = {"items": [{"snippet": {"title": "Pamela 30 Day Challenge"}}]}
VIDEOS = {
    "items": [
        {"id": "v1", "snippet": {"title": "Day 1 全身"}, "contentDetails": {"duration": "PT12M34S"}},
        {"id": "v2", "snippet": {"title": "Day 2 腹肌"}, "contentDetails": {"duration": "PT1H2M3S"}},
        {"id": "v3", "snippet": {"title": "Day 3 拉伸"}, "contentDetails": {"duration": "PT45S"}},
    ]
}
CHANNEL = {
    "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUabc123"}}}]
}


# ---------------------------------------------------------------------- helpers


@contextmanager
def with_key(value: str = FAKE_KEY):
    with patch.dict(os.environ, {"YOUTUBE_API_KEY": value}):
        yield


@contextmanager
def without_key():
    with patch.dict(os.environ, {}):
        os.environ.pop("YOUTUBE_API_KEY", None)
        yield


def router(routes: dict[str, dict], calls: list | None = None):
    """Patch the one API seam; match on the endpoint path."""

    def fake(path: str, params: dict) -> dict:
        if calls is not None:
            calls.append((path, dict(params)))
        for needle, payload in routes.items():
            if needle in path:
                if callable(payload):
                    return payload(params)
                return payload
        raise AssertionError(f"unexpected request: {path} {params}")

    return patch.object(y, "_api_get", side_effect=fake)


def http_error(code: int, reason: str | None = None) -> HTTPError:
    """A real HTTPError, with the key in its URL so leak tests have something to find."""
    body = b""
    if reason:
        body = json.dumps({"error": {"code": code, "errors": [{"reason": reason}]}}).encode()
    url = f"https://www.googleapis.com/youtube/v3/videos?id=v1&key={FAKE_KEY}"
    return HTTPError(url, code, "error", email.message.Message(), io.BytesIO(body))


def raising_urlopen(exc):
    return patch.object(y, "urlopen", side_effect=exc)


def message_of(exc_type, fn) -> str:
    try:
        fn()
    except exc_type as e:
        return str(e)
    raise AssertionError("expected a ParseError")


# ------------------------------------------------------- §10 playlist pagination


def test_playlist_pagination_keeps_every_page_in_order():
    calls: list = []
    routes = {
        "playlistItems": lambda p: PLAYLIST_PAGE_2 if p.get("pageToken") else PLAYLIST_PAGE_1,
        "videos": VIDEOS,
        "playlists": PLAYLIST_META,
    }
    with with_key(), router(routes, calls):
        result = y.parse_url("https://www.youtube.com/playlist?list=PLx")

    assert result["type"] == "playlist"
    assert result["playlistId"] == "PLx"
    assert result["title"] == "Pamela 30 Day Challenge"
    assert [v["nativeId"] for v in result["videos"]] == ["v1", "v2", "v3"]
    assert [v["playlistIndex"] for v in result["videos"]] == [1, 2, 3]
    assert [v["durationSec"] for v in result["videos"]] == [754, 3723, 45]
    assert all(v["sourceName"] == "Pamela 30 Day Challenge" for v in result["videos"])
    # page 2 was asked for with the token page 1 handed back
    tokens = [p.get("pageToken") for path, p in calls if path == "playlistItems"]
    assert tokens == [None, "EAAaBlBUOkNESQ"]


# ------------------------------------------------------------ §10 50-id batching


def test_videos_list_is_batched_fifty_ids_at_a_time():
    ids = [f"id{n:03d}" for n in range(120)]
    calls: list = []
    with with_key(), router({"videos": {"items": []}}, calls):
        y._videos_details(ids)

    assert len(calls) == 3
    sent = [c[1]["id"].split(",") for c in calls]
    assert [len(s) for s in sent] == [50, 50, 20]
    assert [i for chunk in sent for i in chunk] == ids  # order and nothing dropped


def test_enrich_durations_uses_one_request_per_fifty_and_never_retries_one_by_one():
    videos = [
        {"id": f"yt:id{n}", "nativeId": f"id{n}", "title": f"T{n}", "durationSec": None}
        for n in range(60)
    ]
    calls: list = []
    details = {"items": [{"id": f"id{n}", "contentDetails": {"duration": "PT10M"}} for n in range(60)]}
    with with_key(), router({"videos": details}, calls), patch.object(y, "_run_yt_dlp") as dlp:
        out = y.enrich_durations(videos)

    assert len(calls) == 2  # 60 ids -> 50 + 10, and no per-id follow-up
    assert all(v["durationSec"] == 600 for v in out)
    assert dlp.call_count == 0


# ---------------------------------------------------------- §6.3 duration parsing


def test_iso8601_duration_boundaries():
    assert y._parse_iso8601_duration("PT12M34S") == 754
    assert y._parse_iso8601_duration("PT1H2M3S") == 3723
    assert y._parse_iso8601_duration("PT45S") == 45
    assert y._parse_iso8601_duration("PT1H") == 3600
    assert y._parse_iso8601_duration("P0D") is None  # live stream / no length
    assert y._parse_iso8601_duration("") is None
    assert y._parse_iso8601_duration(None) is None
    # a missing contentDetails block reaches the parser as None, not as 0
    assert y._parse_iso8601_duration({}.get("duration")) is None


def test_missing_duration_is_none_not_zero_so_the_title_can_fill_it():
    """0 would look like a real length and stop duration_from_title from running."""
    videos = [{"id": "yt:v9", "nativeId": "v9", "title": "Day 5 全身 20 min", "durationSec": None}]
    live = {"items": [{"id": "v9", "contentDetails": {"duration": "P0D"}}]}
    with with_key(), router({"videos": live}):
        out = y.enrich_durations(videos)
    assert out[0]["durationSec"] == 1200  # from the title, not 0


def test_video_the_api_will_not_serve_keeps_its_entry():
    """Private/deleted ids vanish from videos.list; the playlist entry must not."""
    routes = {
        "playlistItems": PLAYLIST_PAGE_2,  # asks for v3
        "videos": {"items": []},
        "playlists": PLAYLIST_META,
    }
    with with_key(), router(routes):
        result = y.parse_url("https://www.youtube.com/playlist?list=PLx")
    assert [v["nativeId"] for v in result["videos"]] == ["v3"]
    assert result["videos"][0]["durationSec"] is None
    assert result["videos"][0]["title"] == "v3"


# ------------------------------------------------------------ §8 error mapping


def test_error_403_quota_exceeded():
    with with_key(), raising_urlopen(http_error(403, "quotaExceeded")):
        msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
    assert msg == "YouTube 接口今日配额已用完，请明天再试"


def test_error_403_other_reason_is_a_key_problem():
    with with_key(), raising_urlopen(http_error(403, "forbidden")):
        msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
    assert msg == "YouTube API key 无效或未授权"


def test_error_400_key_invalid():
    with with_key(), raising_urlopen(http_error(400, "keyInvalid")):
        msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
    assert msg == "YouTube API key 无效或未授权"


def test_error_404_not_found():
    with with_key(), raising_urlopen(http_error(404, "playlistNotFound")):
        msg = message_of(ParseError, lambda: y._api_get("playlistItems", {"playlistId": "PLx"}))
    assert msg == "找不到这个播放列表或视频，可能是私有的"


def test_error_network_or_timeout():
    with with_key(), raising_urlopen(URLError("timed out")):
        msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
    assert msg == "YouTube 接口请求超时"
    with with_key(), raising_urlopen(TimeoutError()):
        msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
    assert msg == "YouTube 接口请求超时"


def test_unparseable_error_body_falls_back_to_the_status_code():
    """A gateway HTML page must map on status alone — never be shown to the user."""
    gateway = HTTPError(
        f"https://www.googleapis.com/youtube/v3/videos?key={FAKE_KEY}",
        502, "Bad Gateway", email.message.Message(), io.BytesIO(b"<html>nginx</html>"),
    )
    with with_key(), raising_urlopen(gateway):
        msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
    assert msg == "YouTube 接口请求超时"
    assert "nginx" not in msg


# ------------------------------------------------------------------ §10 the key


def test_api_key_never_leaks_into_an_error_message():
    failures = [
        http_error(403, "quotaExceeded"),
        http_error(403, "forbidden"),
        http_error(400, "keyInvalid"),
        http_error(404, "playlistNotFound"),
        URLError(f"tunnel failed for ...key={FAKE_KEY}"),
    ]
    for exc in failures:
        with with_key(), raising_urlopen(exc):
            msg = message_of(ParseError, lambda: y._api_get("videos", {"id": "v1"}))
        assert FAKE_KEY not in msg, msg
        assert "key=" not in msg, msg


def test_the_key_is_sent_as_a_query_parameter_and_read_from_the_env():
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"items": []}'

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        return _Resp()

    with with_key(), patch.object(y, "urlopen", side_effect=fake_urlopen):
        assert y._api_get("videos", {"id": "v1"}) == {"items": []}
    assert f"key={FAKE_KEY}" in seen["url"]
    assert seen["url"].startswith("https://www.googleapis.com/youtube/v3/videos?")


# ------------------------------------------------------------ §6.4 the two paths


def test_without_a_key_the_yt_dlp_path_is_unchanged():
    flat = {
        "title": "My List",
        "entries": [
            {"id": "v1", "title": "One", "duration": 60},
            {"id": "v2", "title": "Two", "duration": 90},
        ],
    }
    with without_key():
        assert y.api_configured() is False
        with patch.object(y, "_run_yt_dlp", return_value=json.dumps(flat)) as dlp:
            with patch.object(y, "_api_get", side_effect=AssertionError("no API without a key")):
                result = y.parse_url("https://www.youtube.com/playlist?list=PLx")
    assert dlp.call_count == 1
    assert "--flat-playlist" in dlp.call_args[0][0]
    assert [v["nativeId"] for v in result["videos"]] == ["v1", "v2"]
    assert [v["durationSec"] for v in result["videos"]] == [60, 90]


def test_api_failure_never_falls_back_to_yt_dlp():
    """The nail in D2: yt-dlp is 200s of failure in production, so it must not run."""
    boom = patch.object(y, "_api_get", side_effect=ParseError(y.ERR_QUOTA))
    videos = [{"id": "yt:v1", "nativeId": "v1", "title": "One", "durationSec": None}]

    for call in (
        lambda: y.parse_url("https://www.youtube.com/playlist?list=PLx"),
        lambda: y.parse_url("https://www.youtube.com/watch?v=v1"),
        lambda: y.enrich_durations(videos),
    ):
        with with_key(), boom, patch.object(y, "_run_yt_dlp") as dlp:
            msg = message_of(ParseError, call)
        assert msg == y.ERR_QUOTA
        assert dlp.call_count == 0


def test_single_video_goes_through_videos_list():
    calls: list = []
    one = {"items": [VIDEOS["items"][0]]}
    # refine_keywords would reach ModelScope if that token happened to be set
    with with_key(), router({"videos": one}, calls), patch.object(
        y, "refine_keywords", return_value=["全身"]
    ):
        result = y.parse_url("https://www.youtube.com/watch?v=v1&t=568s")

    assert [c[0] for c in calls] == ["videos"]
    assert calls[0][1]["id"] == "v1"
    assert result["type"] == "video"
    assert result["videos"][0]["durationSec"] == 754
    assert result["videos"][0]["url"] == "https://www.youtube.com/watch?v=v1"
    assert result["title"] == "Day 1 全身"


def test_a_video_id_the_api_does_not_return_is_a_clear_error():
    with with_key(), router({"videos": {"items": []}}):
        msg = message_of(ParseError, lambda: y.parse_url("https://www.youtube.com/watch?v=gone"))
    assert msg == "找不到这个播放列表或视频，可能是私有的"


def test_channel_url_resolves_to_the_uploads_playlist():
    calls: list = []
    routes = {
        "channels": CHANNEL,
        "playlistItems": PLAYLIST_PAGE_2,
        "videos": VIDEOS,
        "playlists": PLAYLIST_META,
    }
    with with_key(), router(routes, calls):
        result = y.parse_url("https://www.youtube.com/@PamelaRf1")

    assert calls[0] == ("channels", {"part": "contentDetails", "forHandle": "@PamelaRf1"})
    assert result["type"] == "playlist"
    assert result["playlistId"] == "UUabc123"
    assert [v["nativeId"] for v in result["videos"]] == ["v3"]


def test_channel_id_url_resolves_too_and_other_paths_do_not():
    with with_key(), router({"channels": CHANNEL}):
        assert y._channel_uploads_playlist("https://www.youtube.com/channel/UCxyz") == "UUabc123"
    with with_key(), patch.object(y, "_api_get", side_effect=AssertionError("no request")):
        assert y._channel_uploads_playlist("https://www.youtube.com/") is None
        assert y._channel_uploads_playlist("https://www.youtube.com/feed/subscriptions") is None


def test_paging_stops_at_the_cap_instead_of_looping_forever():
    endless = {"nextPageToken": "always", "items": []}
    calls: list = []
    with with_key(), router({"playlistItems": endless}, calls):
        pages = list(y._api_pages("playlistItems", {"playlistId": "PLx"}))
    assert len(pages) == y._MAX_PAGES == len(calls)


def test_env_var_is_the_only_switch():
    with without_key():
        assert y.api_configured() is False
    with with_key("  " + FAKE_KEY + "  "):
        assert y.api_configured() is True
        assert y._api_key() == FAKE_KEY  # whitespace in a .env line is not a key
    with with_key("   "):
        assert y.api_configured() is False
