"""`python3 -m app` —— 唯一入口的形状（spec §10）。

P2b-1 第二段（下）删掉了 `app/server.py` 和 `app/reloader.py`，进程唯一的起点
变成 `app/__main__.py`。这个文件守着那份入口的四条不变量：

1. **自检早于一切**：`guard_store_freshness()` 在 `load_store()` **之前**、在
   uvicorn 起来（也就是 bind）**之前**。这是 spec §6 的硬要求——`load_store`
   一跑，陈旧的库就把磁盘镜像刷掉，那 N 天记录真没了。
2. **自检拒绝 = 一个端口都不开**：guard 退出时 `uvicorn.run` 必须一次都没被调到。
3. **`workers=1` 写死**，且 app 是**字符串**（reload 模式下 uvicorn 要在子进程里
   重新 import 它；顺带保证 `app.asgi` 不会在 guard 之前被 import）。
4. **`FORGEBOARD_RELOAD` / `--reload` / `--no-reload` 语义一个字没变**。这三种
   写法是用户每天在用的开发习惯，换实现（自写 reloader → uvicorn watchfiles）
   不许顺手改语义。老实现是 `app/reloader.py:66` 的 `reload_enabled()`。

外加一条 §2.1 的守卫：全仓库不许再有 `app.server` / `app.reloader` 的活引用。
那条 grep 原本只能靠人跑，这里把它变成断言。
"""

from __future__ import annotations

import io
import os
import re
import tempfile
from contextlib import contextmanager, redirect_stdout
from pathlib import Path

from app import __main__ as entry
from app import models
from tests.boot import patched

ROOT = Path(__file__).resolve().parent.parent


@contextmanager
def _env(**values: str | None):
    """临时改环境变量，`None` = 删掉。"""
    old = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextmanager
def _store_in_tempdir():
    """就算某条断言写错、真的走到 IO，也只落在临时目录里，碰不到 `data/`。"""
    old_db, old_store = models.DB_PATH, models.STORE_PATH
    with tempfile.TemporaryDirectory() as tmp:
        models.DB_PATH = Path(tmp) / "forgeboard.db"
        models.STORE_PATH = Path(tmp) / "store.json"
        try:
            yield
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


class _Run:
    """跑一次 `entry.main()`，把发生了什么按**顺序**记下来。

    `guard` / `load_store` / `uvicorn.run` 三样全部替身，一个真活都不干：
    这条测试要验的是次序和参数，不是启动本身。
    """

    def __init__(self, guard_raises: BaseException | None = None):
        self.order: list[str] = []
        self.kwargs: dict = {}
        self.guard_raises = guard_raises

    def _guard(self) -> None:
        self.order.append("guard")
        if self.guard_raises is not None:
            raise self.guard_raises

    def _load(self, *a, **kw):
        self.order.append("load_store")
        return models.empty_store()

    def _run(self, app, **kwargs):
        self.order.append("uvicorn.run")
        self.kwargs = dict(kwargs, app=app)

    def __enter__(self):
        self._stack = [
            # `main()` 会打三行启动说明；测试里那是噪音，收进内存。
            redirect_stdout(io.StringIO()),
            _store_in_tempdir(),
            patched(entry, "guard_store_freshness", self._guard),
            patched(models, "load_store", self._load),
            patched(entry.uvicorn, "run", self._run),
        ]
        for cm in self._stack:
            cm.__enter__()
        return self

    def __exit__(self, *exc):
        for cm in reversed(self._stack):
            cm.__exit__(*exc)
        return False


# ---------------------------------------------------------------------------
# 1–3. 启动次序
# ---------------------------------------------------------------------------


def test_the_guard_runs_before_load_store_and_before_uvicorn():
    """次序就是防线本身（spec §10）。

    `lifespan` 和 uvicorn 建 socket 的先后不去赌——`guard_store_freshness()`
    是 `main()` 的第一行，所以「自检 → load_store → 起服务」这个顺序是结构
    保证的，不是时序运气。
    """
    with _env(FORGEBOARD_RELOAD="0"), _Run() as run:
        entry.main()
    assert run.order == ["guard", "load_store", "uvicorn.run"], run.order


def test_a_refused_guard_never_reaches_bind():
    """自检判定库陈旧 → `sys.exit(1)`。此时**一个端口都不许开**。

    老壳靠 `main()` 里 guard 在 `ThreadingHTTPServer(...)` 之前；新壳靠 guard 在
    `uvicorn.run` 之前。真陈旧的库上，浏览器绝不能连得上——连上了就会有人操作，
    操作就会 `save_store`，那 N 天记录就正式没了。
    """
    with _env(FORGEBOARD_RELOAD="0"), _Run(guard_raises=SystemExit(1)) as run:
        try:
            entry.main()
        except SystemExit as e:
            assert e.code == 1, e.code
        else:
            assert False, "guard 说退出，main() 却继续跑下去了"
    assert run.order == ["guard"], run.order
    assert "uvicorn.run" not in run.order, "自检拒绝了，端口却还是开了"
    assert "load_store" not in run.order, "自检拒绝了，却已经动过库了"


