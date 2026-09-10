"""`scripts/backup_store.sh` —— 每天 4:17 由 cron 跑的那份备份。

这个文件守的是 `docs/plans/2026-09-03-handoff.md` §8 点名的那笔债：备份脚本一直
只备 `data/store.json`，而那份 JSON **只镜 owner 一个人**（`app/models.py` 的
`_is_owner`）。P3-B/P3-C 上线 Google / GitHub 登录之后，真实的第二个用户能登进来
了，他的训练记录只活在 `data/forgeboard.db` 里 —— 不部署就永远不进备份。

所以这套测试的重心不是「脚本跑完 exit 0」，而是**跑完之后备份里到底有没有东西**：

* 非 owner 用户的行必须能从备份里查出来（`test_a_second_users_rows_...`，整笔债
  的核心断言）；
* 还躺在 `-wal` 里没落盘的已提交事务也必须在（`test_rows_still_sitting_in_the_...`
  ——这条正是「不许用 `cp`」的理由，写成断言就不会有人哪天顺手改回去）；
* `sqlite3` 不在 PATH 上时必须报错退出，**绝不许静默跳过**。一个「跑了但什么都
  没备」的备份脚本正是这笔债的本体。

--------------------------------------------------------------------------
## 两条不许改的性质

1. **跑真的脚本**（`tests/test_entrypoint.py` 起真的 `python3 -m app` 是同一个
   路子）。备份脚本的失败模式是静默的，用 mock 复述一遍 bash 逻辑等于什么都没验。
2. **三个 `FORGEBOARD_*` 全部指进临时目录，并且先把继承来的 `FORGEBOARD_*` 抹
   干净**（`tests/test_db_guard.py` 的 `_sandbox` 是同一个理由）。少抹一个，开发
   机上恰好 export 了 `FORGEBOARD_DIR` 的人就会拿真实的 `data/` 跑这套测试。
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from app import db, models

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "backup_store.sh"


# ---------------------------------------------------------------------------
# 沙箱
# ---------------------------------------------------------------------------


@contextmanager
def _sandbox():
    """临时的 APP_DIR + 备份目录。真实的 `data/` 一个字节都不碰。

    返回 (app_dir, dest)：库在 `app_dir/data/forgeboard.db`，备份落在 `dest`。
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app_dir = root / "app"
        (app_dir / "data").mkdir(parents=True)
        dest = root / "backups"
        dest.mkdir()
        yield app_dir, dest


