"""哔哩哔哩 provider — talks to bilibili's own web JSON APIs, no yt-dlp.

yt-dlp is an order of magnitude slower than these endpoints, which hand us
title + duration for a whole 合集 in one round trip.

Two gotchas that are load-bearing and easy to "clean up" by accident:

* The User-Agent must be honest and must not be ``Python-urllib/3.x``. Both a
  urllib UA *and* a Chrome UA get 412 from our VPS; ``ForgeBoard/1.0`` gets 200
  there and at home, 10/10 tries each. A datacenter IP claiming to be Chrome
  with no cookies is exactly what the 风控 looks for, so pretending to be a
  browser is worse than saying what we are. Do not "fix" this back to a
  browser UA — it passes from a home IP and fails in production.
* ``seasons_archives_list`` answers ``-352`` (风控) without a ``Referer``, while
  ``web-interface/view`` does not care. Send the Referer everywhere.

Creator playlists come in two flavours with different endpoints and *different
paging shapes*: 合集 (season, ``page.total``) and 系列/列表 (series,
``page.num/size/total``). Both are namespaced into ``playlistId`` so a season id
and a series id can never collide.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from app.providers.base import ParseError, TimeBudget, normalize_video

PROVIDER_ID = "bili"
PROVIDER_NAME = "哔哩哔哩"

_TIMEOUT = 15
_HEADERS = {
    "User-Agent": "ForgeBoard/1.0 (+https://workout.251125.xyz)",
    "Referer": "https://www.bilibili.com",
}

_API = "https://api.bilibili.com"
_PAGE_SIZE = 30
_FAV_PAGE_SIZE = 20
_MAX_PAGES = 60  # a 1800-item 收藏夹 is already absurd; stop rather than loop forever

# The page cap and the time cap catch different failures, so both stay: the page
# cap stops a *runaway* loop, this stops a *slow* one. 60 pages answer in ~20
# seconds normally (~0.4s a page) and in 900 seconds when every one of them hits
# the 15s timeout, and the page cap cannot tell those apart. 120 seconds holds
# ~8 timed-out pages or ~300 normal ones.
_PAGING_BUDGET_SEC = 120
_PAGING_TIMEOUT_MSG = "B 站列表翻页超时，列表可能不完整，请稍后重试"
_FAV_TIMEOUT_MSG = "B 站收藏夹翻页超时，列表可能不完整，请稍后重试"
_LIST_KIND_TIMEOUT_MSG = "B 站列表类型判定超时，无法确定这是合集还是系列，请稍后重试"

# What the 风控 wall looks like from a datacenter IP, in the user's words. Not a
# generic "request failed": from the VPS *every* bilibili request ends here, so
# the only useful thing to say is "use a YouTube link instead".
_BLOCKED_MSG = "B 站解析在当前部署环境不可用（IP 被风控拦截），请改用 YouTube 链接"

_BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")
_AV_RE = re.compile(r"av([1-9][0-9]*)", re.IGNORECASE)
_HOSTS = ("bilibili.com", "b23.tv", "bili2233.cn")
_SHORT_HOSTS = _HOSTS[1:]
_VIDEO_HOSTS = ("bilibili.com", "www.bilibili.com", "m.bilibili.com")
_WEB_HOSTS = (*_VIDEO_HOSTS, "space.bilibili.com", *_SHORT_HOSTS)
_BAD_LINK = "无法从链接中识别 B 站视频或列表，请复制视频、合集或系列页链接"
_BAD_LIST = "B 站列表不完整，请稍后重试"
_BAD_IDENTITY = "无法核实 B 站列表的类型或归属，请复制明确的合集或系列页链接"
_BAD_PART = "链接指定的分 P 无效或不存在"

# 合集 titles arrive bare from web-interface/view but prefixed from
# seasons_series_list — strip so one season never gets two names.
_TITLE_PREFIXES = ("合集·", "系列·")


# --------------------------------------------------------------------------- http


def _is_ip_blocked(e: BaseException) -> bool:
    """Is this failure the IP-level 风控 wall, rather than an ordinary error?

    Only the two shapes measured from the VPS count:

    * HTTP 412 — what bilibili answers a blocked IP on every endpoint.
    * a body that is not JSON — the 风控 HTML page served in place of the API
      response, which ``json.loads`` reports as a ``ValueError``.

    Deliberately narrow. A timeout or a 500 is bilibili having a bad day and
    must keep saying so; calling those "your deployment is blocked" would hide
    real outages behind a known limitation. Note ``-352`` is *not* here — see
    the plan §7.1: it arrives inside a perfectly good HTTP 200 JSON body and
    keeps flowing through :func:`_api_data` with bilibili's own message.
    """
    if isinstance(e, HTTPError):
        return e.code == 412
    return isinstance(e, ValueError)  # body was not JSON -> a 风控 HTML page


def _api_get(url: str) -> dict[str, Any]:
    """The one network seam. Tests monkeypatch this; nothing else does IO."""
    try:
        with urlopen(Request(url, headers=_HEADERS), timeout=_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except (OSError, ValueError) as e:  # URLError/HTTPError/timeout/bad JSON
        if _is_ip_blocked(e):
            raise ParseError(_BLOCKED_MSG) from e
        raise ParseError(f"B 站接口请求失败: {e}") from e


def _api_data(url: str) -> dict[str, Any]:
    """``code != 0`` is a failure even on HTTP 200; bilibili's own 中文 message
    is the most useful thing we can put in front of the user."""
    payload = _api_get(url)
    if not isinstance(payload, dict):
        raise ParseError("B 站接口数据格式异常")
    code = payload.get("code")
    if code != 0:
        raise ParseError(str(payload.get("message") or "").strip() or f"B 站返回错误 {code}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ParseError("B 站接口数据格式异常")
    return data


def _resolve_short(url: str) -> str:
    """b23.tv/<opaque> -> the real /video/BV… URL, read off the 302 Location.

    Following the redirect is pointless: the HTML page 412s us anyway.
    """
    class _NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
            return None

    try:
        with build_opener(_NoRedirect).open(Request(url, headers=_HEADERS), timeout=_TIMEOUT) as r:
            return r.headers.get("Location") or url
    except OSError as e:
        # A 302 arrives here as an error, and its Location is the answer we came
        # for — so the happy path must be tried *before* any 风控 verdict, or
        # every b23.tv link breaks the moment bilibili starts 412-ing us.
        loc = getattr(e, "headers", None) and e.headers.get("Location")
        if loc:
            return loc
        if _is_ip_blocked(e):
            raise ParseError(_BLOCKED_MSG) from e
        raise ParseError(f"短链解析失败: {e}") from e


# ---------------------------------------------------------------------------- urls


@dataclass(frozen=True)
class _Link:
    native: str = ""
    kind: str = ""  # season, series, list (untyped), or fav
    mid: str = ""
    sid: str = ""
    short_url: str = ""
    explicit_part: bool = False


def _positive_id(value: str) -> bool:
    return bool(re.fullmatch(r"[1-9][0-9]*", value))


def _input_url(text: str) -> str:
    """Accept one link or one share message containing a single HTTP(S) URL."""
    text = (text or "").strip()
    if not text:
        raise ParseError("URL 为空")
    if _BV_RE.fullmatch(text) or _AV_RE.fullmatch(text):
        return watch_url(text)
    if text.partition("/")[0].lower() in _WEB_HOSTS:
        return "https://" + text
    links = re.findall(r"https?://[^\s<>\"'【】《》「」，。！？、]+", text, re.I)
    if len(links) != 1:
        raise ParseError(_BAD_LINK)
    return links[0]


def _read_url(url: str) -> _Link:
    """Only validated path/query fields may select an API endpoint or video."""
    if re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ParseError(_BAD_LINK)
    try:
        u = urlsplit(url)
    except ValueError as exc:
        raise ParseError(_BAD_LINK) from exc
    # Compare the whole authority. Credentials, ports and suffix lookalikes
    # never reach the short-link opener.
    host = u.netloc.lower()
    if u.scheme not in ("http", "https") or host not in _WEB_HOSTS:
        raise ParseError(_BAD_LINK)
    path = u.path.removesuffix("/")
    query = parse_qs(u.query, keep_blank_values=True)
    params = {}
    for key in ("p", "bvid", "type", "sid", "fid", "media_id"):
        if key in query:
            if len(query[key]) != 1:
                raise ParseError(_BAD_LINK)
            params[key] = query[key][0]

    part = params.get("p", "1")
    if not re.fullmatch(r"[0-9]{1,9}", part) or int(part) < 1:
        raise ParseError(_BAD_PART)
    suffix = f"?p={int(part)}" if int(part) > 1 else ""
    bvid = params.get("bvid", "")
    if "bvid" in params and not _BV_RE.fullmatch(bvid):
        raise ParseError(_BAD_LINK)
    if host in _SHORT_HOSTS:
        if not re.fullmatch(r"/[A-Za-z0-9_-]+", path):
            raise ParseError(_BAD_LINK)
        query_string = "?" + urlencode(params) if params else ""
        native = path[1:] + suffix if _BV_RE.fullmatch(path[1:]) else ""
        return _Link(native=native, short_url=f"https://{host}{path}{query_string}")

    if host in _VIDEO_HOSTS:
        match = re.fullmatch(r"/video/([^/]+)", path)
        if match:
            native = match[1]
            if _AV_RE.fullmatch(native):
                native = native.lower()
            elif not _BV_RE.fullmatch(native) or (bvid and bvid != native):
                raise ParseError(_BAD_LINK)
            return _Link(native=native + suffix, explicit_part="p" in params)

    mid = sid = kind = ""
    if host == "space.bilibili.com":
        listing = re.fullmatch(r"/([0-9]+)/lists(?:/([0-9]+))?", path)
        channel = re.fullmatch(r"/([0-9]+)/channel/(collectiondetail|seriesdetail)", path)
        fav = re.fullmatch(r"/([0-9]+)/favlist", path)
        if listing:
            mid, sid = listing.groups()
            if sid and "sid" in params and sid != params["sid"]:
                raise ParseError(_BAD_LINK)
            sid = sid or params.get("sid", "")
            kind = params.get("type", "list")
        elif channel:
            mid, sid = channel[1], params.get("sid", "")
            kind = "season" if channel[2] == "collectiondetail" else "series"
        elif fav:
            mid, sid, kind = fav[1], params.get("fid", params.get("media_id", "")), "fav"
    elif host in _VIDEO_HOSTS:
        listing = re.fullmatch(r"/list/([0-9]+)", path)
        fav = re.fullmatch(r"/(?:medialist/(?:detail|play)|list)/ml([0-9]+)", path)
        if listing:
            mid, sid, kind = listing[1], params.get("sid", ""), params.get("type", "list")
        elif fav:
            sid, kind = fav[1], "fav"

    if not _positive_id(sid) or (mid and not _positive_id(mid)):
        raise ParseError(_BAD_LINK)
    if kind != "fav" and (kind not in ("list", "season", "series")
                          or ("type" in params and params["type"] not in ("season", "series"))
                          or ("type" in params and params["type"] != kind)):
        raise ParseError(_BAD_IDENTITY)
    if "p" in params and not bvid:
        raise ParseError(_BAD_PART)
    return _Link(native=bvid + suffix if bvid else "", kind=kind, mid=mid, sid=sid,
                 explicit_part="p" in params)


def _resolve_link(text: str) -> _Link:
    link = _read_url(_input_url(text))
    seen = set()
    while link.short_url:
        url = link.short_url
        if url in seen or len(seen) >= 3:
            raise ParseError("短链跳转异常，请复制视频或列表页链接")
        seen.add(url)
        location = _resolve_short(url)
        link = _read_url(urljoin(url, location))
    return link


def matches(url: str) -> bool:
    try:
        _read_url(_input_url(url))
        return True
    except ParseError:
        return False


def native_id_from_url(url: str) -> str | None:
    """Offline lookup. Opaque short codes and list-only URLs have no video key."""
    try:
        return _read_url(_input_url(url)).native or None
    except ParseError:
        return None


def watch_url(native_id: str) -> str:
    return f"https://www.bilibili.com/video/{native_id}"


def _split_page(native_id: str) -> tuple[str, int]:
    """``"BV1x?p=3"`` -> ``("BV1x", 3)``."""
    bvid, _, q = (native_id or "").partition("?")
    page = parse_qs(q).get("p", ["1"])[0]
    return bvid, int(page) if page.isdigit() else 1


def _season_archives(mid: str | int, sid: str | int) -> tuple[str, list[dict[str, Any]]]:
    return _archive_pages("season", mid, sid)


def _series_archives(mid: str | int, sid: str | int) -> tuple[str, list[dict[str, Any]]]:
    return _archive_pages("series", mid, sid)


def _clean_title(title: str) -> str:
    title = (title or "").strip()
    for prefix in _TITLE_PREFIXES:
        if title.startswith(prefix):
            return title[len(prefix) :].strip()
    return title


# ------------------------------------------------------------------------ fetching


def _view(native_id: str) -> dict[str, Any]:
    bvid, _ = _split_page(native_id)
    key = f"aid={bvid[2:]}" if bvid.lower().startswith("av") else f"bvid={bvid}"
    return _api_data(f"{_API}/x/web-interface/view?{key}")


def _upper_name(mid: str | int) -> str:
    """UP 主 name for a season/series URL, where no video told us the owner."""
    try:
        data = _api_data(f"{_API}/x/web-interface/card?mid={mid}")
    except ParseError:
        return ""
    return ((data.get("card") or {}).get("name") or "").strip()


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _archive_bvid(archive: dict[str, Any]) -> str:
    bvid = archive.get("bvid") or archive.get("bv_id")
    if not isinstance(bvid, str) or not _BV_RE.fullmatch(bvid):
        raise ParseError(_BAD_LIST)
    return bvid


def _check_identity(meta: dict[str, Any], mid: str | int, key: str, sid: str | int) -> None:
    if str(meta.get("mid")) != str(mid) or str(meta.get(key)) != str(sid):
        raise ParseError(_BAD_IDENTITY)


def _archive_pages(kind: str, mid: str | int, sid: str | int) -> tuple[str, list[dict[str, Any]]]:
    """Publish only a stable total of unique videos from one verified source."""
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    total = None
    title = ""
    archives = []
    seen = set()
    if kind == "series":
        meta = _api_data(f"{_API}/x/series/series?series_id={sid}").get("meta") or {}
        _check_identity(meta, mid, "series_id", sid)
        total = _count(meta.get("total"))
        title = _clean_title(meta.get("name") or "")

    for number in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_PAGING_TIMEOUT_MSG)
        if kind == "season":
            url = (f"{_API}/x/polymer/web-space/seasons_archives_list?mid={mid}&season_id={sid}"
                   f"&sort_reverse=false&page_num={number}&page_size={_PAGE_SIZE}")
        else:
            url = (f"{_API}/x/series/archives?mid={mid}&series_id={sid}"
                   f"&only_normal=true&sort=desc&pn={number}&ps={_PAGE_SIZE}")
        data = _api_data(url)
        if budget.expired():
            raise ParseError(_PAGING_TIMEOUT_MSG)
        meta = data.get("meta") or {}
        if kind == "season":
            _check_identity(meta, mid, "season_id", sid)
            title = title or _clean_title(meta.get("title") or meta.get("name") or "")
        page = data.get("page") or {}
        page_number = page.get("page_num" if kind == "season" else "num", number)
        if page_number != number:
            raise ParseError(_BAD_LIST)
        for advertised in (meta.get("total"), page.get("total")):
            if advertised is None:
                continue
            if _count(advertised) is None or (total is not None and advertised != total):
                raise ParseError(_BAD_LIST)
            total = advertised
        batch = data.get("archives")
        if total is None or not isinstance(batch, list):
            raise ParseError(_BAD_LIST)
        for archive in batch:
            if not isinstance(archive, dict):
                raise ParseError(_BAD_LIST)
            bvid = _archive_bvid(archive)
            if bvid in seen:
                raise ParseError(_BAD_LIST)
            seen.add(bvid)
            archives.append(archive)
        if len(archives) == total:
            return title, archives
        if not batch or len(archives) > total:
            raise ParseError(_BAD_LIST)
    raise ParseError(_BAD_LIST)


# ------------------------------------------------------------------------- parsing


def _archives_playlist(
    playlist_id: str,
    title: str,
    url: str,
    archives: list[dict[str, Any]],
    source_name: str,
) -> dict[str, Any]:
    videos = []
    for i, a in enumerate(archives, start=1):
        bvid = _archive_bvid(a)
        videos.append(
            normalize_video(
                PROVIDER_ID,
                bvid,
                _clean_title(a.get("title") or ""),
                url=watch_url(bvid),
                duration_sec=a.get("duration"),
                playlist_id=playlist_id,
                source_name=source_name,
                playlist_index=i,
            )
        )
    return {
        "type": "playlist",
        "playlistId": playlist_id,
        "title": title or playlist_id,
        "url": url,
        "videos": videos,
    }


def _list_kind(mid: str, sid: str) -> str:
    """An untyped SID is ambiguous even if its first match is on page one."""
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    found = set()
    seen = set()
    expected = None
    for number in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_LIST_KIND_TIMEOUT_MSG)
        data = _api_data(
            f"{_API}/x/polymer/web-space/seasons_series_list?mid={mid}"
            f"&page_num={number}&page_size=20"
        )
        if budget.expired():
            raise ParseError(_LIST_KIND_TIMEOUT_MSG)
        lists = data.get("items_lists") or {}
        page = lists.get("page") or {}
        total = _count(page.get("total"))
        if total is None or (expected is not None and total != expected):
            raise ParseError(_BAD_IDENTITY)
        expected = total
        for kind, key in (("season", "seasons_list"), ("series", "series_list")):
            for item in lists.get(key) or []:
                meta = item.get("meta") or {}
                identity = str(meta.get(kind + "_id", ""))
                if not _positive_id(identity) or str(meta.get("mid", mid)) != mid:
                    raise ParseError(_BAD_IDENTITY)
                if (kind, identity) in seen:
                    raise ParseError(_BAD_IDENTITY)
                seen.add((kind, identity))
                if identity == sid:
                    found.add(kind)
        if len(seen) == total:
            if len(found) > 1:
                raise ParseError(_BAD_IDENTITY)
            return next(iter(found), "")
        if len(seen) > total or not (lists.get("seasons_list") or lists.get("series_list")):
            raise ParseError(_BAD_IDENTITY)
    raise ParseError(_BAD_IDENTITY)


def _parse_list(link: _Link, owner: str = "") -> dict[str, Any]:
    if link.kind == "fav":
        return _parse_fav(link.sid, link.mid)
    kind = _list_kind(link.mid, link.sid) if link.kind == "list" else link.kind
    if kind not in ("season", "series"):
        raise ParseError(_BAD_IDENTITY)
    title, archives = _archive_pages(kind, link.mid, link.sid)
    return _archives_playlist(
        f"{kind}:{link.sid}", title,
        f"https://space.bilibili.com/{link.mid}/lists/{link.sid}?type={kind}",
        archives, owner or _upper_name(link.mid),
    )


def _parse_fav(media_id: str, mid: str = "") -> dict[str, Any]:
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    title, archives = "", []
    seen = set()
    total = None
    for pn in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_FAV_TIMEOUT_MSG)
        data = _api_data(
            f"{_API}/x/v3/fav/resource/list?media_id={media_id}&pn={pn}&ps={_FAV_PAGE_SIZE}"
        )
        if budget.expired():
            raise ParseError(_FAV_TIMEOUT_MSG)
        info = data.get("info") or {}
        if str(info.get("id")) != media_id:
            raise ParseError(_BAD_IDENTITY)
        owner = (info.get("upper") or {}).get("mid")
        if mid and owner is not None and str(owner) != mid:
            raise ParseError(_BAD_IDENTITY)
        title = title or (info.get("title") or "").strip()
        if "media_count" in info:
            count = _count(info["media_count"])
            if count is None or (total is not None and total != count):
                raise ParseError(_BAD_LIST)
            total = count
        batch = data.get("medias")
        if batch is None and total == 0:
            batch = []
        if not isinstance(batch, list):
            raise ParseError(_BAD_LIST)
        for media in batch:
            if not isinstance(media, dict):
                raise ParseError(_BAD_LIST)
            if media.get("type") == 2:
                entry_id = _archive_bvid(media)
                archives.append(media)
            else:
                # Mixed favourites count non-video cards in media_count.
                entry_id = media.get("id") or media.get("bvid") or media.get("bv_id")
            key = (media.get("type"), entry_id)
            if not entry_id or key in seen:
                raise ParseError(_BAD_LIST)
            seen.add(key)
        more = data.get("has_more")
        if more is False:
            if total is not None and len(seen) != total:
                raise ParseError(_BAD_LIST)
            return _archives_playlist(
                f"fav:{media_id}", title or f"收藏夹 {media_id}",
                f"https://www.bilibili.com/medialist/detail/ml{media_id}", archives, title,
            )
        if more is not True or not batch or (total is not None and len(seen) >= total):
            raise ParseError(_BAD_LIST)
    raise ParseError(_BAD_LIST)


def _season_from_view(data: dict[str, Any]) -> dict[str, Any] | None:
    season = data.get("ugc_season") or {}
    if not season:
        return None
    mid = str((data.get("owner") or {}).get("mid", ""))
    sid = str(season.get("id", ""))
    if not _positive_id(sid) or not _positive_id(mid) or str(season.get("mid", mid)) != mid:
        raise ParseError(_BAD_IDENTITY)
    owner = (data.get("owner") or {}).get("name") or ""
    expected = _count(season.get("ep_count"))
    episodes = [e for section in season.get("sections") or [] for e in section.get("episodes") or []]
    ids = [e.get("bvid") for e in episodes]
    # A view can inline only the first section. A complete, unique inline
    # roster containing this BV avoids a second lookup for small seasons.
    if (len(episodes) == expected and data["bvid"] in ids
            and all(isinstance(i, str) and _BV_RE.fullmatch(i) for i in ids)
            and len(set(ids)) == expected):
        flat = [
            {"bvid": e["bvid"], "title": e.get("title") or (e.get("arc") or {}).get("title"),
             "duration": (e.get("arc") or {}).get("duration")}
            for e in episodes
        ]
        return _archives_playlist(
            f"season:{sid}", _clean_title(season.get("title") or ""),
            f"https://space.bilibili.com/{mid}/lists/{sid}?type=season", flat, owner,
        )
    result = _parse_list(_Link(kind="season", mid=mid, sid=sid), owner)
    if not any(v["nativeId"] == data["bvid"] for v in result["videos"]):
        raise ParseError(_BAD_IDENTITY)
    return result


def _part_video(data: dict[str, Any], page: dict[str, Any], playlist_id: str | None,
                repeated_titles: set[str]) -> dict[str, Any]:
    number = page["page"]
    bvid = data["bvid"]
    native = bvid if number == 1 else f"{bvid}?p={number}"
    part = (page.get("part") or "").strip()
    title = part if part and part not in repeated_titles else _clean_title(data.get("title") or "")
    return normalize_video(
        PROVIDER_ID, native, title, url=watch_url(native), duration_sec=page.get("duration"),
        source_name=(data.get("owner") or {}).get("name") or "",
        playlist_id=playlist_id, playlist_index=number if playlist_id else None,
    )


def _repeated_titles(pages: list[dict[str, Any]]) -> set[str]:
    seen, repeated = set(), set()
    for page in pages:
        title = (page.get("part") or "").strip()
        if title in seen:
            repeated.add(title)
        seen.add(title)
    return repeated


def _pages_playlist(data: dict[str, Any]) -> dict[str, Any]:
    pages = data.get("pages") or []
    total = _count(data.get("videos"))
    if len(pages) != total or not all(p.get("page") == n for n, p in enumerate(pages, 1)):
        raise ParseError(_BAD_LIST)
    bvid = data["bvid"]
    playlist_id = f"pages:{bvid}"
    repeated = _repeated_titles(pages)
    return {
        "type": "playlist", "playlistId": playlist_id, "title": _clean_title(data.get("title") or ""),
        "url": watch_url(bvid), "videos": [_part_video(data, p, playlist_id, repeated) for p in pages],
    }


def _video_data(native: str) -> dict[str, Any]:
    base, _ = _split_page(native)
    data = _view(base)
    bvid = data.get("bvid")
    if not isinstance(bvid, str) or not _BV_RE.fullmatch(bvid):
        raise ParseError("无法核实 B 站视频 ID")
    if (base.startswith("av") and str(data.get("aid")) != base[2:]) or (
            base.startswith("BV") and base != bvid):
        raise ParseError("B 站返回的视频与链接不符")
    return data


def _exact_video(data: dict[str, Any], native: str) -> dict[str, Any]:
    _, number = _split_page(native)
    pages = data.get("pages") or []
    total = _count(data.get("videos"))
    if total is not None and number > total:
        raise ParseError(_BAD_PART)
    if number > 1 or len(pages) > 1 or (total or 0) > 1:
        selected = [p for p in pages if p.get("page") == number]
        if len(selected) != 1:
            raise ParseError(_BAD_PART)
        video = _part_video(data, selected[0], None, _repeated_titles(pages))
    else:
        bvid = data["bvid"]
        video = normalize_video(
            PROVIDER_ID, bvid, _clean_title(data.get("title") or ""), url=watch_url(bvid),
            duration_sec=data.get("duration"), source_name=(data.get("owner") or {}).get("name") or "",
        )
    return {"type": "video", "playlistId": None, "title": video["title"],
            "url": video["url"], "videos": [video]}


def _collection(link: _Link, data: dict[str, Any]) -> dict[str, Any] | None:
    if link.kind:
        result = _parse_list(link)
        if not any(v["nativeId"] == data["bvid"] for v in result["videos"]):
            raise ParseError(_BAD_IDENTITY)
        return result
    multipart = (data.get("videos") or 0) > 1 or len(data.get("pages") or []) > 1
    if link.explicit_part and multipart:
        return _pages_playlist(data)
    return _season_from_view(data) or (_pages_playlist(data) if multipart else None)


def parse_video_url(url: str) -> dict[str, Any]:
    """Exact lookup for adding one video or replacing a scheduled workout."""
    link = _resolve_link(url)
    if not link.native:
        raise ParseError("此链接指向列表，请复制具体视频的链接")
    return _exact_video(_video_data(link.native), link.native)


def preview_url(url: str) -> dict[str, Any]:
    """Default to the linked video. Attach a collection only after verification."""
    link = _resolve_link(url)
    if not link.native:
        return _parse_list(link)
    try:
        data = _video_data(link.native)
    except ParseError:
        if link.kind and not link.explicit_part:
            return _parse_list(link)
        raise
    result = _exact_video(data, link.native)
    try:
        collection = _collection(link, data)
    except ParseError:
        return result
    if collection is not None:
        result["collection"] = collection
    return result


def parse_url(url: str) -> dict[str, Any]:
    """Legacy collection-first parsing, including all-parts playlist sync."""
    link = _resolve_link(url)
    if not link.native:
        return _parse_list(link)
    data = _video_data(link.native)
    exact = _exact_video(data, link.native)
    return _collection(link, data) or exact


def enrich_durations(
    videos: list[dict[str, Any]], limit: int | None = None
) -> list[dict[str, Any]]:
    """Fill missing ``durationSec`` from the view API, one request per bvid.

    Mostly a safety net — every parse path above already returns durations — so
    it stays cheap: bvids are deduped and a failure on one leaves the rest alone.
    """
    out = [dict(v) for v in videos]
    need = [
        i
        for i, v in enumerate(out)
        if v.get("durationSec") is None and v.get("provider") == PROVIDER_ID and v.get("nativeId")
    ]
    if limit is not None:
        need = need[:limit]

    cache: dict[str, dict[str, Any]] = {}
    for i in need:
        bvid, page = _split_page(out[i]["nativeId"])
        if bvid not in cache:
            try:
                cache[bvid] = _view(bvid)
            except ParseError:
                cache[bvid] = {}
        data = cache[bvid]
        pages = data.get("pages") or []
        # a "pages:" entry means one 分P, not the whole upload
        if str(out[i].get("playlistId") or "").startswith("pages:") and len(pages) >= page:
            out[i]["durationSec"] = pages[page - 1].get("duration")
        elif data.get("duration") is not None:
            out[i]["durationSec"] = int(data["duration"])
    return out
