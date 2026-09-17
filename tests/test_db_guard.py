"""陈旧数据库防呆：库里记的镜像指纹 vs 磁盘上的 store.json。

要防的事故是**手动回滚**：有人直接检出 P2a 之前的旧代码树（或跑旧镜像），
旧代码只认 ``store.json``，往它写了 N 天记录，数据库时间冻结。前滚回新代码后，
「DB 是唯一事实源」会加载陈旧的库、再把它刷回镜像，那 N 天静默消失。

指纹能识破它，正因为**旧代码碰不到数据库**：库里记着「我最后写出的镜像长什么
样」，旧代码无从更新。反过来，四种放行情形一个都不能少，否则会误伤自己人。

--------------------------------------------------------------------------
P2b-1 第二段（下）：`guard_store_freshness` 从 `app/server.py` 搬到了
`app/boot.py`，下面所有 `server.*` 跟着改成 `boot.*`。

⚠️ **这里有两处按模块属性打的桩**（`boot.check_mirror_freshness` /
`boot.adopt_mirror_fingerprint`），它们能生效的前提是 `app/boot.py` 用
`from app.models import check_mirror_freshness, adopt_mirror_fingerprint` 把这
两个名字绑成**本模块的模块级属性**，并且函数体里直接用裸名字调用。哪天有人把
`app/boot.py` 改成 `models.check_mirror_freshness(...)`，**这两处桩就静默失效、
测试照样绿**，而它们守的东西没了。spec §13.2、`app/boot.py` 的模块注释写死了
这条约束；`tests/test_asgi_skeleton.py` 里有一条断言直接盯着它。
"""

import hashlib
import io
import json
import sqlite3
import tempfile
from contextlib import contextmanager, redirect_stderr
from pathlib import Path

from app import boot, db, models
from app.migrations import STORE_VERSION
from app.settle import settle_past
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
    models._write_mirror = lambda data, path: None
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
        models.save_store(_store(), models.owner_user_id())
        models.check_mirror_freshness()          # 不抛就算通过


def test_old_code_writing_json_behind_our_back_is_detected():
    """主场景：库还是旧的，JSON 被旧代码写过——必须拦下来。"""
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())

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


def test_recovery_direction_b_really_restores_the_mirror():
    """报错里 B 方向说「改名 store.json，程序会用库重新刷出一份」——真的执行一遍。

    光断言消息里有那串字符没有意义：字符串在、行为不在，运维照做之后
    backup_store.sh 没东西可备、GitHub 同步没有源，下一次部署还会因为
    data/store.json 缺失直接失败。
    """
    with _sandbox():
        store = _store()
        models.save_store(store, models.owner_user_id())
        _old_code_writes_json({"version": 3, "days": {"2026-08-03": {}}})

        try:
            models.check_mirror_freshness()
            assert False, "应当抛 StaleDatabaseError"
        except models.StaleDatabaseError as e:
            msg = str(e)

        assert "mirror_sha" in msg and "mirror_sha_prev" in msg
        assert ".stale" in msg                       # 方向 A：库改名，不是删除
        assert "import_store_to_sqlite.py" in msg     # 万一 JSON 也坏了，还能捞
        assert str(models.DB_PATH) in msg and str(models.STORE_PATH) in msg
        assert f"mv {models.STORE_PATH} {models.STORE_PATH}.bak" in msg

        # 照着 B 方向做：镜像改名 → 重启
        models.STORE_PATH.rename(models.STORE_PATH.with_suffix(".json.bak"))
        loaded = models.load_store(models.owner_user_id())

        assert models.STORE_PATH.exists(), "B 方向说会刷出一份新镜像，就必须真的刷"
        mirrored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        settle_past(mirrored)                        # 读出来的那份在内存里固定了过去（P5-A）
        assert mirrored == loaded
        settle_past(store)
        assert loaded == store                       # 内容来自库，不是那份脏 JSON
        models.check_mirror_freshness()               # 而且新镜像的指纹也记上了