def _run(app_dir: Path, dest: Path, keep_days: int = 30,
         path: str | None = None,
         umask: int | None = None) -> subprocess.CompletedProcess:
    """跑一次真的 `scripts/backup_store.sh`。

    继承来的 `FORGEBOARD_*` 显式抹掉——否则「备的是哪个目录」这件事就由跑测试的
    那台机器决定，换台机器结论就变（`tests/test_entrypoint.py` 的 `_WIPE_PREFIXES`
    是同一条红线）。
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGEBOARD_")}
    env["FORGEBOARD_DIR"] = str(app_dir)
    env["FORGEBOARD_BACKUP_DIR"] = str(dest)
    env["FORGEBOARD_BACKUP_KEEP_DAYS"] = str(keep_days)
    if path is not None:
        env["PATH"] = path
    assert str(app_dir).startswith(tempfile.gettempdir()) or "/tmp" in str(app_dir), \
        f"沙箱没落在临时目录里：{app_dir}"
    # umask 只作用在子进程里（`preexec_fn` 在 fork 之后、exec 之前跑），跑测试的
    # 这个进程自己的 umask 一个字节都不动。
    pre = (lambda: os.umask(umask)) if umask is not None else None
    return subprocess.run([str(SCRIPT)], env=env, capture_output=True,
                          text=True, timeout=120, preexec_fn=pre)


def _db(app_dir: Path) -> Path:
    return app_dir / "data" / "forgeboard.db"


def _backups(dest: Path, pattern: str = "forgeboard.db.daily-*") -> list[Path]:
    return sorted(dest.glob(pattern))


def _seed(app_dir: Path, note: str = "第一天") -> str:
    """建一个真的库（真 schema、真 owner），写一天记录。返回 owner_id。"""
    conn = db.connect(_db(app_dir))
    try:
        owner = db.ensure_owner(conn)
        store = models.empty_store()
        store["days"]["2026-09-01"] = {"date": "2026-09-01", "status": "completed",
                                       "note": note, "extras": [], "completed": True}
        with conn:
            db.dump_store(conn, store, owner)
        return owner
    finally:
        conn.close()


def _read_back(backup: Path, user_id: str) -> dict | None:
    """从备份文件里读某个用户的 store。

    用裸 `sqlite3.connect` 而不是 `db.connect`：后者会跑迁移、建 owner，那是**改
    动备份**，验的东西就不再是「备份里原本有什么」。
    """
    conn = sqlite3.connect(backup)
    try:
        return db.load_dump(conn, user_id)
    finally:
        conn.close()


@contextmanager
def _frozen_clock():
    """把 `date +%Y%m%d-%H%M%S` 钉死成一个固定值，其余用法照旧转发给真的 date。

    「同一秒内跑两次」不能靠赌时序：两次调用之间跨过一次秒边界，测试就绿得毫无
    意义。钉死时钟之后，撞名是必然发生的，后缀循环才真的被走到。
    """
    with tempfile.TemporaryDirectory() as tmp:
        shim = Path(tmp)
        real_date = shutil.which("date") or "/bin/date"
        fake = shim / "date"
        fake.write_text(
            "#!/bin/sh\n"
            'case "$1" in\n'
            "  +%Y%m%d-%H%M%S) echo 20260101-000000 ;;\n"
            f'  *) exec {real_date} "$@" ;;\n'
            "esac\n"
        )
        fake.chmod(0o755)
        yield f"{shim}:{os.environ['PATH']}"


@contextmanager
def _path_without_sqlite3():
    """一份「除了 sqlite3 什么都有」的 PATH。

    做法是把现有 PATH 上的可执行文件逐个软链进一个临时目录、**只漏掉 sqlite3**。
    比手写一张白名单可靠：脚本哪天多用一个 coreutils，这条测试不会跟着莫名其妙
    地红。
    """
    with tempfile.TemporaryDirectory() as tmp:
        shim = Path(tmp)
        for entry in os.environ.get("PATH", "").split(os.pathsep):
            d = Path(entry)
            if not d.is_dir():
                continue
            try:
                names = list(d.iterdir())
            except OSError:
                continue
            for f in names:
                if f.name == "sqlite3" or (shim / f.name).exists():
                    continue
                try:
                    (shim / f.name).symlink_to(f)
                except OSError:
                    pass
        assert shutil.which("bash", path=str(shim)), "shim PATH 上连 bash 都没有"
        assert not shutil.which("sqlite3", path=str(shim)), "shim PATH 上还有 sqlite3"
        yield str(shim)


def _age(path: Path, days: float) -> None:
    old = time.time() - days * 86400
    os.utime(path, (old, old))


# ---------------------------------------------------------------------------
# 1. 前置检查：宁可报错，绝不静默跳过
# ---------------------------------------------------------------------------


def test_a_missing_database_is_an_error_and_leaves_the_backup_dir_empty():
    """库不存在 → 非零退出，且备份目录里一个文件都不产生。

    「没有库」在 cron 眼里必须是响的：静默 exit 0 会让 `/var/log` 里连着几个月
    都是一片安静，而实际上一份备份都没有。
    """
    with _sandbox() as (app_dir, dest):
        proc = _run(app_dir, dest)
        assert proc.returncode != 0, f"库不存在却 exit 0\n{proc.stdout}{proc.stderr}"
        # 报的必须是**库**不存在。老脚本在同样的场景下也非零退出，但它报的是
        # `store.json 不存在` —— exit code 一样，备的东西完全不是一回事。
        assert "forgeboard.db" in (proc.stdout + proc.stderr), \
            f"报错说的不是 forgeboard.db\n{proc.stdout}{proc.stderr}"
        assert list(dest.iterdir()) == [], list(dest.iterdir())


def test_without_the_sqlite3_command_the_script_refuses_instead_of_backing_up_nothing():
    """PATH 上没有 `sqlite3` → **那道显式前置检查**必须响，而且要指对方向。

    这是整笔债的形状本身：一个「跑完了、日志好看、备份目录是空的」脚本。VPS 上
    哪天换了基础镜像、少装了 sqlite3，必须当天在 cron 日志里响，而不是等到需要
    恢复数据的那一天才发现三个月没有备份。

    钉的不只是「非零退出 + 报错里出现 sqlite3」—— 那个把前置检查整段删掉也照样
    满足：脚本会硬着头皮跑到 `.backup`，shell 打一句 `sqlite3: command not found`，
    脚本再打一句「库被锁？磁盘满？」。退出码一样，运维却被指向完全错误的方向，
    会去查锁、查磁盘，而真相是这台机器上根本没装 sqlite3。所以这里同时断言：
    报错说的是「找不到 sqlite3 命令」，且**不许**出现那句误导性的诊断。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        with _path_without_sqlite3() as path:
            proc = _run(app_dir, dest, path=path)
        out = proc.stdout + proc.stderr
        assert proc.returncode != 0, f"没有 sqlite3 却 exit 0\n{out}"
        assert "找不到 sqlite3" in out, \
            f"报错没说清是「这台机器上没有 sqlite3」，运维会查错方向\n{out}"
        assert "install" in out, f"报错里没有「怎么修」（装 sqlite3）\n{out}"
        assert "库被锁" not in out and "磁盘满" not in out, \
            f"把「没装 sqlite3」报成了「库被锁？磁盘满？」\n{out}"
        # 前置检查在的时候，`sqlite3` 这个命令根本没被执行过，所以 shell 那句
        # `sqlite3: command not found` 不该出现在任何地方。
        assert "command not found" not in out, \
            f"脚本还是去执行了 sqlite3，说明前置检查没拦住\n{out}"
        assert _backups(dest) == [], "没有 sqlite3 却产出了「备份」"


