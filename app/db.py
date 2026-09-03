"""SQLite 数据层：schema、连接，以及 store dict 的整体落表 / 整体拼回。

设计说明：P2 的目的只是让 P3 能给每张表加 `user_id` 做隔离，不是让 SQL 能查到
day 的每个字段。所以是「实体一行 + JSON payload」而不是把 extras/queue 再拆
成子表——那是 handoff 文档警告过的过度设计。日历渲染要求 dict **精确往返**
（字段有无都不能变，比如 `courseCount` 缺席 ≠ 等于 1 再补上），JSON payload
天然满足这个约束；`pos` 列保留 dict 插入顺序，因为前端展示顺序与
`/api/store/export` 的 diff 都依赖它。

`dump_store` 不管理自己的事务——调用方负责用 `with conn:` 包起来（这样上层
才能把多个写操作合并成一个原子提交）。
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
    conn.execute("PRAGMA user_version=1")
    return conn


def dump_store(conn: sqlite3.Connection, store: dict) -> None:
    """把 store dict 整体写入六张表：先清空再插入。调用方负责事务。"""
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


def load_dump(conn: sqlite3.Connection) -> dict | None:
    """把六张表拼回 store dict；空库（无 meta.version）返回 None。"""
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