def test_missing_mirror_is_refilled_without_rewriting_the_db():
    """补镜像不许把读时软合并出来的默认值回写进库。"""
    with _sandbox():
        partial = {"version": STORE_VERSION, "library": _store()["library"]}  # 缺 settings/days
        models.save_store(partial, models.owner_user_id())
        models.STORE_PATH.unlink()

        models.load_store(models.owner_user_id())

        assert models.STORE_PATH.exists()
        conn = db.connect(models.DB_PATH)
        try:
            raw = db.load_dump(conn, db.ensure_owner(conn))
        finally:
            conn.close()
        assert raw["settings"] == {} and raw["days"] == {}       # 库仍是残缺版


def test_crash_before_mirror_write_is_not_a_false_alarm():
    """落库成功、写镜像前进程挂了：库比镜像新，是安全方向，不许报警。

    少了这一条，一次崩溃就会让服务第二天起不来。
    """
    with _sandbox():
        first = _store()
        models.save_store(first, models.owner_user_id())

        second = _store()
        second["days"]["2026-08-04"] = {"date": "2026-08-04", "status": "planned",
                                        "extras": [], "note": "第二次写"}
        with _mirror_write_disabled():
            models.save_store(second, models.owner_user_id())                # 库进了，磁盘还是第一次那份

        assert json.loads(models.STORE_PATH.read_text(encoding="utf-8")) == first
        models.check_mirror_freshness()              # 必须通过


def test_repeated_mirror_write_failures_are_not_a_false_alarm():
    """prev 记的是「落库那一刻磁盘上是什么」，所以连崩几次也不会误报。

    ``_write_mirror`` 抛异常（磁盘满、权限）**不会杀死进程**：handler 返回 500，
    同一个保存重试一次。若 prev 记的是「上一个 mirror_sha」，重试就会把它顶掉，
    磁盘那一份两个指纹都不等 → 下次重启拒绝启动，而其实什么都没丢。
    """
    with _sandbox():
        first = _store()
        models.save_store(first, models.owner_user_id())

        with _mirror_write_disabled():
            for day in ("2026-08-05", "2026-08-06", "2026-08-07"):
                store = _store()
                store["days"][day] = {"date": day, "status": "planned", "extras": []}
                models.save_store(store, models.owner_user_id())

        assert json.loads(models.STORE_PATH.read_text(encoding="utf-8")) == first
        models.check_mirror_freshness()          # 磁盘没变过，就还是那个 prev


def test_mirror_write_raising_then_retry_is_not_a_false_alarm():
    """更贴近现场的版本：_write_mirror 真的抛，进程活着，同一份 store 重试。"""
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        on_disk_before = models.STORE_PATH.read_bytes()

        store = _store()
        store["days"]["2026-08-08"] = {"date": "2026-08-08", "status": "planned",
                                       "extras": []}

        original = models._write_mirror

        def _disk_full(data: bytes, path: Path) -> None:
            raise OSError(28, "No space left on device")

        models._write_mirror = _disk_full
        try:
            for _ in range(2):                   # 500 → 用户点了重试
                try:
                    models.save_store(store, models.owner_user_id())
                except OSError:
                    pass
        finally:
            models._write_mirror = original

        assert models.STORE_PATH.read_bytes() == on_disk_before
        models.check_mirror_freshness()          # 什么都没丢，不许拦


def test_legacy_db_without_fingerprint_passes():
    """P2a 建的现役库、导入脚本建的老库都没有指纹——放行，下次写入时补上。"""
    with _sandbox():
        conn = db.connect(models.DB_PATH)
        try:
            with conn:
                db.dump_store(conn, _store(), db.ensure_owner(conn))
        finally:
            conn.close()
        _old_code_writes_json({"version": 3, "days": {"2026-08-07": {}}})

        models.check_mirror_freshness()              # 无据可查，不许误伤

        sha_db, sha_prev = _read_shas()
        assert (sha_db, sha_prev) == (None, None)

        models.save_store(_store(), models.owner_user_id())                  # 下一次写入补上指纹
        assert _read_shas()[0] is not None
        models.check_mirror_freshness()


