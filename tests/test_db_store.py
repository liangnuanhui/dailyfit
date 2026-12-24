import sqlite3
import tempfile
from pathlib import Path

from app import db


def test_connect_creates_schema_idempotently():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sub" / "fb.db"
        conn = db.connect(path)
        try:
            names = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            assert {"meta", "users", "settings", "videos", "playlists",
                    "tracks", "days"} <= names
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
            # 五张数据表的主键都是复合键 (user_id, 原主键)
            for table, key_col, _val in db.SCOPED_TABLES:
                pk = [r[1] for r in conn.execute(f"PRAGMA table_info({table})") if r[5]]
                assert pk == ["user_id", key_col], (table, pk)
        finally:
            conn.close()
        conn2 = db.connect(path)  # 第二次连接不报错、不重建
        conn2.close()


import copy
import json

from tests.test_diff_render import _store


def _roundtrip(store):
    with tempfile.TemporaryDirectory() as tmp:
        conn = db.connect(Path(tmp) / "fb.db")
        try:
            owner = db.ensure_owner(conn)
            with conn:
                db.dump_store(conn, store, owner)
            return db.load_dump(conn, owner)
        finally:
            conn.close()


def test_roundtrip_is_exact_for_v3():
    store = _store()
    store["library"]["videos"]["yt:a1"]["playlistIndex"] = 7   # 遗留未知字段也要原样保住
    store["days"]["2026-07-22"] = {"date": "2026-07-22", "status": "planned",
                                   "courseCount": 2, "extras": [], "note": ""}
    before = copy.deepcopy(store)
    assert _roundtrip(store) == before


def test_roundtrip_preserves_dict_order():
    store = _store()
    store["library"]["videos"] = {
        "yt:z9": {"id": "yt:z9", "title": "z"},
        "yt:a1": {"id": "yt:a1", "title": "a"},
    }
    out = _roundtrip(store)
    assert list(out["library"]["videos"]) == ["yt:z9", "yt:a1"]


def test_roundtrip_keeps_v1_shape_verbatim():
    v1 = {"version": 1,
          "settings": {"startDate": "2026-07-24", "trackOrder": ["B", "A"]},
          "library": {"videos": {"a1": {"id": "a1", "title": "裸 id"}}, "playlists": {}},
          "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0}},
          "days": {}}
    assert _roundtrip(v1) == v1


def test_empty_db_loads_as_none():
    with tempfile.TemporaryDirectory() as tmp:
        conn = db.connect(Path(tmp) / "fb.db")
        try:
            assert db.load_dump(conn, db.ensure_owner(conn)) is None
        finally:
            conn.close()


def test_dump_replaces_previous_content():
    store = _store()
    with tempfile.TemporaryDirectory() as tmp:
        conn = db.connect(Path(tmp) / "fb.db")
        try:
            owner = db.ensure_owner(conn)
            with conn:
                db.dump_store(conn, store, owner)
            smaller = _store()
            del smaller["library"]["videos"]["bili:BV1x"]
            with conn:
                db.dump_store(conn, smaller, owner)
            assert db.load_dump(conn, owner) == smaller
        finally:
            conn.close()


from scripts.diff_render import render_lines


def test_roundtrip_renders_identically():
    store = _store()
    assert render_lines(_roundtrip(store)) == render_lines(store)


def test_connect_sets_user_version_on_fresh_db():
    with tempfile.TemporaryDirectory() as tmp:
        conn = db.connect(Path(tmp) / "fb.db")
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        finally:
            conn.close()


def test_connect_does_not_reset_existing_user_version():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fb.db"
        conn = db.connect(path)
        future_version = db.SCHEMA_VERSION + 1
        conn.execute(f"PRAGMA user_version={future_version}")
        conn.close()

        conn2 = db.connect(path)
        try:
            assert conn2.execute("PRAGMA user_version").fetchone()[0] == future_version
        finally:
            conn2.close()
