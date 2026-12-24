"""Offline starter playlists and pure in-memory interactive Demo state builder.

Phase 3:
- Loads curated home-fitness starter playlists from ``app/data/starter_playlists.json``.
- Idempotently imports starter playlists into a user's v7 store.
- Builds a pure in-memory v7 demo store and ``/api/demo/state`` payload relative to
  ``date.today()`` without ever calling ``save_store`` or touching disk/DB.
"""

from __future__ import annotations

import copy
import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.metrics import DEFAULT_MODULES
from app.models import empty_store
from app.muscles import (
    attach_schedule_muscles,
    review_heatmap,
    review_muscles,
)
from app.schedule import (
    build_schedule,
    find_day,
    playlist_progress,
    review_months,
    review_stats,
    review_weeks,
    set_following,
    today_stats,
)
from app.settle import settle_past

STARTER_DATA_PATH = Path(__file__).resolve().parent / "data" / "starter_playlists.json"

DEMO_STRENGTH_STARTER_ID = "starter:dumbbell-strength-5d"
DEMO_HIIT_STARTER_ID = "starter:hiit-fatburn-6d"
DEMO_BONUS_STARTER_ID = "starter:stretch-mobility-5d"

DEMO_HISTORY_DAYS = 28
# Offsets (days before today) for rest days and extra-training days.
# Keeping the most recent rest day at -10 produces a 9-day active streak ending yesterday.
DEMO_REST_OFFSETS = (21, 10)
DEMO_EXTRA_OFFSETS = (4,)


@lru_cache(maxsize=1)
def _load_starter_playlists_cached() -> tuple[dict[str, Any], ...]:
    raw = STARTER_DATA_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("starter_playlists.json must contain a JSON array")
    return tuple(data)


def load_starter_playlists() -> list[dict[str, Any]]:
    """Load and return all curated starter playlists (cached, defensive deep copy)."""
    items = copy.deepcopy(list(_load_starter_playlists_cached()))
    for item in items:
        item["videoCount"] = len(item.get("videos", []))
    return items


def get_starter_playlist(starter_id: str) -> dict[str, Any] | None:
    """Return a single starter playlist by ID, or ``None`` if not found."""
    if not starter_id:
        return None
    for item in _load_starter_playlists_cached():
        if item.get("id") == starter_id:
            copied = copy.deepcopy(item)
            copied["videoCount"] = len(copied.get("videos", []))
            return copied
    return None


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def import_starter_into_store(
    store: dict[str, Any],
    starter_id: str,
    follow: bool = True,
    lang: str = "zh",
) -> dict[str, Any]:
    """Idempotently import a starter playlist and its videos into ``store['library']``.

    Raises ``KeyError`` if ``starter_id`` does not exist.
    """
    starter = get_starter_playlist(starter_id)
    if starter is None:
        raise KeyError(f"未找到入门片单：{starter_id}")

    is_en = lang == "en"
    pl_title = starter.get("titleEn") if is_en else starter["title"]
    pl_title = pl_title or starter["title"]
    pl_display = (
        starter.get("displayNameEn") or starter.get("titleEn")
        if is_en
        else starter.get("displayName") or starter["title"]
    ) or pl_title

    library = store.setdefault("library", {})
    videos_map: dict[str, Any] = library.setdefault("videos", {})
    playlists_map: dict[str, Any] = library.setdefault("playlists", {})

    pid = starter["id"]
    added_videos = 0
    existing_videos = 0
    video_ids: list[str] = []

    for idx, video in enumerate(starter.get("videos", []), start=1):
        vid = video["id"]
        video_ids.append(vid)
        day_label = video.get("dayLabel")
        if not isinstance(day_label, int):
            day_label = idx
        raw_kws = list(video.get("keywords", []))
        kws = [k for k in raw_kws if not _has_cjk(str(k))] if is_en else raw_kws
        v_title = (video.get("titleEn") if is_en else video["title"]) or video["title"]
        video_entry = {
            "id": vid,
            "title": v_title,
            "url": video.get("url", ""),
            "durationSec": int(video["durationSec"]),
            "keywords": kws or raw_kws,
            "dayLabel": day_label,
            "sourceName": pl_title,
            "playlistId": pid,
            "playlistIndex": idx,
        }
        if vid in videos_map:
            existing_videos += 1
            videos_map[vid] = {**videos_map[vid], **video_entry}
        else:
            added_videos += 1
            videos_map[vid] = video_entry

    created_playlist = pid not in playlists_map
    prior_following = bool(playlists_map.get(pid, {}).get("following", False))

    playlist_entry = dict(playlists_map.get(pid, {}))
    playlist_entry.update(
        {
            "id": pid,
            "title": pl_title,
            "displayName": pl_display,
            "url": "",
            "videoIds": video_ids,
            "excluded": list(playlist_entry.get("excluded") or []),
            "following": prior_following,
        }
    )
    playlists_map[pid] = playlist_entry

    if follow:
        set_following(store, pid, True)

    return {
        "starterId": pid,
        "playlistId": pid,
        "title": playlist_entry["title"],
        "displayName": playlist_entry["displayName"],
        "createdPlaylist": created_playlist,
        "addedVideos": added_videos,
        "existingVideos": existing_videos,
        "totalVideos": len(video_ids),
        "following": bool(playlists_map[pid].get("following", False)),
    }


