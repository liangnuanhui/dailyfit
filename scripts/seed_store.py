#!/usr/bin/env python3
"""Seed the SQLite store (data/forgeboard.db), mirrored to data/store.json,
from known playlists and current plan rules."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.keywords import extract_day_label, extract_keywords  # noqa: E402
from app.models import save_store  # noqa: E402
from app.youtube import parse_playlist  # noqa: E402

FORGE = "PLp-P9xvWJNaEVjzm-TtY0bvQ3_fv4QTuq"
LEVEL = "PL9jpSjr09H4fVnDw6BwVqNn_jKlT5aX9D"
HIIT = "PL9jpSjr09H4c0VxzoAQARZoWG5AFfIHU4"


def index_videos(parsed: dict) -> dict[str, dict]:
    out = {}
    for v in parsed.get("videos") or []:
        if v.get("id"):
            out[v["id"]] = v
    return out


def by_day(videos: list[dict]) -> dict[int, dict]:
    m: dict[int, dict] = {}
    for v in videos:
        d = v.get("dayLabel")
        if d is None:
            d = extract_day_label(v.get("title") or "")
        if d is None:
            continue
        # prefer first occurrence unless better title
        if d not in m:
            m[d] = v
    return m


def main() -> None:
    print("Fetching FORGE…")
    forge_p = parse_playlist(f"https://www.youtube.com/playlist?list={FORGE}", FORGE)
    print(f"  {len(forge_p['videos'])} entries")
    print("Fetching Level Up 2.0…")
    level_p = parse_playlist(f"https://www.youtube.com/playlist?list={LEVEL}", LEVEL)
    print(f"  {len(level_p['videos'])} entries")
    print("Fetching HIIT IT HARD…")
    hiit_p = parse_playlist(f"https://www.youtube.com/playlist?list={HIIT}", HIIT)
    print(f"  {len(hiit_p['videos'])} entries")

    library_videos: dict[str, dict] = {}
    for p in (forge_p, level_p, hiit_p):
        for v in p["videos"]:
            # skip intro without day
            title = v.get("title") or ""
            if re.search(r"28 DAY CHALLENGE", title, re.I) and extract_day_label(title) is None:
                continue
            if not v.get("keywords"):
                v["keywords"] = extract_keywords(title)
            if v.get("dayLabel") is None:
                v["dayLabel"] = extract_day_label(title)
            if v.get("durationSec") is None:
                from app.keywords import duration_from_title

                v["durationSec"] = duration_from_title(title)
            library_videos[v["id"]] = {
                "id": v["id"],
                "title": title,
                "url": v.get("url")
                or f"https://www.youtube.com/watch?v={v['id']}&list={v.get('playlistId') or ''}",
                "durationSec": v.get("durationSec"),
                "keywords": v.get("keywords") or [],
                "dayLabel": v.get("dayLabel"),
                "playlistId": v.get("playlistId"),
                "sourceName": v.get("sourceName") or p.get("title") or "",
            }

    forge_by_day = by_day(forge_p["videos"])
    level_by_day = by_day(level_p["videos"])
    hiit_by_day = by_day(hiit_p["videos"])

    # Track A: FORGE Day 3–24 ascending
    queue_a = []
    for day in range(3, 25):
        v = forge_by_day.get(day)
        if not v:
            print(f"WARN missing FORGE day {day}")
            continue
        queue_a.append(v["id"])

    # Track B: Level Up 8–14 then HIIT 1–28
    queue_b = []
    for day in range(8, 15):
        v = level_by_day.get(day)
        if not v:
            print(f"WARN missing Level day {day}")
            continue
        queue_b.append(v["id"])
    for day in range(1, 29):
        v = hiit_by_day.get(day)
        if not v:
            print(f"WARN missing HIIT day {day}")
            continue
        queue_b.append(v["id"])

    store = {
        "version": 1,
        "settings": {
            "startDate": "2026-07-24",
            "trackOrder": ["B", "A"],
        },
        "library": {
            "videos": library_videos,
            "playlists": {
                FORGE: {
                    "id": FORGE,
                    "title": forge_p.get("title") or "FORGE",
                    "url": f"https://www.youtube.com/playlist?list={FORGE}",
                    "videoIds": [v["id"] for v in forge_p["videos"] if v.get("id")],
                },
                LEVEL: {
                    "id": LEVEL,
                    "title": level_p.get("title") or "Level Up 2.0",
                    "url": f"https://www.youtube.com/playlist?list={LEVEL}",
                    "videoIds": [v["id"] for v in level_p["videos"] if v.get("id")],
                },
                HIIT: {
                    "id": HIIT,
                    "title": hiit_p.get("title") or "HIIT IT HARD",
                    "url": f"https://www.youtube.com/playlist?list={HIIT}",
                    "videoIds": [v["id"] for v in hiit_p["videos"] if v.get("id")],
                },
            },
        },
        "tracks": {
            "A": {
                "id": "A",
                "name": "FORGE",
                "queue": queue_a,
                "cursor": 0,
                # Plan start 7/24; FORGE Day1–2 done just before on 7/21–22
                "history": [
                    {
                        "date": "2026-07-21",
                        "videoId": forge_by_day[1]["id"],
                        "completed": True,
                    },
                    {
                        "date": "2026-07-22",
                        "videoId": forge_by_day[2]["id"],
                        "completed": True,
                    },
                ]
                if 1 in forge_by_day and 2 in forge_by_day
                else [],
            },
            "B": {
                "id": "B",
                "name": "Level Up → HIIT Hard",
                "queue": queue_b,
                "cursor": 0,
                # Level Up Day1–7: consecutive days before FORGE block (7/14–20)
                "history": [
                    {
                        "date": f"2026-07-{day + 13:02d}",
                        "videoId": level_by_day[day]["id"],
                        "completed": True,
                    }
                    for day in range(1, 8)
                    if day in level_by_day
                ],
            },
        },
        "days": {
            "2026-07-25": {
                "date": "2026-07-25",
                "status": "rest",
                "restReason": "休息",
                "shiftSchedule": True,
                "mainOverrideVideoId": None,
                "extras": [],
                "completed": False,
                "completedAt": None,
                "note": "",
            },
            "2026-07-26": {
                "date": "2026-07-26",
                "status": "rest",
                "restReason": "休息",
                "shiftSchedule": True,
                "mainOverrideVideoId": None,
                "extras": [],
                "completed": False,
                "completedAt": None,
                "note": "",
            },
        },
    }

    save_store(store)
    print(f"Saved store: A={len(queue_a)} B={len(queue_b)} videos={len(library_videos)}")
    from app.schedule import build_schedule

    sched = build_schedule(store)
    print(f"Schedule rows: {len(sched)}")
    print("First 5:")
    for r in sched[:5]:
        main = (r.get("main") or {}).get("title", r.get("restReason"))
        print(" ", r["date"], r["kind"], (main or "")[:60])


if __name__ == "__main__":
    main()
