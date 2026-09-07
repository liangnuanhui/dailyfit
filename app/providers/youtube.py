"""YouTube provider: the official Data API v3 when a key is configured, yt-dlp otherwise.

Two paths, and which one runs is decided by one thing only — whether
``YOUTUBE_API_KEY`` is set (:func:`api_configured`). There is no feature flag,
because "is there a key" already answers the question everywhere.

* **With a key** every read goes to ``googleapis.com``: one ``videos.list``
  request carries 50 ids and comes back in well under a second. That endpoint
  authenticates by key, not by IP reputation, which is why it works from a
  datacenter while yt-dlp does not.
* **Without a key** nothing changes: the yt-dlp path below is exactly what it
  was, so a laptop with no key keeps working the way it always did.

Two rules that are load-bearing and easy to "tidy up" by accident:

* **The API path must not fall back to yt-dlp.** In production yt-dlp answers
  "Sign in to confirm you're not a bot" for every id, and the batch-then-retry
  structure below turns that into ~200 seconds of failure for a 50-video
  playlist — while holding the global store lock. Falling back to oEmbed is
  fine (one 12s-capped call); falling back to yt-dlp is the outage.
* **The API path must not copy the per-id retry.** That retry exists because a
  single bad URL fails a whole yt-dlp batch. ``videos.list`` simply omits ids it
  cannot serve and returns the rest, so retrying buys nothing and costs 4x.

The key is read here and nowhere else. It never reaches a log, an exception
message, or a response body — every API failure is mapped to one of the fixed
Chinese strings below.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen

from app.keywords import duration_from_title, refine_keywords
from app.providers.base import ParseError, TimeBudget, normalize_video

PROVIDER_ID = "yt"
PROVIDER_NAME = "YouTube"

_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")

# ---------------------------------------------------------------------- Data API

_API_BASE = "https://www.googleapis.com/youtube/v3/"
_API_TIMEOUT = 15
_API_HEADERS = {"User-Agent": "ForgeBoard/1.0 (+https://workout.251125.xyz)"}
_PAGE_SIZE = 50  # playlistItems maxResults ceiling
_ID_CHUNK = 50  # videos.list takes at most 50 ids per request
_MAX_PAGES = 40  # 2000 videos is already absurd; stop rather than loop forever

# Round caps and time caps catch different failures, so both stay. ``_MAX_PAGES``
# and ``ceil(N/50)`` stop a *runaway* loop; these stop a *slow* one — 40 rounds
# answer in ~12 seconds normally and in 600 seconds when every one of them times
# out, and no round cap can tell those apart. 180 seconds holds 12 timed-out
# requests or several hundred normal ones (a real page answers in ~0.3s), which
# leaves the good case untouched and kills the 600-second one.
_PAGES_BUDGET_SEC = 180
_DETAILS_BUDGET_SEC = 180  # timed separately from _PAGES_BUDGET_SEC, never shared

# The user reads these verbatim (server.py -> 400 {"error": …} -> app.js), so they
# are plain 中文 and they never interpolate anything — least of all the key.
ERR_QUOTA = "YouTube 接口今日配额已用完，请明天再试"
ERR_KEY = "YouTube API key 无效或未授权"
ERR_NOT_FOUND = "找不到这个播放列表或视频，可能是私有的"
ERR_NETWORK = "YouTube 接口请求超时"
ERR_PAGES_TIMEOUT = "YouTube 播放列表翻页超时，列表可能不完整，请稍后重试"


def matches(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _HOSTS)


def playlist_id_from_url(url: str) -> str | None:
    q = parse_qs(urlparse(url).query)
    if "list" in q:
        return q["list"][0]
    m = re.search(r"list=([A-Za-z0-9_-]+)", url)
    return m.group(1) if m else None


def native_id_from_url(url: str) -> str | None:
    u = urlparse(url or "")
    if u.hostname and "youtu.be" in u.hostname:
        return u.path.strip("/").split("/")[0] or None
    q = parse_qs(u.query)
    if "v" in q:
        return q["v"][0]
    m = re.search(r"/shorts/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None


# Kept under the old name because schedule.py and the tests read better with it.
video_id_from_url = native_id_from_url


def watch_url(native_id: str) -> str:
    """Canonical watch URL from 0s — no t=/start= and no playlist companion."""
    return f"https://www.youtube.com/watch?v={native_id}"


def playlist_url(native_playlist_id: str) -> str:
    return f"https://www.youtube.com/playlist?list={native_playlist_id}"


# ------------------------------------------------------------------- api plumbing


def _api_key() -> str:
    return os.environ.get("YOUTUBE_API_KEY", "").strip()


def api_configured() -> bool:
    """The single "which path" question. Branches and tests ask only this."""
    return bool(_api_key())


def _error_reason(err: HTTPError) -> str:
    """``{"error": {"errors": [{"reason": "quotaExceeded"}]}}`` -> ``quotaExceeded``.

    A gateway can answer HTML instead; then we know only the status code, and
    the caller maps on that. The body is never shown — it can echo the request
    URL, and the request URL carries the key.
    """
    try:
        body = json.loads(err.read().decode("utf-8", "replace") or "{}")
        errors = ((body.get("error") or {}).get("errors")) or []
        first = errors[0] if isinstance(errors, list) and errors else {}
        return str(first.get("reason") or "").strip() if isinstance(first, dict) else ""
    except Exception:
        return ""


def _http_error_message(err: HTTPError) -> str:
    code = getattr(err, "code", None)
    if code == 403:
        return ERR_QUOTA if _error_reason(err) == "quotaExceeded" else ERR_KEY
    if code == 400:
        return ERR_KEY  # keyInvalid, and every other malformed-request shape
    if code == 404:
        return ERR_NOT_FOUND
    return ERR_NETWORK


def _api_get(path: str, params: dict[str, str]) -> dict[str, Any]:
    """The one network seam of the API path. Tests monkeypatch this.

    Raises only :class:`ParseError`, and only with the fixed strings above.
    """
    url = f"{_API_BASE}{path}?" + urlencode({**params, "key": _api_key()})
    try:
        with urlopen(Request(url, headers=_API_HEADERS), timeout=_API_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except HTTPError as e:
        raise ParseError(_http_error_message(e)) from None
    except (OSError, ValueError):  # URLError / timeout / non-JSON body
        raise ParseError(ERR_NETWORK) from None


def _api_pages(path: str, params: dict[str, str]):
    """Follow ``nextPageToken``, capped twice — by rounds and by wall clock.

    Running out of time **raises**, because what this loop fetches is a
    *collection*. A playlist truncated halfway looks exactly like a complete
    one, so returning what we have would import half a playlist and say nothing
    about it; the user would have to notice the missing days themselves. A loud
    failure they can retry is the cheaper mistake.
    """
    budget = TimeBudget(_PAGES_BUDGET_SEC)
    token = ""
    for _ in range(_MAX_PAGES):
        if budget.expired():
            raise ParseError(ERR_PAGES_TIMEOUT)
        page = _api_get(path, {**params, "pageToken": token} if token else params)
        yield page
        token = (page.get("nextPageToken") or "").strip()
        if not token:
            return


_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def _parse_iso8601_duration(text: Any) -> int | None:
    """``PT1H2M3S`` -> ``3723``. Anything without a real length -> ``None``.

    ``None`` (never ``0``) is the point: it lets ``normalize_video`` fall back to
    ``duration_from_title``, exactly as a yt-dlp miss does. A live stream answers
    ``P0D``, and a video the API would not serve has no ``contentDetails`` at all.
    """
    if not isinstance(text, str):
        return None
    m = _ISO_DURATION_RE.match(text.strip())
    if not m:
        return None
    part = {k: int(v) for k, v in m.groupdict(default="0").items()}
    total = part["days"] * 86400 + part["hours"] * 3600 + part["minutes"] * 60 + part["seconds"]
    return total or None


def _videos_details(native_ids: list[str]) -> dict[str, dict[str, Any]]:
    """``videos.list`` in 50-id requests -> ``{native_id: {title, durationSec}}``.

    Ids the API will not serve (private, deleted) are simply absent from the
    result; callers keep the entry and let the title fallback fill the duration.
    No per-id retry — see the module docstring.

    Running out of time **stops and returns what it has**, the opposite of
    :func:`_api_pages` and deliberately so: this loop fetches *optional
    metadata*, not a collection. An id left out is an id the caller already
    knows how to handle — its ``durationSec`` stays ``None`` and
    ``duration_from_title`` fills it, which is where every private or deleted
    video lands anyway.

    Its budget is its own. ``_api_playlist`` walks this loop right after
    :func:`_api_pages`, and a shared budget would leave the second loop with
    whatever the first one did not spend — one slow playlist page would then
    cost every duration on the list.
    """
    budget = TimeBudget(_DETAILS_BUDGET_SEC)
    ids = [i for i in dict.fromkeys(native_ids) if i]
    out: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), _ID_CHUNK):
        if budget.expired():
            break
        chunk = ids[start : start + _ID_CHUNK]
        payload = _api_get("videos", {"part": "snippet,contentDetails", "id": ",".join(chunk)})
        for item in payload.get("items") or []:
            native = (item.get("id") or "").strip()
            if not native:
                continue
            out[native] = {
                "title": ((item.get("snippet") or {}).get("title") or "").strip(),
                "durationSec": _parse_iso8601_duration(
                    (item.get("contentDetails") or {}).get("duration")
                ),
            }
    return out


def _channel_uploads_playlist(url: str) -> str | None:
    """``/@handle`` or ``/channel/UC…`` -> that channel's uploads playlist id."""
    parts = [p for p in (urlparse(url or "").path or "").split("/") if p]
    if not parts:
        return None
    if parts[0].startswith("@"):
        params = {"part": "contentDetails", "forHandle": parts[0]}
    elif parts[0] == "channel" and len(parts) > 1:
        params = {"part": "contentDetails", "id": parts[1]}
    else:
        return None
    items = _api_get("channels", params).get("items") or []
    if not items:
        return None
    related = (items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}
    return (related.get("uploads") or "").strip() or None


