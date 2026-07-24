"""YouTube parse via yt-dlp CLI."""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.keywords import duration_from_title, extract_day_label, extract_keywords


class ParseError(Exception):
    pass


def playlist_id_from_url(url: str) -> str | None:
    q = parse_qs(urlparse(url).query)
    if "list" in q:
        return q["list"][0]
    m = re.search(r"list=([A-Za-z0-9_-]+)", url)
    return m.group(1) if m else None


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
    url = entry.get("url") or entry.get("webpage_url")
    if not url and vid:
        url = f"https://www.youtube.com/watch?v={vid}"
        if playlist_id:
            url += f"&list={playlist_id}"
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
        # duration often missing in flat mode — optional second pass later
        if nv.get("durationSec") is None and nv.get("title"):
            nv["durationSec"] = duration_from_title(nv["title"])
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
    return {
        "type": "video",
        "playlistId": v.get("playlistId"),
        "title": v.get("title"),
        "url": v.get("url"),
        "videos": [v],
    }


def enrich_durations(videos: list[dict[str, Any]], limit: int = 40) -> list[dict[str, Any]]:
    """Fetch duration for items missing it (best-effort, capped)."""
    result = []
    for i, v in enumerate(videos):
        if v.get("durationSec") is not None or i >= limit:
            result.append(v)
            continue
        try:
            out = _run_yt_dlp(
                ["--print", "%(duration)s", "--no-playlist", v["url"] or f"https://www.youtube.com/watch?v={v['id']}"],
                timeout=60,
            )
            sec = out.strip().splitlines()[0].strip()
            if sec.isdigit():
                v = {**v, "durationSec": int(sec)}
        except ParseError:
            pass
        if v.get("durationSec") is None:
            v = {**v, "durationSec": duration_from_title(v.get("title") or "")}
        result.append(v)
    return result
