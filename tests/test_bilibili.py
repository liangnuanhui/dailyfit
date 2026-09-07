"""Offline tests for the bilibili provider.

Every fixture below is a trimmed recording of a real response (2026-09,
BV1MB4y1r7fu / BV1RA411n79f / BV13c411d7xG / ml3292793080). Only the fields the
provider reads are kept — a real payload is ~40x this size.

The suite must never touch the network: CI gates the deploy on it and B 站 being
slow or 风控-ing us is not a reason to block a deploy. So the single network
seam, ``bilibili._api_get``, is patched for every test — except the 风控
section at the bottom, where what ``urlopen`` raises *is* the subject.
"""

import email.message
import io
import json
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from app.providers import bilibili as b
from app.providers.base import ParseError

# --------------------------------------------------------------------- fixtures

VIEW_SEASON = {
    "code": 0,
    "message": "0",
    "data": {
        "bvid": "BV1MB4y1r7fu",
        "aid": 599015384,
        "title": "帕梅拉 - 歌曲热身 心情加速器｜欢乐舞蹈 (Pamela Reif Official)",
        "duration": 183,
        "videos": 1,
        "owner": {"mid": 604003146, "name": "帕梅拉PamelaReif"},
        "pages": [{"cid": 792549527, "page": 1, "part": "帕梅拉 - 歌曲热身 心情加速器", "duration": 183}],
        "ugc_season": {
            "id": 1783342,
            "title": "你你你你要跳舞吗？和帕比一起跳舞吧！",
            "mid": 604003146,
            "ep_count": 3,
            "sections": [
                {
                    "id": 2047517,
                    "title": "正片",
                    "episodes": [
                        {
                            "bvid": "BV1MB4y1r7fu",
                            "title": "帕梅拉 - 3分钟歌曲热身 心情加速器｜欢乐舞蹈",
                            "arc": {"duration": 183, "title": "帕梅拉 - 歌曲热身 心情加速器"},
                        },
                        {
                            "bvid": "BV1xK4y1R7fZ",
                            "title": "帕梅拉 - 3分钟歌曲舞蹈训练|趣味舞蹈 快速热身",
                            "arc": {"duration": 149, "title": "帕梅拉 - 歌曲舞蹈训练"},
                        },
                        {
                            "bvid": "BV1De4y1K7rz",
                            "title": "帕梅拉 - 4分钟 Ulala拉丁歌曲 舞蹈热身",
                            "arc": {"duration": 199, "title": "帕梅拉 - Ulala拉丁歌曲 舞蹈热身"},
                        },
                    ],
                }
            ],
        },
    },
}

# same season, but sections inline only a prefix — forces the paging fallback
VIEW_SEASON_TRUNCATED = {
    "code": 0,
    "data": {
        **VIEW_SEASON["data"],
        "ugc_season": {
            **VIEW_SEASON["data"]["ugc_season"],
            "ep_count": 28,
            "sections": [
                {"episodes": VIEW_SEASON["data"]["ugc_season"]["sections"][0]["episodes"][:1]}
            ],
        },
    },
}

SEASON_ARCHIVES = {
    "code": 0,
    "message": "0",
    "data": {
        "meta": {
            "mid": 604003146,
            "season_id": 1783342,
            "name": "合集·你你你你要跳舞吗？和帕比一起跳舞吧！",
            "title": "你你你你要跳舞吗？和帕比一起跳舞吧！",
            "total": 3,
        },
        "page": {"page_num": 1, "page_size": 30, "total": 3},
        "archives": [
            {"bvid": "BV1MB4y1r7fu", "title": "帕梅拉 - 歌曲热身 心情加速器", "duration": 183},
            {"bvid": "BV1xK4y1R7fZ", "title": "帕梅拉 - 歌曲舞蹈训练", "duration": 149},
            {"bvid": "BV1De4y1K7rz", "title": "帕梅拉 - Ulala拉丁歌曲 舞蹈热身", "duration": 199},
        ],
    },
}

VIEW_PAGES = {
    "code": 0,
    "data": {
        "bvid": "BV1RA411n79f",
        "aid": 329458462,
        "title": "UG NX 12.0产品设计全套视频教程46例",
        "duration": 2255,
        "videos": 3,
        "owner": {"mid": 1, "name": "UG三维工作室"},
        "pages": [
            {"cid": 232396335, "page": 1, "part": "1 叶轮实体造型", "duration": 597},
            {"cid": 232398610, "page": 2, "part": "2 平口钳实体建模", "duration": 737},
            {"cid": 232400686, "page": 3, "part": "", "duration": 921},
        ],
    },
}

