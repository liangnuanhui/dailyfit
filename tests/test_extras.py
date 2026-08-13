from unittest.mock import patch

from app.schedule import build_schedule, hydrate_extra, repair_store_extras, review_weeks
from app.youtube import ParseError, parse_or_library

from tests.test_schedule import base_store

BARE_URL = "https://www.youtube.com/watch?v=a1&list=PLxxxx"


def _day_with_extra(extra, *, completed=True):
    return {
        "date": "2026-07-24",
        "status": "completed" if completed else "planned",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "extras": [extra],
        "completed": completed,
        "completedAt": "2026-07-24T20:00:00" if completed else None,
        "note": "",
    }


def test_url_only_extra_hydrates_from_library():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": BARE_URL, "url": BARE_URL, "durationSec": None}
    )
    extra = build_schedule(store)[0]["extras"][0]
    assert extra["title"] == "A1"
    assert extra["durationSec"] == 800
    assert extra["videoId"] == "a1"
    assert extra["id"] == "a1"


def test_review_weeks_includes_hydrated_extra_duration():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": BARE_URL, "url": BARE_URL, "durationSec": None}
    )
    weeks = review_weeks(store, 12)
    week = next(w for w in weeks if w["weekStart"] <= "2026-07-24" <= w["weekEnd"])
    assert week["sessions"] == 2
    assert week["durationSec"] == 600 + 800


def test_named_extra_without_id_is_unchanged():
    extra = {"title": "core", "durationSec": 600}
    store = base_store()
    assert hydrate_extra(store, extra) == extra


def test_hydrate_strips_youtube_timestamp():
    store = base_store()
    extra = hydrate_extra(
        store,
        {
            "title": "core extra",
            "url": "https://www.youtube.com/watch?v=a1&t=568s",
            "durationSec": 800,
            "videoId": "a1",
        },
    )
    assert extra["url"] == "https://www.youtube.com/watch?v=a1"
    assert "t=" not in extra["url"]


def test_repair_store_extras_writes_library_metadata():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": BARE_URL, "url": BARE_URL, "durationSec": None}
    )
    assert repair_store_extras(store) == 1
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"] == "A1"
    assert extra["durationSec"] == 800
    assert extra["videoId"] == "a1"
    assert repair_store_extras(store) == 0


def test_parse_or_library_uses_library_when_ytdlp_fails():
    def boom(*_args, **_kwargs):
        raise ParseError("yt-dlp failed")

    with patch("app.youtube._run_yt_dlp", boom):
        result = parse_or_library(
            BARE_URL,
            {"a1": {"id": "a1", "title": "A1", "url": "https://youtu.be/a1", "durationSec": 800}},
        )
    assert result["videos"][0]["title"] == "A1"
    assert result["videos"][0]["durationSec"] == 800


def test_parse_or_library_reraises_when_unknown_video():
    def boom(*_args, **_kwargs):
        raise ParseError("yt-dlp failed")

    with patch("app.youtube._run_yt_dlp", boom):
        try:
            parse_or_library("https://www.youtube.com/watch?v=unknownVid", {})
        except ParseError as e:
            assert "yt-dlp" in str(e)
        else:
            raise AssertionError("expected ParseError")


UNKNOWN_URL = "https://www.youtube.com/watch?v=kIwUE2qmR5M&t=568s"


def test_repair_fetches_unknown_youtube_extra():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": UNKNOWN_URL, "url": UNKNOWN_URL, "durationSec": None}
    )
    fetched = {
        "id": "kIwUE2qmR5M",
        "title": "15 Min Standing Abs Workout",
        "url": "https://www.youtube.com/watch?v=kIwUE2qmR5M",
        "durationSec": 960,
        "keywords": ["腹肌"],
        "dayLabel": None,
    }

    def fake_parse(url):
        assert "kIwUE2qmR5M" in url
        return {"type": "video", "videos": [fetched]}

    with (
        patch("app.youtube.oembed_lookup", return_value=None),
        patch("app.youtube.parse_url", fake_parse),
    ):
        assert repair_store_extras(store) == 1
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"] == "15 Min Standing Abs Workout"
    assert extra["durationSec"] == 960
    assert extra["videoId"] == "kIwUE2qmR5M"
    assert extra["url"] == "https://www.youtube.com/watch?v=kIwUE2qmR5M"
    assert store["library"]["videos"]["kIwUE2qmR5M"]["title"] == "15 Min Standing Abs Workout"
    with (
        patch("app.youtube.oembed_lookup", return_value=None),
        patch("app.youtube.parse_url", fake_parse),
    ):
        assert repair_store_extras(store) == 0


def test_repair_uses_oembed_when_ytdlp_blocked():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": UNKNOWN_URL, "url": UNKNOWN_URL, "durationSec": None}
    )

    def boom(_url):
        raise ParseError("Sign in to confirm you’re not a bot")

    with (
        patch("app.youtube.parse_url", boom),
        patch(
            "app.youtube.oembed_lookup",
            return_value={
                "id": "kIwUE2qmR5M",
                "title": "20 Min NO REPEAT Full Body HYROX Workout | Dumbbells Only | PROJECT ROX",
                "url": "https://www.youtube.com/watch?v=kIwUE2qmR5M",
                "durationSec": 1200,
                "keywords": ["hyrox"],
                "dayLabel": None,
            },
        ),
    ):
        assert repair_store_extras(store) == 1
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"].startswith("20 Min NO REPEAT")
    assert extra["durationSec"] == 1200
    assert extra["videoId"] == "kIwUE2qmR5M"


def test_parse_or_library_falls_back_to_oembed():
    def boom(*_a, **_k):
        raise ParseError("Sign in to confirm you’re not a bot")

    with (
        patch("app.youtube._run_yt_dlp", boom),
        patch(
            "app.youtube.oembed_lookup",
            return_value={
                "id": "kIwUE2qmR5M",
                "title": "20 Min NO REPEAT Full Body HYROX Workout",
                "url": "https://www.youtube.com/watch?v=kIwUE2qmR5M",
                "durationSec": 1200,
                "keywords": [],
                "dayLabel": None,
            },
        ),
    ):
        result = parse_or_library(UNKNOWN_URL, {})
    assert result["videos"][0]["title"].startswith("20 Min")
    assert result["videos"][0]["durationSec"] == 1200


def test_repair_unknown_extra_keeps_url_if_fetch_fails():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": UNKNOWN_URL, "url": UNKNOWN_URL, "durationSec": None}
    )

    def boom(_url):
        raise ParseError("yt-dlp failed")

    with (
        patch("app.youtube.parse_url", boom),
        patch("app.youtube.oembed_lookup", return_value=None),
    ):
        repair_store_extras(store)
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"] == UNKNOWN_URL
    assert extra["durationSec"] is None