# ---------------------------------------------------------------------------
# 2. 正常路径
# ---------------------------------------------------------------------------


def test_the_first_run_writes_a_backup_sqlite_can_open_with_the_same_rows():
    """首次跑产出一份 `forgeboard.db.daily-*`，能被 sqlite3 打开，内容与源库一致。

    「文件存在」远远不够：`cp` 一个 WAL 模式的库也能得到一个存在的文件，只是里面
    少了几天记录。所以断言一路走到「把 store 读回来逐字段比对」。
    """
    with _sandbox() as (app_dir, dest):
        owner = _seed(app_dir, note="第一天")
        proc = _run(app_dir, dest)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"

        files = _backups(dest)
        assert len(files) == 1, files
        # 权限（0600）单独一条测试，在 umask 000 下跑：见
        # `test_a_backup_is_never_readable_by_other_users_...`。放在这里的话它是
        # 一句恒真的断言——mktemp 建出来就是 0600，mv 保留权限。
        # 备份目录里只许有那一份备份。校验快照要开一次连接，WAL 模式的库被打开
        # 就会长出 `-wal` / `-shm` 两个附属文件；不收拾干净的话，每天跑一次就在
        # 备份目录里留两坨垃圾，一年下来 730 个。
        assert list(dest.iterdir()) == files, list(dest.iterdir())

        restored = _read_back(files[0], owner)
        assert restored == _read_back(_db(app_dir), owner), restored
        assert restored["days"]["2026-09-01"]["note"] == "第一天", restored["days"]


