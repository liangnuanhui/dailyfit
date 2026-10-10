"""P3-A：数据层多用户化。

这一期**只做数据层**，不加任何新登录方式：线上仍然是一个用户、同一个环境变量
口令，只是底下变成了「有一个用户的多用户系统」。所以这套测试守两件事：

1. **隔离**：两个用户互相看不见对方的 videos / playlists / days / settings；
2. **迁移**：单用户老库升到复合主键时，一行不丢、payload 逐字节不变、可重入、
   失败整体回滚。

外加一条最要紧的**约定钉子**：`load_store` / `save_store` 的 `user_id` 是
**必需参数**。给它默认值，任何一处漏传都会静默读到 / 写进别人的训练记录——
不报错、不留痕迹。那是这一期最危险的失败模式，所以用测试把它焊死。
"""

import copy
import inspect
import json
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

from app import auth, db, models
from tests.boot import Boot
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


# ---------------------------------------------------------------------------
# 约定：user_id 是必需参数
# ---------------------------------------------------------------------------


def test_user_id_is_a_required_parameter_on_the_store_api():
    """**这一期最重要的一条测试。**

    `load_store()` / `save_store(store)` 必须直接 `TypeError`，而不是「悄悄用
    某个默认用户」。可选参数意味着：某个 handler 漏传一次，那个请求就读到了别人
    的训练记录——不报错、日志里也没有痕迹，只有当事人看见别人的日历。

    签名检查和真调用两条都要：只看签名，有人加个 `user_id=None` 再在函数体里
    兜底就能骗过去；只看调用，有人把参数改成关键字-only 也可能过。
    """
    for fn, args in ((models.load_store, ()), (models.save_store, ({},))):
        param = inspect.signature(fn).parameters["user_id"]
        assert param.default is inspect.Parameter.empty, \
            f"{fn.__name__} 的 user_id 有默认值了——漏传会静默读到别人的数据"
        try:
            fn(*args)
        except TypeError as e:
            assert "user_id" in str(e), e
        else:
            raise AssertionError(f"{fn.__name__} 少给 user_id 竟然没报错")

    # 数据层同理：db.dump_store / db.load_dump 也不许有默认作用域。
    for fn in (db.dump_store, db.load_dump):
        assert inspect.signature(fn).parameters["user_id"].default \
            is inspect.Parameter.empty, f"db.{fn.__name__} 的 user_id 有默认值了"


def test_an_empty_or_unknown_scope_is_an_error_not_everybody():
    """空 user_id 不是「全部用户」，是错误；不存在的用户也一样。

    没有这条，一次 `load_store("")` 会安静地返回一个空 store，看起来像「这个人
    还没数据」，而真相是作用域根本没解出来。
    """
    with _sandbox():
        models.save_store(_store(), models.owner_user_id())
        for bad in ("", None, "no-such-user"):
            try:
                models.load_store(bad)
            except models.UnknownUserError:
                pass
            else:
                raise AssertionError(f"load_store({bad!r}) 竟然读出了东西")


# ---------------------------------------------------------------------------
# 隔离
# ---------------------------------------------------------------------------


def _two_users():
    """owner + 第二个用户，各自写入不同的数据。返回 (owner_id, other_id)。"""
    owner = models.owner_user_id()
    other = models.create_user("second")

    a = models.empty_store()
    a["library"]["videos"]["yt:only-a"] = {"id": "yt:only-a", "title": "A 的视频"}
    a["library"]["playlists"]["yt:PL"] = {"id": "yt:PL", "title": "A 的片单",
                                          "videoIds": ["yt:only-a"], "following": True,
                                          "excluded": []}
    a["settings"]["playlistOrder"] = ["yt:PL"]
    a["settings"]["startDate"] = "2026-07-24"
    a["days"]["2026-09-01"] = {"date": "2026-09-01", "status": "completed",
                               "note": "A 的记录", "extras": [], "completed": True}
    models.save_store(a, owner)

    b = models.empty_store()
    b["library"]["videos"]["yt:only-b"] = {"id": "yt:only-b", "title": "B 的视频"}
    b["library"]["playlists"]["yt:PL"] = {"id": "yt:PL", "title": "B 的片单",
                                          "videoIds": ["yt:only-b"], "following": True,
                                          "excluded": []}
    b["settings"]["playlistOrder"] = ["yt:PL"]
    b["settings"]["startDate"] = "2026-01-01"
    b["days"]["2026-09-01"] = {"date": "2026-09-01", "status": "rest",
                               "note": "B 的记录", "extras": [], "completed": False}
    models.save_store(b, other)
    return owner, other


