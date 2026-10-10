import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

from app import db, models
from app.migrations import STORE_VERSION
from app.plan import is_recorded
from app.settle import settle_past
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


def _settled(store):
    """`load_store` 在内存里多做的那一步（P5-A）：把过去固定下来。"""
    from copy import deepcopy

    out = deepcopy(store)
    settle_past(out)
    return out


def test_settling_on_read_never_writes_the_db():
    """固定发生在 `load_store` 里，**只在内存里**（P5 spec §5.1）：纯读不落库。"""
    with sandbox():
        store = _store()
        models.save_store(store, models.owner_user_id())
        loaded = models.load_store(models.owner_user_id())
        assert any(is_recorded(rec) for rec in loaded["days"].values()), "没固定"
        conn = db.connect(models.DB_PATH)
        try:
            assert db.load_dump(conn, db.ensure_owner(conn)) == store
        finally:
            conn.close()


def test_save_then_load_is_exact():
    with sandbox():
        store = _store()
        models.save_store(store, models.owner_user_id())
        # 读出来的 = 存进去的 + 在内存里固定好的过去（P5-A）。固定不写盘，所以库里
        # 仍然逐字节是存进去的那份，见 `test_settling_on_read_never_writes_the_db`。
        assert models.load_store(models.owner_user_id()) == _settled(store)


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
        store = models.load_store(models.owner_user_id())
        assert store["version"] == STORE_VERSION
        assert "yt:a1" in store["library"]["videos"]        # 迁移跑过了
        assert models.load_store(models.owner_user_id()) == store                  # 幂等
        mirrored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        assert mirrored["version"] == STORE_VERSION          # 镜像已更新


def test_fresh_dir_without_json_creates_empty_store():
    with sandbox():
        store = models.load_store(models.owner_user_id())
        assert store["version"] == models.DEFAULT_STORE["version"]
        assert store["library"] == models.DEFAULT_STORE["library"]
        assert "tracks" not in store


def test_save_updates_json_mirror():
    with sandbox():
        store = _store()
        store["days"]["2026-08-01"] = {"date": "2026-08-01",
                                       "extras": [], "note": "镜像检查"}
        models.save_store(store, models.owner_user_id())
        mirrored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        assert mirrored["days"]["2026-08-01"]["note"] == "镜像检查"


def test_db_wins_over_stale_json():
    with sandbox():
        models.save_store(_store(), models.owner_user_id())                 # DB + 镜像都写了
        models.STORE_PATH.write_text(json.dumps({"version": 3, "tracks": {}}),
                                     encoding="utf-8")   # 弄脏 JSON
        store = models.load_store(models.owner_user_id())
        assert store["library"]["playlists"]         # 读到的是 DB 的内容，不是脏 JSON


def test_first_load_mirror_matches_db_content():
    with sandbox():
        v1 = {"version": 1,
              "settings": {"startDate": "2026-07-20"},
              "library": {"videos": {"a1": {"id": "a1", "title": "裸 id 视频"}},
                          "playlists": {}},
              "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0},
                         "B": {"id": "B", "name": "乙", "queue": [], "cursor": 0}},
              "days": {}}
        models.STORE_PATH.write_text(json.dumps(v1), encoding="utf-8")
        store = models.load_store(models.owner_user_id())                          # 首启：空库 + 遗留 JSON
        assert models.STORE_PATH.exists()
        mirrored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        # 镜像与库拼出来的内容一致；读出来的那份另外在内存里固定了过去（P5-A）
        assert _settled(mirrored) == store


def test_pure_read_does_not_touch_json_mtime():
    with sandbox():
        models.save_store(_store(), models.owner_user_id())                           # 库非空，镜像已是最新
        mtime_before = models.STORE_PATH.stat().st_mtime_ns

        store = models.load_store(models.owner_user_id())                           # 纯读：不触发迁移、不是首启

        assert store == _settled(_store())
        assert models.STORE_PATH.stat().st_mtime_ns == mtime_before   # 镜像文件完全没被碰


def test_load_soft_merges_defaults_without_persisting_them():
    with sandbox():
        # 缺 settings / library。（P6 之前这里只放了 `tracks`；轨道删了，换成一条开练日之前的
        # 日记录——开练日之前的日子不会被固定，读出来就是原样。）
        old_day = {"2020-01-01": {"date": "2020-01-01", "note": "很早以前"}}
        partial = {"version": STORE_VERSION, "days": old_day}
        models.save_store(partial, models.owner_user_id())

        store = models.load_store(models.owner_user_id())
        # 比的是 `empty_store()` 而不是 `DEFAULT_STORE`：`startDate` 由
        # `empty_store()` 在建 store 那一刻盖上当天，常量里那个是空串。
        assert store["settings"] == models.empty_store()["settings"]
        assert store["library"] == models.DEFAULT_STORE["library"]
        assert store["days"] == old_day

        # 内存合并不能回写：DB 里仍是残缺版
        conn = db.connect(models.DB_PATH)
        try:
            raw = db.load_dump(conn, db.ensure_owner(conn))
        finally:
            conn.close()
        assert raw["settings"] == {}
        assert raw["library"] == {"videos": {}, "playlists": {}}
        assert raw["days"] == old_day
