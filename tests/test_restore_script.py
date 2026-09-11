"""`scripts/restore_backup.sh` —— 灾难那天真正被执行的那条路径。

每日 cron 现在备的是 `data/forgeboard.db`（`sqlite3 .backup`，产物是一个**裸的
`.db`**，不带 `-wal` / `-shm`）。一轮对抗性复核实证发现：**这份备份恢复不出来**，
两个独立的坑，都在这里钉成回归护栏。

* **CRITICAL 1 —— 恢复完 app 拒绝启动，而屏幕上的指引会销毁刚恢复的库。**
  把旧的 `.db` 拷回去之后，库里记的 `mirror_sha` 与磁盘上那份**一直在更新的**
  `store.json` 对不上，`check_mirror_freshness()` 抛 `StaleDatabaseError`。正确
  处置是把 `store.json` 挪开；照「JSON 才是最新的」那条做，则是拿一份只镜 owner
  一个人的陈旧 JSON 重建新库 —— 第二个用户彻底消失。
  → `test_the_restored_db_boots`

* **CRITICAL 2 —— 陈旧的 `-wal` 会把恢复静默撤销，`integrity_check` 还报 ok。**
  线上 `data/` 里永远躺着 `forgeboard.db-wal`。不删它就直接拷备份进去，SQLite
  会把陈旧的 WAL 重放到恢复出来的库上：运维看到 `ok`，读回来的却是备份之后的
  全部记录。
  → `test_a_stale_wal_does_not_silently_undo_the_restore`

--------------------------------------------------------------------------
## 三条不许改的性质

1. **跑真的脚本**（`tests/test_backup_script.py` / `tests/test_entrypoint.py` 起
   真进程是同一个路子）。这两个失败模式**都是静默的** —— 用 mock 复述一遍 bash
   逻辑等于什么都没验，`integrity_check` 说 ok 的那一份正是坏的那一份。
2. **两个 `FORGEBOARD_*` 全部指进临时目录，并且先把继承来的 `FORGEBOARD_*` 抹
   干净**（`tests/test_entrypoint.py` 的 `_WIPE_PREFIXES` 是同一条红线）。少抹
   一个，开发机上恰好 export 了 `FORGEBOARD_DIR` 的人就会拿**真实的 `data/`**
   跑一遍恢复。
3. **备份夹具用 `sqlite3 .backup` 直接造**，不调 `scripts/backup_store.sh`：产物
   格式就是一个裸 `.db`，直接造等价，而且这套测试不该因为备份脚本改了一行就红。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sqlite3
import sys
import tempfile
import textwrap
from contextlib import contextmanager, redirect_stderr
from io import StringIO
from pathlib import Path

from app import boot, models

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "restore_backup.sh"


# ---------------------------------------------------------------------------
# 沙箱
# ---------------------------------------------------------------------------


@contextmanager
def _sandbox():
    """临时的 APP_DIR + 备份目录，外加 monkeypatch 两个路径全局。

    → (app_dir, dest)。库在 `app_dir/data/forgeboard.db`，恢复前的存档落在 `dest`。

    `models.DB_PATH` / `models.STORE_PATH` 一起改掉：这套测试要用 `app/models.py`
    和 `app/boot.py` 去读脚本恢复出来的库（CRITICAL 1 的断言就是「app 真的能
    起来」），不改路径全局它们会去读**真实的 `data/`**。
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app_dir = root / "app"
        (app_dir / "data").mkdir(parents=True)
        dest = root / "backups"
        dest.mkdir()
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = app_dir / "data" / "forgeboard.db"
        models.STORE_PATH = app_dir / "data" / "store.json"
        try:
            yield app_dir, dest
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


