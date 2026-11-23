"""The wall-clock cap on every loop that makes one network call per round.

These loops all had a *round* cap already, and a round cap says nothing about
time: forty YouTube pages answer in ~12 seconds when the API is healthy and in
600 seconds when every request times out, and ``_MAX_PAGES = 40`` is equally
happy with both. So each loop now also carries a :class:`TimeBudget`, and this
suite is about the difference between the two caps — every test here asserts
that the loop stopped on *time*, well before its round cap would have fired.

Nothing sleeps. ``base.monotonic`` is patched with a hand-cranked clock and the
fake network seam advances it, which is the whole reason the budget takes its
clock from a module global instead of calling ``time.monotonic`` inline.

The two behaviours on exhaustion are opposite on purpose and the tests must not
be copied from one to the other: a loop fetching a **collection** raises (a
truncated playlist is indistinguishable from a complete one), a loop fetching
**optional metadata** returns what it has (a missing duration already falls back
to the title).
"""

import os
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app.providers import base
from app.providers import bilibili as b
from app.providers import youtube as y
from app.providers.base import ParseError, TimeBudget

FAKE_KEY = "AIzaTESTKEY-not-a-real-one-0000"


# ---------------------------------------------------------------------- helpers


class Clock:
    """A monotonic clock nobody has to wait for. Callable, so it *is* the seam."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> "Clock":
        self.now += seconds
        return self


@contextmanager
def fake_clock(clock: Clock):
    """Every budget built while this is open reads ``clock`` instead of the OS."""
    with patch.object(base, "monotonic", clock):
        yield


@contextmanager
def with_key(value: str = FAKE_KEY):
    with patch.dict(os.environ, {"YOUTUBE_API_KEY": value}):
        yield


@contextmanager
def without_key():
    with patch.dict(os.environ, {}):
        os.environ.pop("YOUTUBE_API_KEY", None)
        yield


def slow_api_get(clock: Clock, seconds: float, reply, calls: list):
    """Patch the YouTube seam so each request costs ``seconds`` of the budget."""

    def fake(path: str, params: dict) -> dict:
        calls.append((path, dict(params)))
        clock.advance(seconds)
        return reply(path, params) if callable(reply) else reply

    return patch.object(y, "_api_get", side_effect=fake)


def message_of(fn) -> str:
    try:
        fn()
    except ParseError as e:
        return str(e)
    raise AssertionError("expected a ParseError")


# ------------------------------------------------------------ §10.5 the helper


def test_the_budget_is_an_absolute_deadline_fixed_when_the_operation_starts():
    clock = Clock()
    budget = TimeBudget(180, clock=clock)

    assert budget.deadline == 180
    assert budget.expired() is False
    clock.advance(179.9)
    assert budget.expired() is False  # still inside, so the next round may run
    clock.advance(0.1)
    assert budget.expired() is True  # exactly at the deadline is already spent


def test_a_clock_that_steps_backwards_does_not_decide_the_budget_is_spent():
    """Why ``monotonic`` and not ``time.time``: an NTP correction an hour back
    mid-loop must not make the loop think it has overspent, or underspent."""
    clock = Clock()
    budget = TimeBudget(60, clock=clock)

    clock.advance(-3600)  # a wall clock stepping an hour backwards
    assert budget.expired() is False
    clock.advance(3600)  # and back to where it was: still 60 seconds to spend
    assert budget.expired() is False
    clock.advance(60)
    assert budget.expired() is True


def test_the_default_clock_is_monotonic_and_is_reachable_from_a_test():
    """No ``clock=`` argument here — this is the seam the providers actually use,
    since ``enrich_durations`` has a frozen signature and cannot be handed one."""
    clock = Clock()
    with fake_clock(clock):
        budget = TimeBudget(30)
        assert budget.expired() is False
        clock.advance(30)
        assert budget.expired() is True


# ------------------------------ §10.3 _api_pages — a collection, so it must raise


def test_playlist_paging_raises_rather_than_importing_half_a_playlist():
    clock = Clock()
    endless = {"nextPageToken": "always", "items": [{"contentDetails": {"videoId": "v1"}}]}
    calls: list = []

    with with_key(), fake_clock(clock), slow_api_get(clock, 20, endless, calls):
        msg = message_of(lambda: list(y._api_pages("playlistItems", {"playlistId": "PLx"})))

    assert msg == y.ERR_PAGES_TIMEOUT
    assert "不完整" in msg  # the user has to learn the list may be short
    # 180s at 20s a page: nine requests, then the tenth round is refused.
    assert len(calls) == 9
    assert len(calls) < y._MAX_PAGES  # time bit first — that is the point of it


def test_playlist_paging_within_budget_is_untouched():
    """The cap must be invisible when the API is healthy: ~0.3s a page here."""
    clock = Clock()
    pages = [
        {"nextPageToken": "t1", "items": []},
        {"nextPageToken": "t2", "items": []},
        {"items": []},
    ]
    calls: list = []
    reply = lambda path, params: pages[len(calls) - 1]  # noqa: E731

    with with_key(), fake_clock(clock), slow_api_get(clock, 0.3, reply, calls):
        got = list(y._api_pages("playlistItems", {"playlistId": "PLx"}))

    assert len(got) == 3
    assert clock.now < 180


# ------------------- §10.3 _videos_details — optional metadata, so it returns part


def test_video_details_stops_on_time_and_returns_the_ids_it_already_has():
    clock = Clock()
    ids = [f"id{n:03d}" for n in range(300)]  # six 50-id requests
    calls: list = []

    def reply(path, params):
        return {
            "items": [
                {"id": i, "snippet": {"title": i}, "contentDetails": {"duration": "PT1M"}}
                for i in params["id"].split(",")
            ]
        }

    with with_key(), fake_clock(clock), slow_api_get(clock, 50, reply, calls):
        got = y._videos_details(ids)

    # 180s at 50s a request: four requests land, the fifth round is refused.
    assert len(calls) == 4
    assert len(got) == 200
    assert set(got) == set(ids[:200])  # the rest are simply absent, not empty
    assert all(i not in got for i in ids[200:])


def test_a_playlist_keeps_every_entry_when_details_runs_out_of_time():
    """The contract that makes returning part safe: an id missing from
    ``_videos_details`` still gets an entry, exactly as a private video does."""
    clock = Clock()
    natives = [f"v{n:03d}" for n in range(120)]  # three 50-id requests
    calls: list = []

    def reply(path, params):
        if path == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": n}} for n in natives]}
        if path == "playlists":
            return {"items": [{"snippet": {"title": "Full Body"}}]}
        return {
            "items": [
                {"id": i, "snippet": {"title": f"real {i}"},
                 "contentDetails": {"duration": "PT10M"}}
                for i in params["id"].split(",")
            ]
        }

    # 100s a request: paging spends 100, then details gets two requests in.
    with with_key(), fake_clock(clock), slow_api_get(clock, 100, reply, calls):
        result = y.parse_url("https://www.youtube.com/playlist?list=PLx")

    videos = result["videos"]
    assert len(videos) == 120  # every entry kept, nothing silently dropped
    assert [v["durationSec"] for v in videos[:100]] == [600] * 100
    assert [v["playlistIndex"] for v in videos] == list(range(1, 121))
    # The last twenty never reached the API: no title, no duration, but they are
    # still in the list and still playable — the same state a private video is in.
    assert [v["durationSec"] for v in videos[100:]] == [None] * 20
    assert [v["title"] for v in videos[100:]] == natives[100:]


def test_the_api_enrich_path_stops_on_time_and_the_title_fallback_fills_the_rest():
    clock = Clock()
    calls: list = []
    videos = [
        {"nativeId": f"v{i}", "title": f"Day {i} 30 MIN", "url": f"u{i}", "durationSec": None}
        for i in range(300)
    ]

    def reply(path, params):
        return {
            "items": [
                {"id": i, "snippet": {"title": i}, "contentDetails": {"duration": "PT10M"}}
                for i in params["id"].split(",")
            ]
        }

    with with_key(), fake_clock(clock), slow_api_get(clock, 50, reply, calls):
        out = y.enrich_durations(videos)

    assert len(calls) == 4  # 180s at 50s a request, then the fifth is refused
    assert [v["durationSec"] for v in out[:200]] == [600] * 200
    assert [v["durationSec"] for v in out[200:]] == [1800] * 100  # "30 MIN"


def test_the_two_api_loops_do_not_share_one_budget():
    """Paging and details run back to back. On a shared budget a slow first loop
    would silently spend the second one's time, coupling two unrelated failures."""
    clock = Clock()
    natives = ["v1", "v2", "v3", "v4"]
    calls: list = []

    def reply(path, params):
        if path == "playlistItems":
            token = params.get("pageToken") or ""
            n = len(token)  # "", "t", "tt", "ttt"
            return {
                "items": [{"contentDetails": {"videoId": natives[n]}}],
                **({"nextPageToken": "t" * (n + 1)} if n < 3 else {}),
            }
        if path == "playlists":
            return {"items": [{"snippet": {"title": "Season"}}]}
        return {
            "items": [
                {"id": i, "snippet": {"title": f"real {i}"},
                 "contentDetails": {"duration": "PT2M"}}
                for i in params["id"].split(",")
            ]
        }

    # Four pages at 50s each leaves the clock at 200 — past a shared 180s budget.
    with with_key(), fake_clock(clock), slow_api_get(clock, 50, reply, calls):
        result = y.parse_url("https://www.youtube.com/playlist?list=PLx")

    assert clock.now > y._PAGES_BUDGET_SEC  # paging really did outlive one budget
    assert [v["durationSec"] for v in result["videos"]] == [120] * 4
    assert [v["title"] for v in result["videos"]] == [f"real {n}" for n in natives]


