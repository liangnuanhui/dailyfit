"""YouTube parse via yt-dlp CLI."""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

from app.keywords import duration_from_title, extract_day_label, extract_keywords, refine_keywords


class ParseError(Exception):
    pass


def playlist_id_from_url(url: str) -> str | None:
    q = parse_qs(urlparse(url).query)
    if "list" in q:
        return q["list"][0]
    m = re.search(r"list=([A-Za-z0-9_-]+)", url)
    return m.group(1) if m else None


def watch_url(video_id: str | None = None, source_url: str | None = None) -> str | None:
    """Canonical watch URL from 0s. Drops t=/start= timestamps and playlist companions."""
    vid = video_id or (video_id_from_url(source_url) if source_url else None)
    if not vid:
        return source_url
    return f"https://www.youtube.com/watch?v={vid}"


def video_id_from_url(url: str) -> str | None:
    u = urlparse(url)
    if u.hostname and "youtu.be" in u.hostname:
        return u.path.strip("/").split("/")[0] or None
    q = parse_qs(u.query)
    if "v" in q:
        return q["v"][0]
    m = re.search(r"/shorts/([A-Za-z0-9_-]+)", url)
    if m:
        return m.group(1)
    return None


def _run_yt_dlp(args: list[str], timeout: int = 120) -> str:
    cmd = ["yt-dlp", *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as e:
        raise ParseError("未找到 yt-dlp，请先安装: brew install yt-dlp") from e
    except subprocess.TimeoutExpired as e:
        raise ParseError("yt-dlp 超时") from e
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ParseError(err[:500] or f"yt-dlp failed ({proc.returncode})")
    return proc.stdout


def _normalize_video(entry: dict[str, Any], playlist_id: str | None = None, source_name: str = "") -> dict[str, Any]:
    vid = entry.get("id") or entry.get("display_id")
    title = entry.get("title") or vid or ""
    duration = entry.get("duration")
    if duration is None:
        duration = duration_from_title(title)
    url = watch_url(
        vid,
        entry.get("webpage_url") or entry.get("original_url") or entry.get("url"),
    )
    return {
        "id": vid,
        "title": title,
        "url": url,
        "durationSec": int(duration) if duration is not None else None,
        "dayLabel": extract_day_label(title),
        "keywords": extract_keywords(title),
        "playlistId": playlist_id,
        "sourceName": source_name or entry.get("playlist_title") or "",
        "playlistIndex": entry.get("playlist_index") or entry.get("playlist_autonumber"),
    }


def oembed_lookup(url: str) -> dict[str, Any] | None:
    """Title (and title-derived duration) via YouTube oEmbed — works when yt-dlp is bot-blocked."""
    vid = video_id_from_url(url)
    watch = f"https://www.youtube.com/watch?v={vid}" if vid else (url or "").strip()
    if not watch:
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
    duration = duration_from_title(title)
    return {
        "id": vid,
        "title": title,
        "url": watch,
        "durationSec": int(duration) if duration is not None else None,
        "keywords": refine_keywords(title),
        "dayLabel": extract_day_label(title),
        "playlistId": playlist_id_from_url(url),
        "sourceName": data.get("author_name") or "",
    }


def parse_or_library(
    url: str,
    library_videos: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Parse a YouTube URL; if yt-dlp fails, reuse library then oEmbed."""
    try:
        return parse_url(url)
    except ParseError:
        vid = video_id_from_url(url)
        lib = (library_videos or {}).get(vid) if vid else None
        if lib:
            return {
                "type": "video",
                "playlistId": lib.get("playlistId"),
                "title": lib.get("title"),
                "url": lib.get("url") or url,
                "videos": [{**lib, "id": vid}],
            }
        oe = oembed_lookup(url)
        if not oe:
            raise
        return {
            "type": "video",
            "playlistId": oe.get("playlistId"),
            "title": oe.get("title"),
            "url": oe.get("url") or url,
            "videos": [oe],
        }


def parse_url(url: str) -> dict[str, Any]:
    url = url.strip()
    if not url:
        raise ParseError("URL 为空")

    pl = playlist_id_from_url(url)
    path = urlparse(url).path or ""
    # Explicit playlist page, or list= without a video id
    if "playlist" in path or (pl and not video_id_from_url(url)):
        return parse_playlist(url, pl)

    # single video (watch URL may also include list= companion)
    return parse_video(url)


def parse_playlist(url: str, playlist_id: str | None = None) -> dict[str, Any]:
    playlist_id = playlist_id or playlist_id_from_url(url)
    # flat dump entries
    out = _run_yt_dlp(
        [
            "--flat-playlist",
            "--dump-single-json",
            url if "playlist" in url else f"https://www.youtube.com/playlist?list={playlist_id}",
        ],
        timeout=180,
    )
    data = json.loads(out)
    title = data.get("title") or "Playlist"
    entries = data.get("entries") or []
    videos = []
    for e in entries:
        if not e:
            continue
        # skip non-video
        if e.get("_type") == "playlist":
            continue
        nv = _normalize_video(e, playlist_id=playlist_id, source_name=title)
        if not nv.get("id"):
            continue
        # leave duration empty in flat mode — enrich_durations fills via yt-dlp
        videos.append(nv)

    return {
        "type": "playlist",
        "playlistId": playlist_id,
        "title": title,
        "url": f"https://www.youtube.com/playlist?list={playlist_id}",
        "videos": videos,
    }


def parse_video(url: str) -> dict[str, Any]:
    out = _run_yt_dlp(["--dump-single-json", "--no-playlist", url], timeout=90)
    data = json.loads(out)
    v = _normalize_video(data, playlist_id=playlist_id_from_url(url), source_name="")
    v["keywords"] = refine_keywords(v.get("title") or "")
    return {
        "type": "video",
        "playlistId": v.get("playlistId"),
        "title": v.get("title"),
        "url": v.get("url"),
        "videos": [v],
    }


def enrich_durations(
    videos: list[dict[str, Any]],
    limit: int | None = None,
    batch_size: int = 12,
) -> list[dict[str, Any]]:
    """
    Fetch duration for items missing it via yt-dlp.
    limit=None means all videos; batches multiple URLs per yt-dlp call.
    """
    # work on shallow copies preserving order
    out = [dict(v) for v in videos]
    need_idx = [
        i
        for i, v in enumerate(out)
        if v.get("durationSec") is None and v.get("id")
    ]
    if limit is not None:
        need_idx = need_idx[:limit]

    def url_for(v: dict[str, Any]) -> str:
        return v.get("url") or f"https://www.youtube.com/watch?v={v['id']}"

    # batch fetch
    for start in range(0, len(need_idx), batch_size):
        chunk = need_idx[start : start + batch_size]
        urls = [url_for(out[i]) for i in chunk]
        try:
            printed = _run_yt_dlp(
                ["--print", "%(id)s\t%(duration)s", "--no-playlist", *urls],
                timeout=max(90, 30 * len(urls)),
            )
            by_id: dict[str, int] = {}
            for line in printed.splitlines():
                line = line.strip()
                if not line or "\t" not in line:
                    continue
                vid, sec = line.split("\t", 1)
                sec = sec.strip()
                if sec.isdigit():
                    by_id[vid.strip()] = int(sec)
            for i in chunk:
                vid = out[i].get("id")
                if vid in by_id:
                    out[i]["durationSec"] = by_id[vid]
        except ParseError:
            # fall back one-by-one for this chunk
            for i in chunk:
                try:
                    printed = _run_yt_dlp(
                        [
                            "--print",
                            "%(duration)s",
                            "--no-playlist",
                            url_for(out[i]),
                        ],
                        timeout=60,
                    )
                    sec = printed.strip().splitlines()[0].strip()
                    if sec.isdigit():
                        out[i]["durationSec"] = int(sec)
                except ParseError:
                    pass

        for i in chunk:
            if out[i].get("durationSec") is None:
                out[i]["durationSec"] = duration_from_title(out[i].get("title") or "")

    # title fallback for any still missing (e.g. no id)
    for v in out:
        if v.get("durationSec") is None:
            v["durationSec"] = duration_from_title(v.get("title") or "")
    return out


def enrich_library_videos(
    library_videos: dict[str, dict[str, Any]],
    video_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Enrich store library videos in place; returns stats."""
    ids = video_ids or list(library_videos.keys())
    batch = []
    for vid in ids:
        v = library_videos.get(vid)
        if not v:
            continue
        batch.append(v)
    enriched = enrich_durations(batch, limit=None)
    filled = 0
    for v in enriched:
        vid = v.get("id")
        if not vid:
            continue
        prev = library_videos.get(vid, {})
        library_videos[vid] = {**prev, **v, "id": vid}
        if v.get("durationSec") is not None:
            filled += 1
    return {"requested": len(batch), "withDuration": filled}