def test_an_unchanged_database_is_not_backed_up_twice():
    """库没变 → 第二次跑不新增文件。

    「几天没练」不该在备份目录里堆出一串一模一样的库文件——这是老脚本就有的性质
    （`cmp -s` 那段），换了备份对象之后必须还在。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        assert _run(app_dir, dest).returncode == 0
        first = _backups(dest)
        proc = _run(app_dir, dest)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        assert _backups(dest) == first, _backups(dest)
        assert "unchanged" in proc.stdout, proc.stdout


def test_a_changed_database_produces_a_second_backup():
    """库改了一行 → 再跑一次就多一份。去重不许把真实变更也一起吞掉。"""
    with _sandbox() as (app_dir, dest):
        owner = _seed(app_dir, note="第一天")
        assert _run(app_dir, dest).returncode == 0

        conn = db.connect(_db(app_dir))
        try:
            store = db.load_dump(conn, owner)
            store["days"]["2026-09-02"] = {"date": "2026-09-02", "status": "completed",
                                           "note": "第二天", "extras": [], "completed": True}
            with conn:
                db.dump_store(conn, store, owner)
        finally:
            conn.close()

        time.sleep(1.1)                      # 文件名只到秒，别撞进上一份的名字
        proc = _run(app_dir, dest)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        files = _backups(dest)
        assert len(files) == 2, files
        newest = max(files, key=lambda p: p.stat().st_mtime)
        assert "2026-09-02" in _read_back(newest, owner)["days"], "新记录没进备份"


# ---------------------------------------------------------------------------
# 3. 这笔债的核心：非 owner 的数据
# ---------------------------------------------------------------------------


def test_a_second_users_rows_are_inside_the_backup():
    """**这一笔改动最重要的一条测试。**

    `data/store.json` 只镜 owner（`app/models.py` 的 `_is_owner`），所以只要备份
    对象还是那份 JSON，第二个用户的训练记录就一天都没被备份过。这条测试从备份
    文件里把他的 day / video 原样查出来——查不到，这笔债就还在。
    """
    with _sandbox() as (app_dir, dest):
        owner = _seed(app_dir, note="owner 的记录")
        conn = db.connect(_db(app_dir))
        try:
            other = db.new_user_id()
            store = models.empty_store()
            store["library"]["videos"]["yt:only-b"] = {"id": "yt:only-b", "title": "B 的视频"}
            store["days"]["2026-09-01"] = {"date": "2026-09-01", "status": "rest",
                                           "note": "第二个用户的记录", "extras": [],
                                           "completed": False}
            with conn:
                db.create_user(conn, other, "second")
                db.dump_store(conn, store, other)
        finally:
            conn.close()

        proc = _run(app_dir, dest)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        backup = _backups(dest)[0]

        theirs = _read_back(backup, other)
        assert theirs is not None, "第二个用户在备份里根本不存在"
        assert theirs["days"]["2026-09-01"]["note"] == "第二个用户的记录", theirs["days"]
        assert "yt:only-b" in theirs["library"]["videos"], theirs["library"]
        # owner 没有因此被挤掉：备的是整个库，不是某一个人。
        assert _read_back(backup, owner)["days"]["2026-09-01"]["note"] == "owner 的记录"


def test_rows_still_sitting_in_the_write_ahead_log_make_it_into_the_backup():
    """已提交但还在 `-wal` 里没 checkpoint 的事务，必须进备份。

    这条是「不许用 `cp`」写成的断言。库跑在 WAL 模式（`app/db.py` 的
    `PRAGMA journal_mode=WAL`），而 cron 跑备份的时候服务是活着的：刚提交的几天
    记录往往还只在 `-wal` 里。`cp` 只搬主库文件，那几天就静静消失；
    `sqlite3 .backup` 走正常读事务，看得见已提交的 WAL 内容。

    测试里显式验了「裸 cp 主库文件确实读不到这一行」，否则这条断言可能在一个已经
    checkpoint 过的库上假绿。
    """
    with _sandbox() as (app_dir, dest):
        owner = _seed(app_dir, note="第一天")
        conn = db.connect(_db(app_dir))       # 故意**不关**：WAL 不会被 checkpoint
        try:
            store = db.load_dump(conn, owner)
            store["days"]["2026-09-09"] = {"date": "2026-09-09", "status": "completed",
                                           "note": "还在 WAL 里", "extras": [],
                                           "completed": True}
            with conn:
                db.dump_store(conn, store, owner)

            naive = dest.parent / "naive-cp.db"
            shutil.copy2(_db(app_dir), naive)  # 老脚本的做法
            assert "2026-09-09" not in (_read_back(naive, owner) or {"days": {}})["days"], \
                "这个库已经 checkpoint 过了，这条测试证明不了 cp 会丢数据"

            proc = _run(app_dir, dest)
        finally:
            conn.close()

        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        restored = _read_back(_backups(dest)[0], owner)
        assert "2026-09-09" in restored["days"], "WAL 里的已提交事务没进备份——这就是 cp 的坑"


# ---------------------------------------------------------------------------
# 4. 坏库
# ---------------------------------------------------------------------------


def test_a_corrupt_database_is_refused_and_no_existing_backup_is_touched():
    """源库坏了 → 非零退出，且**已有的旧备份一个都没被删、没被盖**。

    老脚本「坏 JSON 别盖掉好备份」那条注释守的就是这件事：库坏掉的那一天，昨天
    那份好备份是唯一的救命稻草，绝不能被今天这份垃圾顶掉。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        assert _run(app_dir, dest).returncode == 0
        good = _backups(dest)[0]
        before = (good.name, good.read_bytes())

        raw = bytearray(_db(app_dir).read_bytes())
        assert len(raw) > 8192, len(raw)
        raw[4096:8192] = b"\xde\xad\xbe\xef" * 1024     # 头是好的，页面全是垃圾
        _db(app_dir).write_bytes(bytes(raw))

        proc = _run(app_dir, dest)
        out = proc.stdout + proc.stderr
        assert proc.returncode != 0, f"坏库却 exit 0\n{out}"
        # 日志里要留下 sqlite3 自己的诊断。它判定库坏掉时 exit 11，一个「非零就
        # 换成自己的通用文案」的写法会把这句话吞掉，运维只看得到「校验没过」，
        # 不知道是坏在哪、是不是磁盘出问题了。
        assert "integrity_check" in out, f"日志里没有 integrity_check，没法 grep\n{out}"
        assert "malformed" in out, \
            f"sqlite3 的原文被吞了（SQLITE_CORRUPT 的固定措辞是 malformed）\n{out}"
        assert _backups(dest) == [good], _backups(dest)
        assert (good.name, good.read_bytes()) == before, "坏库把昨天那份好备份盖掉了"
        assert list(dest.iterdir()) == [good], f"留下了临时文件：{list(dest.iterdir())}"


