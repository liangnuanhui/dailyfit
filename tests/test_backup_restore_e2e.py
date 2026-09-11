"""备份脚本 → 恢复脚本 → app 启动：这三步**串起来**的那条路径。

`tests/test_backup_script.py`（备份）和 `tests/test_restore_script.py`（恢复）
各自全绿，但它们从来没有一起跑过 —— 恢复那套的备份夹具是拿
`sqlite3 <db> ".backup <file>"` 直接造的，刻意没有调用 `scripts/backup_store.sh`
（当时两个文件在被并行修改，那是对的选择）。于是这件事没有任何测试在守：

    **备份脚本每天 4:17 实际产出的那份文件，恢复脚本能不能吃下、
      恢复完 app 能不能起来。**

而这正是这两个脚本存在的全部意义。中间任何一处对不上 —— 文件名的形状、
`.backup` 产物的附属文件、权限、`store.json` 的处置 —— 都只会在**真的需要恢复
数据的那一天**才被发现，那天没有第二次机会。

--------------------------------------------------------------------------
## 三条不许改的性质

1. **每一步都跑真的脚本**，不许用等价物替代。这条缝上的失败模式全是静默的：
   `PRAGMA integrity_check` 对一份被陈旧 WAL 悄悄撤销掉的恢复照样说 ok。把哪
   一步换成「等价的一行 Python」，验的就不再是线上那天会发生的事。
2. **必须走 `app/boot.py` 的启动自检**，不许只用裸 `sqlite3.connect` 读回内容。
   第一版交付的恢复测试全部只读内容、从没走过 app 的启动路径，整个恢复面因此
   漏掉了两条 CRITICAL（陈旧镜像指纹拒绝启动、陈旧 `-wal` 静默撤销恢复）。
3. **两个 `FORGEBOARD_*` 全部指进临时目录，并且先把继承来的 `FORGEBOARD_*` 抹
   干净**（`tests/test_entrypoint.py` 的 `_WIPE_PREFIXES` 是同一条红线）。少抹
   一个，开发机上恰好 export 了 `FORGEBOARD_DIR` 的人就会拿**真实的 `data/`**
   跑一遍恢复。
"""

from __future__ import annotations

import os
import subprocess
import sqlite3
import sys
import tempfile
import textwrap
from contextlib import contextmanager, redirect_stderr
from io import StringIO
from pathlib import Path

from app import boot, db, models

ROOT = Path(__file__).resolve().parent.parent
BACKUP_SCRIPT = ROOT / "scripts" / "backup_store.sh"
RESTORE_SCRIPT = ROOT / "scripts" / "restore_backup.sh"


# ---------------------------------------------------------------------------
# 沙箱
# ---------------------------------------------------------------------------


@contextmanager
def _sandbox():
    """临时的 APP_DIR + 备份目录，外加 monkeypatch 两个路径全局。

    → (app_dir, dest)。库在 `app_dir/data/forgeboard.db`，备份落在 `dest`。

    `models.DB_PATH` / `models.STORE_PATH` 一起改掉：这套测试要用 `app/models.py`
    和 `app/boot.py` 去读脚本恢复出来的库（「app 真的能起来」是验收标准），
    不改路径全局它们会去读**真实的 `data/`**。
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


def _env(app_dir: Path, dest: Path) -> dict[str, str]:
    """两个脚本共用的环境。继承来的 `FORGEBOARD_*` 显式抹掉 —— 否则「动的是哪个
    目录」这件事由跑测试的那台机器决定，换台机器结论就变。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGEBOARD_")}
    env["FORGEBOARD_DIR"] = str(app_dir)
    env["FORGEBOARD_BACKUP_DIR"] = str(dest)
    env["FORGEBOARD_BACKUP_KEEP_DAYS"] = "30"
    assert str(app_dir).startswith(tempfile.gettempdir()) or "/tmp" in str(app_dir), \
        f"沙箱没落在临时目录里：{app_dir}"
    return env


