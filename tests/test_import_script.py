import json
import tempfile
from pathlib import Path

from app import db
from app.migrations import STORE_VERSION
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
        assert stats["version"] == STORE_VERSION and stats["videos"] == 1
        conn = db.connect(tmpdir / "fb.db")
        try:
            out = db.load_dump(conn, db.ensure_owner(conn))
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


def _v1(day: str, title: str) -> dict:
    return {"version": 1, "settings": {},
            "library": {"videos": {"a1": {"id": "a1", "title": title}}, "playlists": {}},
            "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0}},
            "days": {day: {"date": day, "status": "planned"}}}


def test_import_refreshes_json_mirror_next_to_db():
    """镜像永远躺在 DB 旁边——尤其是 --force 恢复之后。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        dbdir = tmpdir / "restore"          # 备份 JSON 与 DB 不同目录，别混在一起
        db_path = dbdir / "fb.db"
        mirror = dbdir / "store.json"

        src = tmpdir / "backup-old.json"
        src.write_text(json.dumps(_v1("2026-01-01", "旧")), encoding="utf-8")
        import_json(src, db_path)

        assert mirror.exists(), "导入后 DB 旁边应当出现 store.json 镜像"
        conn = db.connect(db_path)
        try:
            dumped = db.load_dump(conn, db.ensure_owner(conn))
        finally:
            conn.close()
        text = mirror.read_text(encoding="utf-8")
        assert json.loads(text) == dumped   # 镜像内容 == 库里的真相
        assert text.endswith("\n")

        # --force 恢复到另一份备份后，镜像不许留着恢复前的内容
        newer = tmpdir / "backup-new.json"
        newer.write_text(json.dumps(_v1("2026-02-02", "新")), encoding="utf-8")
        import_json(newer, db_path, force=True)
        assert list(json.loads(mirror.read_text(encoding="utf-8"))["days"]) == ["2026-02-02"]
        assert not list(dbdir.glob("*.tmp")), "原子写不该留下临时文件"