# ---------------------------------------------------------------------------
# 5. 撞名
# ---------------------------------------------------------------------------


def test_two_runs_in_the_same_second_do_not_overwrite_each_other():
    """文件名只到秒。手动跑一次紧接着 cron 又跑，两份必须都留下。

    时钟被钉死（`_frozen_clock`），所以撞名是必然发生的——不靠赌时序。
    """
    with _sandbox() as (app_dir, dest), _frozen_clock() as path:
        owner = _seed(app_dir, note="第一天")
        assert _run(app_dir, dest, path=path).returncode == 0

        conn = db.connect(_db(app_dir))
        try:
            store = db.load_dump(conn, owner)
            store["days"]["2026-09-01"]["note"] = "改过了"
            with conn:
                db.dump_store(conn, store, owner)
        finally:
            conn.close()

        proc = _run(app_dir, dest, path=path)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"

        names = sorted(p.name for p in _backups(dest))
        assert names == ["forgeboard.db.daily-20260101-000000",
                         "forgeboard.db.daily-20260101-000000-1"], names
        first = _read_back(dest / names[0], owner)
        assert first["days"]["2026-09-01"]["note"] == "第一天", "第一份被第二份悄悄覆盖了"


# ---------------------------------------------------------------------------
# 6. 保留窗口
# ---------------------------------------------------------------------------