def test_missing_store_json_passes():
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        models.STORE_PATH.unlink()
        models.check_mirror_freshness()              # 无据可查：库会重新刷出镜像


def test_empty_db_starts_normally():
    """空库能正常启动——这才是可观察的行为。

    （代码里那条「load_dump 返回 None」的豁免其实不可达：库空 → 也没有指纹 →
    下一条豁免会接住。留着当纵深防御，但别假装这个测试在验它。）
    """
    with _sandbox():
        _old_code_writes_json(_store())              # 只有 JSON，库还没建
        models.check_mirror_freshness()              # 不抛
        store = models.load_store(models.owner_user_id())                  # 从 JSON 种子化
        assert store["library"]["playlists"]
        models.check_mirror_freshness()              # 种子化之后依然自洽
        assert _read_shas()[0] is not None            # 而且指纹当场就记上了


def test_corrupt_db_is_not_mistaken_for_a_stale_one():
    """库损坏时抛的是 sqlite3.DatabaseError，不是 StaleDatabaseError。

    调用方（boot.guard_store_freshness）分别接住这两种，各给各的处置说明，
    谁都不许漏成 traceback。
    """
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        models.DB_PATH.write_bytes(b"this is definitely not a sqlite database")

        try:
            models.check_mirror_freshness()
        except sqlite3.DatabaseError:
            pass
        except models.StaleDatabaseError:
            assert False, "损坏 ≠ 陈旧，不能混为一谈"
        else:
            assert False, "损坏的库应当抛 sqlite3.DatabaseError"


def test_check_does_not_create_the_database():
    """自检是只读判断：库文件不在就不许 db.connect() 把它建出来。"""
    with _sandbox():
        _old_code_writes_json(_store())
        models.check_mirror_freshness()
        assert not models.DB_PATH.exists(), "自检不该创建数据库文件"


def test_fingerprint_does_not_disturb_exact_roundtrip():
    """指纹是 meta 表里多出来的两行；load_dump 只读 meta.version，不许漏进 store。"""
    with _sandbox():
        store = _store()
        models.save_store(store, models.owner_user_id())
        models.save_store(store, models.owner_user_id())                     # 第二次：prev 也在库里了

        conn = db.connect(models.DB_PATH)
        try:
            dumped = db.load_dump(conn, db.ensure_owner(conn))
            keys = {k for (k,) in conn.execute("SELECT key FROM meta")}
        finally:
            conn.close()

        assert dumped == store                       # 精确往返不受影响
        # `owner_user_id` 也是库级元数据（P3-A）：库的首个账号是谁，和某个用户无关。
        assert keys == {"version", "mirror_sha", "mirror_sha_prev", "owner_user_id"}
        settle_past(store)                           # load_store 在内存里固定过去（P5-A）
        assert models.load_store(models.owner_user_id()) == store


def test_first_load_seeds_fingerprint_too():
    """首启从 JSON 种子化也会刷镜像——那一份同样要留下指纹，否则下次启动靠豁免过关。"""
    with _sandbox():
        v1 = {"version": 1, "settings": {"startDate": "2026-07-20"},
              "library": {"videos": {"a1": {"id": "a1", "title": "裸 id 视频"}},
                          "playlists": {}},
              "tracks": {"A": {"id": "A", "name": "甲", "queue": ["a1"], "cursor": 0}},
              "days": {}}
        models.STORE_PATH.write_text(json.dumps(v1), encoding="utf-8")

        models.load_store(models.owner_user_id())                          # 空库 + 遗留 JSON：种子化 + 迁移

        sha_db, _ = _read_shas()
        assert sha_db == hashlib.sha256(models.STORE_PATH.read_bytes()).hexdigest()
        models.check_mirror_freshness()


def _legacy_db(store: dict) -> None:
    """造一个 P2a 那样的库：内容有了，指纹没有。"""
    conn = db.connect(models.DB_PATH)
    try:
        with conn:
            db.dump_store(conn, store, db.ensure_owner(conn))
    finally:
        conn.close()


