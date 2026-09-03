"""JSON store load/save for ForgeBoard."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.migrations import STORE_VERSION, run_migrations

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STORE_PATH = DATA_DIR / "store.json"

# Every write is a read-modify-write over one JSON file, and the server is
# threaded. save_store itself is atomic, so the file never tears — but two
# requests that load the same store and save it back would silently drop the
# first one's edit. Handlers that touch the store hold this for the whole cycle.
_STORE_LOCK = threading.RLock()


def store_lock() -> threading.RLock:
    """Guard a load_store -> mutate -> save_store cycle. Re-entrant."""
    return _STORE_LOCK


DEFAULT_STORE: dict[str, Any] = {
    "version": STORE_VERSION,
    "settings": {
        "startDate": "2026-07-24",
        "trackOrder": ["B", "A"],
    },
    "library": {"videos": {}, "playlists": {}},
    "tracks": {
        "A": {"id": "A", "name": "FORGE", "queue": [], "cursor": 0},
        "B": {"id": "B", "name": "Level Up → HIIT Hard", "queue": [], "cursor": 0},
    },
    "days": {},
}


def empty_store() -> dict[str, Any]:
    return deepcopy(DEFAULT_STORE)


def load_store(path: Path | None = None) -> dict[str, Any]:
    p = path or STORE_PATH
    if not p.exists():
        store = empty_store()
        save_store(store, p)
        return store
    with p.open("r", encoding="utf-8") as f:
        data = json.load(f)
    # soft-merge defaults
    base = empty_store()
    base.update({k: data.get(k, base[k]) for k in base})
    if "settings" in data:
        base["settings"] = {**empty_store()["settings"], **data["settings"]}
    if "library" in data:
        base["library"] = {
            "videos": data["library"].get("videos", {}),
            "playlists": data["library"].get("playlists", {}),
        }
    if "tracks" in data:
        base["tracks"] = data["tracks"]
    if "days" in data:
        base["days"] = data["days"]
    base["version"] = data.get("version", 1)

    if run_migrations(base) is not None:
        save_store(base, p)
    return base


def save_store(store: dict[str, Any], path: Path | None = None) -> None:
    p = path or STORE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(store, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(raw)
            f.write("\n")
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def ensure_day(store: dict[str, Any], date_str: str) -> dict[str, Any]:
    days = store.setdefault("days", {})
    if date_str not in days:
        days[date_str] = {
            "date": date_str,
            "status": "planned",
            "restReason": "",
            "shiftSchedule": True,
            "mainOverrideVideoId": None,
            # True  = 这一天仍从 Track 队列取一节（可改视频但推进计划）
            # False = 自定义主课，不消耗 Track 队列、不计入 Track 进度
            # None  = 未设置：有 override 时由 schedule 按规则推断
            "consumeTrack": None,
            "extras": [],
            "completed": False,
            "completedAt": None,
            "note": "",
        }
    return days[date_str]