def test_the_keep_window_prunes_daily_backups_but_never_predeploy_snapshots():
    """窗口只清 `daily-*`。`predeploy-*` 是回滚保险，另算，永远不清。"""
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        stale = dest / "forgeboard.db.daily-20200101-000000"
        keep = dest / "forgeboard.db.predeploy-20200101-000000"
        for p in (stale, keep):
            p.write_bytes(b"old")
            _age(p, 5)

        proc = _run(app_dir, dest, keep_days=0)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        assert not stale.exists(), "过期的 daily 没被清掉"
        assert keep.exists(), "predeploy 快照被保留窗口误伤了"
        assert len(_backups(dest)) == 1, _backups(dest)


def test_legacy_store_json_backups_fall_out_of_the_same_keep_window():
    """上一代的 `store.json.daily-*` 也走同一个窗口，让它自然清空。

    不清的话，备份目录里会永远留着一批 2026 年 9 月的 JSON——既占地方，又会让人
    误以为「JSON 那条线还活着」。`store.json.predeploy-*` 同样不受窗口影响。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        legacy = dest / "store.json.daily-20260101-000000"
        legacy_predeploy = dest / "store.json.predeploy-20260101-000000"
        for p in (legacy, legacy_predeploy):
            p.write_text("{}")
            _age(p, 5)

        proc = _run(app_dir, dest, keep_days=0)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        assert not legacy.exists(), "遗留的 store.json.daily-* 没被清掉"
        assert legacy_predeploy.exists(), "store.json.predeploy-* 被误伤了"


# ---------------------------------------------------------------------------
# 7. 备份归零：去重 + 保留窗口的合谋
# ---------------------------------------------------------------------------


@contextmanager
def _cmp_that_wipes_the_backup_dir():
    """一个在比对的同时把「拿来比对的那份备份」删掉的 `cmp`。

    模拟的是真实的竞态：别人的清理脚本、`rsync --delete`、磁盘满之后的手动
    `rm`，在本脚本跑到一半时把备份目录清空。脚本这时正走「unchanged — skipped」
    那条分支，于是跑完一个字节都没留下，而日志从头到尾是绿的。
    """
    with tempfile.TemporaryDirectory() as tmp:
        shim = Path(tmp)
        fake = shim / "cmp"
        fake.write_text(
            "#!/bin/sh\n"
            'for a in "$@"; do last="$a"; done\n'
            'rm -f "$last"\n'
            "exit 0\n"
        )
        fake.chmod(0o755)
        yield f"{shim}:{os.environ['PATH']}"


def test_the_only_backup_is_kept_even_when_it_is_older_than_the_keep_window():
    """连着一个多月没写库 → 唯一那份备份**不许**被保留窗口删掉。

    去重在「库没变」时跳过保存，而窗口清理是无条件跑的：受伤、出差，31 天没
    碰这个健身应用，唯一一份备份就会因为超龄被删，而同一次运行还在打印
    「unchanged since 它」。之后库一坏，`integrity_check` 会正确地拒绝覆盖
    「已有备份」—— 而已有备份是零。**备份可以旧，不能没有。**
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        assert _run(app_dir, dest).returncode == 0
        only = _backups(dest)[0]
        _age(only, 31)

        proc = _run(app_dir, dest, keep_days=30)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, out
        assert only.exists(), f"唯一一份备份被窗口清掉了，备份归零\n{out}"
        assert "total: 0" not in out, out


