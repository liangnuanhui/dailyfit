"""Store load/save for ForgeBoard —— SQLite 是事实源，JSON 是镜像。

``data/forgeboard.db`` 保存全部状态；``data/store.json`` 每次写后同步刷新，
只作为回滚保险与备份格式（首次启动时它还是种子：空库会把它导入进来）。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from copy import deepcopy
from datetime import datetime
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


def _mirror_bytes(store: dict[str, Any]) -> bytes:
    """镜像文件的**字节**——指纹算的就是这一串，不能是别的。

    与 ``_write_mirror`` 拆开，是因为 ``hashlib.sha256`` 必须喂给它磁盘上真正
    落下去的那些字节：先 dumps 再 hash 再写，中间任何一步换了编码或缩进，库里
    记的指纹就永远对不上磁盘。结尾那个 "\\n" 也是字节的一部分。
    """
    return (json.dumps(store, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_mirror(data: bytes) -> None:
    """把镜像字节原子地写到 STORE_PATH —— 回滚保险，不是事实源。

    DB 才是唯一事实源，但每次写库后镜像都跟着刷新，所以这份 JSON 永远是新鲜
    的：真出事了，把代码回滚到 JSON 版本就能直接接管；备份 cron
    （scripts/backup_store.sh）和 CD 的 predeploy 快照也因此一行都不用改。
    """
    p = STORE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class StaleDatabaseError(RuntimeError):
    """库里记的镜像指纹与磁盘上的 ``store.json`` 对不上：有人绕过新代码写过镜像。"""


def check_mirror_freshness(db_path: Path | None = None,
                           store_path: Path | None = None) -> None:
    """库里记的镜像指纹与磁盘上的 store.json 对不上就抛 StaleDatabaseError。

    防的是**手动回滚**：有人在 VPS 上直接检出 P2a 之前的旧代码树（或跑一个旧
    镜像），旧代码只认 ``store.json``，往它写了 N 天训练记录，数据库原封不动。
    前滚回新代码后，「DB 是唯一事实源」的规矩会直接加载那个陈旧的库、再把它刷
    回镜像——那 N 天被静默丢弃。指纹能识破它，正因为旧代码碰不到数据库。

    四种放行情形一个都不能少，否则会误伤：没有 JSON、空库、老库（P2a 建的现役
    库还没有指纹）、以及**磁盘 sha == mirror_sha_prev**（上次落库成功、写镜像
    前进程挂了：库比镜像新，是安全方向）。少了最后一条，一次崩溃就会让服务第二
    天起不来。
    """
    p = Path(db_path or DB_PATH)
    sp = Path(store_path or STORE_PATH)

    if not sp.exists():
        return                      # 1. 无据可查：库会重新刷出镜像

    conn = db.connect(p)
    try:
        if db.load_dump(conn) is None:
            return                  # 2. 空库：首启，会从 JSON 种子化
        sha_db, sha_prev = db.read_mirror_sha(conn)
    finally:
        conn.close()

    if sha_db is None:
        return                      # 3. 老库没有指纹：下次写入时补上

    disk_sha = hashlib.sha256(sp.read_bytes()).hexdigest()
    if disk_sha == sha_db:
        return                      # 4. 正常
    if sha_prev is not None and disk_sha == sha_prev:
        return                      # 5. 崩在「已落库、未写镜像」之间：库更新，安全

    mtime = datetime.fromtimestamp(sp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    raise StaleDatabaseError(
        f"检测到陈旧数据库：{p} 记录的镜像指纹与 {sp} 对不上。\n"
        f"\n"
        f"  库里 mirror_sha      : {sha_db[:12]}\n"
        f"  库里 mirror_sha_prev : {(sha_prev or '无')[:12]}\n"
        f"  磁盘 store.json sha  : {disk_sha[:12]}\n"
        f"  store.json 修改时间  : {mtime}\n"
        f"\n"
        f"最可能的原因：有人用 P2a 之前的旧代码写过 {sp.name}（手动回滚、或跑了旧镜像），\n"
        f"那段时间的改动只进了 JSON、没进数据库。直接启动会用陈旧的库覆盖掉它们，\n"
        f"所以进程拒绝启动。二选一处理完再重启：\n"
        f"\n"
        f"A. JSON 才是最新的（手动回滚过，或刚从备份恢复了 {sp.name}）——\n"
        f"   把数据库连同 -wal / -shm 一起改名，程序会拿 JSON 重新种子化：\n"
        f"     mv {p} {p}.stale\n"
        f"     mv {p}-wal {p}-wal.stale   # 文件不存在就跳过\n"
        f"     mv {p}-shm {p}-shm.stale   # 文件不存在就跳过\n"
        f"   改名不是删除：万一 JSON 也有问题，{p.name}.stale 那份还能用\n"
        f"     python3 scripts/import_store_to_sqlite.py <备份.json> --db {p} --force\n"
        f"   捞回来（或者把 .stale 改回原名）。\n"
        f"\n"
        f"B. 库才是最新的（只是手工看过或编辑过 {sp.name}）——\n"
        f"   把镜像改名或删掉，程序会用库重新刷出一份：\n"
        f"     mv {sp} {sp}.bak\n"
    )


def load_store(path: Path | None = None) -> dict[str, Any]:
    """从 SQLite 读出 store（``path`` 现在是 **DB 路径**）。

    空库 = 第一次跑：导入遗留 JSON（没有就用空 store）并落库。迁移在
    load_dump 之后跑；跑过了（或刚导入）就重新落库并刷新 JSON 镜像。

    镜像字节在事务里算好（指纹是库的状态，跟着事务一起提交），文件在
    ``conn.close()`` **之后**才落盘（那是文件状态，不该占着库锁做 IO）。纯读
    这条路径一个字节都不写：``data/store.json`` 的 mtime 不许被碰。
    """
    p = Path(path or DB_PATH)
    conn = db.connect(p)
    try:
        mirror_data: bytes | None = None
        with conn:
            prev, _ = db.read_mirror_sha(conn)      # 先读旧的：dump_store 会清空 meta
            store = db.load_dump(conn)
            fresh = store is None
            if fresh:
                store = _initial_store()
                db.dump_store(conn, store)
            else:
                store = merge_defaults(store)
            if run_migrations(store) is not None or fresh:
                mirror_data = _mirror_bytes(store)
                db.dump_store(conn, store)
                db.write_mirror_sha(
                    conn, hashlib.sha256(mirror_data).hexdigest(), prev)
    finally:
        conn.close()
    if mirror_data is not None:
        _write_mirror(mirror_data)
    return store


def save_store(store: dict[str, Any], path: Path | None = None) -> None:
    """整体写回 SQLite（``path`` 是 DB 路径），然后刷新 JSON 镜像。

    顺序有讲究：指纹算的是**将要落盘的那串字节**，读旧指纹在 ``dump_store``
    之前（它会清空 meta）、写新指纹在它之后，三步同一个事务；镜像文件等事务提
    交完再写。中间崩了的话，库里的 ``mirror_sha`` 领先磁盘一步，磁盘那份正好
    等于 ``mirror_sha_prev`` —— ``check_mirror_freshness`` 认得这个形状，不报警。
    """
    p = Path(path or DB_PATH)
    data = _mirror_bytes(store)
    sha = hashlib.sha256(data).hexdigest()
    conn = db.connect(p)
    try:
        with conn:
            prev, _ = db.read_mirror_sha(conn)
            db.dump_store(conn, store)
            db.write_mirror_sha(conn, sha, prev)
    finally:
        conn.close()
    _write_mirror(data)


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