# ------------------------------- §10.3 yt-dlp enrich — the ~200s failure storm


def slow_yt_dlp(clock: Clock, seconds: float, calls: list, fail: bool = True):
    def fake(args, timeout=120):
        calls.append(list(args))
        clock.advance(seconds)
        if fail:
            raise ParseError("Sign in to confirm you're not a bot")
        return ""

    return patch.object(y, "_run_yt_dlp", side_effect=fake)


def _videos(n: int) -> list[dict]:
    return [
        {"nativeId": f"v{i}", "title": f"Day {i} 30 MIN", "url": f"u{i}", "durationSec": None}
        for i in range(n)
    ]


def test_the_yt_dlp_retry_storm_is_inside_the_budget_not_beside_it():
    """The per-id retry *is* the storm: one blocked batch becomes 12 more calls
    at 60s each. Skipping the check there would cap nothing that gets slow."""
    clock = Clock()
    calls: list = []

    with without_key(), fake_clock(clock), slow_yt_dlp(clock, 45, calls):
        out = y.enrich_durations(_videos(60))

    assert len(out) == 60  # returns, never raises: a duration is optional
    # 180s at 45s a call is four calls total — one batch plus three retries —
    # and every one after that is refused, batches and retries alike.
    assert len(calls) == 4
    assert clock.now <= 180 + 45  # bounded by the budget plus the call in flight