def test_adopt_claims_the_fingerprint_when_db_and_mirror_agree():
    """现役库（P2a 建的、没指纹）健康启动时认领指纹，防呆才真的武装起来。"""
    with _sandbox():
        store = _store()
        _legacy_db(store)
        models.STORE_PATH.write_bytes(models._mirror_bytes(store))   # 逐字节相等

        assert models.mirror_guard_unarmed() is True
        assert models.adopt_mirror_fingerprint() is True

        sha, prev = _read_shas()
        assert sha == hashlib.sha256(models.STORE_PATH.read_bytes()).hexdigest()
        assert prev is None
        assert models.mirror_guard_unarmed() is False
        assert models.adopt_mirror_fingerprint() is False            # 已有指纹，不重复认领

        # 武装之后，同一个事故就拦得住了
        _old_code_writes_json({"version": 3, "days": {"2026-08-09": {}}})
        try:
            models.check_mirror_freshness()
        except models.StaleDatabaseError:
            pass
        else:
            assert False, "认领之后必须能拦住陈旧库"


def test_adopt_refuses_to_rubber_stamp_a_mismatch():
    """字节不等就什么都不做、正常启动——绝不能给一个可能已经陈旧的库盖章。"""
    with _sandbox():
        _legacy_db(_store())
        _old_code_writes_json({"version": 3, "days": {"2026-08-10": {}}})  # 与库不同

        assert models.adopt_mirror_fingerprint() is False
        assert _read_shas() == (None, None)          # 一个字都没写进去
        models.check_mirror_freshness()              # 而且仍然放行，不是报错
        assert models.mirror_guard_unarmed() is True  # 但会在启动日志里说自己没武装


def test_adopt_is_a_noop_without_db_or_mirror():
    with _sandbox():
        assert models.adopt_mirror_fingerprint() is False     # 库和镜像都不在
        assert models.mirror_guard_unarmed() is False
        _old_code_writes_json(_store())
        assert models.adopt_mirror_fingerprint() is False     # 只有镜像、库还没建
        assert not models.DB_PATH.exists()


def test_migration_only_path_records_the_fingerprint():
    """非首启、只跑了迁移的那条刷镜像路径——之前没有测试碰过它。"""
    with _sandbox():
        old = _store()
        old["version"] = 1
        old["library"]["videos"] = {"a1": {"id": "a1", "title": "裸 id 视频"}}
        _legacy_db(old)
        models.STORE_PATH.write_bytes(models._mirror_bytes(old))   # 镜像在，不走「补文件」

        store = models.load_store(models.owner_user_id())                  # 非空、非 fresh，只是版本旧

        assert store["version"] == STORE_VERSION and "yt:a1" in store["library"]["videos"]
        sha, _ = _read_shas()
        assert sha == hashlib.sha256(models.STORE_PATH.read_bytes()).hexdigest()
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


# ---------------------------------------------------------------------------
# guard_store_freshness()：它才是真正的守门人。两条 except 分支上一轮只有手工
# 验证，F1（健康但被锁住的库被判成「损坏」，处置说明还会丢数据）正是从这个缺口
# 漏过去的。以下都是回归护栏。
# ---------------------------------------------------------------------------


@contextmanager
def _exclusive_lock(path: Path):
    """另一条连接死死攥着写锁：库毫发无伤，只是这一刻写不进去。"""
    conn = sqlite3.connect(path, timeout=0.1)
    conn.execute("BEGIN EXCLUSIVE")
    try:
        yield
    finally:
        conn.rollback()
        conn.close()


def _guard(err: io.StringIO) -> None:
    """跑一次启动自检，stderr 收进 err；SystemExit 直接冒出去让测试断言。"""
    with redirect_stderr(err):
        boot.guard_store_freshness()