def test_uvicorn_gets_one_worker_and_an_import_string():
    """`workers=1` 写死，app 是字符串。

    多 worker 会同时打断两件事：`app/auth.py:11` 的 `_SESSIONS` 是进程内 dict
    （登录后随机 401），`app/models.py:31` 的 `_STORE_LOCK` 是进程内 `RLock`
    （丢更新防护失效）。这两个都不是 P2b-1 能解的，所以这个 1 不许动。
    """
    with _env(FORGEBOARD_RELOAD="0"), _Run() as run:
        entry.main()
    assert run.kwargs["app"] == "app.asgi:app", run.kwargs["app"]
    assert run.kwargs["workers"] == 1, run.kwargs
    assert run.kwargs["reload"] is False, run.kwargs
    assert run.kwargs["host"] == entry.HOST and run.kwargs["port"] == entry.PORT, run.kwargs


def test_reload_on_passes_uvicorns_watch_list_not_just_the_cwd():
    """热更新开着的时候，监听范围要和老 reloader 一样宽。

    `app/reloader.py:36`、`:88` 盯的是 `app/` + `scripts/` 下的 `.py` 和前端三件
    套；uvicorn 默认只盯 **CWD** 下的 `*.py`。不显式传的话，改 `app/static/app.js`
    就不再触发重启——用户的开发习惯当场变了。
    """
    with _env(FORGEBOARD_RELOAD="1"), _Run() as run:
        entry.main()
    assert run.kwargs["reload"] is True, run.kwargs
    dirs = [Path(d).name for d in run.kwargs["reload_dirs"]]
    assert dirs == ["app", "scripts"], run.kwargs["reload_dirs"]
    assert all(Path(d).is_absolute() for d in run.kwargs["reload_dirs"]), run.kwargs
    for pattern in ("*.py", "*.js", "*.css", "*.html"):
        assert pattern in run.kwargs["reload_includes"], run.kwargs["reload_includes"]


# ---------------------------------------------------------------------------
# 4. 热更新开关的语义（`app/reloader.py:66` 逐条搬过来）
# ---------------------------------------------------------------------------


def test_reload_is_on_by_default():
    with _env(FORGEBOARD_RELOAD=None):
        assert entry.reload_enabled([]) is True


def test_the_env_switch_turns_reload_off():
    for value in ("0", "false", "no", "off", "OFF", " 0 "):
        with _env(FORGEBOARD_RELOAD=value):
            assert entry.reload_enabled([]) is False, value
    for value in ("1", "true", "yes", ""):
        with _env(FORGEBOARD_RELOAD=value):
            assert entry.reload_enabled([]) is True, value


def test_the_flags_beat_the_env_switch():
    with _env(FORGEBOARD_RELOAD="0"):
        assert entry.reload_enabled(["--reload"]) is True
    with _env(FORGEBOARD_RELOAD="1"):
        assert entry.reload_enabled(["--no-reload"]) is False


def test_no_reload_wins_when_both_flags_are_given():
    """老实现先看 `--no-reload`（`app/reloader.py:71-74`）。关掉比开着安全。"""
    with _env(FORGEBOARD_RELOAD=None):
        assert entry.reload_enabled(["--reload", "--no-reload"]) is False
        assert entry.reload_enabled(["--no-reload", "--reload"]) is False


def test_reload_reads_sys_argv_when_no_argv_is_handed_in():
    """`main()` 不传参数地调它，所以默认必须落到 `sys.argv[1:]`。"""
    import sys

    old = sys.argv
    try:
        sys.argv = ["app", "--no-reload"]
        with _env(FORGEBOARD_RELOAD="1"):
            assert entry.reload_enabled() is False
        sys.argv = ["app"]
        with _env(FORGEBOARD_RELOAD="0"):
            assert entry.reload_enabled() is False
        with _env(FORGEBOARD_RELOAD=None):
            assert entry.reload_enabled() is True
    finally:
        sys.argv = old


# ---------------------------------------------------------------------------
# 5. 老壳真的走干净了（spec §2.1 那条 grep，变成断言）
# ---------------------------------------------------------------------------


def test_the_old_shell_is_gone_and_nothing_still_imports_it():
    """`app/server.py` / `app/reloader.py` 不在了，`app/` 和 `tests/` 里也没有
    任何活引用。

    留一条死引用的代价是「某天 import 才炸」，而那一天多半是部署那天。
    历史提及只允许出现在注释 / docstring 里，所以这里只查真正的 import 语句。
    """
    assert not (ROOT / "app" / "server.py").exists()
    assert not (ROOT / "app" / "reloader.py").exists()

    live = re.compile(
        r"^\s*(?:from\s+app\.(?:server|reloader)\b"
        r"|from\s+app\s+import\s+[^#\n]*\b(?:server|reloader)\b"
        r"|import\s+app\.(?:server|reloader)\b)",
        re.MULTILINE,
    )
    offenders: list[str] = []
    for path in sorted(list((ROOT / "app").rglob("*.py")) + list((ROOT / "tests").rglob("*.py"))):
        if "__pycache__" in path.parts:
            continue
        for m in live.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(ROOT)}: {m.group(0).strip()}")
    assert not offenders, offenders
