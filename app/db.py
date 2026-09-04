"""SQLite 数据层：schema、连接，以及 store dict 的整体落表 / 整体拼回。

设计说明：P2 的目的只是让 P3 能给每张表加 `user_id` 做隔离，不是让 SQL 能查到
day 的每个字段。所以是「实体一行 + JSON payload」而不是把 extras/queue 再拆
成子表——那是 handoff 文档警告过的过度设计。日历渲染要求 dict **精确往返**
（字段有无都不能变，比如 `courseCount` 缺席 ≠ 等于 1 再补上），JSON payload
天然满足这个约束；`pos` 列保留 dict 插入顺序，因为前端展示顺序与
`/api/store/export` 的 diff 都依赖它。

`dump_store` 不管理自己的事务——调用方负责用 `with conn:` 包起来（这样上层
才能把多个写操作合并成一个原子提交）；`load_dump` 反过来自己开只读事务，因为
它的六个 SELECT 必须来自同一个快照，谁也不能替它保证这一点。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta      (key  TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings  (key  TEXT PRIMARY KEY, pos INTEGER NOT NULL, value   TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS videos    (id   TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS playlists (id   TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tracks    (id   TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS days      (date TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
"""


def connect(path: Path) -> sqlite3.Connection:
    """打开（必要时创建）SQLite 数据库，建好父目录与 schema，幂等。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_SCHEMA)
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    if version == 0:
        conn.execute("PRAGMA user_version=1")
    return conn


def dump_store(conn: sqlite3.Connection, store: dict) -> None:
    """把 store dict 整体写入六张表：先清空再插入。调用方负责事务。

    注意 meta 也在清空之列：``mirror_sha`` 这类附加行要在本函数**之后**补写
    （见 ``write_mirror_sha``）。
    """
    for table in ("meta", "settings", "videos", "playlists", "tracks", "days"):
        conn.execute(f"DELETE FROM {table}")
    conn.execute("INSERT INTO meta(key, value) VALUES('version', ?)",
                 (str(store.get("version", 1)),))
    for pos, (k, v) in enumerate((store.get("settings") or {}).items()):
        conn.execute("INSERT INTO settings(key, pos, value) VALUES(?,?,?)",
                     (k, pos, json.dumps(v, ensure_ascii=False)))
    lib = store.get("library") or {}
    for table, entries in (("videos", lib.get("videos") or {}),
                           ("playlists", lib.get("playlists") or {}),
                           ("tracks", store.get("tracks") or {})):
        for pos, (key, v) in enumerate(entries.items()):
            conn.execute(f"INSERT INTO {table}(id, pos, payload) VALUES(?,?,?)",
                         (key, pos, json.dumps(v, ensure_ascii=False)))
    for pos, (day, v) in enumerate((store.get("days") or {}).items()):
        conn.execute("INSERT INTO days(date, pos, payload) VALUES(?,?,?)",
                     (day, pos, json.dumps(v, ensure_ascii=False)))


def read_mirror_sha(conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """返回 (mirror_sha, mirror_sha_prev)，没有记录的返回 (None, None)。

    ``mirror_sha`` = 「本次落库之后要写出的那份 store.json 长什么样」；
    ``mirror_sha_prev`` = 「落库那一刻，磁盘上的镜像长什么样」（不是上一个
    ``mirror_sha``，别被 prev 这个名字带偏——见 ``models.save_store``）。

    旧代码只认 JSON、碰不到数据库，所以它改了镜像也没法更新这里——磁盘上的镜像
    对不上库里的指纹，就说明有人绕过新代码写过它（见
    ``models.check_mirror_freshness``）。

    **必须在 ``dump_store`` 之前调用**：``dump_store`` 第一件事就是清空 meta。
    """
    rows = dict(conn.execute(
        "SELECT key, value FROM meta WHERE key IN ('mirror_sha', 'mirror_sha_prev')"))
    return rows.get("mirror_sha"), rows.get("mirror_sha_prev")


def write_mirror_sha(conn: sqlite3.Connection, sha: str, prev: str | None) -> None:
    """把这两个指纹写进 meta 表。调用方负责事务。

    ``prev`` 传的是**落库这一刻磁盘上镜像的 sha**（文件不在就传 None）。

    **必须在 ``dump_store`` 之后调用**，否则刚写的立刻被 DELETE 掉；而且两步
    必须在同一个事务里，中途崩溃不能留下半套指纹。
    """
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('mirror_sha', ?)",
                 (sha,))
    if prev is None:
        conn.execute("DELETE FROM meta WHERE key='mirror_sha_prev'")
    else:
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('mirror_sha_prev', ?)",
            (prev,))


def load_dump(conn: sqlite3.Connection) -> dict | None:
    """把六张表拼回 store dict；空库（无 meta.version）返回 None。

    六个 SELECT 必须落在同一个快照上，所以这里自己开一个只读事务：传统隔离
    模式下 SELECT 走 autocommit（不触发隐式 BEGIN），写者只要在两个 SELECT
    之间提交，拼出来的就是 settings 来自旧快照、days 来自新快照的撕裂 store。
    调用方已经在事务里时（比如把读包进自己的写事务）不重复开、也不替它收尾。
    只读事务 COMMIT 即释放快照，与 ROLLBACK 等价。
    """
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN")
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        if row is None:
            return None

        def table(name, key_col):
            return {k: json.loads(payload) for k, payload in conn.execute(
                f"SELECT {key_col}, payload FROM {name} ORDER BY pos")}

        return {
            "version": int(row[0]),
            "settings": {k: json.loads(v) for k, v in conn.execute(
                "SELECT key, value FROM settings ORDER BY pos")},
            "library": {"videos": table("videos", "id"),
                        "playlists": table("playlists", "id")},
            "tracks": table("tracks", "id"),
            "days": table("days", "date"),
        }
    finally:
        # in_transaction 复查：SQLite 遇到 FULL/IOERR 一类错误会自动回滚，
        # 那时再 COMMIT 会抛异常盖掉真正的报错。
        if own_tx and conn.in_transaction:
            conn.execute("COMMIT")