def test_guard_passes_when_the_db_is_merely_locked():
    """被锁住 ≠ 损坏：写锁被别人拿着时必须照常启动。

    ``sqlite3.OperationalError`` 是 ``DatabaseError`` 的子类，而认领是个**写**
    操作。分不清这两者的话，一个健康的库会被判成损坏，运维照着「把库改名、从
    JSON 重建」做完，持锁那位自上次刷镜像以来提交的一切就没了。
    """
    with _sandbox():
        store = _store()
        _legacy_db(store)                            # 没有指纹 → 会尝试认领 = 写
        models.STORE_PATH.write_bytes(models._mirror_bytes(store))

        err = io.StringIO()
        with _exclusive_lock(models.DB_PATH):
            try:
                _guard(err)
            except SystemExit:
                assert False, "被锁住的库不许拦住启动"

        assert "损坏" not in err.getvalue(), "更不许给出会丢数据的『损坏』处置说明"
        assert _read_shas()[0] is None               # 认领确实没成，但没人被挡在门外


def test_guard_passes_when_the_freshness_check_itself_hits_a_locked_db():
    """自检本身撞上 OperationalError 也是放行——活性问题，不是陈旧问题。"""
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        original = boot.check_mirror_freshness

        def _locked() -> None:
            raise sqlite3.OperationalError("database is locked")

        boot.check_mirror_freshness = _locked
        err = io.StringIO()
        try:
            _guard(err)
        except SystemExit:
            assert False, "打不开 ≠ 陈旧，不许拒绝启动"
        finally:
            boot.check_mirror_freshness = original

        assert "跳过" in err.getvalue()               # 但要说清楚这次没检查


def test_guard_refuses_to_start_on_a_corrupt_db():
    """真损坏（不是 SQLite 文件）仍然 fail-closed，且给的是损坏那套说明。"""
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        models.DB_PATH.write_bytes(b"this is definitely not a sqlite database")

        err = io.StringIO()
        try:
            _guard(err)
        except SystemExit as e:
            assert e.code == 1
        else:
            assert False, "损坏的库必须拒绝启动"

        msg = err.getvalue()
        assert "损坏" in msg and str(models.DB_PATH) in msg
        assert "Traceback" not in msg                # 给人看的运维信息，不是崩溃


def test_guard_survives_an_exploding_adoption():
    """认领是锦上添花：它炸了只能让防呆晚一轮武装，不许升级成服务起不来。"""
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        original = boot.adopt_mirror_fingerprint

        def _boom(*a, **kw):
            raise RuntimeError("认领时磁盘炸了")

        boot.adopt_mirror_fingerprint = _boom
        err = io.StringIO()
        try:
            _guard(err)
        except SystemExit:
            assert False, "认领失败不许拦住启动"
        finally:
            boot.adopt_mirror_fingerprint = original

        assert "认领失败" in err.getvalue()


def test_adopt_holds_the_write_lock_across_read_and_write():
    """认领的读—判断—写必须在同一把写锁下（F2）。

    ``with conn:`` 挡不住：Python 的 sqlite3 默认 DEFERRED，压根不 BEGIN，
    而 ``load_dump`` 读完会自己 COMMIT——缝里插进来一次 ``save_store``，认领就会
    把人家刚写好的正确指纹改写成陈旧的。这里在读的**当口**从另一条连接抢写锁，
    抢得到就说明缝还在。
    """
    with _sandbox():
        store = _store()
        _legacy_db(store)
        models.STORE_PATH.write_bytes(models._mirror_bytes(store))

        original = db.load_dump
        observed: list[str] = []

        def _spy(conn, user_id):
            other = sqlite3.connect(models.DB_PATH, timeout=0)
            try:
                other.execute("BEGIN IMMEDIATE")
                observed.append("抢到了写锁")
                other.rollback()
            except sqlite3.OperationalError:
                observed.append("锁在认领手里")
            finally:
                other.close()
            return original(conn, user_id)

        db.load_dump = _spy
        try:
            assert models.adopt_mirror_fingerprint() is True
        finally:
            db.load_dump = original

        assert observed == ["锁在认领手里"]
        assert _read_shas()[0] is not None            # 而且 load_dump 的事务守卫没被绊倒


