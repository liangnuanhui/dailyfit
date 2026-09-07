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
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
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
_AV_RE = re.compile(r"av(\d+)", re.IGNORECASE)
_ML_RE = re.compile(r"/ml(\d+)")
_HOSTS = ("bilibili.com", "b23.tv", "bili2233.cn")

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
    code = payload.get("code")
    if code != 0:
        raise ParseError(str(payload.get("message") or "").strip() or f"B 站返回错误 {code}")
    return payload.get("data") or {}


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


def matches(url: str) -> bool:
    url = (url or "").strip()
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _HOSTS):
        return True
    # a bare id pasted into the box is unambiguous enough to claim
    return bool(_BV_RE.fullmatch(url) or _AV_RE.fullmatch(url))


def native_id_from_url(url: str) -> str | None:
    """``…/video/BV1x/?spm=…`` -> ``BV1x``; ``…/video/BV1x?p=3`` -> ``BV1x?p=3``.

    ``p=1`` collapses to the bare id so one video never gets two library keys.
    Opaque b23.tv codes need the network and are resolved in :func:`parse_url`.
    """
    url = (url or "").strip()
    if not url:
        return None
    u = urlparse(url)
    q = parse_qs(u.query)

    m = _BV_RE.search(q.get("bvid", [""])[0] or u.path or url) or _BV_RE.search(url)
    base = m.group(0) if m else None
    if not base:
        av = _AV_RE.search(u.path or "")  # a bare "av123" parses as its own path
        if not av:
            return None
        base = "av" + av.group(1)

    page = (q.get("p", [""])[0] or "").strip()
    if page.isdigit() and int(page) > 1:
        return f"{base}?p={int(page)}"
    return base


def watch_url(native_id: str) -> str:
    return f"https://www.bilibili.com/video/{native_id}"


def _split_page(native_id: str) -> tuple[str, int]:
    """``"BV1x?p=3"`` -> ``("BV1x", 3)``."""
    bvid, _, q = (native_id or "").partition("?")
    page = parse_qs(q).get("p", ["1"])[0]
    return bvid, int(page) if page.isdigit() else 1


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


def _season_archives(mid: str | int, season_id: str | int) -> tuple[str, list[dict[str, Any]]]:
    """合集. Pages until ``page.total`` is covered; returns (title, archives).

    Running out of time raises rather than returning the pages it got: a
    truncated 合集 looks exactly like a complete one, so a silent half import is
    a wrong collection the user has no way to notice.
    """
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    title, out = "", []
    for page_num in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_PAGING_TIMEOUT_MSG)
        data = _api_data(
            f"{_API}/x/polymer/web-space/seasons_archives_list?mid={mid}"
            f"&season_id={season_id}&sort_reverse=false"
            f"&page_num={page_num}&page_size={_PAGE_SIZE}"
        )
        meta = data.get("meta") or {}
        title = title or _clean_title(meta.get("title") or meta.get("name") or "")
        batch = data.get("archives") or []
        out.extend(batch)
        total = (data.get("page") or {}).get("total")
        if not batch or (isinstance(total, int) and len(out) >= total):
            break
    return title, out


def _series_archives(mid: str | int, series_id: str | int) -> tuple[str, list[dict[str, Any]]]:
    """系列/列表. Note ``page`` is ``{num,size,total}`` here, not the season shape.

    Same time cap and the same reason to raise as :func:`_season_archives`.
    """
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    out: list[dict[str, Any]] = []
    for pn in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_PAGING_TIMEOUT_MSG)
        data = _api_data(
            f"{_API}/x/series/archives?mid={mid}&series_id={series_id}"
            f"&only_normal=true&sort=desc&pn={pn}&ps={_PAGE_SIZE}"
        )
        batch = data.get("archives") or []
        out.extend(batch)
        total = (data.get("page") or {}).get("total")
        if not batch or (isinstance(total, int) and len(out) >= total):
            break
    title = ""
    try:
        meta = (_api_data(f"{_API}/x/series/series?series_id={series_id}") or {}).get("meta") or {}
        title = _clean_title(meta.get("name") or "")
    except ParseError:
        pass
    return title, out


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
        bvid = a.get("bvid") or a.get("bv_id")
        if not bvid:
            continue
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


def _parse_season(mid: str, sid: str, source_name: str = "") -> dict[str, Any]:
    title, archives = _season_archives(mid, sid)
    return _archives_playlist(
        f"season:{sid}",
        title,
        f"https://space.bilibili.com/{mid}/lists/{sid}?type=season",
        archives,
        source_name or _upper_name(mid),
    )