def _run_backup(app_dir: Path, dest: Path) -> subprocess.CompletedProcess:
    """跑一次真的 `scripts/backup_store.sh`（= VPS 上 4:17 那次 cron）。"""
    return subprocess.run([str(BACKUP_SCRIPT)], env=_env(app_dir, dest),
                          capture_output=True, text=True, timeout=120)


def _run_restore(app_dir: Path, dest: Path, backup: Path | str,
                 *args: str) -> subprocess.CompletedProcess:
    """跑一次真的 `scripts/restore_backup.sh`（= 灾难那天手敲的那一条）。"""
    return subprocess.run([str(RESTORE_SCRIPT), str(backup), *args],
                          env=_env(app_dir, dest), input="",
                          capture_output=True, text=True, timeout=120)


def _db(app_dir: Path) -> Path:
    return app_dir / "data" / "forgeboard.db"


def _dailies(dest: Path) -> list[Path]:
    """备份目录里**能拿来恢复**的那些文件（`-wal` / `-shm` 不算数）。"""
    return sorted(p for p in dest.glob("forgeboard.db.daily-*")
                  if not p.name.endswith(("-wal", "-shm")))


# ---------------------------------------------------------------------------
# 夹具：真实结构的库、两个用户、WAL 现场
# ---------------------------------------------------------------------------


def _store_of(days: tuple[str, ...]) -> dict:
    return {"version": 3,
            "days": {d: {"date": d, "status": "done", "extras": [], "note": ""}
                     for d in days}}


def _seed_two_users(days_owner: tuple[str, ...],
                    days_second: tuple[str, ...]) -> tuple[str, str]:
    """owner + 第二个用户各写几天，走真的 `app/models.py`（真 schema、真指纹）。

    第二个用户的数据**只活在库里**：`store.json` 只镜 owner 一个人（P3-A 的
    `_is_owner`）。整条备份/恢复链路要守的核心就是他那些行。
    """
    owner = models.owner_user_id()
    second = models.create_user("second-user")
    models.save_store(_store_of(days_owner), owner)
    models.save_store(_store_of(days_second), second)
    return owner, second


def _append_day(user_id: str, date: str) -> None:
    """让某个用户往前多练一天（owner 的话，`store.json` 也跟着往前走）。"""
    s = models.load_store(user_id)
    s["days"][date] = {"date": date, "status": "done", "extras": [], "note": ""}
    models.save_store(s, user_id)


