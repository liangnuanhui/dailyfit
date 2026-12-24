"""P2b-1 第一段：新 FastAPI 骨架的形状。

**这个文件需要 fastapi / uvicorn，所以整套测试要用 `.venv/bin/python -m tests.run` 跑。**
裸 `python3` 起不来（本机是 PEP 668 externally-managed 的 3.14.7，装不进系统 Python）。

写于第一段（纯增量，`app/server.py` 一个字节没动）。第二段（下）删掉老壳之后，
下文的 `app/server.py:NNN` 只是搬过来时的出处，不是活代码。
下面测的全是新文件——`app/asgi.py` / `app/boot.py` / `app/payloads.py` /
`app/api/{deps,schemas}.py`——而且全部用真实 socket + `http.client`，不引入 httpx。
（`fastapi.testclient.TestClient` 要 httpx，而这套依赖里没有它，也不为它单独装。）
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import time
from contextlib import closing, contextmanager, redirect_stderr
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path

import sqlite3

import uvicorn
from fastapi import APIRouter, Depends

from app import boot, models, payloads
from app.api.deps import require_auth, store_guard
from app.api.schemas import DayPatch, SwapIn
from app.asgi import app as asgi_app
from app.days_ops import DuplicateExtra
from app.providers import ParseError

from tests.test_diff_render import _store as _diff_store
from tests.test_schedule import base_store


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _probe_router() -> APIRouter:
    """几条只在测试里存在的假路由，用来验异常处理器和锁形态。

    它们**必须**挂在 `app/asgi.py` 的裸路径兜底之前，理由和第二段挂真路由完全
    一样——`/{rel:path}` 会吃掉一切。`Boot` 负责插在正确的位置。
    """
    router = APIRouter(prefix="/api/_probe")

    @router.get("/ok")
    def ok():
        return {"ok": True, "msg": "中文没被转义"}

    @router.get("/parse-error")
    def parse_error():
        raise ParseError("解析失败了")

    @router.get("/value-error")
    def value_error():
        raise ValueError("日期格式不对")

    @router.get("/duplicate")
    def duplicate():
        raise DuplicateExtra("该视频已加练")

    @router.get("/boom")
    def boom():
        raise RuntimeError("没接住的异常")

    @router.get("/needs-auth")
    def needs_auth(token: str | None = Depends(require_auth)):
        return {"token": token}

    @router.post("/day-patch")
    def day_patch(patch: DayPatch):
        return {"sent": sorted(patch.model_dump(exclude_unset=True))}

    @router.post("/swap")
    def swap(body: SwapIn):
        return {"a": body.dateA, "b": body.dateB}

    @router.get("/full-lock")
    @store_guard
    def full_lock():
        # 今天 `app/server.py:329` 在已持锁的**同一线程**上再取一次锁，靠的是
        # RLock 可重入。锁必须在跑 handler 的这个线程上被持有，重入才成立。
        lock = models.store_lock()
        reentered = lock.acquire(timeout=3)
        if reentered:
            lock.release()
        time.sleep(0.05)  # 逼出并发重叠
        return {"reentered": reentered, "thread": threading.get_ident()}

    return router


class Boot:
    """真的 uvicorn，真的 socket，临时端口。probe 路由插在兜底路由之前。"""

    def __enter__(self):
        routes = asgi_app.router.routes
        self._catch_all = next(
            i for i, r in enumerate(routes) if getattr(r, "path", None) == "/{rel:path}"
        )
        self._added = list(_probe_router().routes)
        for offset, route in enumerate(self._added):
            routes.insert(self._catch_all + offset, route)

        self.port = _free_port()
        config = uvicorn.Config(
            asgi_app, host="127.0.0.1", port=self.port, log_level="error"
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 20
        while not self.server.started and time.time() < deadline:
            time.sleep(0.02)
        assert self.server.started, "uvicorn 没起来"
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)
        for route in self._added:
            asgi_app.router.routes.remove(route)
        return False

    def raw(self, method: str, path: str, body=None, headers=None, timeout: float = 30):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        raw = json.dumps(body).encode() if body is not None else None
        head = dict(headers or {})
        if raw:
            head.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=head)
        resp = conn.getresponse()
        payload = resp.read()
        status, hdrs = resp.status, dict(resp.getheaders())
        conn.close()
        return status, hdrs, payload

    def request(self, method: str, path: str, body=None, headers=None, timeout: float = 30):
        status, hdrs, payload = self.raw(method, path, body, headers, timeout)
        try:
            return status, json.loads(payload or b"{}")
        except ValueError:
            return status, {"_raw": payload}


@contextmanager
def _sandbox():
    """tempdir + monkeypatch 两个路径全局。绝不碰真实的 data/。"""
    with tempfile.TemporaryDirectory() as tmp:
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = Path(tmp) / "forgeboard.db"
        models.STORE_PATH = Path(tmp) / "store.json"
        try:
            yield Path(tmp)
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store


@contextmanager
def _patched(module, name: str, value):
    """临时换掉一个模块属性（`tests/test_lock_hoisting.py:119` 那个小工具）。"""
    old = getattr(module, name)
    setattr(module, name, value)
    try:
        yield value
    finally:
        setattr(module, name, old)


@contextmanager
def _password(value: str):
    old = os.environ.get("FORGEBOARD_PASSWORD")
    os.environ["FORGEBOARD_PASSWORD"] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("FORGEBOARD_PASSWORD", None)
        else:
            os.environ["FORGEBOARD_PASSWORD"] = old


# ---------------------------------------------------------------------------
# 错误映射（spec §8）
# ---------------------------------------------------------------------------


def test_domain_errors_keep_their_status_and_error_key():
    """ParseError / ValueError → 400，DuplicateExtra → 409。

    全都是 `{"error": ...}`：前端对所有非 2xx 读的就是 `data.error`
    （`app/static/app.js:222`），换成 `detail` 等于给用户看一句英文。
    """
    with Boot() as srv:
        for path, want_status, want_text in (
            ("/api/_probe/parse-error", 400, "解析失败了"),
            ("/api/_probe/value-error", 400, "日期格式不对"),
            ("/api/_probe/duplicate", 409, "该视频已加练"),
        ):
            status, body = srv.request("GET", path)
            assert status == want_status, (path, status, body)
            assert body == {"error": want_text}, (path, body)


def test_unhandled_exception_is_500_with_an_error_key():
    """没接住的异常 → 500 `{"error": str(e)}`（下面 stderr 上那坨 traceback 是有意的）。"""
    with Boot() as srv:
        status, body = srv.request("GET", "/api/_probe/boom")
    assert status == 500, (status, body)
    assert body == {"error": "没接住的异常"}, body


def test_validation_failure_is_400_chinese_not_422_detail():
    """FastAPI 默认是 `422 {"detail": [...]}`，那样用户看到的是英文的
    "Unprocessable Content"。必须是 400、必须是中文、必须在 `error` 键里。"""
    with Boot() as srv:
        status, body = srv.request(
            "POST", "/api/_probe/day-patch", {"courseCount": 99}
        )
        assert status == 400, (status, body)
        assert "detail" not in body, body
        assert set(body) == {"error"}, body
        assert "courseCount" in body["error"], body
        assert any("一" <= ch <= "鿿" for ch in body["error"]), body

        # 未知字段（extra="forbid"）也走同一条路，不是 422
        status, body = srv.request("POST", "/api/_probe/day-patch", {"nope": 1})
        assert status == 400 and "error" in body, (status, body)

        # 自定义校验器抛的中文原样透出来（parse_iso_date）
        status, body = srv.request(
            "POST", "/api/_probe/swap", {"dateA": "2026-13-99", "dateB": "2026-01-02"}
        )
        assert status == 400, (status, body)
        assert "日期格式不对" in body["error"], body


def test_401_body_carries_auth_required():
    """`authRequired` 少了，前端 `app/static/app.js:217` 就不会弹登录框，
    用户只会看到一个空页面。"""
    with _password("hunter2"), Boot() as srv:
        status, body = srv.request("GET", "/api/_probe/needs-auth")
    assert status == 401, (status, body)
    assert body == {"error": "未登录", "authRequired": True}, body


def test_api_404_is_json_not_html():
    with Boot() as srv:
        status, body = srv.request("GET", "/api/nope")
    assert status == 404, (status, body)
    assert body == {"error": "not found"}, body


# ---------------------------------------------------------------------------
# 响应侧（spec §8 末尾）
# ---------------------------------------------------------------------------


def test_chinese_is_not_escaped_on_the_wire():
    """starlette 的 JSONResponse 用 `ensure_ascii=False` —— 这里实测一遍，
    因为它是别人的默认值，不是我们写下的约定。"""
    with Boot() as srv:
        _, _, raw = srv.raw("GET", "/api/_probe/ok")
    assert "中文没被转义".encode() in raw, raw
    assert b"\\u" not in raw, raw


def test_every_api_response_is_no_store():
    with Boot() as srv:
        for path in ("/api/_probe/ok", "/api/_probe/parse-error", "/api/_probe/boom",
                     "/api/nope"):
            _, headers, _ = srv.raw("GET", path)
            got = {k.lower(): v for k, v in headers.items()}.get("cache-control")
            assert got == "no-store", (path, got)


# ---------------------------------------------------------------------------
# 静态文件（spec §9）
# ---------------------------------------------------------------------------


def test_index_is_served_at_both_paths():
    with Boot() as srv:
        for path in ("/", "/index.html"):
            status, headers, raw = srv.raw("GET", path)
            assert status == 200, (path, status)
            assert b"<html" in raw.lower(), path
            got = {k.lower(): v for k, v in headers.items()}
            assert got.get("cache-control") == "no-store", (path, got)


def test_demo_routes_serve_localized_html():
    with Boot() as srv:
        for path in ("/en/demo", "/en/demo/"):
            status, headers, raw = srv.raw("GET", path)
            assert status == 200, (path, status)
            assert b'<html lang="en"' in raw, (path, raw[:200])
            got = {k.lower(): v for k, v in headers.items()}
            assert "text/html" in got.get("content-type", ""), (path, got)
            assert got.get("cache-control") == "no-store", (path, got)

        for path in ("/zh/demo", "/zh/demo/"):
            status, headers, raw = srv.raw("GET", path)
            assert status == 200, (path, status)
            assert b'<html lang="zh-CN"' in raw, (path, raw[:200])

        for path in ("/demo", "/demo/"):
            status, _, raw = srv.raw("GET", path, headers={"Accept-Language": "en-US,en;q=0.9"})
            assert status == 200, (path, status)
            assert b'<html lang="en"' in raw, (path, raw[:200])

        status, body = srv.request("GET", "/en/nonexistent")
        assert status == 404, (status, body)
        assert body == {"error": "not found"}, body


def test_traversal_is_forbidden_not_leaked():
    """逃逸判断做在**解析后的路径**上，不是字符串前缀比较——前缀比较会放过
    `static-evil/` 这种同级目录（`app/server.py:609-618` 的注释）。"""
    with Boot() as srv:
        for path in ("/../../README.md", "/../../data/store.json", "/../../.env.example"):
            status, body = srv.request("GET", path)
            assert status == 403, (path, status, body)
            assert body == {"error": "forbidden"}, (path, body)

        status, body = srv.request("GET", "/static/../../README.md")
        assert status in (403, 404), (status, body)


def test_missing_static_file_is_404():
    with Boot() as srv:
        status, body = srv.request("GET", "/definitely-not-here.svg")
    assert status == 404, (status, body)
    assert body == {"error": "not found"}, body


def test_static_assets_keep_their_mime_and_no_store():
    with Boot() as srv:
        status, headers, raw = srv.raw("GET", "/static/app.js")
    assert status == 200, status
    got = {k.lower(): v for k, v in headers.items()}
    assert got["content-type"] == "application/javascript; charset=utf-8", got
    assert got["cache-control"] == "no-store", got
    assert len(raw) > 1000


def test_bare_path_fallback_does_not_eat_registered_api_routes():
    """`/{rel:path}` 匹配一切。注册顺序错了，所有 `/api/*` 都会掉进 static 查找。"""
    with Boot() as srv:
        status, body = srv.request("GET", "/api/_probe/ok")
        assert status == 200 and body["ok"] is True, (status, body)

    # 兜底必须是**最后**一条路由；第二段挂真 router 时也确实挂在了它前面
    paths = [getattr(r, "path", None) for r in asgi_app.router.routes]
    assert paths[-1] == "/{rel:path}", paths


# ---------------------------------------------------------------------------
# 请求体模型（spec §7）
# ---------------------------------------------------------------------------


def test_day_patch_exclude_unset_only_reports_what_was_sent():
    """**本次迁移最容易静默毁数据的一处。**

    现有 handler 靠 `"mainOverrideVideoId" in data` 区分「没传」和「传了 null」，而
    `null` 是有意义的值（P6 之前这里用的是 `consumeTrack`，那个字段删了）。少了 `exclude_unset`，一次只改备注的 PATCH 会把当天的
    `extras` 清空、把 `status` 抹掉——不报错、没痕迹。
    """
    patch = DayPatch.model_validate({"note": "今天有点累"})
    assert patch.model_dump(exclude_unset=True) == {"note": "今天有点累"}

    # 显式传 null 必须和「没传」区分得开
    patch = DayPatch.model_validate({"mainOverrideVideoId": None})
    dumped = patch.model_dump(exclude_unset=True)
    assert dumped == {"mainOverrideVideoId": None}
    assert "mainOverrideVideoId" in dumped

    # 走一遍真的 HTTP，确认解析后的模型仍然只带发过来的那个键
    with Boot() as srv:
        status, body = srv.request("POST", "/api/_probe/day-patch", {"note": "x"})
    assert status == 200, (status, body)
    assert body["sent"] == ["note"], body


def test_swap_accepts_both_spellings_of_the_date_fields():
    """`app/server.py:371-372` 两种写法都兜着，迁移后不能只认一种。"""
    assert SwapIn.model_validate({"date_a": "2026-01-01", "date_b": "2026-01-02"}).dateA == "2026-01-01"
    assert SwapIn.model_validate({"dateA": "2026-01-01", "dateB": "2026-01-02"}).dateB == "2026-01-02"


# ---------------------------------------------------------------------------
# 「测试按模块属性打补丁」那一类硬约束（spec §13.2、简报 §3.1/§3.2）
# ---------------------------------------------------------------------------


def test_boot_freshness_names_stay_monkeypatchable():
    """`tests/test_db_guard.py` 的 6 处补丁打的就是这两个模块级属性。

    `boot.py` 若改成 `from app import models` + `models.check_mirror_freshness(...)`，
    补丁就没人读了——**测试照样绿，守的东西没了**。这条断言让那件事变成红的。
    """
    with _sandbox():
        models.save_store(_diff_store(), models.owner_user_id())

        def _locked() -> None:
            raise sqlite3.OperationalError("database is locked")

        err = StringIO()
        with _patched(boot, "check_mirror_freshness", _locked), redirect_stderr(err):
            boot.guard_store_freshness()          # 不许 SystemExit
        assert "跳过" in err.getvalue(), err.getvalue()   # 替身确实被走到了

        calls: list[str] = []

        def _boom(*a, **kw):
            calls.append("adopt")
            raise RuntimeError("认领时磁盘炸了")

        err = StringIO()
        with _patched(boot, "adopt_mirror_fingerprint", _boom), redirect_stderr(err):
            boot.guard_store_freshness()          # 认领失败不许拦住启动
        assert calls == ["adopt"], calls
        assert "认领失败" in err.getvalue(), err.getvalue()


def test_payloads_save_store_stays_monkeypatchable():
    """`state_payload` 里那次写是真会发生的，`tests/test_extras.py:236` 靠打
    `save_store` 挡着它。这里既确认它确实被调用，也确认它挡得住。

    路径同时重定向到临时目录：补丁失效时也不许写到真实训练记录上。
    """
    store = base_store()
    store["days"]["2026-07-24"] = {
        "date": "2026-07-24",
        "status": "planned",
        "shiftSchedule": True,
        "mainOverrideVideoId": None,
        "extras": [{"videoId": "yt:b1"}],      # 缺 title/duration，会被 hydrate 补上
        "completed": False,
        "completedAt": None,
        "note": "",
    }
    saved: list[dict] = []

    with _sandbox(), _patched(payloads, "save_store",
                              lambda s, uid: saved.append((s, uid))):
        payload = payloads.state_payload(store, "user-under-test")

    assert saved[0][1] == "user-under-test", "那次写必须落回同一个人的作用域"
    saved = [s for s, _uid in saved]

    assert len(saved) == 1, "state_payload 应该写一次（hydrate 补了东西）"
    assert saved[0] is store
    assert payload["store"] is store
    extra = store["days"]["2026-07-24"]["extras"][0]
    assert extra["title"] == "B1" and extra["durationSec"] == 600, extra


# ---------------------------------------------------------------------------
# 锁形态（spec §5、简报 §3.3）
# ---------------------------------------------------------------------------


def test_full_lock_holds_the_lock_on_the_handler_thread():
    """全程锁必须在**跑 handler 的那个线程上**持有，否则 RLock 的重入就没了。

    这条不是理论：把 `store_lock()` 放进 `yield` 型依赖里，实测并发下
    handler 拿不到锁（永久死锁），退出时还会 `RuntimeError: cannot release
    un-acquired lock` 把锁彻底漏掉。串行请求时 anyio 恰好复用同一个 worker，
    所以那个坏形状**单跑测试是绿的**——这条断言用并发把它逼出来。
    """
    results: list[tuple[int, dict]] = []

    def hit(srv: Boot) -> None:
        results.append(srv.request("GET", "/api/_probe/full-lock", timeout=20))

    with Boot() as srv:
        threads = [threading.Thread(target=hit, args=(srv,)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

    assert len(results) == 6, results
    assert all(status == 200 for status, _ in results), results
    assert all(body["reentered"] for _, body in results), results
