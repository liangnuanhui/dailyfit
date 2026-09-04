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


def _disk_mirror_sha(path: Path) -> str | None:
    """磁盘上那份镜像**此刻**的 sha256；文件不在就是 None。

    这就是 ``mirror_sha_prev`` 记的东西（见 ``save_store``）。
    """
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


class StaleDatabaseError(RuntimeError):
    """库里记的镜像指纹与磁盘上的 ``store.json`` 对不上：有人绕过新代码写过镜像。"""


def check_mirror_freshness(db_path: Path | None = None,
                           store_path: Path | None = None) -> None:
    """库里记的镜像指纹与磁盘上的 store.json 对不上就抛 StaleDatabaseError。

    防的是**手动回滚**：有人在 VPS 上直接检出 P2a 之前的旧代码树（或跑一个旧
    镜像），旧代码只认 ``store.json``，往它写了 N 天训练记录，数据库原封不动。
    前滚回新代码后，「DB 是唯一事实源」的规矩会直接加载那个陈旧的库、再把它刷
    回镜像——那 N 天被静默丢弃。指纹能识破它，正因为旧代码碰不到数据库。

    四种放行情形一个都不能少，否则会误伤：没有 JSON、空库、老库（还没有指纹）、
    以及**磁盘 sha == mirror_sha_prev**（落库成功了，但镜像没能跟着落盘：进程
    挂了、或者 ``_write_mirror`` 抛异常后又重试了一次。磁盘还停在落库前那一份，
    库比镜像新，是安全方向）。少了最后一条，一次崩溃或一次磁盘满就会让服务起不来。

    本函数**只读、不写**：判断而已，认领指纹是 ``adopt_mirror_fingerprint``
    的事，两件事分开才好推理。
    """
    p = Path(db_path or DB_PATH)
    sp = Path(store_path or STORE_PATH)

    if not sp.exists():
        return                      # 1. 无据可查：库会重新刷出镜像
    if not p.exists():
        return                      # 1b. 库还不存在：别用 db.connect() 把它建出来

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
        return                      # 5. 落库成功但镜像没落盘：库更新，安全

    mtime = datetime.fromtimestamp(sp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    raise StaleDatabaseError(
        f"检测到陈旧数据库：{p} 记录的镜像指纹与 {sp} 对不上。\n"
        f"\n"
        f"  库里 mirror_sha      : {sha_db[:12]}   （库最后写出的镜像长这样）\n"
        f"  库里 mirror_sha_prev : {(sha_prev or '无')[:12]}   （最后一次落库时，磁盘上是这样）\n"
        f"  磁盘 store.json sha  : {disk_sha[:12]}   （现在磁盘上是这样）\n"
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
        f"   把镜像改名或删掉，程序启动时会用库重新刷出一份：\n"
        f"     mv {sp} {sp}.bak\n"
    )


def adopt_mirror_fingerprint(db_path: Path | None = None,
                             store_path: Path | None = None) -> bool:
    """库里没有指纹、且磁盘镜像与库内容逐字节相等时，认领这个 sha。返回是否认领了。

    P2a 建的现役库没有指纹，走的是 ``check_mirror_freshness`` 的「豁免 3」——
    意味着防呆对它**永远不会响**：第一次写入时 ``load_store`` 已经读出了陈旧库
    的内容，紧接着 ``save_store`` 就把镜像覆盖了，丢数据的正是那一次写入。所以
    要在健康启动时主动补上指纹。

    门槛是**严格字节相等**：``_mirror_bytes(库里的 store) == 磁盘上的字节``。
    只有这样才能证明「库与镜像此刻讲的是同一件事」。绝不能退而求其次去记磁盘
    文件的 sha、或无条件记库内容的 sha——那等于给一个可能已经陈旧的库永久盖章，
    比现在更糟：运维会以为自己受保护了。

    不相等就**什么都不做、正常启动**（失败放行）。第一次部署后因为一个空白字符
    的差异就拒绝启动，是不可接受的。

    诚实的局限：认领保护的是**下一次**回滚。要是部署之前就已经发生过回滚，这次
    认领会因为字节不等而放弃、静默放行——和没有防呆时一样。
    """
    p = Path(db_path or DB_PATH)
    sp = Path(store_path or STORE_PATH)
    if not p.exists() or not sp.exists():
        return False

    conn = db.connect(p)
    try:
        with conn:
            store = db.load_dump(conn)
            if store is None:
                return False                    # 空库：首启会自己写指纹
            if db.read_mirror_sha(conn)[0] is not None:
                return False                    # 已经有了，防呆已武装
            data = _mirror_bytes(store)
            if data != sp.read_bytes():
                return False                    # 对不上：不盖章，放行
            db.write_mirror_sha(conn, hashlib.sha256(data).hexdigest(), None)
            return True
    finally:
        conn.close()


def mirror_guard_unarmed(db_path: Path | None = None,
                         store_path: Path | None = None) -> bool:
    """库非空、镜像也在，但库里没有指纹——防呆响不了。给启动日志报个信。"""
    p = Path(db_path or DB_PATH)
    sp = Path(store_path or STORE_PATH)
    if not p.exists() or not sp.exists():
        return False
    conn = db.connect(p)
    try:
        return db.load_dump(conn) is not None and db.read_mirror_sha(conn)[0] is None
    finally:
        conn.close()


def load_store(path: Path | None = None) -> dict[str, Any]:
    """从 SQLite 读出 store（``path`` 现在是 **DB 路径**）。

    空库 = 第一次跑：导入遗留 JSON（没有就用空 store）并落库。迁移在
    load_dump 之后跑；跑过了（或刚导入）就重新落库并刷新 JSON 镜像。

    镜像字节在事务里算好（指纹是库的状态，跟着事务一起提交），文件在
    ``conn.close()`` **之后**才落盘（那是文件状态，不该占着库锁做 IO）。镜像
    **存在**时的纯读一个字节都不写：``data/store.json`` 的 mtime 不许被碰。

    镜像**不存在**时补写一份（第三个条件）。这是防呆报错里 B 方向的兑现——
    「把 store.json 改名，程序会用库重新刷出一份」必须真的发生：少了它，
    backup_store.sh 没东西可备、GitHub 同步没有源，而且下一次部署会因为
    ``data/store.json`` 缺失直接失败，等于把一个可恢复的状态变成坏掉的部署。
    文件都不在，也就没有 mtime 要保。
    """
    p = Path(path or DB_PATH)
    sp = STORE_PATH
    on_disk = _disk_mirror_sha(sp)      # 落库这一刻磁盘上的镜像（不在就是 None）
    conn = db.connect(p)
    try:
        mirror_data: bytes | None = None
        with conn:
            store = db.load_dump(conn)
            fresh = store is None
            if fresh:
                store = _initial_store()
                db.dump_store(conn, store)
            else:
                store = merge_defaults(store)
            if run_migrations(store) is not None or fresh:
                mirror_data = _mirror_bytes(store)
                db.dump_store(conn, store)     # 先落库：它会清空 meta
                db.write_mirror_sha(
                    conn, hashlib.sha256(mirror_data).hexdigest(), on_disk)
            elif on_disk is None:
                # 只是镜像文件不见了：补文件、补指纹，但**不重写库**——
                # merge_defaults 是读时软合并，那些默认值不许回写进库。
                mirror_data = _mirror_bytes(store)
                db.write_mirror_sha(
                    conn, hashlib.sha256(mirror_data).hexdigest(), None)
    finally:
        conn.close()
    if mirror_data is not None:
        _write_mirror(mirror_data)
    return store


def save_store(store: dict[str, Any], path: Path | None = None) -> None:
    """整体写回 SQLite（``path`` 是 DB 路径），然后刷新 JSON 镜像。

    两个指纹的含义：``mirror_sha`` = 这次将要落盘的那串字节；``mirror_sha_prev``
    = **落库这一刻磁盘上镜像的真实 sha**（不是「上一个 mirror_sha」）。

    差别很要命。``_write_mirror`` 抛异常（磁盘满、权限）**不会杀死进程**：
    handler 返回 500，进程还活着，同一个保存重试一次。若 prev 记的是「上一个
    mirror_sha」，第二次落库会把 prev 改成第一次尝试的 sha，而磁盘上还停在两次
    尝试之前那一份——两个指纹都不等，下次重启就会拒绝启动，其实什么都没丢。
    记「落库那一刻磁盘上是什么」则天然免疫：磁盘没变，prev 就还是它。

    代价是每次保存多读一次镜像文件（几十 KB），可以忽略。

    顺序仍然有讲究：``dump_store`` 第一件事是清空 meta，所以指纹写在它之后，
    两步同一个事务；镜像文件等事务提交完才落盘。
    """
    p = Path(path or DB_PATH)
    data = _mirror_bytes(store)
    sha = hashlib.sha256(data).hexdigest()
    on_disk = _disk_mirror_sha(STORE_PATH)
    conn = db.connect(p)
    try:
        with conn:
            db.dump_store(conn, store)
            db.write_mirror_sha(conn, sha, on_disk)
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