def test_a_run_that_ends_with_an_empty_backup_dir_is_a_loud_error():
    """跑完备份目录是空的 → 必须响，不许混在正常日志里 exit 0。

    「total: 0 file(s)」是这个脚本最坏的状态的书面形式：什么都没备，什么都没
    报。cron 只认退出码，所以这一句必须配一个非零退出。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        assert _run(app_dir, dest).returncode == 0
        with _cmp_that_wipes_the_backup_dir() as path:
            proc = _run(app_dir, dest, path=path)
        out = proc.stdout + proc.stderr
        assert _backups(dest) == [], f"这条测试的前提没成立：目录没被清空\n{out}"
        assert "0 file(s)" in out, out
        assert "ERROR" in out, f"备份归零却没有一句显眼的告警\n{out}"
        assert proc.returncode != 0, f"备份归零却 exit 0，cron 不会响\n{out}"


# ---------------------------------------------------------------------------
# 8. sqlite3 CLI 在备份目录里留下的 -wal / -shm
# ---------------------------------------------------------------------------


def test_a_stray_wal_file_next_to_a_backup_does_not_break_dedupe_or_the_count():
    """有人拿 sqlite3 CLI 看过备份 → 旁边多出 `-wal`/`-shm`，不许影响去重和统计。

    备份从源库继承了 WAL 模式，用 CLI 打开一次就会长出 0 字节的
    `forgeboard.db.daily-<ts>-wal`，而且 mtime 比备份本身新 —— 正好被
    `ls -1t` 挑成「最新一份」，于是去重拿一个 0 字节文件当基准，白存一份。
    后果偏安全（不会漏备），但会污染 `total:` 和清理集合。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        assert _run(app_dir, dest).returncode == 0
        backup = _backups(dest)[0]
        for suffix in ("-wal", "-shm"):
            (dest / (backup.name + suffix)).write_bytes(b"")

        proc = _run(app_dir, dest)               # 库一个字都没改
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, out
        real = [p for p in _backups(dest) if not p.name.endswith(("-wal", "-shm"))]
        assert real == [backup], f"0 字节的 -wal 被当成了去重基准\n{out}"
        assert "unchanged" in proc.stdout, out
        assert "total: 1 file(s)" in proc.stdout, f"-wal/-shm 混进了 total 统计\n{out}"


# ---------------------------------------------------------------------------
# 9. 被 SIGKILL / OOM 打断留下的临时文件
# ---------------------------------------------------------------------------


def test_a_temp_file_left_behind_by_a_killed_run_is_swept_and_shows_up_in_the_log():
    """SIGKILL / OOM / 断电留下的 `.forgeboard.db.tmp.*` 必须被后续的运行回收。

    trap 抓不到 SIGKILL —— 这是内核的事，不是脚本的 bug。但**没人回收**就是
    bug：每个孤儿都是一份完整的库拷贝，4:17 反复被 OOM killer 打断就会静静把磁
    盘塞满；而它开头那个点让它同时从 `total:` 的统计里消失，日志上一片正常。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        orphan = dest / ".forgeboard.db.tmp.A1b2C3"
        orphan.write_bytes(b"x" * 4096)            # 一份没写完的库拷贝
        _age(orphan, 3)
        stray_wal = dest / ".forgeboard.db.tmp.A1b2C3-wal"
        stray_wal.write_bytes(b"")
        _age(stray_wal, 3)

        proc = _run(app_dir, dest)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, out
        assert not orphan.exists(), f"没人回收，磁盘迟早被塞满\n{out}"
        assert not stray_wal.exists(), f"孤儿的 -wal 也得一起收走\n{out}"
        assert "orphan" in out.lower(), f"清理了但日志里看不见，等于没发生过\n{out}"


def test_a_temp_file_from_a_run_that_is_still_going_is_left_alone():
    """回收的年龄阈值不许短到误杀「另一个进程此刻正在写的那份临时文件」。

    `sqlite3 .backup` 是边写边更新 mtime 的，所以「正在写」= mtime 很新。阈值取
    「至少一天没动过」：cron 一天只跑一次，一份还在写的临时文件不可能已经一天没
    动过；反过来，真的孤儿最多在磁盘上多躺一天。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        live = dest / ".forgeboard.db.tmp.Z9y8X7"
        live.write_bytes(b"x" * 4096)             # mtime = 现在，正被写着

        proc = _run(app_dir, dest, keep_days=0)   # 窗口开到最小也不许误伤
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, out
        assert live.exists(), f"把另一个正在跑的备份的半份快照删了\n{out}"


