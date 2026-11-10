import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

from app import models
from app.schedule import build_schedule, hydrate_extra, repair_store_extras, review_weeks
from app.providers import ParseError, parse_or_library

from tests.test_schedule import base_store


@contextmanager
def store_paths_in_tempdir():
    """Point the store at a throwaway directory for the duration of the block.

    This file has no other isolation: every test here works on plain dicts and
    never means to touch disk. The one exception is ``state_payload``, which
    calls ``save_store`` when ``hydrate_store_extras`` fills something in — and
    the only thing standing between that call and the real database is a
    ``patch("app.payloads.save_store")`` naming one specific module.

    Patching by module name is fragile in exactly the way that matters here: if
    ``state_payload`` ever moves to another module again (P2b-1 已经把它从
    ``app/server.py`` 搬到了 ``app/payloads.py``，补丁目标也跟着改了), the
    patch silently stops applying, the real ``save_store`` runs, and the test
    writes into someone's actual training records — while still passing,
    because it asserts about network calls, not about writes.

    So redirect the paths too. Belt and braces: with the patch in place this is
    redundant, and that is the point — it keeps being true after the patch
    stops working.
    """
    old_db, old_store = models.DB_PATH, models.STORE_PATH
    with tempfile.TemporaryDirectory() as tmp:
        models.DB_PATH = Path(tmp) / "forgeboard.db"
        models.STORE_PATH = Path(tmp) / "store.json"
        try:
            yield
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store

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
    assert extra["videoId"] == "yt:a1"
    assert extra["id"] == "yt:a1"


def test_review_weeks_includes_hydrated_extra_duration():
    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": BARE_URL, "url": BARE_URL, "durationSec": None}
    )
    weeks = review_weeks(store, 12, today=date(2026, 7, 24))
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
            "videoId": "yt:a1",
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
    assert extra["videoId"] == "yt:a1"
    assert repair_store_extras(store) == 0


def test_parse_or_library_uses_library_when_ytdlp_fails():
    def boom(*_args, **_kwargs):
        raise ParseError("yt-dlp failed")

    with patch("app.providers.youtube._run_yt_dlp", boom):
        result = parse_or_library(
            BARE_URL,
            {"yt:a1": {"id": "yt:a1", "title": "A1", "url": "https://youtu.be/a1", "durationSec": 800}},
        )
    assert result["videos"][0]["title"] == "A1"
    assert result["videos"][0]["durationSec"] == 800


def test_parse_or_library_reraises_when_unknown_video():
    def boom(*_args, **_kwargs):
        raise ParseError("yt-dlp failed")

    with patch("app.providers.youtube._run_yt_dlp", boom):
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
        patch("app.providers.youtube.oembed_lookup", return_value=None),
        patch("app.providers.youtube.parse_url", fake_parse),
    ):
        assert repair_store_extras(store) == 1
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"] == "15 Min Standing Abs Workout"
    assert extra["durationSec"] == 960
    assert extra["videoId"] == "kIwUE2qmR5M"
    assert extra["url"] == "https://www.youtube.com/watch?v=kIwUE2qmR5M"
    assert store["library"]["videos"]["kIwUE2qmR5M"]["title"] == "15 Min Standing Abs Workout"
    with (
        patch("app.providers.youtube.oembed_lookup", return_value=None),
        patch("app.providers.youtube.parse_url", fake_parse),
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
        patch("app.providers.youtube.parse_url", boom),
        patch(
            "app.providers.youtube.oembed_lookup",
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
        patch("app.providers.youtube._run_yt_dlp", boom),
        patch(
            "app.providers.youtube.oembed_lookup",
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
        patch("app.providers.youtube.parse_url", boom),
        patch("app.providers.youtube.oembed_lookup", return_value=None),
    ):
        repair_store_extras(store)
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"] == UNKNOWN_URL
    assert extra["durationSec"] is None


def test_state_payload_does_not_network_repair_extras():
    from app.payloads import state_payload

    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {"title": UNKNOWN_URL, "url": UNKNOWN_URL, "durationSec": None}
    )
    net = []

    def no_oembed(*_a, **_k):
        net.append("oembed")
        return None

    def no_parse(*_a, **_k):
        net.append("parse")
        raise ParseError("network")

    with (
        store_paths_in_tempdir(),
        patch("app.payloads.save_store"),
        patch("app.providers.youtube.parse_url", no_parse),
        patch("app.providers.youtube.oembed_lookup", no_oembed),
    ):
        payload = state_payload(store, "user-under-test")
    assert net == []
    extra = payload["schedule"][0]["extras"][0]
    assert extra["url"]
    assert extra["durationSec"] is None


def test_replace_day_extras_does_not_network_fetch():
    from app.days_ops import replace_day_extras

    store = base_store()
    extras = [{"title": UNKNOWN_URL, "url": UNKNOWN_URL, "durationSec": None}]
    net = []

    def no_oembed(*_a, **_k):
        net.append("oembed")
        return None

    def no_parse(*_a, **_k):
        net.append("parse")
        raise ParseError("network")

    with (
        patch("app.providers.youtube.parse_url", no_parse),
        patch("app.providers.youtube.oembed_lookup", no_oembed),
    ):
        out = replace_day_extras(store, extras)
    assert net == []
    assert len(out) == 1
    assert out[0]["url"]


def test_add_day_extra_rejects_duplicate_video():
    from app.days_ops import DuplicateExtra, add_day_extra

    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {
            "videoId": "yt:a1",
            "id": "yt:a1",
            "title": "A1",
            "url": "https://youtu.be/a1",
            "durationSec": 800,
        }
    )
    try:
        add_day_extra(
            store,
            "2026-07-24",
            {
                "videoId": "yt:a1",
                "id": "yt:a1",
                "title": "A1 again",
                "url": "https://youtu.be/a1",
                "durationSec": 800,
            },
        )
    except DuplicateExtra as e:
        assert "已加练" in str(e)
    else:
        raise AssertionError("expected DuplicateExtra")
    assert len(store["days"]["2026-07-24"]["extras"]) == 1


def test_add_day_extra_appends_new_video_and_fills_duration():
    from app.days_ops import add_day_extra

    store = base_store()
    store["days"]["2026-07-24"] = _day_with_extra(
        {
            "videoId": "yt:a1",
            "id": "yt:a1",
            "title": "A1",
            "url": "https://youtu.be/a1",
            "durationSec": 800,
        }
    )
    extra = add_day_extra(
        store,
        "2026-07-24",
        {
            "videoId": "yt:a2",
            "id": "yt:a2",
            "title": "A2",
            "url": "https://youtu.be/a2",
            "durationSec": 900,
        },
    )
    assert extra["durationSec"] == 900
    assert len(store["days"]["2026-07-24"]["extras"]) == 2


def test_fetch_and_fill_uses_title_minutes_when_network_has_no_duration():
    from app.schedule import fetch_and_fill_extra

    store = base_store()
    extra = {
        "title": "10 Min Cardio Workout",
        "url": "https://www.youtube.com/watch?v=unknownVid",
        "durationSec": None,
    }
    with (
        patch(
            "app.providers.youtube.oembed_lookup",
            return_value={
                "id": "unknownVid",
                "title": "10 Min Cardio Workout",
                "url": extra["url"],
                "durationSec": None,
                "keywords": [],
            },
        ),
        patch("app.providers.youtube.parse_url", side_effect=ParseError("blocked")),
    ):
        filled = fetch_and_fill_extra(store, extra)
    assert filled["durationSec"] == 600