def test_yt_dlp_enrich_keeps_what_it_got_before_the_budget_ran_out():
    clock = Clock()
    calls: list = []

    def fake(args, timeout=120):
        calls.append(list(args))
        clock.advance(100)
        urls = [a for a in args if a.startswith("u")]
        return "".join(f"v{u[1:]}\t{600}\n" for u in urls)

    with without_key(), fake_clock(clock), patch.object(y, "_run_yt_dlp", side_effect=fake):
        out = y.enrich_durations(_videos(60), batch_size=12)

    # Two batches at 100s, then the third round is refused: 24 real durations.
    assert len(calls) == 2
    assert [v["durationSec"] for v in out[:24]] == [600] * 24
    # The other 36 are not left as None — the title fallback still runs.
    assert [v["durationSec"] for v in out[24:]] == [1800] * 36


def test_enrich_scales_with_the_budget_not_with_the_number_of_videos():
    """The property that was actually missing: cost stops tracking input size."""
    counts = []
    for size in (60, 600, 6000):
        clock = Clock()
        calls: list = []
        with without_key(), fake_clock(clock), slow_yt_dlp(clock, 45, calls):
            y.enrich_durations(_videos(size))
        counts.append(len(calls))

    assert counts == [4, 4, 4]


# ------------------------- §10.4 bilibili paging — a collection, so it must raise


def slow_bili_get(clock: Clock, seconds: float, payload, calls: list):
    def fake(url: str) -> dict:
        calls.append(url)
        clock.advance(seconds)
        return payload(url) if callable(payload) else payload

    return patch.object(b, "_api_get", side_effect=fake)


def endless_season(url: str) -> dict:
    number = int(parse_qs(urlsplit(url).query)["page_num"][0])
    return {"code": 0, "data": {
        "meta": {"title": "合集·核心训练", "mid": 1, "season_id": 2},
        "archives": [{"bvid": f"BV{number:010d}", "title": "Day 1", "duration": 600}],
        "page": {"total": 1000},
    }}


def endless_series(url: str) -> dict:
    if urlsplit(url).path == "/x/series/series":
        return {"code": 0, "data": {"meta": {"mid": 1, "series_id": 2, "total": 1000}}}
    number = int(parse_qs(urlsplit(url).query)["pn"][0])
    return {"code": 0, "data": {
        "archives": [{"bvid": f"BV{number:010d}", "title": "Day 1", "duration": 600}],
        "page": {"num": number, "size": 30, "total": 1000},
    }}