def _parse_series(mid: str, sid: str, source_name: str = "") -> dict[str, Any]:
    title, archives = _series_archives(mid, sid)
    return _archives_playlist(
        f"series:{sid}",
        title,
        f"https://space.bilibili.com/{mid}/lists/{sid}?type=series",
        archives,
        source_name or _upper_name(mid),
    )


def _list_kind(mid: str, sid: str) -> str:
    """Is ``sid`` a 合集 or a 系列 for this UP? Probing is *not* safe here:
    ``seasons_archives_list`` ignores ``mid`` and happily returns a stranger's
    season for a series id. This endpoint lists both, scoped to the UP.

    Time-capped like the paging loops, and it raises for the same reason even
    though what it returns is a verdict rather than a collection. ``""`` here
    means "asked, and it is not a series", and :func:`_parse_list` reads that as
    permission to parse a 合集. "Did not finish asking" is *not* that verdict —
    letting it return ``""`` would hand a 系列 to the season parser and quietly
    produce the wrong playlist. The two must not share an exit.
    """
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    for page_num in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_LIST_KIND_TIMEOUT_MSG)
        data = _api_data(
            f"{_API}/x/polymer/web-space/seasons_series_list?mid={mid}"
            f"&page_num={page_num}&page_size=20"
        )
        lists = data.get("items_lists") or {}
        seasons = lists.get("seasons_list") or []
        series = lists.get("series_list") or []
        for item in seasons:
            if str((item.get("meta") or {}).get("season_id")) == str(sid):
                return "season"
        for item in series:
            if str((item.get("meta") or {}).get("series_id")) == str(sid):
                return "series"
        page = lists.get("page") or {}
        total = page.get("total")
        if not (seasons or series) or not isinstance(total, int):
            break
        if page_num * (page.get("page_size") or 20) >= total:
            break
    return ""


def _parse_list(mid: str, sid: str, kind: str = "") -> dict[str, Any]:
    """``/list/{mid}?sid=`` does not say which flavour it is — ask."""
    kind = kind or _list_kind(mid, sid)
    return _parse_series(mid, sid) if kind == "series" else _parse_season(mid, sid)


def _parse_fav(media_id: str) -> dict[str, Any]:
    """收藏夹. Raises when it runs out of time — a 收藏夹 is a collection, and a
    truncated one is indistinguishable from a complete one, so stopping quietly
    would import half a 收藏夹 with nothing to show for the missing half."""
    budget = TimeBudget(_PAGING_BUDGET_SEC)
    title, source, videos = "", "", []
    for pn in range(1, _MAX_PAGES + 1):
        if budget.expired():
            raise ParseError(_FAV_TIMEOUT_MSG)
        data = _api_data(
            f"{_API}/x/v3/fav/resource/list?media_id={media_id}&pn={pn}&ps={_FAV_PAGE_SIZE}"
        )
        info = data.get("info") or {}
        title = title or (info.get("title") or "").strip()
        source = source or title
        for m in data.get("medias") or []:
            bvid = m.get("bvid") or m.get("bv_id")
            # type 2 is a UGC video; 24/12/… are 合集/音频 entries we cannot play
            if not bvid or m.get("type") != 2:
                continue
            videos.append(
                normalize_video(
                    PROVIDER_ID,
                    bvid,
                    _clean_title(m.get("title") or ""),
                    url=watch_url(bvid),
                    duration_sec=m.get("duration"),
                    playlist_id=f"fav:{media_id}",
                    source_name=source,
                    playlist_index=len(videos) + 1,
                )
            )
        if not data.get("has_more"):
            break
    return {
        "type": "playlist",
        "playlistId": f"fav:{media_id}",
        "title": title or f"收藏夹 {media_id}",
        "url": f"https://www.bilibili.com/medialist/detail/ml{media_id}",
        "videos": videos,
    }