VIEW_SINGLE = {
    "code": 0,
    "data": {
        "bvid": "BV13c411d7xG",
        "aid": 280325145,
        "title": "【直播回放】帕梅拉中国行首次粉丝大会 2023年10月31日14点场",
        "duration": 4257,
        "videos": 1,
        "owner": {"mid": 604003146, "name": "帕梅拉PamelaReif"},
        "pages": [{"cid": 1, "page": 1, "part": "直播回放", "duration": 4257}],
    },
}

# 系列/列表 paging is {"num","size","total"} — NOT the season shape
SERIES_ARCHIVES = {
    "code": 0,
    "message": "0",
    "data": {
        "page": {"num": 1, "size": 30, "total": 1},
        "archives": [
            {
                "bvid": "BV13c411d7xG",
                "title": "【直播回放】帕梅拉中国行首次粉丝大会 2023年10月31日14点场",
                "duration": 4257,
            }
        ],
    },
}

SERIES_META = {
    "code": 0,
    "data": {"meta": {"series_id": 3728266, "mid": 604003146, "name": "直播回放", "total": 1}},
}

SEASONS_SERIES_LIST = {
    "code": 0,
    "data": {
        "items_lists": {
            "page": {"page_num": 1, "page_size": 20, "total": 2},
            "seasons_list": [{"meta": {"season_id": 1783342, "title": "你你你你要跳舞吗？"}}],
            "series_list": [{"meta": {"series_id": 3728266, "name": "直播回放"}}],
        }
    },
}

CARD = {"code": 0, "data": {"card": {"mid": 604003146, "name": "帕梅拉PamelaReif"}}}

FAV_LIST = {
    "code": 0,
    "message": "0",
    "data": {
        "has_more": False,
        "info": {"id": 3292793080, "title": "高数", "media_count": 3},
        "medias": [
            {"bvid": "BV1Sw411J7Zm", "type": 2, "title": "卷绩点有意义吗？", "duration": 608, "page": 1},
            # type 24 is a 合集 card, not something we can queue
            {"bvid": "BV1zz411z7zz", "type": 24, "title": "某个合集", "duration": 0, "page": 1},
            {"bvid": "BV1aa411a7aa", "type": 2, "title": "高数入门", "duration": 300, "page": 1},
        ],
    },
}

ERR_NOT_FOUND = {"code": -400, "message": "请求错误", "data": None}


def _router(routes: dict[str, dict], default: dict | None = None):
    """Patch the one network seam; match on a substring of the request URL."""

    def fake(url: str) -> dict:
        for needle, payload in routes.items():
            if needle in url:
                return payload
        if default is not None:
            return default
        raise AssertionError(f"unexpected request: {url}")

    return patch.object(b, "_api_get", side_effect=fake)


# ------------------------------------------------------------------- url parsing