def _run(app_dir: Path, dest: Path, backup: Path | str, *args: str,
         stdin: str = "") -> subprocess.CompletedProcess:
    """跑一次真的 `scripts/restore_backup.sh`。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGEBOARD_")}
    env["FORGEBOARD_DIR"] = str(app_dir)
    env["FORGEBOARD_BACKUP_DIR"] = str(dest)
    assert str(app_dir).startswith(tempfile.gettempdir()) or "/tmp" in str(app_dir), \
        f"沙箱没落在临时目录里：{app_dir}"
    return subprocess.run([str(SCRIPT), str(backup), *args], env=env,
                          input=stdin, capture_output=True, text=True, timeout=120)


def _db(app_dir: Path) -> Path:
    return app_dir / "data" / "forgeboard.db"


def _store(day: str) -> dict:
    return {"version": 3, "days": {day: {"date": day, "status": "done",
                                         "extras": [], "note": ""}}}


def _seed_two_users(days_owner: tuple[str, ...] = ("2026-09-01",),
                    days_second: tuple[str, ...] = ("2026-09-01",)) -> tuple[str, str]:
    """owner + 第二个用户各写几天。第二个用户的数据**只活在库里**（JSON 只镜 owner）。"""
    owner = models.owner_user_id()
    second = models.create_user("second-user")
    models.save_store({"version": 3,
                       "days": {d: {"date": d, "status": "done", "extras": [], "note": ""}
                                for d in days_owner}}, owner)
    models.save_store({"version": 3,
                       "days": {d: {"date": d, "status": "done", "extras": [], "note": ""}
                                for d in days_second}}, second)
    return owner, second


def _snapshot(db_path: Path, out: Path) -> Path:
    """造一份和 cron 产物等价的备份：`sqlite3 .backup` 出来的裸 `.db`。"""
    subprocess.run(["sqlite3", str(db_path), f".backup '{out}'"],
                   check=True, capture_output=True, text=True)
    for suffix in ("-wal", "-shm"):
        Path(str(out) + suffix).unlink(missing_ok=True)
    return out


def _fork_into_wal(db_path: Path, user_id: str, date: str) -> None:
    """让库在备份之后继续分叉，且新数据**留在 `-wal` 里没落盘**。

    线上就是这个样子：服务活着的时候 `forgeboard.db-wal` 一直躺在 `data/` 里，
    刚提交的几天往往还没 checkpoint 回主库文件。子进程 `os._exit()` 不 close，
    正是为了不触发关连接时的 checkpoint —— 干净地 close 掉，WAL 会被清空，这条
    测试就什么都没验。
    """
    code = textwrap.dedent(f"""
        import json, os, sqlite3
        conn = sqlite3.connect({str(db_path)!r})
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute(
            "INSERT OR REPLACE INTO days(user_id, date, pos, payload) VALUES(?,?,?,?)",
            ({user_id!r}, {date!r}, 99,
             json.dumps({{"date": {date!r}, "status": "done", "extras": [], "note": ""}})))
        conn.commit()
        os._exit(0)
    """)
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True)


def _prerestore(dest: Path, pattern: str = "forgeboard.db.prerestore-*") -> list[Path]:
    return sorted(p for p in dest.glob(pattern)
                  if not p.name.endswith(("-wal", "-shm")))


def _report_row(out: str, user_id: str) -> list[str]:
    """报告里那个用户那一行，按空白切开。找不到就断言失败。"""
    for line in out.splitlines():
        fields = line.split()
        if fields and fields[0] == user_id:
            return fields
    assert False, f"恢复报告里没有 {user_id} 这一行：\n{out}"


# ---------------------------------------------------------------------------
# CRITICAL 1：恢复完 app 真的能起来
# ---------------------------------------------------------------------------


def test_the_restored_db_boots():
    """把备份恢复回去之后，启动自检**不许**抛 StaleDatabaseError。

    这条是整件事的验收标准：备份「恢复出来了」不等于「app 能用它启动」。复核实测
    的现场是 —— 库回到了 9-01，磁盘上那份 `store.json` 还停在 9-26，指纹对不上，
    进程拒绝启动，而屏幕上的指引会把刚恢复的库换成一个从陈旧 JSON 重建的新库。
    """
    with _sandbox() as (app_dir, dest):
        owner, _second = _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")

        # 备份之后又练了 25 天：库和 store.json 一起往前走。
        for d in range(2, 27):
            date = f"2026-09-{d:02d}"
            s = models.load_store(owner)
            s["days"][date] = {"date": date, "status": "done", "extras": [], "note": ""}
            models.save_store(s, owner)

        r = _run(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        err = StringIO()
        try:
            with redirect_stderr(err):
                boot.guard_store_freshness()
        except SystemExit as e:                      # noqa: PERF203 - 断言要看到理由
            assert False, (f"恢复完 app 仍然拒绝启动（exit={e.code}）：\n"
                           f"{err.getvalue()}")

        assert sorted(models.load_store(owner)["days"]) == ["2026-09-01"], \
            "读回来的必须是备份里那一天"


# ---------------------------------------------------------------------------
# CRITICAL 2：陈旧的 -wal 不许把恢复撤销
# ---------------------------------------------------------------------------


def test_a_stale_wal_does_not_silently_undo_the_restore():
    """备份之后库继续分叉、新数据留在 `-wal` 里 —— 恢复完读回来的必须是备份。

    不删 `-wal` / `-shm` 就拷备份进去的话，SQLite 会把陈旧的 WAL 重放到恢复出来的
    库上：`PRAGMA integrity_check` 照样说 ok，运维得不到任何「恢复失败了」的信号。
    """
    with _sandbox() as (app_dir, dest):
        owner, _second = _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")

        _fork_into_wal(_db(app_dir), owner, "2026-09-26")
        assert Path(str(_db(app_dir)) + "-wal").stat().st_size > 0, \
            "夹具没造出现场：-wal 是空的，这条测试什么都没验"

        r = _run(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        # 先把"还有没有 -wal"记下来：下面一读库，SQLite 自己就会重新建一个。
        wal_left = Path(str(_db(app_dir)) + "-wal").exists()

        days = sorted(models.load_store(owner)["days"])
        assert days == ["2026-09-01"], f"读回来的不是备份里的内容：{days}"
        assert not wal_left, "恢复完不许留下旧的 -wal，它会在下一次打开时被重放"


# ---------------------------------------------------------------------------
# 第二个用户
# ---------------------------------------------------------------------------


def test_the_second_users_rows_come_back():
    """备份里有第二个用户的行，恢复完就必须还在 —— 他的数据只活在库里。"""
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(days_owner=("2026-09-01", "2026-09-02"),
                                        days_second=("2026-09-03",))
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")

        _db(app_dir).write_bytes(b"whatever happened to the live db")

        r = _run(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        assert sorted(models.load_store(owner)["days"]) == ["2026-09-01", "2026-09-02"]
        assert sorted(models.load_store(second)["days"]) == ["2026-09-03"], \
            "第二个用户的数据没恢复回来"


def test_the_report_shows_how_many_rows_each_user_got_back():
    """运维要一眼看出「第二个人的数据回来了没有」，所以按用户分行打计数。"""
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(
            days_owner=("2026-09-01", "2026-09-02", "2026-09-03"),
            days_second=("2026-09-04",))
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")

        r = _run(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        out = r.stdout
        assert int(_report_row(out, owner)[2]) == 3, f"owner 的 days 计数不对：\n{out}"
        assert int(_report_row(out, second)[2]) == 1, f"第二个用户的 days 计数不对：\n{out}"
        assert "owner" in _report_row(out, owner), "得标出哪一个才是 owner"


# ---------------------------------------------------------------------------
# 动手之前先留一份
# ---------------------------------------------------------------------------


def test_the_current_db_is_kept_before_it_is_overwritten():
    """恢复本身也可能是误操作，不能让它成为不可逆的一步。"""
    with _sandbox() as (app_dir, dest):
        owner, _second = _seed_two_users(days_owner=("2026-09-01",))
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")

        s = models.load_store(owner)
        s["days"]["2026-09-26"] = {"date": "2026-09-26", "status": "done",
                                   "extras": [], "note": ""}
        models.save_store(s, owner)
        before = _db(app_dir).read_bytes()

        r = _run(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        kept = _prerestore(dest)
        assert len(kept) == 1, f"恢复前的库没被留下来：{[p.name for p in kept]}"
        assert kept[0].read_bytes() == before, "留下来的那份必须是原样，不是重新拍的"
        assert kept[0].name in r.stdout, "得把它的名字打出来，运维才知道怎么退回去"


def test_the_store_json_is_moved_aside_not_deleted():
    """指纹自检要过就得挪开 `store.json` —— 但挪开不是删除。"""
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")
        before = models.STORE_PATH.read_bytes()

        r = _run(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        assert not models.STORE_PATH.exists(), "留在原地的话指纹自检会拦住启动"
        kept = sorted(dest.glob("store.json.prerestore-*"))
        assert len(kept) == 1, f"store.json 被删了，没挪开：{[p.name for p in kept]}"
        assert kept[0].read_bytes() == before


# ---------------------------------------------------------------------------
# 拒绝的那几条路：一律不许动现有数据
# ---------------------------------------------------------------------------


def test_a_corrupt_backup_is_refused_without_touching_anything():
    """备份自己就是坏的时候，现役库是**唯一**还活着的一份，一个字节都不许碰。"""
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        before_db = _db(app_dir).read_bytes()
        before_json = models.STORE_PATH.read_bytes()

        bad = dest / "forgeboard.db.daily-20260901-041700"
        bad.write_bytes(b"this is definitely not a sqlite database")

        r = _run(app_dir, dest, bad, "--yes")
        assert r.returncode != 0, "坏备份必须拒绝恢复"
        assert _db(app_dir).read_bytes() == before_db, "拒绝的路径上不许动现役库"
        assert models.STORE_PATH.read_bytes() == before_json
        assert _prerestore(dest) == [], "都没恢复，不该留下 prerestore 存档"


def test_a_missing_backup_is_refused_without_touching_anything():
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        before_db = _db(app_dir).read_bytes()
        before_json = models.STORE_PATH.read_bytes()

        r = _run(app_dir, dest, dest / "forgeboard.db.daily-does-not-exist", "--yes")
        assert r.returncode != 0, "文件不存在必须拒绝恢复"
        assert _db(app_dir).read_bytes() == before_db
        assert models.STORE_PATH.read_bytes() == before_json


def test_it_refuses_while_something_still_holds_the_write_lock():
    """app 还活着就恢复 = 一边换轮胎一边开。检测得到就拒绝，让运维先停。"""
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")
        before_db = _db(app_dir).read_bytes()

        conn = sqlite3.connect(_db(app_dir), timeout=0.1)
        conn.execute("BEGIN EXCLUSIVE")
        try:
            r = _run(app_dir, dest, backup, "--yes")
        finally:
            conn.rollback()
            conn.close()

        assert r.returncode != 0, "有人正拿着写锁，不许恢复"
        assert _db(app_dir).read_bytes() == before_db, "拒绝的路径上不许动现役库"
        assert _prerestore(dest) == []


def test_saying_no_at_the_prompt_restores_nothing():
    """危险操作前要有确认，而「不」必须真的什么都不做。"""
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")
        before_db = _db(app_dir).read_bytes()
        before_json = models.STORE_PATH.read_bytes()

        r = _run(app_dir, dest, backup, stdin="no\n")
        assert r.returncode != 0, "回答不是 yes 就必须中止"
        assert _db(app_dir).read_bytes() == before_db
        assert models.STORE_PATH.read_bytes() == before_json
        assert _prerestore(dest) == []


def test_an_empty_answer_is_not_a_yes():
    """非交互地跑（stdin 是 EOF）而又没给开关时，默认是**不动手**。"""
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")
        before_db = _db(app_dir).read_bytes()

        r = _run(app_dir, dest, backup)          # stdin 空 = 直接 EOF
        assert r.returncode != 0, "读不到确认就必须中止，绝不许当成 yes"
        assert _db(app_dir).read_bytes() == before_db


# ---------------------------------------------------------------------------
# `app/boot.py` 打给运维的处置说明
#
# 脚本写好了不等于运维会用它 —— 灾难那天他看到的是屏幕上那段中文，照着做。所以那
# 段文案本身就是这个修复的一部分：它现在指向的两条路，一条会踩坑 2（手动 cp 备份），
# 一条会踩坑 1（拿只镜 owner 的 JSON 重建）。
# ---------------------------------------------------------------------------


def _guard_message() -> str:
    """跑一次启动自检，把它打给运维的那段文字取回来。必须是拒绝启动那一路。"""
    err = StringIO()
    try:
        with redirect_stderr(err):
            boot.guard_store_freshness()
    except SystemExit as e:
        assert e.code == 1, f"拒绝启动的退出码应当是 1，实际 {e.code}"
        return err.getvalue()
    assert False, f"这一路必须拒绝启动，却放行了：\n{err.getvalue()}"


def _assert_no_bare_cp_onto_the_db(msg: str) -> None:
    """说明里不许出现「把备份 cp 到库文件上」这条指令 —— 它正是坑 2 的本体。"""
    for line in msg.splitlines():
        s = line.strip()
        assert not (s.startswith("cp ") and s.endswith(str(models.DB_PATH))), \
            f"这条指令会让陈旧的 -wal 把恢复静默撤销：{s}"


def test_the_corrupt_db_message_sends_the_operator_to_the_restore_script():
    """库损坏时那段说明：指向恢复脚本，别再教人手动 cp，也别把每日快照说成 JSON。"""
    with _sandbox() as (app_dir, dest):
        _seed_two_users()
        models.DB_PATH.write_bytes(b"this is definitely not a sqlite database")

        msg = _guard_message()

        assert "损坏" in msg and str(models.DB_PATH) in msg   # 原本就守的：给的是损坏那套说明
        assert "Traceback" not in msg                        # 原本就守的：给人看的运维信息
        assert "restore_backup.sh" in msg, "恢复这件事只有一条对的路径，说明里得有它"
        assert "forgeboard.db.daily-" in msg, "每日快照现在是 .db"
        assert "store.json.daily-" not in msg, \
            "每日快照早就不是 JSON 了，这句话在部署 30 天后会变成假的"
        assert "第二个用户" in msg, "拿只镜 owner 的 JSON 重建会丢人，得说出来"
        _assert_no_bare_cp_onto_the_db(msg)


def test_the_stale_db_message_does_not_send_a_fresh_restore_down_option_a():
    """刚从 .db 备份恢复完撞上的那条自检，说明里必须把「照 A 做」的代价讲明白。

    复核照 A 做的实测结果：刚恢复的库被移走，从陈旧 JSON 重建出一个新库，报
    `UnknownUserError`，第二个用户彻底消失。
    """
    with _sandbox() as (app_dir, dest):
        owner, _second = _seed_two_users()
        backup = _snapshot(_db(app_dir), dest / "forgeboard.db.daily-20260901-041700")
        for d in range(2, 6):
            date = f"2026-09-{d:02d}"
            s = models.load_store(owner)
            s["days"][date] = {"date": date, "status": "done", "extras": [], "note": ""}
            models.save_store(s, owner)

        shutil.copy2(backup, models.DB_PATH)         # 手动恢复：正是运维会做的那一步

        msg = _guard_message()

        assert "陈旧数据库" in msg                     # 原本就守的：判的是陈旧，不是损坏
        assert "restore_backup.sh" in msg, "刚从 .db 备份恢复的人得知道有这条正路"
        assert "第二个用户" in msg, "A 会让第二个用户消失，这个代价必须写在屏幕上"
        _assert_no_bare_cp_onto_the_db(msg)