def test_explicit_db_path_keeps_the_mirror_next_to_that_db():
    """镜像跟着库走：指着副本库跑的调用不许写到真实的 data/store.json（F3/F4）。

    ``scripts/diff_render.py`` 正是这种用法——把线上 store 的副本导进 scratch 库
    再渲染比对。`4a88f22` 关掉的就是这条缝，而「镜像缺失就补刷」这个新分支让
    ``load_store`` 又成了一条写镜像的途径，路径要是取全局，缝就开回来了。
    """
    with _sandbox() as tmpdir:
        models.save_store(_store(), models.owner_user_id())                  # 「真实」那一份，不许被碰
        real_bytes = models.STORE_PATH.read_bytes()
        real_mtime = models.STORE_PATH.stat().st_mtime_ns

        scratch = tmpdir / "scratch"
        scratch.mkdir()
        src = scratch / "backup.json"
        src.write_text(json.dumps(_store(), ensure_ascii=False), encoding="utf-8")
        copy_db = scratch / "forgeboard.db"
        import_json(src, copy_db)
        (scratch / "store.json").unlink()            # 逼出「补刷镜像」那条分支

        models.load_store(models.owner_user_id(copy_db), copy_db)

        assert (scratch / "store.json").exists()     # 补刷到副本旁边
        assert models.STORE_PATH.read_bytes() == real_bytes
        assert models.STORE_PATH.stat().st_mtime_ns == real_mtime, "真实镜像连 mtime 都不许动"

        models.save_store(_store(), models.owner_user_id(copy_db), copy_db)  # save 也一样
        assert models.STORE_PATH.stat().st_mtime_ns == real_mtime
        assert (scratch / "store.json").read_bytes() == models._mirror_bytes(_store())


@contextmanager
def _unreadable(path: Path):
    """镜像还在，但读不出来（权限没了、坏扇区）。root 跑的话这条测试没意义。"""
    mode = path.stat().st_mode
    path.chmod(0o000)
    try:
        yield
    finally:
        path.chmod(mode)


def test_unreadable_mirror_is_never_silently_overwritten():
    """镜像存在却读不了 → 一个字节都不许动它。

    ``_disk_mirror_sha`` 读不到就返回 None，而补刷分支原本只看
    ``on_disk is None``——于是一份读不出来的镜像会被当成「不见了」，
    ``_write_mirror`` 只要目录可写就能 os.replace 掉它：只存在于镜像里的记录
    静默消失，权限还被重置。对一个专门防止镜像被静默覆盖的功能来说方向反了。
    """
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        # 往镜像里塞一条只有它才有的记录，模拟「旧代码写过、库里没有」
        only_in_mirror = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        only_in_mirror["days"]["2026-09-06"] = {"note": "只存在于镜像里"}
        models.STORE_PATH.write_text(
            json.dumps(only_in_mirror, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        before = models.STORE_PATH.read_bytes()
        mtime = models.STORE_PATH.stat().st_mtime_ns

        with _unreadable(models.STORE_PATH):
            models.load_store(models.owner_user_id())

        assert models.STORE_PATH.read_bytes() == before, "读不了就不许重写它"
        assert models.STORE_PATH.stat().st_mtime_ns == mtime
        restored = json.loads(models.STORE_PATH.read_text(encoding="utf-8"))
        assert "2026-09-06" in restored["days"], "只存在于镜像里的记录被抹掉了"


def test_unreadable_mirror_does_not_blow_up_the_startup_guard():
    """自检撞上读不了的镜像 → 放弃判断，不是抛 PermissionError。

    裸 ``sp.read_bytes()`` 会让异常一路冒到 guard_store_freshness()，
    变成一个 traceback——正是自检要消除的东西。
    """
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        with _unreadable(models.STORE_PATH):
            models.check_mirror_freshness()          # 不抛就是通过
            err = io.StringIO()
            with redirect_stderr(err):
                boot.guard_store_freshness()         # 不 SystemExit、不 traceback
            assert "Traceback" not in err.getvalue()
