import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

from app import models
from tests.test_diff_render import _store


@contextmanager
def sandbox():
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = tmpdir / "forgeboard.db"
        models.STORE_PATH = tmpdir / "store.json"
        try:
            yield tmpdir
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


def test_save_then_load_is_exact():
    with sandbox():
        store = _store()
        models.save_store(store)
        assert models.load_store() == store


def test_first_load_imports_legacy_json_and_migrates():
    with sandbox():
        v1 = {"version": 1,
              "settings": {"startDate": "2026-07-20"},
              "library": {"videos": {"a1": {"id": "a1", "title": "裸 id 视频"}},
                          "playlists": {}},
              "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0},
                         "B": {"id": "B", "name": "乙", "queue": [], "cursor": 0}},
              "days": {}}
        models.STORE_PATH.write_text(json.dumps(v1), encoding="utf-8")
        store = models.load_store()
        assert store["version"] == 3
        assert "yt:a1" in store["library"]["videos"]        # 迁移跑过了
        assert models.load_store() == store                  # 幂等
        mirrored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        assert mirrored["version"] == 3                      # 镜像已更新


def test_fresh_dir_without_json_creates_empty_store():
    with sandbox():
        store = models.load_store()
        assert store["version"] == models.DEFAULT_STORE["version"]
        assert store["tracks"].keys() == models.DEFAULT_STORE["tracks"].keys()


def test_save_updates_json_mirror():
    with sandbox():
        store = _store()
        store["days"]["2026-08-01"] = {"date": "2026-08-01", "status": "planned",
                                       "extras": [], "note": "镜像检查"}
        models.save_store(store)
        mirrored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        assert mirrored["days"]["2026-08-01"]["note"] == "镜像检查"


def test_db_wins_over_stale_json():
    with sandbox():
        models.save_store(_store())                 # DB + 镜像都写了
        models.STORE_PATH.write_text(json.dumps({"version": 3, "tracks": {}}),
                                     encoding="utf-8")   # 弄脏 JSON
        store = models.load_store()
        assert store["tracks"]                       # 读到的是 DB 的内容，不是脏 JSON