def test_two_users_do_not_see_each_others_store():
    """同一天、同一个视频 id，两个用户各存各的——这正是主键必须变复合键的理由。"""
    with _sandbox():
        owner, other = _two_users()

        a = models.load_store(owner)
        b = models.load_store(other)

        assert set(a["library"]["videos"]) == {"yt:only-a"}
        assert set(b["library"]["videos"]) == {"yt:only-b"}
        assert a["library"]["playlists"]["yt:PL"]["videoIds"] == ["yt:only-a"]
        assert b["library"]["playlists"]["yt:PL"]["videoIds"] == ["yt:only-b"]
        assert a["settings"]["startDate"] == "2026-07-24"
        assert b["settings"]["startDate"] == "2026-01-01"
        # 同一个日期键，两份互不相干的记录
        assert a["days"]["2026-09-01"]["note"] == "A 的记录"
        assert b["days"]["2026-09-01"]["note"] == "B 的记录"


def test_writing_as_one_user_never_touches_the_other():
    """B 的整份保存（`dump_store` 会先 DELETE 再 INSERT）不许波及 A 的行。

    这是 `DELETE FROM days` 忘了带 `WHERE user_id=?` 的那种 bug——它不会报错，
    只会把别人的记录全删光。
    """
    with _sandbox():
        owner, other = _two_users()
        before = copy.deepcopy(models.load_store(owner))

        wiped = models.empty_store()          # B 把自己清空
        models.save_store(wiped, other)

        assert models.load_store(owner) == before, "A 的 store 被 B 的保存改动了"
        assert models.load_store(other)["days"] == {}


def test_a_new_user_does_not_inherit_the_legacy_json_seed():
    """遗留 `store.json` 是 **owner 一个人的**训练记录，绝不能变成新用户的初始库。

    （P3-1 把这份 JSON 从仓库里删掉，防的就是同一件事——这里守的是同一条线在
    多用户下的那一半。）
    """
    with _sandbox():
        models.STORE_PATH.write_text(
            json.dumps(_store(), ensure_ascii=False), encoding="utf-8")
        owner = models.owner_user_id()
        assert models.load_store(owner)["library"]["videos"], "owner 应当读到种子"

        other = models.create_user("second")
        fresh = models.load_store(other)
        assert fresh["library"]["videos"] == {}
        assert fresh["days"] == {}
        assert fresh["library"]["playlists"] == {}
        assert fresh["settings"]["playlistOrder"] == []


def test_a_non_owner_save_leaves_the_legacy_mirror_alone():
    """`store.json` 只镜 owner 的 store：备份脚本备的就是它，别人不许覆盖。"""
    with _sandbox():
        owner = models.owner_user_id()
        models.save_store(_store(), owner)
        mirror_bytes = models.STORE_PATH.read_bytes()
        mirror_mtime = models.STORE_PATH.stat().st_mtime_ns

        other = models.create_user("second")
        models.save_store(models.empty_store(), other)

        assert models.STORE_PATH.read_bytes() == mirror_bytes
        assert models.STORE_PATH.stat().st_mtime_ns == mirror_mtime, \
            "非 owner 的保存动了 owner 的镜像（连 mtime 都不许碰）"


# ---------------------------------------------------------------------------
# 越权：404，不是 403
# ---------------------------------------------------------------------------


@contextmanager
def _session_for(user_id: str):
    """给某个 user_id 造一个会话，返回 Cookie 头。

    P3-A 时这里直接往进程内的 `auth._SESSIONS` 里塞一行；P3-B 把会话搬进了
    `sessions` 表（存哈希不存 token），所以改走 `auth.create_session()` —— 同一
    个入口，两条登录路径（口令 / Google）用的也是它。要验的东西没变：
    `require_auth` 交给 handler 的那个作用域。
    """
    token = auth.create_session(user_id)
    try:
        yield {"Cookie": f"{auth.COOKIE_NAME}={token}"}
    finally:
        auth.logout(token)


def test_patching_someone_elses_day_never_reveals_it():
    """B 打 A 的日期：拿到的是 **B 自己**那一天，A 的记录一个字节都不变。

    `PATCH /api/days/<date>` 是这套 API 里唯一一条「客户端指名某个资源」的写
    路由。多用户之后 `date` 只在**调用者自己的** store 里解析，所以别人的
    `2026-09-01` 从这条路由根本不可达；也**不能**去查一次「这天是不是别人的」
    ——那次查询本身就是泄露，而且查完无论回 403 还是回别的，都等于承认它存在。
    """
    with Boot(password="hunter2") as srv:
        owner = models.owner_user_id()
        a = models.load_store(owner)
        # `update`，不是整条换掉：那天已经固定了（P5-A），换掉会把 `settled` 也抹了。
        a["days"].setdefault("2026-09-01", {"date": "2026-09-01"}).update(
            {"status": "completed", "note": "A 的私密备注", "extras": [],
             "completed": True, "completedAt": "2026-09-01T08:00:00",
             "mainOverrideVideoId": None})
        models.save_store(a, owner)
        a_day_before = copy.deepcopy(models.load_store(owner)["days"]["2026-09-01"])

        other = models.create_user("second")
        with _session_for(other) as head:
            status, payload = srv.request(
                "PATCH", "/api/days/2026-09-01", {"note": "B 写的"}, headers=head)

        assert status == 200, payload
        body = json.dumps(payload, ensure_ascii=False)
        assert "A 的私密备注" not in body, "越权请求把别人的记录回显出来了"
        assert payload["store"]["days"]["2026-09-01"]["note"] == "B 写的"
        assert payload["store"]["days"]["2026-09-01"]["completed"] is False
        assert models.load_store(owner)["days"]["2026-09-01"] == a_day_before, \
            "B 的 PATCH 改到了 A 的那一天"