def _playlist_title(playlist_id: str) -> str:
    """Best effort. A nameless playlist is cosmetic; a missing one is caught by
    ``playlistItems``, which is the authoritative call."""
    try:
        items = _api_get("playlists", {"part": "snippet", "id": playlist_id}).get("items") or []
    except ParseError:
        return ""
    if not items:
        return ""
    return ((items[0].get("snippet") or {}).get("title") or "").strip()


# ---------------------------------------------------------------------- yt-dlp

# 50 videos take ~80 seconds through the batch path when yt-dlp is working, so
# 180 leaves the healthy case plenty of room while capping the failure storm.
_YTDLP_BUDGET_SEC = 180


def _run_yt_dlp(args: list[str], timeout: int = 120) -> str:
    try:
        proc = subprocess.run(
            ["yt-dlp", *args], capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as e:
        raise ParseError("未找到 yt-dlp，请先安装: brew install yt-dlp") from e
    except subprocess.TimeoutExpired as e:
        raise ParseError("yt-dlp 超时") from e
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ParseError(err[:500] or f"yt-dlp failed ({proc.returncode})")
    return proc.stdout


def _normalize(
    entry: dict[str, Any], playlist_id: str | None = None, source_name: str = ""
) -> dict[str, Any] | None:
    native = entry.get("id") or entry.get("display_id")
    if not native:
        return None
    return normalize_video(
        PROVIDER_ID,
        native,
        entry.get("title") or native,
        url=watch_url(native),
        duration_sec=entry.get("duration"),
        playlist_id=playlist_id,
        source_name=source_name or entry.get("playlist_title") or "",
        playlist_index=entry.get("playlist_index") or entry.get("playlist_autonumber"),
    )


# ----------------------------------------------------------------------- oembed


def oembed_lookup(url: str) -> dict[str, Any] | None:
    """Title (and title-derived duration) via oEmbed — works when yt-dlp is bot-blocked."""
    native = native_id_from_url(url)
    watch = watch_url(native) if native else (url or "").strip()
    if not watch or not native:
        return None
    endpoint = "https://www.youtube.com/oembed?format=json&url=" + quote(watch, safe="")
    try:
        req = Request(endpoint, headers={"User-Agent": "ForgeBoard/1.0"})
        with urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
    except Exception:
        return None
    title = (data.get("title") or "").strip()
    if not title:
        return None
    return normalize_video(
        PROVIDER_ID,
        native,
        title,
        url=watch,
        playlist_id=playlist_id_from_url(url),
        source_name=data.get("author_name") or "",
        keywords=refine_keywords(title),
    )


def quick_lookup(url: str) -> dict[str, Any] | None:
    """oEmbed needs no key and answers from anywhere, so it stays the cheap fallback.

    ``parse_or_library`` reaches here only after a full parse failed, which now
    means "the Data API said no" — 1 unit spent, one 12s-capped call to go.
    """
    return oembed_lookup(url)


# ---------------------------------------------------------------------- parsing


def parse_url(url: str) -> dict[str, Any]:
    url = (url or "").strip()
    if not url:
        raise ParseError("URL 为空")
    pl = playlist_id_from_url(url)
    path = urlparse(url).path or ""
    # Explicit playlist page, or list= without a video id
    if "playlist" in path or (pl and not native_id_from_url(url)):
        return parse_playlist(url, pl)
    # A channel page has no id of its own; the API can turn it into a playlist.
    if api_configured() and not native_id_from_url(url):
        uploads = _channel_uploads_playlist(url)
        if uploads:
            return parse_playlist(playlist_url(uploads), uploads)
    return parse_video(url)


def _api_playlist(playlist_id: str) -> dict[str, Any]:
    native_ids: list[str] = []
    for page in _api_pages(
        "playlistItems",
        {"part": "contentDetails", "playlistId": playlist_id, "maxResults": str(_PAGE_SIZE)},
    ):
        for item in page.get("items") or []:
            native = ((item.get("contentDetails") or {}).get("videoId") or "").strip()
            if native:
                native_ids.append(native)

    details = _videos_details(native_ids)
    title = _playlist_title(playlist_id) or "Playlist"
    videos = []
    for index, native in enumerate(native_ids, start=1):
        got = details.get(native) or {}
        videos.append(
            normalize_video(
                PROVIDER_ID,
                native,
                got.get("title") or native,
                url=watch_url(native),
                duration_sec=got.get("durationSec"),
                playlist_id=playlist_id,
                source_name=title,
                playlist_index=index,
            )
        )
    return {
        "type": "playlist",
        "playlistId": playlist_id,
        "title": title,
        "url": playlist_url(playlist_id),
        "videos": videos,
    }


def parse_playlist(url: str, playlist_id: str | None = None) -> dict[str, Any]:
    playlist_id = playlist_id or playlist_id_from_url(url)
    if api_configured():
        if not playlist_id:
            raise ParseError("未能从该 URL 解析出播放列表")
        return _api_playlist(playlist_id)

    out = _run_yt_dlp(
        [
            "--flat-playlist",
            "--dump-single-json",
            url if "playlist" in url else playlist_url(playlist_id),
        ],
        timeout=180,
    )
    data = json.loads(out)
    title = data.get("title") or "Playlist"
    videos = []
    for e in data.get("entries") or []:
        if not e or e.get("_type") == "playlist":
            continue
        # Durations stay empty in flat mode; enrich_durations fills them.
        nv = _normalize(e, playlist_id=playlist_id, source_name=title)
        if nv:
            videos.append(nv)
    return {
        "type": "playlist",
        "playlistId": playlist_id,
        "title": title,
        "url": playlist_url(playlist_id),
        "videos": videos,
    }


def _api_video(url: str) -> dict[str, Any]:
    native = native_id_from_url(url)
    if not native:
        raise ParseError("未能从该 URL 解析出视频")
    got = _videos_details([native]).get(native)
    if not got:
        raise ParseError(ERR_NOT_FOUND)
    return normalize_video(
        PROVIDER_ID,
        native,
        got.get("title") or native,
        url=watch_url(native),
        duration_sec=got.get("durationSec"),
        playlist_id=playlist_id_from_url(url),
    )


def parse_video(url: str) -> dict[str, Any]:
    if api_configured():
        v = _api_video(url)
    else:
        data = json.loads(_run_yt_dlp(["--dump-single-json", "--no-playlist", url], timeout=90))
        v = _normalize(data, playlist_id=playlist_id_from_url(url))
    if not v:
        raise ParseError("未能从该 URL 解析出视频")
    v["keywords"] = refine_keywords(v.get("title") or "")
    return {
        "type": "video",
        "playlistId": v.get("playlistId"),
        "title": v.get("title"),
        "url": v.get("url"),
        "videos": [v],
    }


def enrich_durations(
    videos: list[dict[str, Any]], limit: int | None = None, batch_size: int = 12
) -> list[dict[str, Any]]:
    """Fill missing durations: one ``videos.list`` per 50 ids, or yt-dlp with no key.

    ``batch_size`` only sizes the yt-dlp batches; the API path is fixed at the
    50-id ceiling of ``videos.list``. It stays in the signature because callers
    pass it.

    Both paths are time-capped and both stop rather than raise when the cap is
    reached: a duration is optional metadata, and whatever is still missing at
    the end falls to ``duration_from_title`` below — the same place a private
    video has always landed. The API path inherits its cap from
    :func:`_videos_details`; the yt-dlp path takes its own.
    """
    out = [dict(v) for v in videos]
    need = [i for i, v in enumerate(out) if v.get("durationSec") is None and v.get("nativeId")]
    if limit is not None:
        need = need[:limit]

    if api_configured():
        # No per-id retry, and no yt-dlp fallback: an API error propagates.
        details = _videos_details([out[i]["nativeId"] for i in need])
        for i in need:
            got = details.get(out[i]["nativeId"]) or {}
            if got.get("durationSec") is not None:
                out[i]["durationSec"] = got["durationSec"]
    else:
        # The failure storm the module docstring names lives here: a bot-blocked
        # yt-dlp fails every batch, and the per-id retry below then pays 60s per
        # video. ~200 seconds for 50 videos, measured. So the retry is inside the
        # budget too — exempting it would exempt the only part that gets slow.
        budget = TimeBudget(_YTDLP_BUDGET_SEC)
        for start in range(0, len(need), batch_size):
            if budget.expired():
                break
            chunk = need[start : start + batch_size]
            urls = [out[i].get("url") or watch_url(out[i]["nativeId"]) for i in chunk]
            try:
                printed = _run_yt_dlp(
                    ["--print", "%(id)s\t%(duration)s", "--no-playlist", *urls],
                    timeout=max(90, 30 * len(urls)),
                )
                by_native: dict[str, int] = {}
                for line in printed.splitlines():
                    if "\t" not in line:
                        continue
                    native, sec = line.split("\t", 1)
                    sec = sec.strip()
                    if sec.isdigit():
                        by_native[native.strip()] = int(sec)
                for i in chunk:
                    if out[i]["nativeId"] in by_native:
                        out[i]["durationSec"] = by_native[out[i]["nativeId"]]
            except ParseError:
                # One bad URL fails the whole batch, so retry the chunk one at a time.
                for i in chunk:
                    if budget.expired():
                        break
                    try:
                        printed = _run_yt_dlp(
                            ["--print", "%(duration)s", "--no-playlist",
                             out[i].get("url") or watch_url(out[i]["nativeId"])],
                            timeout=60,
                        )
                        sec = printed.strip().splitlines()[0].strip()
                        if sec.isdigit():
                            out[i]["durationSec"] = int(sec)
                    except (ParseError, IndexError):
                        pass

    for v in out:
        if v.get("durationSec") is None:
            v["durationSec"] = duration_from_title(v.get("title") or "")
    return out
