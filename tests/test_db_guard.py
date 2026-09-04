"""陈旧数据库防呆：库里记的镜像指纹 vs 磁盘上的 store.json。

要防的事故是**手动回滚**：有人直接检出 P2a 之前的旧代码树（或跑旧镜像），
旧代码只认 ``store.json``，往它写了 N 天记录，数据库时间冻结。前滚回新代码后，
「DB 是唯一事实源」会加载陈旧的库、再把它刷回镜像，那 N 天静默消失。

指纹能识破它，正因为**旧代码碰不到数据库**：库里记着「我最后写出的镜像长什么
样」，旧代码无从更新。反过来，四种放行情形一个都不能少，否则会误伤自己人。
"""

import hashlib
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

from app import db, models
from scripts.import_store_to_sqlite import import_json
from tests.test_diff_render import _store


@contextmanager
def _sandbox():
    """tempdir + monkeypatch 两个路径全局。绝不碰真实的 data/。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = tmpdir / "forgeboard.db"
        models.STORE_PATH = tmpdir / "store.json"
        try:
            yield tmpdir
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


@contextmanager
def _mirror_write_disabled():
    """模拟「事务提交了、镜像还没落盘」就崩掉的进程。"""
    original = models._write_mirror
    models._write_mirror = lambda data: None
    try:
        yield
    finally:
        models._write_mirror = original


def _old_code_writes_json(store: dict) -> None:
    """模拟旧代码：整份 dict 读进来、改、整份写回 store.json，完全绕过数据库。"""
    models.STORE_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2),
                                 encoding="utf-8")


def test_check_passes_right_after_save():
    with _sandbox():
        models.save_store(_store())
        models.check_mirror_freshness()          # 不抛就算通过


def test_old_code_writing_json_behind_our_back_is_detected():
    """主场景：库还是旧的，JSON 被旧代码写过——必须拦下来。"""
    with _sandbox():
        models.save_store(_store())

        stolen = _store()
        stolen["days"]["2026-08-02"] = {"date": "2026-08-02", "status": "done",
                                        "extras": [], "note": "旧代码写的一天"}
        _old_code_writes_json(stolen)

        try:
            models.check_mirror_freshness()
        except models.StaleDatabaseError:
            pass
        else:
            assert False, "库陈旧、JSON 被改过，必须抛 StaleDatabaseError"


def test_error_message_carries_both_recovery_directions():
    """报错要能让人自己解决：两个方向的指令 + 三个 sha + 镜像修改时间。"""
    with _sandbox():
        models.save_store(_store())
        _old_code_writes_json({"version": 3, "days": {"2026-08-03": {}}})

        try:
            models.check_mirror_freshness()
            assert False, "应当抛 StaleDatabaseError"
        except models.StaleDatabaseError as e:
            msg = str(e)

        assert "mirror_sha" in msg and "mirror_sha_prev" in msg
        assert ".stale" in msg                       # 方向 A：库改名，不是删除
        assert "import_store_to_sqlite.py" in msg     # 万一 JSON 也坏了，还能捞
        assert "store.json.bak" in msg               # 方向 B：镜像改名
        assert str(models.DB_PATH) in msg and str(models.STORE_PATH) in msg


def test_crash_before_mirror_write_is_not_a_false_alarm():
    """落库成功、写镜像前进程挂了：库比镜像新，是安全方向，不许报警。

    少了这一条，一次崩溃就会让服务第二天起不来。
    """
    with _sandbox():
        first = _store()
        models.save_store(first)

        second = _store()
        second["days"]["2026-08-04"] = {"date": "2026-08-04", "status": "planned",
                                        "extras": [], "note": "第二次写"}
        with _mirror_write_disabled():
            models.save_store(second)                # 库进了，磁盘还是第一次那份

        assert json.loads(models.STORE_PATH.read_text(encoding="utf-8")) == first
        models.check_mirror_freshness()              # 必须通过


def test_two_crashes_in_a_row_still_get_caught():
    """prev 只回溯一步：磁盘落后两代就分不清是崩溃还是回滚，按危险处理。"""
    with _sandbox():
        models.save_store(_store())
        with _mirror_write_disabled():
            for day in ("2026-08-05", "2026-08-06"):
                store = _store()
                store["days"][day] = {"date": day, "status": "planned", "extras": []}
                models.save_store(store)

        try:
            models.check_mirror_freshness()
        except models.StaleDatabaseError:
            pass
        else:
            assert False, "磁盘落后两代应当报警"


def test_legacy_db_without_fingerprint_passes():
    """P2a 建的现役库、导入脚本建的老库都没有指纹——放行，下次写入时补上。"""
    with _sandbox():
        conn = db.connect(models.DB_PATH)
        try:
            with conn:
                db.dump_store(conn, _store())
        finally:
            conn.close()
        _old_code_writes_json({"version": 3, "days": {"2026-08-07": {}}})

        models.check_mirror_freshness()              # 无据可查，不许误伤

        sha_db, sha_prev = _read_shas()
        assert (sha_db, sha_prev) == (None, None)

        models.save_store(_store())                  # 下一次写入补上指纹
        assert _read_shas()[0] is not None
        models.check_mirror_freshness()


def test_missing_store_json_passes():
    with _sandbox():
        models.save_store(_store())
        models.STORE_PATH.unlink()
        models.check_mirror_freshness()              # 无据可查：库会重新刷出镜像


def test_empty_db_passes():
    with _sandbox():
        _old_code_writes_json(_store())              # 只有 JSON，库还没建
        models.check_mirror_freshness()              # 首启：会从 JSON 种子化
        assert models.load_store()["tracks"]         # 而且真的种子化得起来


def test_fingerprint_does_not_disturb_exact_roundtrip():
    """指纹是 meta 表里多出来的两行；load_dump 只读 meta.version，不许漏进 store。"""
    with _sandbox():
        store = _store()
        models.save_store(store)
        models.save_store(store)                     # 第二次：prev 也在库里了

        conn = db.connect(models.DB_PATH)
        try:
            dumped = db.load_dump(conn)
            keys = {k for (k,) in conn.execute("SELECT key FROM meta")}
        finally:
            conn.close()

        assert dumped == store                       # 精确往返不受影响
        assert keys == {"version", "mirror_sha", "mirror_sha_prev"}
        assert models.load_store() == store


def test_first_load_seeds_fingerprint_too():
    """首启从 JSON 种子化也会刷镜像——那一份同样要留下指纹，否则下次启动靠豁免过关。"""
    with _sandbox():
        v1 = {"version": 1, "settings": {"startDate": "2026-07-20"},
              "library": {"videos": {"a1": {"id": "a1", "title": "裸 id 视频"}},
                          "playlists": {}},
              "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0}},
              "days": {}}
        models.STORE_PATH.write_text(json.dumps(v1), encoding="utf-8")

        models.load_store()                          # 空库 + 遗留 JSON：种子化 + 迁移

        sha_db, _ = _read_shas()
        assert sha_db == hashlib.sha256(models.STORE_PATH.read_bytes()).hexdigest()
        models.check_mirror_freshness()


def test_import_script_leaves_a_self_consistent_db():
    """--force 恢复出来的库一启动就是自洽的，不是靠「老库没指纹」蒙混过关。"""
    with _sandbox() as tmpdir:
        src = tmpdir / "backup.json"
        src.write_text(json.dumps(_store(), ensure_ascii=False), encoding="utf-8")

        import_json(src, models.DB_PATH)             # 镜像写在 DB 旁边 = STORE_PATH

        assert _read_shas()[0] is not None           # 走的是正路，不是豁免
        models.check_mirror_freshness()


def _read_shas() -> tuple[str | None, str | None]:
    conn = db.connect(models.DB_PATH)
    try:
        return db.read_mirror_sha(conn)
    finally:
        conn.close()