# ---------------------------------------------------------------------------
# 10. 权限
# ---------------------------------------------------------------------------


def test_a_backup_is_never_readable_by_other_users_even_under_a_permissive_umask():
    """备份必须是 0600，哪怕跑脚本的那个 shell 把 umask 开到 000。

    钉的是那个**性质**（VPS 上别的用户读不到这份文件——它是整个库，装着所有人的
    训练记录，不是只有 owner 的），不是脚本里某一行代码。这个性质在脚本里有**两
    道各自独立、各自够用**的保障，实测过：

    * 只删掉 `chmod 600` → 仍然 0600。`mktemp` 按规矩就建 0600，`mv` 保留权限。
      （所以「断言 0600」单看那一行 chmod 确实钉不住任何东西。）
    * 只把 `mktemp` + `mv` 换成直接往 target 上写（`cat "$tmp" > "$target"`、
      `sqlite3 .backup` 直接写 target）→ 仍然 0600，`chmod 600` 兜住了。
    * 两个一起没了 → 0600 变 0666，这条测试红。

    umask 特意开到 000 才让这件事看得见：默认的 022 下漏出来的是 0644，同样红，
    但 000 是真实存在的最坏情况（cron 里 `umask 0` 的环境、别人手动跑一次）。
    结论是那行 `chmod 600` **不是**死代码，它是第二道；这条测试守的是「两道都
    没了」这种改动。
    """
    with _sandbox() as (app_dir, dest):
        _seed(app_dir)
        proc = _run(app_dir, dest, umask=0o000)
        assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"
        backup = _backups(dest)[0]
        mode = backup.stat().st_mode & 0o777
        assert mode == 0o600, \
            f"备份是 {oct(mode)}，同一台机器上的任何人都能读走整个库"


def test_older_backups_still_fall_out_of_the_window_on_a_run_that_saves_nothing():
    """「最新一份永不删」是**只保最新那一份**，不是「不再清理」。

    对上一条的补充：最省事的错误修法是「这次没存东西就整段跳过清理」，那样一批
    过期备份会永远赖在盘上。窗口照常收，只是收不到最新那一份头上。
    """
    with _sandbox() as (app_dir, dest):
        owner = _seed(app_dir, note="第一天")
        assert _run(app_dir, dest).returncode == 0
        conn = db.connect(_db(app_dir))
        try:
            store = db.load_dump(conn, owner)
            store["days"]["2026-09-01"]["note"] = "第二天"
            with conn:
                db.dump_store(conn, store, owner)
        finally:
            conn.close()
        time.sleep(1.1)                       # 文件名只到秒
        assert _run(app_dir, dest).returncode == 0
        old, new = sorted(_backups(dest))     # 名字里是时间戳，排序即时序
        # 两份都超龄，但 mtime 明确分先后：别让「谁是最新一份」取决于两次
        # utime 之间那几微秒，那样这条测试会偶尔换个方向绿。
        _age(old, 41)
        _age(new, 40)

        proc = _run(app_dir, dest, keep_days=30)   # 库没再动 → 这次不存新的
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, out
        assert "unchanged" in proc.stdout, out
        assert new.exists(), f"最新一份被删了\n{out}"
        assert not old.exists(), f"过期的旧备份永远赖着不走\n{out}"