def test_season_paging_raises_rather_than_importing_half_a_season():
    clock = Clock()
    calls: list = []

    with fake_clock(clock), slow_bili_get(clock, 15, endless_season, calls):
        msg = message_of(lambda: b._season_archives(1, 2))

    assert msg == b._PAGING_TIMEOUT_MSG
    assert "不完整" in msg
    # 120s at 15s a page: eight pages, then the ninth round is refused.
    assert len(calls) == 8
    assert len(calls) < b._MAX_PAGES


def test_series_paging_raises_on_the_same_terms_as_a_season():
    clock = Clock()
    calls: list = []

    with fake_clock(clock), slow_bili_get(clock, 15, endless_series, calls):
        msg = message_of(lambda: b._series_archives(1, 2))

    assert msg == b._PAGING_TIMEOUT_MSG
    assert len(calls) == 8


def test_bilibili_paging_within_budget_is_untouched():
    clock = Clock()
    calls: list = []
    one_page = {
        "code": 0,
        "data": {
            "meta": {"title": "合集·核心训练", "mid": 1, "season_id": 2},
            "archives": [{"bvid": "BV1xx411c7mD", "title": "Day 1", "duration": 600}],
            "page": {"total": 1},
        },
    }

    with fake_clock(clock), slow_bili_get(clock, 0.4, one_page, calls):
        title, archives = b._season_archives(1, 2)

    assert title == "核心训练"
    assert len(archives) == 1
    assert len(calls) == 1


def test_favourites_paging_raises_rather_than_importing_half_a_collection():
    """The last path that could silently produce a short collection: 60 pages at
    15s is 900 seconds, and ``has_more`` is the only thing that stops it."""
    clock = Clock()
    calls: list = []
    def endless_fav(url: str) -> dict:
        number = int(parse_qs(urlsplit(url).query)["pn"][0])
        return {"code": 0, "data": {
            "info": {"title": "健身收藏", "id": 123},
            "medias": [{"bvid": f"BV{number:010d}", "type": 2, "title": "Day 1", "duration": 600}],
            "has_more": True,
        }}

    with fake_clock(clock), slow_bili_get(clock, 15, endless_fav, calls):
        msg = message_of(lambda: b._parse_fav("123"))

    assert msg == b._FAV_TIMEOUT_MSG
    assert "不完整" in msg
    assert len(calls) == 8  # 120s at 15s a page
    assert len(calls) < b._MAX_PAGES


def test_a_list_kind_that_did_not_finish_asking_refuses_to_guess():
    clock = Clock()
    calls: list = []

    def endless_lists(url: str) -> dict:
        number = int(parse_qs(urlsplit(url).query)["page_num"][0])
        return {"code": 0, "data": {"items_lists": {
            "seasons_list": [{"meta": {"season_id": 999 + number}}],
            "series_list": [{"meta": {"series_id": 888 + number}}],
            "page": {"total": 10000, "page_size": 20},
        }}}

    with fake_clock(clock), slow_bili_get(clock, 15, endless_lists, calls):
        msg = message_of(lambda: b._list_kind("1", "42"))

    assert msg == b._LIST_KIND_TIMEOUT_MSG
    assert len(calls) == 8
    assert len(calls) < b._MAX_PAGES


def test_list_kind_still_answers_empty_when_it_did_finish_and_found_nothing():
    """The other ``""`` — a real verdict, reached inside the budget, unchanged.
    Only "did not finish" raises; "finished, no match" is still a plain answer."""
    clock = Clock()
    calls: list = []
    one_page = {
        "code": 0,
        "data": {
            "items_lists": {
                "seasons_list": [{"meta": {"season_id": 999}}],
                "series_list": [],
                "page": {"total": 1, "page_size": 20},
            }
        },
    }

    with fake_clock(clock), slow_bili_get(clock, 0.4, one_page, calls):
        assert b._list_kind("1", "42") == ""

    assert len(calls) == 1


def test_favourites_within_budget_is_untouched():
    clock = Clock()
    calls: list = []
    one_page = {
        "code": 0,
        "data": {
            "info": {"title": "健身收藏", "id": 123},
            "medias": [{"bvid": "BV1xx411c7mD", "type": 2, "title": "Day 1", "duration": 600}],
            "has_more": False,
        },
    }

    with fake_clock(clock), slow_bili_get(clock, 0.4, one_page, calls):
        result = b._parse_fav("123")

    assert result["title"] == "健身收藏"
    assert [v["nativeId"] for v in result["videos"]] == ["BV1xx411c7mD"]
    assert len(calls) == 1
