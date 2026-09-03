import json
import tempfile
from pathlib import Path

from app import db
from scripts.import_store_to_sqlite import import_json
from tests.test_diff_render import _store


def test_import_migrates_and_counts():
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        src = tmpdir / "store.json"
        v1 = {"version": 1, "settings": {},
              "library": {"videos": {"a1": {"id": "a1", "title": "x"}}, "playlists": {}},
              "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0}},
              "days": {}}
        src.write_text(json.dumps(v1), encoding="utf-8")
        stats = import_json(src, tmpdir / "fb.db")
        assert stats["version"] == 3 and stats["videos"] == 1
        conn = db.connect(tmpdir / "fb.db")
        try:
            out = db.load_dump(conn)
        finally:
            conn.close()
        assert "yt:a1" in out["library"]["videos"]


def test_import_refuses_nonempty_db_without_force():
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        src = tmpdir / "store.json"
        src.write_text(json.dumps(_store()), encoding="utf-8")
        import_json(src, tmpdir / "fb.db")
        try:
            import_json(src, tmpdir / "fb.db")
            assert False, "应当拒绝覆盖非空 DB"
        except SystemExit:
            pass
        import_json(src, tmpdir / "fb.db", force=True)  # --force 放行