def _fork_into_wal(db_path: Path, user_id: str, date: str) -> None:
    """再写一天，且这一天**留在 `-wal` 里没落盘**。

    线上就是这个样子：服务活着的时候 `forgeboard.db-wal` 一直躺在 `data/` 里，
    刚提交的几天往往还没 checkpoint 回主库文件。子进程 `os._exit()` 不 close，
    正是为了不触发关连接时的 checkpoint —— 干净地 close 掉，WAL 会被清空，现场
    就没了。（与 `tests/test_restore_script.py` 同一个夹具，理由也一样。）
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
    assert Path(str(db_path) + "-wal").stat().st_size > 0, \
        "夹具没造出现场：-wal 是空的，这条测试什么都没验"


# ---------------------------------------------------------------------------
# 读回来
# ---------------------------------------------------------------------------


def _days_in_backup(backup: Path, user_id: str) -> list[str]:
    """直接从备份**文件**里读某个用户的天数。

    裸 `sqlite3.connect` 而不是 `db.connect`：后者会跑迁移、建 owner，那是**改动
    备份**，验的东西就不再是「这份备份里原本有什么」。读完把 sqlite3 顺手长出来的
    `-wal` / `-shm` 收掉 —— 备份目录里那份 0 字节的 `-wal` 会被 `backup_store.sh`
    的 `ls -1t` 挑成「最新一份」。
    """
    conn = sqlite3.connect(backup)
    try:
        dump = db.load_dump(conn, user_id)
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        Path(str(backup) + suffix).unlink(missing_ok=True)
    assert dump is not None, f"备份里 {user_id} 一行都没有：{backup}"
    return sorted(dump["days"])


def _days_live(user_id: str) -> list[str]:
    """app 读现役库时看到的天数（走真的 `app/models.py`）。"""
    return sorted(models.load_store(user_id)["days"])


def _boot_or_fail(context: str) -> None:
    """跑一次真的启动自检。拒绝启动 = 这条测试红，并且把运维会看到的那段话带上。

    这一步是整件事的验收标准：备份「恢复出来了」不等于「app 能用它启动」。
    """
    err = StringIO()
    try:
        with redirect_stderr(err):
            boot.guard_store_freshness()
    except SystemExit as e:
        assert False, (f"{context}：恢复完 app 仍然拒绝启动（exit={e.code}）：\n"
                       f"{err.getvalue()}")


# ---------------------------------------------------------------------------
# 1. 全链路：备份脚本 → 库继续往前走 → 恢复脚本 → app 起来
# ---------------------------------------------------------------------------


def test_a_real_daily_backup_restores_and_the_app_boots():
    """cron 产出的那份文件，恢复脚本吃得下，恢复完 app 起得来，两个人的数据都在。

    红的时候对应的生产事故：灾难那天照 README 敲完恢复命令，屏幕上一片 ok，
    实际拿回来的却不是备份那一刻的库 —— 或者干脆起不来。这条链路上任何一环
    （备份产物的形状、`-wal` 的清理、`store.json` 的挪开）断了都在这里响。

    **恢复时给的是裸文件名**，不是全路径：运维手册（`scripts/restore_backup.sh`
    的开头）教的就是这一条，而这个文件名是备份脚本自己起的。名字的形状是两个
    脚本之间唯一的接口，只有把两边串起来跑才验得到。
    """
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(days_owner=("2026-09-01", "2026-09-02"),
                                        days_second=("2026-09-03",))

        # ── 第 2 步：真的备份脚本 ──────────────────────────────────────
        r = _run_backup(app_dir, dest)
        assert r.returncode == 0, f"备份失败：\n{r.stdout}\n{r.stderr}"
        made = _dailies(dest)
        assert len(made) == 1, f"备份脚本没产出恰好一份日常备份：{[p.name for p in made]}"
        backup = made[0]

        # 备份的那一刻确实包含两个人 —— 后面的断言才有意义。
        assert _days_in_backup(backup, owner) == ["2026-09-01", "2026-09-02"]
        assert _days_in_backup(backup, second) == ["2026-09-03"]

        # ── 第 3 步：库继续往前走，并且新数据还留在 -wal 里 ────────────
        _append_day(owner, "2026-09-20")       # owner 写库 → store.json 跟着刷新
        _append_day(second, "2026-09-21")      # 第二个用户只写库
        _fork_into_wal(_db(app_dir), owner, "2026-09-26")

        # ── 第 4 步：真的恢复脚本，参数是裸文件名 ──────────────────────
        r = _run_restore(app_dir, dest, backup.name, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        # 「还有没有 -wal」得先记下来：下面一读库，SQLite 自己就会重新建一个。
        # 但断言留到最后 —— 内容对不对才是这条测试的主诉，文件层的残留是次要证据，
        # 先断言它会让「数据错了」被一句「多了个文件」盖住。
        wal_left = Path(str(_db(app_dir)) + "-wal").exists()

        # ── 第 7 步：app 真的能起来（放在读库之前：自检必须先跑） ───────
        _boot_or_fail("走完备份→恢复全链路之后")

        # ── 第 5、6 步：内容 == 备份那一刻，两个人的行都回来了 ──────────
        assert _days_live(owner) == ["2026-09-01", "2026-09-02"], \
            "owner 读回来的不是备份那一刻的内容"
        assert _days_live(second) == ["2026-09-03"], \
            "第二个用户的数据没恢复回来 —— 他的记录只活在库里，丢了就没有别的副本"

        assert not wal_left, "恢复完不许留下旧的 -wal，它会在下一次打开时被重放"


# ---------------------------------------------------------------------------
# 2. 备份是在「新数据还在 WAL 里」的时候拍的
# ---------------------------------------------------------------------------


def test_rows_that_were_still_in_the_wal_at_backup_time_survive_the_restore():
    """4:17 拍快照时还没 checkpoint 的那几天，必须能一路活到恢复完的库里。

    红的时候对应的生产事故：服务活着的时候 cron 跑备份（线上的常态），刚提交的
    几天只在 `forgeboard.db-wal` 里。备份端漏了它 = 备的是几天前的库；恢复端漏了
    它 = 恢复出来少几天。两端各自的测试都盯着自己那一半，只有串起来才知道这几天
    真的走完了全程。
    """
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(days_owner=("2026-09-01",),
                                        days_second=("2026-09-02",))
        # 备份**之前**制造现场：这两天只在 WAL 里，主库文件里没有。
        _fork_into_wal(_db(app_dir), owner, "2026-09-10")
        _fork_into_wal(_db(app_dir), second, "2026-09-11")

        r = _run_backup(app_dir, dest)
        assert r.returncode == 0, f"备份失败：\n{r.stdout}\n{r.stderr}"
        backup = _dailies(dest)[0]

        # 灾难：库文件被写坏（磁盘满、拷了一半）。
        _db(app_dir).write_bytes(b"whatever happened to the live db")
        Path(str(_db(app_dir)) + "-wal").unlink(missing_ok=True)
        Path(str(_db(app_dir)) + "-shm").unlink(missing_ok=True)

        r = _run_restore(app_dir, dest, backup, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"

        _boot_or_fail("恢复一份「拍摄时数据还在 WAL 里」的备份之后")

        assert _days_live(owner) == ["2026-09-01", "2026-09-10"], \
            "owner 那天还在 WAL 里没落盘，走完备份→恢复之后不见了"
        assert _days_live(second) == ["2026-09-02", "2026-09-11"], \
            "第二个用户那天还在 WAL 里没落盘，走完备份→恢复之后不见了"


# ---------------------------------------------------------------------------
# 3. 去重不许破坏恢复链路
# ---------------------------------------------------------------------------


def test_a_deduped_backup_run_still_leaves_a_restorable_file():
    """连着跑两次备份（第二次因为库没变而跳过），剩下的唯一那份仍然恢复得出来。

    红的时候对应的生产事故：受伤、出差、连着几天没练 —— 去重于是天天跳过，
    磁盘上只剩最早那一份。真出事那天要恢复的就是它。「跳过」这个优化一旦顺手
    动了那份文件（覆盖、截断、留下 0 字节的 `-wal` 抢走「最新一份」的位置），
    恢复链路就断在没人看的地方。
    """
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(days_owner=("2026-09-01",),
                                        days_second=("2026-09-02",))

        first = _run_backup(app_dir, dest)
        assert first.returncode == 0, f"第一次备份失败：\n{first.stdout}\n{first.stderr}"
        assert len(_dailies(dest)) == 1, [p.name for p in _dailies(dest)]

        second_run = _run_backup(app_dir, dest)
        assert second_run.returncode == 0, \
            f"第二次备份失败：\n{second_run.stdout}\n{second_run.stderr}"
        assert "unchanged since" in second_run.stdout, \
            f"库一个字都没改，第二次却没走去重那条路：\n{second_run.stdout}"

        made = _dailies(dest)
        assert len(made) == 1, f"去重之后不该多出文件：{[p.name for p in made]}"
        backup = made[0]

        # 灾难 + 恢复那唯一的一份。
        _db(app_dir).write_bytes(b"whatever happened to the live db")
        r = _run_restore(app_dir, dest, backup.name, "--yes")
        assert r.returncode == 0, f"恢复被去重跳过后的那份备份失败：\n{r.stdout}\n{r.stderr}"

        _boot_or_fail("恢复一份被去重保留下来的备份之后")

        assert _days_live(owner) == ["2026-09-01"]
        assert _days_live(second) == ["2026-09-02"], "第二个用户的数据没恢复回来"


# ---------------------------------------------------------------------------
# 4. 恢复之后，明天的 cron 还得照常跑
# ---------------------------------------------------------------------------


def test_the_daily_backup_keeps_working_after_a_restore():
    """恢复完第二天，cron 那一跑必须照常成功，且备份目录里仍有可恢复的备份。

    红的时候对应的生产事故：灾难那天恢复成功、服务起回来了，而恢复脚本留在备份
    目录里的存档（`forgeboard.db.prerestore-*` 连同它的 `-wal` / `-shm`）把备份
    脚本的「最新一份」判断带偏 —— cron 从此每天要么报错要么备错文件，日志没人
    天天看，等到下一次真的需要恢复才发现。恢复不能把备份这条线弄坏。
    """
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(days_owner=("2026-09-01",),
                                        days_second=("2026-09-02",))
        assert _run_backup(app_dir, dest).returncode == 0
        backup = _dailies(dest)[0]

        _append_day(owner, "2026-09-20")
        _fork_into_wal(_db(app_dir), owner, "2026-09-26")

        r = _run_restore(app_dir, dest, backup.name, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"
        _boot_or_fail("恢复之后")

        # 服务起回来，第二天继续练一天。
        _append_day(owner, "2026-10-01")

        # 第二天 4:17 的那一跑。
        after = _run_backup(app_dir, dest)
        assert after.returncode == 0, \
            f"恢复之后 cron 备份跑不动了：\n{after.stdout}\n{after.stderr}"

        made = _dailies(dest)
        assert len(made) == 2, \
            f"恢复之后那天的新内容没被备下来：{[p.name for p in made]}"
        newest = max(made, key=lambda p: p.stat().st_mtime)
        assert _days_in_backup(newest, owner) == ["2026-09-01", "2026-10-01"]
        assert _days_in_backup(newest, second) == ["2026-09-02"], \
            "恢复之后的备份里第二个用户不见了"


# ---------------------------------------------------------------------------
# 5. 库被删了、-wal 还留在原地
# ---------------------------------------------------------------------------


def test_a_wal_left_behind_by_the_dead_service_does_not_undo_the_restore():
    """现役库已经被删掉、`forgeboard.db-wal` 还躺在 `data/` 里，恢复仍然作数。

    红的时候对应的生产事故：库写坏了，运维先 `rm data/forgeboard.db`（很自然的
    一步：那个文件是坏的），`-wal` 没跟着删。恢复脚本此时**没有库可探测**，
    `app_looks_alive` 里那次 `sqlite3` 打开根本不会发生 —— 于是清 `-wal` / `-shm`
    这一步是这条路径上**唯一**挡住陈旧 WAL 的东西。不清的话，恢复完第一次打开
    就把旧 WAL 重放进刚恢复的库，而 `PRAGMA integrity_check` 照样说 ok（实测：
    `sqlite3.connect` 读回来的是备份**之后**的行）。运维得不到任何信号。
    """
    with _sandbox() as (app_dir, dest):
        owner, second = _seed_two_users(days_owner=("2026-09-01",),
                                        days_second=("2026-09-02",))
        assert _run_backup(app_dir, dest).returncode == 0
        backup = _dailies(dest)[0]

        # 备份之后又练了几天，最后一天还留在 -wal 里没落盘。
        _append_day(owner, "2026-09-20")
        _fork_into_wal(_db(app_dir), owner, "2026-09-26")

        # 灾难 + 运维顺手把坏掉的库删了；-wal / -shm 留在原地。
        _db(app_dir).unlink()
        assert Path(str(_db(app_dir)) + "-wal").stat().st_size > 0, \
            "现场没造出来：-wal 空了，这条测试什么都没验"

        r = _run_restore(app_dir, dest, backup.name, "--yes")
        assert r.returncode == 0, f"恢复失败：\n{r.stdout}\n{r.stderr}"
        wal_left = Path(str(_db(app_dir)) + "-wal").exists()

        _boot_or_fail("在「库已删除、-wal 还在」的现场恢复之后")

        assert _days_live(owner) == ["2026-09-01"], \
            "陈旧的 -wal 被重放了：读回来的是备份之后的内容，恢复被静默撤销"
        assert _days_live(second) == ["2026-09-02"]

        assert not wal_left, "恢复完不许留下旧的 -wal，它会在下一次打开时被重放"