def test_an_out_of_scope_request_is_404_not_403():
    """作用域指向一个库里没有的用户 → **404 `{"error": "not found"}`**。

    403 会告诉对方「东西在，只是不归你」；404 让「不归我」和「压根没有」从外面
    看完全一样。文案也和别处的 404 逐字相同，不多透露一个字。
    """
    with Boot(password="hunter2") as srv:
        with _session_for("ghost-user-0000") as head:
            for method, path, body in (
                ("GET", "/api/state", None),
                ("GET", "/api/store/export", None),
                ("PATCH", "/api/days/2026-09-01", {"note": "x"}),
            ):
                status, payload = srv.request(method, path, body, headers=head)
                assert status == 404, (method, path, status, payload)
                assert payload == {"error": "not found"}, payload


# ---------------------------------------------------------------------------
# schema 迁移：单用户 → 多用户
# ---------------------------------------------------------------------------

_LEGACY_SCHEMA = """
CREATE TABLE meta      (key  TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE settings  (key  TEXT PRIMARY KEY, pos INTEGER NOT NULL, value   TEXT NOT NULL);
CREATE TABLE videos    (id   TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE playlists (id   TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE tracks    (id   TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE days      (date TEXT PRIMARY KEY, pos INTEGER NOT NULL, payload TEXT NOT NULL);
"""


def _legacy_db(path: Path, store: dict | None = None) -> Path:
    """造一个 P2a 形状的单用户库（`PRAGMA user_version = 1`）。

    **故意用手写 SQL 而不是调 `app/db.py`**：那边已经是新 schema 了，用它造不出
    要被迁移的东西。这份字面 schema 就是 `45416fa` 时 `app/db.py:21-26` 的原文。
    """
    store = store if store is not None else _store()
    conn = sqlite3.connect(path)
    try:
        conn.executescript(_LEGACY_SCHEMA)
        conn.execute("PRAGMA user_version=1")
        with conn:
            conn.execute("INSERT INTO meta(key, value) VALUES('version', ?)",
                         (str(store.get("version", 1)),))
            conn.execute("INSERT INTO meta(key, value) VALUES('mirror_sha', 'deadbeef')")
            for pos, (k, v) in enumerate(store["settings"].items()):
                conn.execute("INSERT INTO settings(key, pos, value) VALUES(?,?,?)",
                             (k, pos, json.dumps(v, ensure_ascii=False)))
            for table, entries in (("videos", store["library"]["videos"]),
                                   ("playlists", store["library"]["playlists"]),
                                   ("tracks", store.get("tracks") or {})):
                for pos, (k, v) in enumerate(entries.items()):
                    conn.execute(
                        f"INSERT INTO {table}(id, pos, payload) VALUES(?,?,?)",
                        (k, pos, json.dumps(v, ensure_ascii=False)))
            for pos, (k, v) in enumerate(store["days"].items()):
                conn.execute("INSERT INTO days(date, pos, payload) VALUES(?,?,?)",
                             (k, pos, json.dumps(v, ensure_ascii=False)))
    finally:
        conn.close()
    return path


def _raw_rows(path: Path) -> dict[str, list[tuple]]:
    """五张表的 (key, pos, payload)，**不经过 app/db.py** —— 迁移前后逐字节比对用。"""
    conn = sqlite3.connect(path)
    try:
        out = {}
        for table, key_col, val_col in db.SCOPED_TABLES:
            out[table] = list(conn.execute(
                f"SELECT {key_col}, pos, {val_col} FROM {table} ORDER BY {key_col}"))
        return out
    finally:
        conn.close()


