"""What every provider agrees on: the error type, id namespacing, video shape.

A provider turns a URL into the normalized video dicts the library stores.
Nothing here imports a provider module, so providers never import each other.

Library keys are namespaced — ``yt:dQw4w9WgXcQ``, ``bili:BV1MB4y1r7fu`` — because
a bare id can only mean one source, and the store now holds more than one.
"""

from __future__ import annotations

from typing import Any

from app.keywords import duration_from_title, extract_day_label, extract_keywords

SEP = ":"

# Ids written before v3 have no prefix, and they were all YouTube.
DEFAULT_PROVIDER = "yt"


class ParseError(Exception):
    pass


def make_id(provider_id: str, native_id: str) -> str:
    return f"{provider_id}{SEP}{native_id}"


def split_id(video_id: Any) -> tuple[str, str]:
    """``"bili:BV1x"`` -> ``("bili", "BV1x")``. A bare id is YouTube.

    Safe because no native id contains ``:`` — YouTube ids are base64url and
    bilibili's are ``BV`` + alphanumerics (plus an optional ``?p=N``).
    """
    if not isinstance(video_id, str) or not video_id:
        return DEFAULT_PROVIDER, ""
    head, sep, rest = video_id.partition(SEP)
    if not sep or not rest:
        return DEFAULT_PROVIDER, video_id
    return head, rest


def normalize_video(
    provider_id: str,
    native_id: str,
    title: str,
    *,
    url: str,
    duration_sec: int | None = None,
    playlist_id: str | None = None,
    source_name: str = "",
    playlist_index: int | None = None,
    keywords: list[str] | None = None,
) -> dict[str, Any]:
    """The one shape the library stores, whoever produced it.

    ``id`` is namespaced; ``nativeId`` keeps the source's own id so a provider
    never has to re-parse it back out of the key.
    """
    title = title or native_id or ""
    if duration_sec is None:
        duration_sec = duration_from_title(title)
    return {
        "id": make_id(provider_id, native_id),
        "provider": provider_id,
        "nativeId": native_id,
        "title": title,
        "url": url,
        "durationSec": int(duration_sec) if duration_sec is not None else None,
        "dayLabel": extract_day_label(title),
        "keywords": keywords if keywords is not None else extract_keywords(title),
        "playlistId": playlist_id,
        "sourceName": source_name,
        "playlistIndex": playlist_index,
    }
