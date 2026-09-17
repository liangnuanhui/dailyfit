"""`FORGEBOARD_DATA_DIR`：把数据目录整体挪走的机制，以及它的两条硬约束。

P3-1。存在的理由是**测试与本地验证**——路径相对 `app/models.py` 的位置解析、
和 cwd 无关，所以从仓库里起一个真实进程就必然读写**真实的** `data/`。这坑绊倒过
几个验证脚本，靠纪律解决不了。**不是部署配置**：Dockerfile / docker-compose.yml
都不设它。

两条硬约束，坏了都不会让别的测试变红，只能靠这里守：

1. **不设变量时缺省仍是仓库的 `data/`**。缺省一旦漂了，生产就读错目录。
2. **`DATA_DIR` / `STORE_PATH` / `DB_PATH` 必须是模块级属性**（写在
   `models.__dict__` 里的普通 `Path`）。整套测试隔离靠 monkeypatch
   `models.DB_PATH` / `models.STORE_PATH`（`tests/boot.py`、`tests/test_extras.py`
   等）。改成函数调用形式，那些补丁会**静默失效**——测试照样绿，隔离却没了，
   下一次 `python3 -m tests.run` 就拿用户真实的训练记录在跑。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app import models

ROOT = Path(__file__).resolve().parent.parent

# 子进程里跑：模块级常量只在 import 那一刻求值，同一个进程里改环境变量没用。
_PROBE = (
    "from app import models\n"
    "print(models.DATA_DIR)\nprint(models.STORE_PATH)\nprint(models.DB_PATH)\n"
)


def _probe(data_dir: str | None) -> list[str]:
    env = {k: v for k, v in os.environ.items() if k != "FORGEBOARD_DATA_DIR"}
    if data_dir is not None:
        env["FORGEBOARD_DATA_DIR"] = data_dir
    out = subprocess.run(
        [sys.executable, "-c", _PROBE],
        cwd=str(ROOT), env=env, capture_output=True, text=True, check=True,
    ).stdout
    return out.strip().splitlines()


def test_unset_falls_back_to_the_repo_data_dir():
    data_dir, store_path, db_path = _probe(None)
    assert data_dir == str(ROOT / "data")
    assert store_path == str(ROOT / "data" / "store.json")
    assert db_path == str(ROOT / "data" / "forgeboard.db")


def test_the_env_var_moves_all_three_paths_together():
    with tempfile.TemporaryDirectory() as tmp:
        data_dir, store_path, db_path = _probe(tmp)
        assert data_dir == tmp
        assert store_path == str(Path(tmp) / "store.json")
        assert db_path == str(Path(tmp) / "forgeboard.db")


def test_an_empty_string_is_not_a_data_dir():
    """`FORGEBOARD_DATA_DIR=` 是「没设」，不是「用当前目录」。

    `Path("")` 会变成 `.`，那就等于跟着 cwd 跑——正是这个变量要根治的病。
    """
    data_dir, _, _ = _probe("")
    assert data_dir == str(ROOT / "data")


def test_the_three_paths_are_plain_module_attributes():
    """不是 property、不是函数、不是 `__getattr__` 变出来的。"""
    for name in ("DATA_DIR", "STORE_PATH", "DB_PATH"):
        assert name in vars(models), f"{name} 不在 models.__dict__ 里——补丁会失效"
        assert isinstance(vars(models)[name], Path), f"{name} 必须是个 Path 常量"


def test_monkeypatching_the_paths_still_reaches_every_reader():
    """改模块属性 → 读它的代码必须跟着改。整套测试隔离就靠这条。"""
    old_db, old_store = models.DB_PATH, models.STORE_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            models.DB_PATH = scratch / "forgeboard.db"
            models.STORE_PATH = scratch / "store.json"

            # 镜像路径：db_path=None 走全局 STORE_PATH
            assert models._mirror_path(None) == scratch / "store.json"

            # 真跑一轮 IO：全部落在临时目录，仓库的 data/ 一个字节都不该被碰
            store = models.load_store(models.owner_user_id())
            models.save_store(store, models.owner_user_id())
            assert (scratch / "forgeboard.db").exists()
            assert (scratch / "store.json").exists()
    finally:
        models.DB_PATH, models.STORE_PATH = old_db, old_store


def test_a_data_dir_with_nothing_in_it_yields_an_empty_store():
    """全新部署走的就是这条路：没有库、没有镜像 → 空 store，不是崩溃。

    首启种子（CD 把仓库里的 `data/store.json` 推上去）已经取消，所以这条路径
    从「没人走过」变成了「每台新机器都要走」。
    """
    old_db, old_store = models.DB_PATH, models.STORE_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            models.DB_PATH = scratch / "forgeboard.db"
            models.STORE_PATH = scratch / "store.json"
            assert not any(scratch.iterdir())

            store = models.load_store(models.owner_user_id())
            assert store["days"] == {}
            assert store["library"] == {"videos": {}, "playlists": {}}
            # 全新部署 = 片库是空的、排列是空的。以前这里是两条预置轨道，名字是原主人的
            # 播放列表名；P6 之后轨道整个没了，片单由用户自己导入、自己打开跟练。
            assert "tracks" not in store
            assert store["settings"]["playlistOrder"] == []

            # 空库也要把镜像刷出来，否则 backup_store.sh 没东西可备
            assert (scratch / "store.json").exists()
    finally:
        models.DB_PATH, models.STORE_PATH = old_db, old_store