def test_matches_bilibili_urls_only():
    assert b.matches("https://www.bilibili.com/video/BV1MB4y1r7fu/")
    assert b.matches("https://m.bilibili.com/video/BV1MB4y1r7fu")
    assert b.matches("https://b23.tv/aB3xY9")
    assert b.matches("https://space.bilibili.com/604003146/favlist?fid=3292793080")
    assert b.matches("BV1MB4y1r7fu")
    assert not b.matches("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert not b.matches("")


def test_native_id_strips_tracking_params():
    url = "https://www.bilibili.com/video/BV1MB4y1r7fu/?spm_id_from=333.1387.0.0&vd_source=abc"
    assert b.native_id_from_url(url) == "BV1MB4y1r7fu"


def test_native_id_keeps_page_but_normalizes_p1():
    assert b.native_id_from_url("https://www.bilibili.com/video/BV1MB4y1r7fu?p=3") == "BV1MB4y1r7fu?p=3"
    # p=1 is the same video as no p at all — one id, or the library holds it twice
    assert b.native_id_from_url("https://www.bilibili.com/video/BV1MB4y1r7fu?p=1") == "BV1MB4y1r7fu"


def test_native_id_from_b23_and_bare_ids():
    assert b.native_id_from_url("https://b23.tv/BV1MB4y1r7fu") == "BV1MB4y1r7fu"
    assert b.native_id_from_url("BV1MB4y1r7fu") == "BV1MB4y1r7fu"
    assert b.native_id_from_url("av599015384") == "av599015384"
    assert b.native_id_from_url("https://www.bilibili.com/video/av599015384") == "av599015384"
    assert b.native_id_from_url("https://www.bilibili.com/") is None


def test_watch_url_round_trip():
    for native in ("BV1MB4y1r7fu", "BV1MB4y1r7fu?p=3"):
        assert b.native_id_from_url(b.watch_url(native)) == native
    assert b.watch_url("BV1MB4y1r7fu") == "https://www.bilibili.com/video/BV1MB4y1r7fu"
    assert b.watch_url("BV1MB4y1r7fu?p=3") == "https://www.bilibili.com/video/BV1MB4y1r7fu?p=3"


# ----------------------------------------------------------------------- parsing


def test_season_episode_imports_the_whole_season():
    with _router({"web-interface/view": VIEW_SEASON}):
        r = b.parse_url("https://www.bilibili.com/video/BV1MB4y1r7fu/?spm_id_from=333.1387.0.0")
    assert r["type"] == "playlist"
    assert r["playlistId"] == "season:1783342"
    assert r["title"] == "你你你你要跳舞吗？和帕比一起跳舞吧！"
    assert [v["nativeId"] for v in r["videos"]] == ["BV1MB4y1r7fu", "BV1xK4y1R7fZ", "BV1De4y1K7rz"]
    assert [v["playlistIndex"] for v in r["videos"]] == [1, 2, 3]
    assert [v["durationSec"] for v in r["videos"]] == [183, 149, 199]
    assert all(v["id"] == "bili:" + v["nativeId"] for v in r["videos"])
    assert all(v["sourceName"] == "帕梅拉PamelaReif" for v in r["videos"])


def test_season_pages_when_sections_are_truncated():
    with _router({"web-interface/view": VIEW_SEASON_TRUNCATED, "seasons_archives_list": SEASON_ARCHIVES}):
        r = b.parse_url("https://www.bilibili.com/video/BV1MB4y1r7fu")
    assert len(r["videos"]) == 3
    assert r["playlistId"] == "season:1783342"


def test_season_title_drops_the_prefix():
    with _router({"seasons_archives_list": SEASON_ARCHIVES, "web-interface/card": CARD}):
        r = b.parse_url("https://space.bilibili.com/604003146/lists/1783342?type=season")
    # seasons_series_list reports "合集·…" while view reports it bare; one name only
    assert r["title"] == "你你你你要跳舞吗？和帕比一起跳舞吧！"
    assert r["videos"][0]["sourceName"] == "帕梅拉PamelaReif"


def test_multi_page_video_becomes_a_pages_playlist():
    with _router({"web-interface/view": VIEW_PAGES}):
        r = b.parse_url("https://www.bilibili.com/video/BV1RA411n79f")
    assert r["type"] == "playlist"
    assert r["playlistId"] == "pages:BV1RA411n79f"
    assert [v["nativeId"] for v in r["videos"]] == [
        "BV1RA411n79f",
        "BV1RA411n79f?p=2",
        "BV1RA411n79f?p=3",
    ]
    assert [v["durationSec"] for v in r["videos"]] == [597, 737, 921]
    assert [v["playlistIndex"] for v in r["videos"]] == [1, 2, 3]
    assert r["videos"][0]["title"] == "1 叶轮实体造型"
    # an empty 分P name says nothing, so fall back to the video title
    assert r["videos"][2]["title"] == "UG NX 12.0产品设计全套视频教程46例"


def test_plain_single_video():
    with _router({"web-interface/view": VIEW_SINGLE}):
        r = b.parse_url("https://www.bilibili.com/video/BV13c411d7xG?p=1")
    assert r["type"] == "video"
    assert r["playlistId"] is None
    assert len(r["videos"]) == 1
    v = r["videos"][0]
    assert v["id"] == "bili:BV13c411d7xG"
    assert v["durationSec"] == 4257
    assert v["url"] == "https://www.bilibili.com/video/BV13c411d7xG"
    assert v["playlistId"] is None


def test_series_url_uses_the_series_endpoint():
    with _router({"series/archives": SERIES_ARCHIVES, "series/series": SERIES_META, "web-interface/card": CARD}):
        r = b.parse_url("https://space.bilibili.com/604003146/lists/3728266?type=series")
    assert r["playlistId"] == "series:3728266"
    assert r["title"] == "直播回放"
    assert [v["nativeId"] for v in r["videos"]] == ["BV13c411d7xG"]
    assert r["videos"][0]["durationSec"] == 4257


def test_bare_list_url_asks_which_flavour_the_sid_is():
    # seasons_archives_list ignores mid and would answer for a stranger's season,
    # so an unlabelled /list/ URL must be disambiguated, not probed.
    routes = {
        "seasons_series_list": SEASONS_SERIES_LIST,
        "series/archives": SERIES_ARCHIVES,
        "series/series": SERIES_META,
        "web-interface/card": CARD,
    }
    with _router(routes):
        r = b.parse_url("https://www.bilibili.com/list/604003146?sid=3728266")
    assert r["playlistId"] == "series:3728266"

    with _router({**routes, "seasons_archives_list": SEASON_ARCHIVES}):
        r = b.parse_url("https://www.bilibili.com/list/604003146?sid=1783342")
    assert r["playlistId"] == "season:1783342"


def test_favlist_url():
    for url in (
        "https://space.bilibili.com/312566523/favlist?fid=3292793080&ftype=create",
        "https://www.bilibili.com/medialist/detail/ml3292793080",
    ):
        with _router({"fav/resource/list": FAV_LIST}):
            r = b.parse_url(url)
        assert r["type"] == "playlist"
        assert r["playlistId"] == "fav:3292793080"
        assert r["title"] == "高数"
        # the type 24 合集 card is not playable and must be dropped
        assert [v["nativeId"] for v in r["videos"]] == ["BV1Sw411J7Zm", "BV1aa411a7aa"]
        assert [v["playlistIndex"] for v in r["videos"]] == [1, 2]
        assert r["videos"][0]["sourceName"] == "高数"


# ------------------------------------------------------------------------ errors


def test_non_zero_code_raises_with_bilibilis_message():
    with _router({"web-interface/view": ERR_NOT_FOUND}):
        try:
            b.parse_url("https://www.bilibili.com/video/BV1zzzzzzzzz")
        except ParseError as e:
            assert str(e) == "请求错误"
        else:
            raise AssertionError("expected ParseError")


def test_unrecognizable_url_raises():
    with _router({}, default=ERR_NOT_FOUND):
        try:
            b.parse_url("https://www.bilibili.com/")
        except ParseError as e:
            assert "识别" in str(e)
        else:
            raise AssertionError("expected ParseError")


# --------------------------------------------------------------- enrich_durations


def test_enrich_durations_fills_only_the_gaps():
    with _router({"web-interface/view": VIEW_PAGES}):
        parsed = b.parse_url("https://www.bilibili.com/video/BV1RA411n79f")["videos"]
    stripped = [dict(v, durationSec=None) for v in parsed]
    stripped[1]["durationSec"] = 999  # already known, must be left alone

    with _router({"web-interface/view": VIEW_PAGES}) as m:
        out = b.enrich_durations(stripped)
    assert [v["durationSec"] for v in out] == [597, 999, 921]
    assert m.call_count == 1  # one view per bvid, deduped across 分P
    assert [v["durationSec"] for v in stripped] == [None, 999, None]  # input untouched


def test_enrich_durations_respects_limit_and_survives_failure():
    missing = [
        dict(v, durationSec=None)
        for v in b._pages_playlist(VIEW_PAGES["data"])["videos"]  # noqa: SLF001
    ]
    with _router({"web-interface/view": VIEW_PAGES}):
        out = b.enrich_durations(missing, limit=1)
    assert [v["durationSec"] for v in out] == [597, None, None]

    with _router({"web-interface/view": ERR_NOT_FOUND}):
        out = b.enrich_durations(missing)
    assert [v["durationSec"] for v in out] == [None, None, None]


def test_user_agent_is_honest_not_a_browser():
    """
    A Chrome UA from a datacenter IP is what bilibili's 风控 blocks.

    Both ``Python-urllib/3.x`` and a Chrome UA get 412 from the VPS; an honest
    ForgeBoard UA gets 200 there and from a home network. This test exists
    because a browser UA *works locally*, so the regression would otherwise only
    show up in production.
    """
    ua = b._HEADERS["User-Agent"]
    assert "ForgeBoard" in ua
    assert "urllib" not in ua.lower()
    for token in ("Mozilla", "AppleWebKit", "Chrome", "Safari", "Gecko"):
        assert token not in ua, f"browser UA token {token!r} is blocked from the VPS"
    assert b._HEADERS["Referer"] == "https://www.bilibili.com"


# ------------------------------------------------------ §7 风控降级 (P2b-0.3 D6)
#
# The only tests in this file that run *through* ``_api_get`` instead of patching
# it: the whole question here is which exception out of the network becomes which
# message, so the seam under test is ``urlopen`` / ``build_opener`` itself.

BLOCKED = "B 站解析在当前部署环境不可用（IP 被风控拦截），请改用 YouTube 链接"
ERR_FENGKONG = {"code": -352, "message": "风控校验失败", "data": None}

_VIEW_URL = "https://api.bilibili.com/x/web-interface/view?bvid=BV13c411d7xG"


def _http_error(code: int, location: str | None = None) -> HTTPError:
    """A real HTTPError, optionally carrying the ``Location`` a 302 would."""
    headers = email.message.Message()
    if location:
        headers["Location"] = location
    return HTTPError(_VIEW_URL, code, "error", headers, io.BytesIO(b""))


class _Response:
    """The bare minimum of what ``urlopen`` returns, usable as a context manager."""

    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _opener_raising(exc):
    """``_resolve_short`` opens its own opener, so ``urlopen`` is the wrong seam."""

    class _Opener:
        def open(self, *args, **kwargs):
            raise exc

    return patch.object(b, "build_opener", new=lambda *a, **kw: _Opener())


def _message_of(fn) -> str:
    try:
        fn()
    except ParseError as e:
        return str(e)
    raise AssertionError("expected a ParseError")


def test_a_412_says_the_deployment_is_blocked_not_that_the_request_failed():
    """412 is what a datacenter IP gets back from every bilibili endpoint."""
    with patch.object(b, "urlopen", side_effect=_http_error(412)):
        assert _message_of(lambda: b._api_get(_VIEW_URL)) == BLOCKED
    assert b._BLOCKED_MSG == BLOCKED  # the copy is fixed; changing it is a UX decision


def test_an_html_body_instead_of_json_reads_as_the_same_ip_block():
    """A body that is not JSON is the 风控 page, not a parsing accident."""
    html = "<!DOCTYPE html><html><body>风控校验</body></html>".encode()
    with patch.object(b, "urlopen", return_value=_Response(html)):
        assert _message_of(lambda: b._api_get(_VIEW_URL)) == BLOCKED


def test_other_failures_still_blame_themselves_and_not_the_ip_block():
    """The verdict stays narrow, or a real bilibili outage hides behind it forever."""
    for exc in (_http_error(500), _http_error(403), URLError("timed out"), TimeoutError()):
        with patch.object(b, "urlopen", side_effect=exc):
            msg = _message_of(lambda: b._api_get(_VIEW_URL))
        assert msg.startswith("B 站接口请求失败: "), msg
        assert msg != BLOCKED


def test_code_352_keeps_bilibilis_own_message_instead_of_the_block_copy():
    """§7.1: a fresh -352 is a new unknown bug; dressing it as a known limitation
    would make sure nobody ever looks at it again."""
    with patch.object(b, "urlopen", return_value=_Response(json.dumps(ERR_FENGKONG).encode())):
        msg = _message_of(lambda: b.parse_url("https://www.bilibili.com/video/BV13c411d7xG"))
    assert msg == "风控校验失败"
    assert msg != BLOCKED


def test_short_link_with_a_location_resolves_even_while_we_are_blocked():
    """The 302 arrives as an HTTPError; reading its Location must win over the
    风控 verdict, or every b23.tv link breaks the day bilibili starts 412-ing us."""
    real = "https://www.bilibili.com/video/BV13c411d7xG"
    with _opener_raising(_http_error(412, location=real)):
        assert b._resolve_short("https://b23.tv/aB3xY9") == real


def test_short_link_without_a_location_falls_back_to_the_block_message():
    with _opener_raising(_http_error(412)):
        assert _message_of(lambda: b._resolve_short("https://b23.tv/aB3xY9")) == BLOCKED


def test_short_link_failing_for_any_other_reason_still_says_so():
    with _opener_raising(URLError("timed out")):
        msg = _message_of(lambda: b._resolve_short("https://b23.tv/aB3xY9"))
    assert msg.startswith("短链解析失败: ")
    assert msg != BLOCKED


def test_a_healthy_200_is_unchanged_which_is_the_whole_point_at_home():
    """No config switch: the verdict is read off the response, and a home network
    never 412s. Local behaviour must not move by one character."""
    body = json.dumps(VIEW_SINGLE).encode()
    with patch.object(b, "urlopen", return_value=_Response(body)):
        r = b.parse_url("https://www.bilibili.com/video/BV13c411d7xG")
    assert r["type"] == "video"
    assert r["videos"][0]["id"] == "bili:BV13c411d7xG"
    assert r["videos"][0]["durationSec"] == 4257
