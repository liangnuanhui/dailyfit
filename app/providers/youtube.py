"""YouTube provider: yt-dlp CLI, with oEmbed as the bot-blocked fallback."""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

from app.keywords import duration_from_title, refine_keywords
from app.providers.base import ParseError, normalize_video

PROVIDER_ID = "yt"
PROVIDER_NAME = "YouTube"

_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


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
    """oEmbed is far cheaper than spawning yt-dlp, so try it before a full parse."""
    return oembed_lookup(url)


def parse_url(url: str) -> dict[str, Any]:
    url = (url or "").strip()
    if not url:
        raise ParseError("URL 为空")
    pl = playlist_id_from_url(url)
    path = urlparse(url).path or ""
    # Explicit playlist page, or list= without a video id
    if "playlist" in path or (pl and not native_id_from_url(url)):
        return parse_playlist(url, pl)
    return parse_video(url)


def parse_playlist(url: str, playlist_id: str | None = None) -> dict[str, Any]:
    playlist_id = playlist_id or playlist_id_from_url(url)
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


def parse_video(url: str) -> dict[str, Any]:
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
    """Fill missing durations via yt-dlp, batching several URLs per call."""
    out = [dict(v) for v in videos]
    need = [i for i, v in enumerate(out) if v.get("durationSec") is None and v.get("nativeId")]
    if limit is not None:
        need = need[:limit]

    for start in range(0, len(need), batch_size):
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