def test_migration_moves_every_row_to_the_owner_byte_for_byte():
    """行数逐表相等 + payload 逐字节不变 + 全部归到 owner 名下。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = _legacy_db(Path(tmp) / "fb.db")
        before = _raw_rows(path)
        assert any(before.values()), "夹具没造出数据，这条测试什么都没验"

        conn = db.connect(path)                      # 迁移发生在这里
        try:
            owner = db.owner_id(conn)
            assert owner and db.user_exists(conn, owner)
            after = {}
            for table, key_col, val_col in db.SCOPED_TABLES:
                rows = list(conn.execute(
                    f"SELECT user_id, {key_col}, pos, {val_col} FROM {table} "
                    f"ORDER BY {key_col}"))
                assert all(r[0] == owner for r in rows), f"{table} 有行没归到 owner"
                after[table] = [tuple(r[1:]) for r in rows]
        finally:
            conn.close()

        for table in before:
            assert len(after[table]) == len(before[table]), \
                f"{table} 行数变了：{len(before[table])} → {len(after[table])}"
        assert after == before, "payload / pos 不是逐字节搬过来的"


def test_migration_bumps_schema_version_but_not_store_version():
    """`PRAGMA user_version`（schema）升到最新；`meta.version`（store dict）不动。

    两个版本号是两码事：一个说「表长什么样」，一个说 `app/migrations.py` 的
    `STORE_VERSION` 把 dict 迁到了第几版。这一期只动前者。
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = _legacy_db(Path(tmp) / "fb.db")
        conn = sqlite3.connect(path)
        store_version_before = conn.execute(
            "SELECT value FROM meta WHERE key='version'").fetchone()[0]
        conn.close()

        conn = db.connect(path)
        try:
            # P3-A 时这里是 2；P3-B 的 v3 迁移接着跑，所以连一次就直接到最新。
            assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
            assert conn.execute(
                "SELECT value FROM meta WHERE key='version'").fetchone()[0] \
                == store_version_before
            # 库级元数据不许被迁移弄丢
            assert conn.execute(
                "SELECT value FROM meta WHERE key='mirror_sha'").fetchone()[0] \
                == "deadbeef"
        finally:
            conn.close()


def test_migration_is_reentrant():
    """连跑两次：不报错、行数不变、owner 还是同一个（不许再建一个用户）。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = _legacy_db(Path(tmp) / "fb.db")
        conn = db.connect(path)
        first_owner = db.owner_id(conn)
        first_rows = _raw_rows(path)
        conn.close()

        conn = db.connect(path)                      # 第二遍
        try:
            assert db.migrate_schema(conn) is None, "第二遍不该再搬一次"
            assert db.owner_id(conn) == first_owner, "又建了一个 owner"
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
        finally:
            conn.close()
        assert _raw_rows(path) == first_rows


def test_migration_rolls_back_as_a_whole_when_it_fails_halfway():
    """搬到一半抛异常 → 库必须停在**迁移前**的状态：老 schema、老数据、老版本号。

    这条守的是事务边界。少了它，一次磁盘满或一次 bug 就会留下「videos 搬了、
    days 没搬」的半套库——而那时人还以为迁移只是「失败了，重跑就好」。
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = _legacy_db(Path(tmp) / "fb.db")
        before = _raw_rows(path)

        real_move = db._move_table
        moved: list[str] = []

        def boom(conn, table, key_col, value_col, user_id):
            if len(moved) >= 2:                      # 前两张搬完了，第三张炸
                raise sqlite3.OperationalError("disk I/O error")
            moved.append(table)
            return real_move(conn, table, key_col, value_col, user_id)

        db._move_table = boom
        try:
            db.connect(path)
        except sqlite3.OperationalError:
            pass
        else:
            raise AssertionError("注入的失败没有冒出来")
        finally:
            db._move_table = real_move

        assert len(moved) == 2, moved                # 确实搬了一部分才炸
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
            for table, _key, _val in db.SCOPED_TABLES:
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
                assert "user_id" not in cols, f"{table} 停在了迁移后的形状"
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0
            assert conn.execute(
                "SELECT value FROM meta WHERE key=?",
                (db.OWNER_META_KEY,)).fetchone() is None
        finally:
            conn.close()
        assert _raw_rows(path) == before, "回滚之后数据变了"


def test_migrated_db_renders_the_same_calendar():
    """迁移前后日历逐行全等——归属变了，人看见的东西一个像素都没变。"""
    from scripts.diff_render import render_lines

    with tempfile.TemporaryDirectory() as tmp:
        store = _store()
        path = _legacy_db(Path(tmp) / "fb.db", store)
        # 读出来的 store 会在内存里固定过去（P5-A），而 P6 起没打卡的过去会让未来的课
        # 重新排（P6 spec §4.2）——所以「迁移前」那一侧也先固定，比的是同一件事。
        from app.settle import settle_past
        before_store = copy.deepcopy(store)
        # v9 之后 `load_store` 先跑 v9 迁移再固定过去：「迁移前」那一侧做同一件事。
        from datetime import date

        from tests.legacy_days import as_v9
        as_v9(before_store, today=date.today())
        settle_past(before_store)
        before = render_lines(before_store)

        after = render_lines(models.load_store(models.owner_user_id(path), path))
        assert after == before
