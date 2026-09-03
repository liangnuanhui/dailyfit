"""Provider registry — the only place that maps a URL or an id to a source.

Everything outside this package works with namespaced ids (``yt:abc``,
``bili:BV1x``) and never builds a watch URL by hand. That is the whole point:
before this, ``https://www.youtube.com/watch?v={id}`` was spelled out in seven
places, so adding a second source meant finding all seven.
"""

from __future__ import annotations

from typing import Any

from app.providers import bilibili, youtube
from app.providers.base import (
    DEFAULT_PROVIDER,
    ParseError,
    make_id,
    normalize_video,
    split_id,
)

__all__ = [
    "DEFAULT_PROVIDER",
    "ParseError",
    "PROVIDERS",
    "enrich_durations",
    "enrich_library_videos",
    "looks_like_url",
    "make_id",
    "normalize_video",
    "parse_or_library",
    "parse_url",
    "playlist_url",
    "provider_name",
    "quick_lookup",
    "split_id",
    "video_id_from_url",
    "watch_url",
]

# Order matters only for `matches` — the first provider that claims a URL wins.
_MODULES = (youtube, bilibili)
PROVIDERS: dict[str, Any] = {m.PROVIDER_ID: m for m in _MODULES}


def provider_for_id(video_id: str | None) -> Any:
    """The module that owns this id. Unknown prefixes fall back to YouTube."""
    pid, _ = split_id(video_id)
    return PROVIDERS.get(pid) or PROVIDERS[DEFAULT_PROVIDER]


def provider_for_url(url: str) -> Any:
    for mod in _MODULES:
        if mod.matches(url or ""):
            return mod
    return None


def provider_name(video_id: str | None) -> str:
    return provider_for_id(video_id).PROVIDER_NAME


def looks_like_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    t = value.strip()
    if t.lower().startswith(("http://", "https://")):
        return True
    # Bare host forms get pasted a lot ("youtu.be/x", "b23.tv/x")
    return provider_for_url("https://" + t) is not None and "/" in t


def video_id_from_url(url: str) -> str | None:
    """Namespaced id for a URL, or None if no provider recognizes it."""
    mod = provider_for_url(url)
    if not mod:
        return None
    native = mod.native_id_from_url(url)
    return make_id(mod.PROVIDER_ID, native) if native else None


def watch_url(video_id: str | None, fallback: str | None = None) -> str | None:
    """Canonical watch URL for a namespaced id, from 0s, without playlist companions."""
    pid, native = split_id(video_id)
    if not native:
        return fallback
    mod = PROVIDERS.get(pid)
    return mod.watch_url(native) if mod else fallback


def _namespace_playlist(provider_id: str, result: dict[str, Any]) -> dict[str, Any]:
    """Prefix playlist ids here so providers can keep using their own naming.

    A YouTube ``PLxxx`` and a bilibili ``season:123`` share one dict in the
    library, so they need the same guarantee video ids get.
    """

    def ns(pid: Any) -> Any:
        if not isinstance(pid, str) or not pid or pid.startswith(provider_id + ":"):
            return pid
        return make_id(provider_id, pid)

    result["playlistId"] = ns(result.get("playlistId"))
    for v in result.get("videos") or []:
        v["playlistId"] = ns(v.get("playlistId"))
    return result


def quick_lookup(url: str) -> dict[str, Any] | None:
    """A cheap metadata read, when the provider has one cheaper than a full parse.

    YouTube has oEmbed; bilibili's own view API is already cheap, so it has none.
    """
    mod = provider_for_url(url)
    fn = getattr(mod, "quick_lookup", None) if mod else None
    return fn(url) if fn else None


def playlist_url(playlist_id: str | None) -> str | None:
    """Source page for a namespaced playlist id, when the provider has one."""
    pid, native = split_id(playlist_id)
    mod = PROVIDERS.get(pid)
    builder = getattr(mod, "playlist_url", None) if mod else None
    return builder(native) if builder and native else None


def parse_url(url: str) -> dict[str, Any]:
    url = (url or "").strip()
    if not url:
        raise ParseError("URL 为空")
    mod = provider_for_url(url)
    if not mod:
        supported = "、".join(m.PROVIDER_NAME for m in _MODULES)
        raise ParseError(f"不认识这个链接，目前支持：{supported}")
    return _namespace_playlist(mod.PROVIDER_ID, mod.parse_url(url))


def parse_or_library(
    url: str, library_videos: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Parse a URL; if the source refuses, reuse the library, then any cheap fallback."""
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
        mod = provider_for_url(url)
        got = quick_lookup(url) if mod else None
        if not got:
            raise
        return _namespace_playlist(mod.PROVIDER_ID, {
            "type": "video",
            "playlistId": got.get("playlistId"),
            "title": got.get("title"),
            "url": got.get("url") or url,
            "videos": [got],
        })


def enrich_durations(
    videos: list[dict[str, Any]], limit: int | None = None
) -> list[dict[str, Any]]:
    """Fill missing durations, one batched call per provider, order preserved."""
    out = [dict(v) for v in videos]
    by_provider: dict[str, list[int]] = {}
    for i, v in enumerate(out):
        pid, native = split_id(v.get("id"))
        v.setdefault("provider", pid)
        v.setdefault("nativeId", native)
        if v.get("durationSec") is None and native:
            by_provider.setdefault(pid, []).append(i)

    for pid, idxs in by_provider.items():
        mod = PROVIDERS.get(pid)
        if not mod:
            continue
        if limit is not None:
            idxs = idxs[:limit]
        for i, filled in zip(idxs, mod.enrich_durations([out[i] for i in idxs])):
            out[i] = filled
    return out


def enrich_library_videos(
    library_videos: dict[str, dict[str, Any]], video_ids: list[str] | None = None
) -> dict[str, Any]:
    """Enrich store library videos in place; returns stats."""
    ids = video_ids if video_ids is not None else list(library_videos)
    batch = [library_videos[vid] for vid in ids if vid in library_videos]
    filled = 0
    for v in enrich_durations(batch, limit=None):
        vid = v.get("id")
        if not vid:
            continue
        library_videos[vid] = {**library_videos.get(vid, {}), **v, "id": vid}
        if v.get("durationSec") is not None:
            filled += 1
    return {"requested": len(batch), "withDuration": filled}
