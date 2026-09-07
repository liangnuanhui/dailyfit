"""What every provider agrees on: the error type, id namespacing, video shape.

A provider turns a URL into the normalized video dicts the library stores.
Nothing here imports a provider module, so providers never import each other.

Library keys are namespaced — ``yt:dQw4w9WgXcQ``, ``bili:BV1MB4y1r7fu`` — because
a bare id can only mean one source, and the store now holds more than one.
"""

from __future__ import annotations

from collections.abc import Callable
from time import monotonic
from typing import Any

from app.keywords import duration_from_title, extract_day_label, extract_keywords

SEP = ":"

# Ids written before v3 have no prefix, and they were all YouTube.
DEFAULT_PROVIDER = "yt"


class ParseError(Exception):
    pass


class TimeBudget:
    """A wall-clock ceiling for a loop that makes one network call per round.

    Every such loop here already has a *round* cap and a *per-call* timeout, and
    neither bounds how long the loop takes. Forty pages at fifteen seconds each
    is ten minutes, and a round cap of forty is perfectly happy with that: the
    difference between forty fast pages and forty timing-out pages is fifty-fold
    and the loop cannot see it. So the two caps do different jobs and neither
    replaces the other — the round cap stops a *runaway* loop (a paging bug that
    hands back a token forever), the budget stops a *slow* one.

    The deadline is absolute and computed once, when the operation starts;
    :meth:`expired` is then checked at the top of every round. It reads
    :func:`time.monotonic`, never ``time.time`` — a wall clock can step
    backwards while the loop runs and hand out a negative budget.

    Two loops that run one after the other take **two** budgets, never a shared
    one: sharing would make the second loop's allowance depend on how slow the
    first one was, which couples two independent failures together.

    Injecting a clock is what makes "the budget works" testable without really
    waiting. Either route works: pass ``clock`` here, or patch this module's
    ``monotonic`` — the default reads it at call time, so a budget built deep
    inside a provider is still reachable from a test.
    """

    def __init__(self, seconds: float, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock
        self.deadline = self._now() + float(seconds)

    def _now(self) -> float:
        return self._clock() if self._clock is not None else monotonic()

    def expired(self) -> bool:
        return self._now() >= self.deadline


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
