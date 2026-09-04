"""Store load/save for ForgeBoard —— SQLite 是事实源，JSON 是镜像。

``data/forgeboard.db`` 保存全部状态；``data/store.json`` 每次写后同步刷新，
只作为回滚保险与备份格式（首次启动时它还是种子：空库会把它导入进来）。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from app import db
from app.migrations import STORE_VERSION, run_migrations

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STORE_PATH = DATA_DIR / "store.json"   # 遗留 JSON：首启种子 + 每次写后的镜像
DB_PATH = DATA_DIR / "forgeboard.db"   # 事实源

# Every write is a read-modify-write over the whole store, and the server is
# threaded. save_store itself is atomic (one SQLite transaction), but two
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


def merge_defaults(data: dict[str, Any]) -> dict[str, Any]:
    """Soft-merge a raw store dict over the defaults.

    Lifted verbatim out of the old JSON ``load_store``: a hand-edited or
    partial store must not lose the keys it never mentioned, and an absent
    ``version`` means «v1, before versions existed» — not «current».
    """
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
    return base


def _initial_store() -> dict[str, Any]:
    """种子：有遗留 JSON 就导入它，否则一个空 store。只在空库时调用。"""
    p = STORE_PATH
    if p.exists():
        with p.open("r", encoding="utf-8") as f:
            return merge_defaults(json.load(f))
    return empty_store()


def _mirror_json(store: dict[str, Any]) -> None:
    """把 store 原子地写到 STORE_PATH —— 回滚保险，不是事实源。

    DB 才是唯一事实源，但每次写库后镜像都跟着刷新，所以这份 JSON 永远是新鲜
    的：真出事了，把代码回滚到 JSON 版本就能直接接管；备份 cron
    （scripts/backup_store.sh）和 CD 的 predeploy 快照也因此一行都不用改。
    """
    p = STORE_PATH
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


def load_store(path: Path | None = None) -> dict[str, Any]:
    """从 SQLite 读出 store（``path`` 现在是 **DB 路径**）。

    空库 = 第一次跑：导入遗留 JSON（没有就用空 store）并落库。迁移在
    load_dump 之后跑；跑过了（或刚导入）就重新落库并刷新 JSON 镜像。
    """
    p = Path(path or DB_PATH)
    conn = db.connect(p)
    try:
        need_mirror = False
        with conn:
            store = db.load_dump(conn)
            fresh = store is None
            if fresh:
                store = _initial_store()
                db.dump_store(conn, store)
            else:
                store = merge_defaults(store)
            if run_migrations(store) is not None or fresh:
                db.dump_store(conn, store)
                need_mirror = True
    finally:
        conn.close()
    if need_mirror:
        _mirror_json(store)
    return store


def save_store(store: dict[str, Any], path: Path | None = None) -> None:
    """整体写回 SQLite（``path`` 是 DB 路径），然后刷新 JSON 镜像。"""
    p = Path(path or DB_PATH)
    conn = db.connect(p)
    try:
        with conn:
            db.dump_store(conn, store)
    finally:
        conn.close()
    _mirror_json(store)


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
