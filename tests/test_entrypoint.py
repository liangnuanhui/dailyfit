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
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

from app import __main__ as entry
from app import models
from tests.boot import patched

ROOT = Path(__file__).resolve().parent.parent

# 假凭据，**故意长得完全不像真的**：本机 `.env` 里那份既不读也不碰。
FAKE_CLIENT_ID = "test-client-id.apps.googleusercontent.example"
FAKE_CLIENT_SECRET = "test-not-a-real-secret"
FAKE_REDIRECT = "https://forgeboard.example/api/auth/callback/google"

# P3-C：GitHub 那三个。同样是**故意长得不像真的**的假值。
FAKE_GH_CLIENT_ID = "Iv1.testonlynotreal"
FAKE_GH_CLIENT_SECRET = "test-not-a-real-github-secret"
FAKE_GH_REDIRECT = "https://forgeboard.example/api/auth/callback/github"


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

    **`GOOGLE_OAUTH_*` / `GITHUB_OAUTH_*` 六个变量由 `_Run` 管**，默认全部清空（理由同
    `tests/boot.py` 里 `Boot` 管 `FORGEBOARD_PASSWORD`：开发机上恰好 export 了
    这几个变量的话，不管这件事的测试会撞上 `guard_oauth_config()` 的 `exit 1`，
    报出来的原因和它们真正要验的东西毫无关系）。传 `google=` 才配上。

    `guard_oauth_config()` **故意不打桩**：它就是被验的对象之一。
    """

    def __init__(self, guard_raises: BaseException | None = None,
                 google: dict[str, str | None] | None = None):
        self.order: list[str] = []
        self.kwargs: dict = {}
        self.guard_raises = guard_raises
        self.err = io.StringIO()
        self.google: dict[str, str | None] = {
            "GOOGLE_OAUTH_CLIENT_ID": None,
            "GOOGLE_OAUTH_CLIENT_SECRET": None,
            "GOOGLE_OAUTH_REDIRECT_URI": None,
            # P3-C：GitHub 那三个同理——`guard_oauth_config()` 现在也检查它们，
            # 开发机上恰好 export 了的话，不管这件事的测试会撞上那个 exit 1。
            "GITHUB_OAUTH_CLIENT_ID": None,
            "GITHUB_OAUTH_CLIENT_SECRET": None,
            "GITHUB_OAUTH_REDIRECT_URI": None,
        }
        if google:
            self.google.update(google)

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
            # 处置说明打在 stderr 上，测试要读它，同样收进内存。
            redirect_stderr(self.err),
            _env(**self.google),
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

    多 worker 会同时打断两件事：`app/models.py` 的 `_STORE_LOCK` 是进程内 `RLock`
    （丢更新防护失效），`app/oauth.py` 的 `_STATES` 是进程内 dict（OAuth 回调
    随机查不到 state → 登录随机失败）。会话本身 P3-B 已经落库，不再是理由。
    剩下这两个都不是入口层能解的，所以这个 1 不许动。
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


# ---------------------------------------------------------------------------
# 6. OAuth 配置自检：`guard_oauth_config()`（起真进程，见下面为什么）
# ---------------------------------------------------------------------------
#
# 上面 1–3 那几条用替身验次序，够验「main() 里谁在谁前面」。这一节验的是另一件
# 事：**这道自检拒绝的时候，操作系统层面一个端口都没被开过。**
#
# 只断言 exit code 是不够的——一个「先 bind、再检查配置」的退化写法照样 exit 1，
# 而那正是这道自检要防的东西：配置错误必须在开端口之前暴露，不能等某个真实用户
# 点了登录按钮（甚至只是撞进那个半开的端口）才暴露。所以这三条起**真的**
# `python3 -m app` 子进程，真的拿 socket 去连那个端口。
#
# 三条红线，缺一不可：
#   * 凭据一律是假的（`FAKE_*`），本机 `.env` 既不读也不碰；
#   * 子进程的环境**显式清掉**继承来的 GOOGLE_/FORGEBOARD_/GITHUB_ —— 否则
#     「配没配 Google」这件事就由跑测试的那台机器决定，换台机器结论就变；
#   * `FORGEBOARD_DATA_DIR` 指临时目录，真实 `data/` 一个字节都不碰。

# 起子进程前要抹掉的继承变量前缀。见上面第二条红线。
_WIPE_PREFIXES = ("GOOGLE_", "FORGEBOARD_", "GITHUB_")


def _free_port() -> int:
    """先 bind 一次拿个没人用的端口，关掉，再交给子进程（`tests/boot.py:51`）。"""
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _listening(port: int) -> bool:
    """这一刻有人在这个端口上 accept 吗。"""
    with closing(socket.socket()) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def _entry_process(port: int, data_dir: str, **google: str):
    """真的跑一次 `python3 -m app --no-reload`，退出块时**保证**收尸。

    `--no-reload`：热更新会再派生一层 watchfiles 子进程，那一层跟这道自检无关，
    只会让收尸变复杂。
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith(_WIPE_PREFIXES)}
    env["FORGEBOARD_DATA_DIR"] = data_dir
    env["FORGEBOARD_HOST"] = "127.0.0.1"
    env["FORGEBOARD_PORT"] = str(port)
    env["FORGEBOARD_RELOAD"] = "0"
    env.update(google)
    proc = subprocess.Popen(
        [sys.executable, "-m", "app", "--no-reload"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        yield proc
    finally:
        # 断言炸了也不许留下一个占着端口的进程。
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
                pass


def _reap(proc, timeout: float = 20.0):
    """还活着就先请它退，然后把 stdout / stderr 收干净。→ (out, err, code)。"""
    if proc.poll() is None:
        proc.terminate()
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate(timeout=timeout)
    return out, err, proc.returncode


def _ever_listened(proc, port: int, timeout: float = 30.0) -> bool:
    """在子进程活着的**整段时间里**，这个端口被开过一次没有。

    轮询到进程退出为止，退出后再补探两次——「开了又立刻关」也算开过。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _listening(port):
            return True
        if proc.poll() is not None:
            return _listening(port) or _listening(port)
        time.sleep(0.01)
    return _listening(port)


def _wait_until_listening(proc, port: int, timeout: float = 40.0) -> bool:
    """等到端口真的能连上。子进程中途死了就当没起来，不干等到超时。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _listening(port):
            return True
        if proc.poll() is not None:
            return _listening(port)
        time.sleep(0.02)
    return False


def test_google_without_a_redirect_uri_refuses_to_start_and_never_binds():
    """配了 Google 却漏了 `GOOGLE_OAUTH_REDIRECT_URI` → `exit 1`，**端口一个都不开**。

    「从未监听端口」这半条不能省。缺省值那个坑（本地对、线上静默错）要求这类配置
    错误在**部署那一刻**就响，而不是先把服务开起来、等某个用户点了登录按钮才发现
    浏览器被扔去了 localhost:8765。一个「先 bind 再检查」的写法 exit code 一样是
    1，只有这条断言认得出它。
    """
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        with _entry_process(
            port, tmp,
            GOOGLE_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
            GOOGLE_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
        ) as proc:
            listened = _ever_listened(proc, port)
            _out, err, code = _reap(proc)

    assert not listened, "自检说要拦住启动，端口却开过——「先 bind 再检查」正是它要防的"
    assert code == 1, f"该 exit 1，实际 {code}\n{err}"
    for keyword in ("ForgeBoard 拒绝启动", "配了 Google 登录",
                    "GOOGLE_OAUTH_REDIRECT_URI"):
        assert keyword in err, f"stderr 里没有「{keyword}」，运维照着这段话改配置\n{err}"


def test_google_with_a_redirect_uri_starts_normally():
    """两个凭据 + 回调地址都给了 → 照常启动、照常监听。自检不许误伤配对了的实例。"""
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        with _entry_process(
            port, tmp,
            GOOGLE_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
            GOOGLE_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
            GOOGLE_OAUTH_REDIRECT_URI=FAKE_REDIRECT,
        ) as proc:
            listened = _wait_until_listening(proc, port)
            _out, err, code = _reap(proc)

    assert listened, f"配全了却没监听端口：exit={code}\n{err}"


def test_an_instance_without_google_is_not_asked_for_a_redirect_uri():
    """完全没配 Google → 这条自检一个字都不检查。

    `GOOGLE_OAUTH_REDIRECT_URI` 只对「配了 Google」的实例是必填项。把它变成人人
    必填，本地开发和所有只用口令登录的部署会在启动时集体被拦下——那是拿一条安全
    规则去砸不相干的人。
    """
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        with _entry_process(port, tmp) as proc:
            listened = _wait_until_listening(proc, port)
            _out, err, code = _reap(proc)

    assert listened, f"没配 Google 的实例被拦下了：exit={code}\n{err}"


def test_github_without_a_redirect_uri_refuses_to_start_and_never_binds():
    """配了 GitHub 却漏了 `GITHUB_OAUTH_REDIRECT_URI` → `exit 1`，**端口一个都不开**。

    和上面 Google 那条**逐字同构**：同一个坑（一个对本地正确、对生产静默错误的
    缺省值），同一道自检，只是换了一个 provider。「从未监听端口」这半条同样不能
    省——一个「先 bind 再检查」的写法 exit code 一样是 1，只有这条断言认得出它。
    """
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        with _entry_process(
            port, tmp,
            GITHUB_OAUTH_CLIENT_ID=FAKE_GH_CLIENT_ID,
            GITHUB_OAUTH_CLIENT_SECRET=FAKE_GH_CLIENT_SECRET,
        ) as proc:
            listened = _ever_listened(proc, port)
            _out, err, code = _reap(proc)

    assert not listened, "自检说要拦住启动，端口却开过——「先 bind 再检查」正是它要防的"
    assert code == 1, f"该 exit 1，实际 {code}\n{err}"
    for keyword in ("ForgeBoard 拒绝启动", "配了 GitHub 登录",
                    "GITHUB_OAUTH_REDIRECT_URI"):
        assert keyword in err, f"stderr 里没有「{keyword}」，运维照着这段话改配置\n{err}"


def test_github_with_a_redirect_uri_starts_normally():
    """两个凭据 + 回调地址都给了 → 照常启动、照常监听。"""
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        with _entry_process(
            port, tmp,
            GITHUB_OAUTH_CLIENT_ID=FAKE_GH_CLIENT_ID,
            GITHUB_OAUTH_CLIENT_SECRET=FAKE_GH_CLIENT_SECRET,
            GITHUB_OAUTH_REDIRECT_URI=FAKE_GH_REDIRECT,
        ) as proc:
            listened = _wait_until_listening(proc, port)
            _out, err, code = _reap(proc)

    assert listened, f"配全了却没监听端口：exit={code}\n{err}"


def test_each_provider_is_asked_only_for_its_own_redirect_uri():
    """**逐个 provider 独立判断**：配了 Google 的实例不许被问 GitHub 那个变量。

    写成「任何一个 provider 配了，两条回调地址就都得给」的话，今天线上那台
    只配了 Google 的机器**下一次重启就起不来**——一道本该只针对新功能的检查，
    砸的是一个配置完全正确的现役部署。
    """
    port = _free_port()
    with tempfile.TemporaryDirectory() as tmp:
        with _entry_process(
            port, tmp,
            GOOGLE_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
            GOOGLE_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
            GOOGLE_OAUTH_REDIRECT_URI=FAKE_REDIRECT,
        ) as proc:
            listened = _wait_until_listening(proc, port)
            _out, err, code = _reap(proc)

    assert listened, f"只配了 Google 的实例被问了 GitHub 的变量：exit={code}\n{err}"
    assert "GITHUB_OAUTH_REDIRECT_URI" not in err, err