def _season_from_view(data: dict[str, Any]) -> dict[str, Any] | None:
    """A 合集 episode means the user wants the whole 合集 — that is the point."""
    season = data.get("ugc_season") or {}
    sid = season.get("id")
    if not sid:
        return None
    mid = season.get("mid") or (data.get("owner") or {}).get("mid")
    owner = (data.get("owner") or {}).get("name") or ""
    episodes: list[dict[str, Any]] = []
    for section in season.get("sections") or []:
        episodes.extend(section.get("episodes") or [])

    expected = season.get("ep_count")
    if isinstance(expected, int) and len(episodes) < expected:
        # sections only inline a prefix for big 合集 — page the real endpoint
        _, archives = _season_archives(mid, sid)
        if archives:
            return _archives_playlist(
                f"season:{sid}",
                _clean_title(season.get("title") or ""),
                f"https://space.bilibili.com/{mid}/lists/{sid}?type=season",
                archives,
                owner,
            )

    flat = [
        {
            "bvid": e.get("bvid"),
            "title": e.get("title") or (e.get("arc") or {}).get("title") or "",
            "duration": (e.get("arc") or {}).get("duration"),
        }
        for e in episodes
    ]
    return _archives_playlist(
        f"season:{sid}",
        _clean_title(season.get("title") or ""),
        f"https://space.bilibili.com/{mid}/lists/{sid}?type=season",
        flat,
        owner,
    )


def _pages_playlist(data: dict[str, Any]) -> dict[str, Any]:
    bvid = data["bvid"]
    video_title = _clean_title(data.get("title") or "")
    owner = (data.get("owner") or {}).get("name") or ""
    pages = data.get("pages") or []
    seen: dict[str, int] = {}
    for p in pages:
        part = (p.get("part") or "").strip()
        seen[part] = seen.get(part, 0) + 1

    videos = []
    for p in pages:
        n = int(p.get("page") or len(videos) + 1)
        native = bvid if n <= 1 else f"{bvid}?p={n}"
        part = (p.get("part") or "").strip()
        # an empty or repeated 分P name says nothing — the video title says more
        title = part if part and seen.get(part, 0) == 1 else video_title
        videos.append(
            normalize_video(
                PROVIDER_ID,
                native,
                title,
                url=watch_url(native),
                duration_sec=p.get("duration"),
                playlist_id=f"pages:{bvid}",
                source_name=owner,
                playlist_index=n,
            )
        )
    return {
        "type": "playlist",
        "playlistId": f"pages:{bvid}",
        "title": video_title,
        "url": watch_url(bvid),
        "videos": videos,
    }


def parse_url(url: str) -> dict[str, Any]:
    url = (url or "").strip()
    if not url:
        raise ParseError("URL 为空")

    u = urlparse(url)
    host = (u.hostname or "").lower()
    if host in ("b23.tv", "bili2233.cn") and not _BV_RE.search(url):
        url = _resolve_short(url)
        u = urlparse(url)
        host = (u.hostname or "").lower()

    path, q = u.path or "", parse_qs(u.query)

    # 收藏夹 / medialist
    ml = _ML_RE.search(path)
    fid = (q.get("fid", [""])[0] or q.get("media_id", [""])[0]).strip()
    if ml or (fid and "favlist" in path) or (fid and "fav" in path):
        return _parse_fav(ml.group(1) if ml else fid)

    # 合集 / 系列 pages, which carry no bvid at all
    sid = (q.get("sid", [""])[0] or "").strip()
    m = re.search(r"space\.bilibili\.com/(\d+)/lists/(\d+)", url)
    if m:
        return _parse_list(m.group(1), m.group(2), (q.get("type", [""])[0] or "").strip())
    m = re.search(r"space\.bilibili\.com/(\d+)/channel/(collectiondetail|seriesdetail)", url)
    if m and sid:
        return _parse_list(m.group(1), sid, "season" if m.group(2)[0] == "c" else "series")
    m = re.search(r"/list/(\d+)", path)
    if m and sid and not _BV_RE.search(url):
        return _parse_list(m.group(1), sid)

    native = native_id_from_url(url)
    if not native:
        raise ParseError("无法从链接中识别 B 站视频 ID")

    data = _view(native)
    bvid = data.get("bvid") or _split_page(native)[0]

    season = _season_from_view(data)
    if season and season["videos"]:
        return season

    if len(data.get("pages") or []) > 1:
        return _pages_playlist(data)

    title = _clean_title(data.get("title") or "")
    video = normalize_video(
        PROVIDER_ID,
        bvid,
        title,
        url=watch_url(bvid),
        duration_sec=data.get("duration"),
        source_name=(data.get("owner") or {}).get("name") or "",
    )
    # single-page video: a stray ?p= in the pasted URL is noise, drop it
    return {
        "type": "video",
        "playlistId": None,
        "title": title,
        "url": video["url"],
        "videos": [video],
    }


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