def build_demo_store(today: date | None = None, lang: str = "zh") -> dict[str, Any]:
    """Build a complete in-memory v7 demo store relative to ``today``.

    Includes:
    - 2 followed starter playlists (1 strength + 1 HIIT/core) rotating daily
    - 28 days of simulated past check-ins (2 rest days, 1 extra-training day,
      and a 9-day active streak ending yesterday)
    - Today's pending workout ready for interactive Demo preview

    Never writes to disk or database.
    """
    is_en = lang == "en"
    ref_today = today or date.today()
    start_day = ref_today - timedelta(days=DEMO_HISTORY_DAYS)

    store = empty_store()
    store["settings"]["startDate"] = start_day.isoformat()
    store["settings"]["scheduleMode"] = "rotate"
    store["settings"]["modules"] = dict(DEFAULT_MODULES)

    import_starter_into_store(store, DEMO_STRENGTH_STARTER_ID, follow=True, lang=lang)
    import_starter_into_store(store, DEMO_HIIT_STARTER_ID, follow=True, lang=lang)

    # Keep one stretch video in library for the simulated extra-training day
    stretch_starter = get_starter_playlist(DEMO_BONUS_STARTER_ID)
    bonus_video: dict[str, Any] | None = None
    if stretch_starter and stretch_starter.get("videos"):
        bv = stretch_starter["videos"][0]
        raw_kws = list(bv.get("keywords", []))
        kws = [k for k in raw_kws if not _has_cjk(str(k))] if is_en else raw_kws
        stretch_title = (stretch_starter.get("titleEn") if is_en else stretch_starter["title"]) or stretch_starter["title"]
        bv_title = (bv.get("titleEn") if is_en else bv["title"]) or bv["title"]
        bonus_video = {
            "id": bv["id"],
            "videoId": bv["id"],
            "title": bv_title,
            "url": bv.get("url", ""),
            "durationSec": int(bv["durationSec"]),
            "keywords": kws or raw_kws,
            "dayLabel": 1,
            "sourceName": stretch_title,
            "playlistId": DEMO_BONUS_STARTER_ID,
        }
        store["library"]["videos"][bv["id"]] = dict(bonus_video)

    days = store.setdefault("days", {})
    rpe_cycle = (3, 4, 3, 4, 5, 3, 4)

    for days_ago in range(DEMO_HISTORY_DAYS, 0, -1):
        cur_day = ref_today - timedelta(days=days_ago)
        day_iso = cur_day.isoformat()

        if days_ago in DEMO_REST_OFFSETS:
            days[day_iso] = {
                "date": day_iso,
                "extras": [],
                "completed": False,
                "completedAt": None,
                "note": "Active recovery & mobility" if is_en else "主动恢复与拉伸",
                "plan": {
                    "kind": "rest",
                    "restReason": "Active recovery" if is_en else "主动恢复",
                    "turns": 0,
                    "manual": True,
                },
            }
            continue

        extras_list: list[dict[str, Any]] = []
        note = ""
        if days_ago in DEMO_EXTRA_OFFSETS and bonus_video is not None:
            extras_list.append(dict(bonus_video))
            note = "Feeling good — added a neck & shoulder stretch" if is_en else "状态不错，加练了一节肩颈拉伸"
        elif days_ago == 1:
            note = "Demo data · Solid core session last night" if is_en else "演示数据 · 昨晚刚练完核心，状态很稳"

        days[day_iso] = {
            "date": day_iso,
            "extras": extras_list,
            "completed": True,
            "completedAt": f"{day_iso}T20:15:00",
            "note": note,
            "rpe": rpe_cycle[days_ago % len(rpe_cycle)],
        }

    # Settle all past days in-memory relative to ref_today
    settle_past(store, today=ref_today)
    return store


def build_demo_state(today: date | None = None, lang: str = "zh") -> dict[str, Any]:
    """Build a complete ``/api/demo/state`` payload purely in memory (zero DB/disk IO)."""
    ref_today = today or date.today()
    store = build_demo_store(ref_today, lang=lang)
    schedule = build_schedule(store)
    attach_schedule_muscles(schedule, (store.get("library") or {}).get("videos"))
    today_iso = ref_today.isoformat()
    today_row = find_day(schedule, today_iso)
    return {
        "demo": True,
        "store": store,
        "schedule": schedule,
        "playlistProgress": playlist_progress(store, schedule),
        "todayStats": today_stats(store, schedule),
        "today": today_iso,
        "todayRow": today_row,
        "reviewWeeks": review_weeks(store, 12, schedule, ref_today),
        "reviewMonths": review_months(store, 12, schedule, ref_today),
        "reviewStats": review_stats(store, schedule, ref_today),
        "reviewMuscles": review_muscles(store, schedule, ref_today),
        "reviewHeatmap": review_heatmap(store, schedule, ref_today),
        "auth": {
            "authRequired": False,
            "authenticated": False,
            "demo": True,
        },
    }
