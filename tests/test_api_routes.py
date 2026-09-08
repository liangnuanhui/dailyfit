"""P2b-1 第二段（上）：22 条路由抄进 `app/api/*.py` 之后的形状和行为。

**这个文件需要 fastapi / uvicorn，所以整套测试要用 `.venv/bin/python -m tests.run` 跑。**

这一段仍然是纯增量：`app/server.py` 一个字节没动，现有测试一条没改。老壳的 15 条
锁测试（`tests/test_lock_hoisting.py`）照旧守着老壳；这里守的是**新壳**同一批
不变量——两份实现同时在跑，两份测试就都得在。

三类断言，按重要性排：

1. **对表**（spec §13.3，本段最重要的一条）：遍历真正注册的路由，用
   `deps.lock_shape()` 读锁形态，和 spec §5 那张 22 行表逐行比。
   `_store_guard` 是 P2b-0.5 那个锁形状的唯一自动化守卫，而 P2b-1 要删掉它——
   下面这张 `SPEC_TABLE` 就是它的替身，也是那张表的可执行版本。
2. **锁真的按那个形态在跑**：自管锁那三条在慢调用期间**不持锁**，全程锁那条
   在写入期间**持锁**。锁形态标记只是个属性，标记对了而函数体写错了，
   1 那条断言看不出来——只有探针能。
3. **行为**：只改备注的 PATCH 不许动别的、enrich 的合并不许写回陈旧快照。

**绝不碰真实 `data/`**：`Boot` 把 `models.DB_PATH` / `models.STORE_PATH` 指进
临时目录（`tests/test_server_guards.py:47-52` 的写法），并且顺手把
`FORGEBOARD_PASSWORD` 清掉——不然开发机上设了口令，这一整套就全 401。
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import time
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

import uvicorn
from fastapi.routing import APIRoute
from starlette.routing import Mount

from app import models
from app.api import days as days_routes
from app.api import deps
from app.api import library as library_routes
from app.api import sync as sync_routes
from app.asgi import app as asgi_app

FULL = deps.FULL_LOCK
SELF = deps.SELF_LOCKED
FREE = deps.UNLOCKED


# ---------------------------------------------------------------------------
# spec §5 那张表，逐行抄成字面量。**改这里之前先改 spec。**
# ---------------------------------------------------------------------------
#
# 22 行里第 3 行（`/static/<rel>`）是 `StaticFiles` 挂载，没有 endpoint 函数，
# 所以它不在这个 dict 里，由 `test_every_route_in_the_spec_table_is_registered`
# 单独断言。其余 21 行都在。
SPEC_TABLE: dict[tuple[str, str], str] = {
    # #   方法      路径                              鉴权  锁
    ("GET", "/"): FREE,                                 # 1  否  无锁   asgi
    ("GET", "/index.html"): FREE,                       # 2  否  无锁   asgi
    ("GET", "/{rel:path}"): FREE,                       # 4  否  无锁   asgi（必须最后注册）
    ("GET", "/api/auth/status"): FREE,                  # 5  否  无锁   api/auth
    ("GET", "/api/state"): FULL,                        # 6  是  全程锁 api/state
    ("GET", "/api/schedule"): FULL,                     # 7  是  全程锁 api/state
    ("GET", "/api/review/weeks"): FULL,                 # 8  是  全程锁 api/state
    ("GET", "/api/sync/status"): FULL,                  # 9  是  全程锁 api/state
    ("GET", "/api/store/export"): FULL,                 # 10 是  全程锁 api/state
    ("POST", "/api/auth/login"): FREE,                  # 11 否  无锁   api/auth
    ("POST", "/api/auth/logout"): FREE,                 # 12 否  无锁   api/auth
    ("POST", "/api/parse"): FREE,                       # 13 是* 无锁   api/library
    #  * spec 第 13 行的「鉴权」列写的是「否」，和代码对不上，按代码走 —— 见下面
    #    test_parse_still_needs_a_login_even_though_it_needs_no_lock。锁形态照 spec。
    ("POST", "/api/library/import"): SELF,              # 14 是  自管锁 api/library
    ("POST", "/api/library/enrich-durations"): SELF,    # 15 是  自管锁 api/library
    ("POST", "/api/export/md"): FULL,                   # 16 是  全程锁 api/library
    ("POST", "/api/days/swap"): FULL,                   # 17 是  全程锁 api/days
    ("POST", "/api/days/complete"): FULL,               # 18 是  全程锁 api/days
    ("POST", "/api/store/import"): FULL,                # 19 是  全程锁 api/sync
    ("POST", "/api/sync/push"): SELF,                   # 20 是  自管锁 api/sync
    ("POST", "/api/sync/pull"): FULL,                   # 21 是  全程锁 api/sync
    ("PATCH", "/api/days/{date_str}"): FULL,            # 22 是  全程锁 api/days
    #                     ↑ spec 里写作 `/api/days/<date>`
}

# fastapi 自己注册的四条文档路由，不是我们的路由，不在表里。
FASTAPI_OWN = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _iter_api_routes(router) -> list[APIRoute]:
    """真正注册的 `APIRoute`，展平到底。

    fastapi 0.141 的 `include_router` **不再把子路由复制进 `app.routes`**，
    而是塞一个惰性的 `_IncludedRouter`（`fastapi/routing.py:1586`），
    `getattr(route, "path")` 是 None。直接遍历 `app.routes` 只会看见三条静态
    路由，对表断言就会「什么都没查到、照样绿」——所以这里按 `original_router`
    递归展开。私有类名不写死，只认这个属性。
    """
    found: list[APIRoute] = []
    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found.extend(_iter_api_routes(inner))
        elif isinstance(route, APIRoute):
            found.append(route)
    return found


def _registered() -> dict[tuple[str, str], APIRoute]:
    out: dict[tuple[str, str], APIRoute] = {}
    for route in _iter_api_routes(asgi_app.router):
        if route.path in FASTAPI_OWN:
            continue
        for method in route.methods or ():
            if method in ("HEAD", "OPTIONS"):
                continue
            out[(method, route.path)] = route
    return out


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _lock_is_free(timeout: float = 5.0) -> bool:
    """Can *another* thread take the store lock right now?

    `threading.RLock` 不会告诉你它是不是被持着，而在本线程上问永远说「能」——
    它可重入。所以要另起一个线程、带超时地问一次
    （`tests/test_lock_hoisting.py:38-57` 的手法）。
    """
    got: list[bool] = []

    def probe() -> None:
        lock = models.store_lock()
        acquired = lock.acquire(timeout=timeout)
        got.append(acquired)
        if acquired:
            lock.release()

    t = threading.Thread(target=probe)
    t.start()
    t.join(timeout=timeout + 5)
    return bool(got) and got[0]


def _seed_store() -> None:
    store = models.empty_store()
    for vid, title, duration in (("yt:a1", "A1", 600), ("yt:a2", "A2", None)):
        store["library"]["videos"][vid] = {
            "id": vid,
            "provider": "yt",
            "nativeId": vid.split(":", 1)[1],
            "title": title,
            "url": f"https://youtu.be/{vid.split(':', 1)[1]}",
            "durationSec": duration,
            "keywords": ["原始"],
            "dayLabel": None,
            "sourceName": "A",
        }
    store["tracks"]["A"]["queue"] = ["yt:a1", "yt:a2"]
    models.save_store(store)


class Boot:
    """真的 uvicorn、真的 socket、临时端口、临时 store。

    `FORGEBOARD_PASSWORD` 由这里管：默认清空（多数用例要的是开放模式），
    传 `password=` 才开登录墙。开发机上恰好设了这个变量的话，不管这件事的测试
    会整套 401。
    """

    def __init__(self, password: str | None = None):
        self.password = password

    def __enter__(self):
        self._old_pw = os.environ.get("FORGEBOARD_PASSWORD")
        if self.password is None:
            os.environ.pop("FORGEBOARD_PASSWORD", None)
        else:
            os.environ["FORGEBOARD_PASSWORD"] = self.password

        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        # SQLite 是事实来源：两个路径全局都指进临时目录，否则这套测试会写真实
        # 的 data/（`tests/test_server_guards.py:47-52`）。
        self._old_db, self._old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = tmp / "forgeboard.db"
        models.STORE_PATH = tmp / "store.json"
        _seed_store()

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
        models.DB_PATH, models.STORE_PATH = self._old_db, self._old_store
        self._tmp.cleanup()
        if self._old_pw is None:
            os.environ.pop("FORGEBOARD_PASSWORD", None)
        else:
            os.environ["FORGEBOARD_PASSWORD"] = self._old_pw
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
        status, _, payload = self.raw(method, path, body, headers, timeout)
        try:
            return status, json.loads(payload or b"{}")
        except ValueError:
            return status, {"_raw": payload}

    def store(self) -> dict:
        return models.load_store()


class patched:
    """Swap a module attribute for the duration of a `with` block
    （`tests/test_lock_hoisting.py:119-132`）。"""

    def __init__(self, module, name: str, value):
        self.module, self.name, self.value = module, name, value

    def __enter__(self):
        self.old = getattr(self.module, self.name)
        setattr(self.module, self.name, self.value)
        return self.value

    def __exit__(self, *exc):
        setattr(self.module, self.name, self.old)
        return False


# ---------------------------------------------------------------------------
# 1. 对表（spec §5 / §13.3）—— 本文件最重要的两条
# ---------------------------------------------------------------------------


def test_lock_shape_matches_the_spec_table():
    """每条路由的锁形态与 spec §5 那张表**逐行一致**，且没有一条漏打标记。

    这条是 `tests/test_lock_hoisting.py:343`
    `test_store_guard_only_stands_down_for_the_two_sets` 的翻译版，而且更强：
    它是按「方法 + 路径」比的，不像老的 `_store_guard(path)` 只看路径
    （handoff §8 记的那笔债，迁到 per-route 之后自动还掉）。

    **它拦的是这一段最容易犯、而且测试全绿的错**：给自管锁那三条打
    `@store_guard`。那样锁会重新罩住整个请求，一次导入又能冻住整站——页面正常、
    `/docs` 里 22 条一条不少，只有真去导一个大 playlist 才会发现（spec §5 的警告）。
    """
    got = {key: deps.lock_shape(route.endpoint) for key, route in _registered().items()}

    missing = sorted(k for k, v in got.items() if v is None)
    assert not missing, f"这些路由没有锁形态标记（三个装饰器必须挑一个）：{missing}"

    assert got == SPEC_TABLE, {
        "只在实现里": sorted(set(got) - set(SPEC_TABLE)),
        "只在 spec 表里": sorted(set(SPEC_TABLE) - set(got)),
        "形态对不上": {k: (got[k], SPEC_TABLE[k]) for k in set(got) & set(SPEC_TABLE)
                        if got[k] != SPEC_TABLE[k]},
    }


def test_full_lock_routes_actually_wrap_the_handler():
    """`@store_guard` 是唯一**真的加锁**的那个，它必然包了一层。

    `@self_locked` / `@unlocked` 是纯标记，原样返回函数。所以「标了全程锁却没有
    wrapper」= 有人把 `store_guard` 也写成了纯标记，那把全程锁那 12 条全变成了
    无锁——丢失更新，没有任何痕迹（`app/api/deps.py` 的第二条警告）。
    """
    for key, route in _registered().items():
        shape = deps.lock_shape(route.endpoint)
        wrapped = hasattr(route.endpoint, "__wrapped__")
        if shape == FULL:
            assert wrapped, f"{key} 标了全程锁却没有真的把 handler 罩起来"
        else:
            assert not wrapped, f"{key} 是纯标记，不该包一层"


def test_every_route_in_the_spec_table_is_registered():
    """spec §5 那张 22 行表：**多一条少一条都要红**。

    §6 点名的迁移风险就是「路由是一条条手抄的，容易漏掉某个 `if path ==` 分支」。
    """
    assert set(_registered()) == set(SPEC_TABLE)

    # 第 3 行：`/static/<rel>` 是 StaticFiles 挂载，没有 endpoint，单独查。
    mounts = [r for r in asgi_app.routes if isinstance(r, Mount) and r.path == "/static"]
    assert len(mounts) == 1, [getattr(r, "path", None) for r in asgi_app.routes]

    assert len(SPEC_TABLE) + len(mounts) == 22


def test_routers_are_registered_before_the_bare_path_fallback():
    """`/{rel:path}` 匹配一切。router 挂晚了，`GET /api/state` 会去 static 目录里
    找一个叫 `api/state` 的文件（404），而不是进 handler。"""
    paths = [getattr(r, "path", None) for r in asgi_app.routes]
    assert paths[-1] == "/{rel:path}", paths

    with Boot() as srv:
        status, body = srv.request("GET", "/api/state")
        assert status == 200, (status, body)
        assert "schedule" in body, sorted(body)

        status, body = srv.request("GET", "/api/nope")
        assert status == 404 and body == {"error": "not found"}, (status, body)


# ---------------------------------------------------------------------------
# 2. 锁真的按那个形态在跑（`tests/test_lock_hoisting.py` 的探针，搬到新壳上）
# ---------------------------------------------------------------------------


def test_import_does_not_hold_the_lock_while_enriching():
    with Boot() as srv:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [dict(v) for v in videos]

        body = {"videos": [{"id": "yt:new", "title": "新课", "durationSec": 120}]}
        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = srv.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert seen == [True], "import held the store lock across the enrich"


def test_enrich_durations_does_not_hold_the_lock_while_enriching():
    with Boot() as srv:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = srv.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, payload
        assert seen == [True], "enrich-durations held the store lock across the enrich"


def test_sync_push_does_not_hold_the_lock_while_uploading():
    with Boot() as srv:
        seen: list[bool] = []

        def slow_push(store, message=None):
            seen.append(_lock_is_free())
            return {"ok": True, "commit": "deadbeef", "path": "p", "repo": "r"}

        with patched(sync_routes, "push_store", slow_push):
            status, payload = srv.request("POST", "/api/sync/push", {})
        assert status == 200, payload
        assert payload["commit"] == "deadbeef", payload
        assert seen == [True], "sync/push held the store lock across the upload"


def test_a_full_lock_route_still_holds_the_lock_end_to_end():
    """自管锁那三条的反面：PATCH 是全程锁，写入期间探针必须**拿不到**锁。

    锁形态标记只是个属性——标了 `@store_guard` 而装饰器没真加锁，对表那条断言
    照样绿。这条是拦那种情况的。
    """
    with Boot() as srv:
        seen: list[bool] = []
        real_save = models.save_store

        def watching_save(store, path=None):
            if not seen:
                seen.append(_lock_is_free(timeout=0.3))
            return real_save(store, path)

        with patched(days_routes, "save_store", watching_save):
            status, payload = srv.request("PATCH", "/api/days/2026-08-01", {"note": "hi"})
        assert status == 200, payload
        assert seen == [False], "PATCH no longer holds the store lock while writing"
        assert srv.store()["days"]["2026-08-01"]["note"] == "hi"


def test_parse_still_reads_the_store_without_waiting_for_the_lock():
    """`/api/parse` 是无锁的，别人持着锁它也得立刻返回。

    它 shell out 给 yt-dlp、可以跑几分钟，而且从头到尾不写 store。让它去等锁，
    「导入的时候页面还能用」就没了。
    """
    with Boot() as srv:
        def fake_parse(url, library=None):
            return {"type": "video", "title": "t", "url": url, "videos": []}

        lock = models.store_lock()
        assert lock.acquire(timeout=5), "could not take the store lock to set up"
        try:
            with patched(library_routes, "parse_or_library", fake_parse):
                status, body = srv.request(
                    "POST",
                    "/api/parse",
                    {"url": "https://youtu.be/x", "enrichDurations": False},
                    timeout=5,
                )
        finally:
            lock.release()
        assert status == 200, body
        assert body["title"] == "t", body


# ---------------------------------------------------------------------------
# 3. 行为：慢调用跑完之后写回去的是**合并**，不是那份陈旧快照（spec §9 的 TOCTOU）
# ---------------------------------------------------------------------------


def test_enrich_keeps_an_edit_made_during_the_wait():
    """有人在 enrich 期间改了标题。合并不许把它撤销。"""
    with Boot() as srv:
        def slow_enrich(videos, limit=None):
            # stand in for another request arriving while we are on the network
            s = models.load_store()
            s["library"]["videos"]["yt:a1"]["title"] = "改过的标题"
            s["days"]["2026-08-01"] = {"date": "2026-08-01", "note": "并发写"}
            models.save_store(s)
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, body = srv.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, body
        assert body["enrichStats"] == {"requested": 2, "withDuration": 2}, body

        store = srv.store()
        assert store["library"]["videos"]["yt:a1"]["title"] == "改过的标题", store
        assert store["library"]["videos"]["yt:a1"]["durationSec"] == 300, store
        assert store["days"]["2026-08-01"]["note"] == "并发写", store["days"]


def test_enrich_does_not_resurrect_a_video_deleted_during_the_wait():
    with Boot() as srv:
        def slow_enrich(videos, limit=None):
            s = models.load_store()
            del s["library"]["videos"]["yt:a2"]
            models.save_store(s)
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, body = srv.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, body

        videos = srv.store()["library"]["videos"]
        assert "yt:a2" not in videos, sorted(videos)
        assert videos["yt:a1"]["durationSec"] == 300, videos["yt:a1"]


def test_import_keeps_an_edit_made_during_the_wait():
    """两段式的意义：import 在 enrich **之后**才 `load_store()`，而不是把开头那份
    快照写回去。合成一个函数就会红在这里。"""
    with Boot() as srv:
        def slow_enrich(videos, limit=None):
            s = models.load_store()
            s["days"]["2026-08-01"] = {"date": "2026-08-01", "note": "并发写"}
            models.save_store(s)
            return [dict(v) for v in videos]

        body = {
            "action": "append_track",
            "trackId": "A",
            "videos": [
                {
                    "id": "yt:new",
                    "title": "新课",
                    "url": "https://youtu.be/new",
                    "durationSec": 120,
                }
            ],
        }
        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = srv.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert payload["importStats"]["count"] == 1, payload["importStats"]

        store = srv.store()
        assert store["days"]["2026-08-01"]["note"] == "并发写", store["days"]
        assert "yt:new" in store["library"]["videos"], sorted(store["library"]["videos"])
        assert store["tracks"]["A"]["queue"][-1] == "yt:new", store["tracks"]["A"]


# ---------------------------------------------------------------------------
# 4. `DayPatch` 的 `exclude_unset` —— 整次迁移最容易静默毁数据的一处
# ---------------------------------------------------------------------------


def test_patching_only_the_note_leaves_the_rest_of_the_day_alone():
    """只发 `{"note": "..."}` 的 PATCH，当天的 `status` / `consumeTrack` /
    `extras` / `courseCount` 必须**一个都不变**。

    少了 `model_dump(exclude_unset=True)`，没传的字段全是 `None`，这一次 PATCH
    会把 extras 清空、把 status 抹掉——不报错、不冲突、没有任何痕迹（spec §7.1）。
    """
    with Boot() as srv:
        store = srv.store()
        store["days"]["2026-08-01"] = {
            "date": "2026-08-01",
            "status": "rest",
            "restReason": "腰疼",
            "shiftSchedule": True,
            "mainOverrideVideoId": None,
            "consumeTrack": True,
            "courseCount": 3,
            "extras": [{"videoId": "yt:a1", "title": "A1", "durationSec": 600}],
            "completed": False,
            "completedAt": None,
            "note": "旧备注",
        }
        models.save_store(store)

        status, payload = srv.request("PATCH", "/api/days/2026-08-01", {"note": "新备注"})
        assert status == 200, payload

        day = srv.store()["days"]["2026-08-01"]
        assert day["note"] == "新备注", day
        assert day["status"] == "rest", day
        assert day["restReason"] == "腰疼", day
        assert day["consumeTrack"] is True, day
        assert day["courseCount"] == 3, day
        assert [e.get("videoId") for e in day["extras"]] == ["yt:a1"], day["extras"]


def test_patch_takes_an_explicit_null_as_a_value():
    """`null` 和「没传」必须区分得开：`consumeTrack: null` 是「未设置」这个状态，
    不是「别动它」（`app/server.py:444-446`）。"""
    with Boot() as srv:
        srv.request("PATCH", "/api/days/2026-08-01", {"consumeTrack": True})
        assert srv.store()["days"]["2026-08-01"]["consumeTrack"] is True

        status, payload = srv.request(
            "PATCH", "/api/days/2026-08-01", {"consumeTrack": None}
        )
        assert status == 200, payload
        assert srv.store()["days"]["2026-08-01"]["consumeTrack"] is None


def test_patch_fields_are_applied_in_order_not_alphabetically():
    """`status` 先落、`completed` 再覆盖它。一次发全套的结果必须和老壳逐字段等价
    （前端 `app/static/app.js:868` 一次就发这四个）。"""
    with Boot() as srv:
        status, payload = srv.request(
            "PATCH",
            "/api/days/2026-08-01",
            {"status": "planned", "restReason": "", "shiftSchedule": False,
             "completed": True},
        )
        assert status == 200, payload
        day = srv.store()["days"]["2026-08-01"]
        # completed=True 把 status 从 planned 顶成 completed
        assert day["status"] == "completed", day
        assert day["completed"] is True and day["completedAt"], day
        assert day["shiftSchedule"] is False, day

        # 反过来：completed=False 又把它退回 planned
        srv.request("PATCH", "/api/days/2026-08-01", {"completed": False})
        day = srv.store()["days"]["2026-08-01"]
        assert day["status"] == "planned" and day["completedAt"] is None, day


def test_patch_rejects_an_illegal_date_without_creating_a_day():
    """非法日期要 400。凭空造出来的 `days[]` 键日历永远不读——那是看不见的垃圾，
    不是看得见的错误（`app/server.py:427-429`）。"""
    with Boot() as srv:
        status, body = srv.request("PATCH", "/api/days/2026-13-99", {"note": "x"})
        assert status == 400, (status, body)
        assert "日期格式不对" in body["error"], body
        assert "2026-13-99" not in srv.store()["days"]


def test_course_count_out_of_range_is_400_chinese():
    """越界照旧是 400 + 中文 + `error` 键（不是 422、不是 `detail`）。"""
    with Boot() as srv:
        for bad in (0, 11, "abc"):
            status, body = srv.request(
                "PATCH", "/api/days/2026-08-01", {"courseCount": bad}
            )
            assert status == 400, (bad, status, body)
            assert set(body) == {"error"}, (bad, body)
            assert any("一" <= ch <= "鿿" for ch in body["error"]), (bad, body)
        assert "courseCount" not in srv.store()["days"].get("2026-08-01", {})

        status, body = srv.request("PATCH", "/api/days/2026-08-01", {"courseCount": 10})
        assert status == 200, body
        assert srv.store()["days"]["2026-08-01"]["courseCount"] == 10


def test_add_extra_twice_is_409_and_writes_nothing():
    with Boot() as srv:
        status, payload = srv.request(
            "PATCH", "/api/days/2026-08-01", {"addExtra": {"videoId": "yt:a1"}}
        )
        assert status == 200, payload

        status, body = srv.request(
            "PATCH", "/api/days/2026-08-01", {"addExtra": {"videoId": "yt:a1"}}
        )
        assert status == 409, (status, body)
        assert body == {"error": "该视频已加练"}, body
        assert len(srv.store()["days"]["2026-08-01"]["extras"]) == 1


# ---------------------------------------------------------------------------
# 5. 其余路由的端到端形状
# ---------------------------------------------------------------------------


def test_read_routes_answer_with_the_shape_the_frontend_expects():
    with Boot() as srv:
        status, body = srv.request("GET", "/api/state")
        assert status == 200 and body["today"], body.keys()
        for key in ("store", "schedule", "progress", "todayRow", "reviewWeeks",
                    "reviewMonths", "auth", "sync"):
            assert key in body, (key, sorted(body))

        status, body = srv.request("GET", "/api/schedule")
        assert status == 200 and isinstance(body["schedule"], list), body

        status, body = srv.request("GET", "/api/review/weeks?n=3")
        assert status == 200 and len(body["weeks"]) == 3, body

        status, body = srv.request("GET", "/api/sync/status")
        assert status == 200 and "configured" in body, body

        status, body = srv.request("GET", "/api/store/export")
        assert status == 200 and "tracks" in body["store"], sorted(body)

        # `export_markdown` 真的会写 `ROOT/workout.md`（`app/export_md.py:13`），
        # 而 ROOT 是仓库根，不跟着 `models.DB_PATH` 进临时目录。所以这里换成替身：
        # 要验的是路由接线（鉴权、锁、响应形状），不是 markdown 生成——那个
        # `tests/test_diff_render.py` 自己有。
        with patched(library_routes, "export_markdown", lambda store: "# 假的"):
            status, body = srv.request("POST", "/api/export/md", {})
        assert status == 200 and body["path"].endswith("workout.md"), body
        assert body["content"] == "# 假的", body


def test_swap_and_complete_round_trip():
    with Boot() as srv:
        status, payload = srv.request("POST", "/api/days/complete", {"date": "2026-08-01"})
        assert status == 200, payload
        day = srv.store()["days"]["2026-08-01"]
        assert day["completed"] is True and day["status"] == "completed", day

        # 两种日期写法都要收（`app/server.py:371-372` 的兜底）
        status, payload = srv.request(
            "POST", "/api/days/swap", {"date_a": "2026-08-01", "date_b": "2026-08-02"}
        )
        assert status == 200, payload
        status, payload = srv.request(
            "POST", "/api/days/swap", {"dateA": "2026-08-01", "dateB": "2026-08-02"}
        )
        assert status == 200, payload

        status, body = srv.request("POST", "/api/days/swap", {"dateA": "nope", "dateB": "x"})
        assert status == 400 and "error" in body, (status, body)


def test_store_export_then_import_round_trips():
    with Boot() as srv:
        _, exported = srv.request("GET", "/api/store/export")
        store = exported["store"]
        store["days"]["2026-08-03"] = {"date": "2026-08-03", "note": "导进来的"}

        status, payload = srv.request("POST", "/api/store/import", {"store": store})
        assert status == 200, payload
        assert srv.store()["days"]["2026-08-03"]["note"] == "导进来的"

        # 没有 tracks 的不是 store，照旧 400
        status, body = srv.request("POST", "/api/store/import", {"store": {"days": {}}})
        assert status == 400 and "error" in body, (status, body)


def test_sync_pull_saves_what_it_pulled():
    with Boot() as srv:
        remote = srv.store()
        remote["days"]["2026-08-04"] = {"date": "2026-08-04", "note": "来自远端"}

        with patched(sync_routes, "pull_store", lambda: remote):
            status, payload = srv.request("POST", "/api/sync/pull", {})
        assert status == 200, payload
        assert payload["syncResult"] == {"ok": True, "action": "pull"}, payload
        assert srv.store()["days"]["2026-08-04"]["note"] == "来自远端"


def test_login_unlocks_the_guarded_routes_and_logout_locks_them_again():
    """顺带钉住 `payload["auth"]` 用的是**真实 token**：`state_payload` 里填的是
    `auth_status(None)` 占位，handler 不覆盖的话登录状态永远显示未登录
    （`app/server.py:276`）。"""
    with Boot(password="hunter2") as srv:
        status, body = srv.request("GET", "/api/state")
        assert status == 401, (status, body)
        assert body == {"error": "未登录", "authRequired": True}, body

        # 未登录也必须问得到「要不要登录」
        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200, body
        assert body == {"authRequired": True, "authenticated": False}, body

        status, body = srv.request("POST", "/api/auth/login", {"password": "nope"})
        assert status == 401 and body == {"error": "密码错误"}, (status, body)

        status, headers, raw = srv.raw("POST", "/api/auth/login", {"password": "hunter2"})
        assert status == 200, raw
        cookie = {k.lower(): v for k, v in headers.items()}["set-cookie"]
        assert cookie.startswith("fb_session="), cookie
        for part in ("Path=/", "HttpOnly", "SameSite=Lax", "Max-Age="):
            assert part in cookie, cookie
        token = cookie.split(";")[0].split("=", 1)[1]

        head = {"Cookie": f"fb_session={token}"}
        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, (status, body)
        assert body["auth"] == {"authRequired": True, "authenticated": True}, body["auth"]

        status, headers, _ = srv.raw("POST", "/api/auth/logout", {}, headers=head)
        assert status == 200
        assert "Max-Age=0" in {k.lower(): v for k, v in headers.items()}["set-cookie"]

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 401, (status, body)


def test_parse_still_needs_a_login_even_though_it_needs_no_lock():
    """**spec §5 第 13 行和 §6 与代码对不上，这里按代码走。**

    那两处写「`/api/parse` 鉴权 = 否」，但老壳的豁免表 `PUBLIC_PREFIXES`
    （`app/server.py:65-68`）只有 status 和 login 两条，`/api/parse` 照常在
    `:311` 被拦（实测未登录 → 401）。spec 多半把「无锁集合」`UNLOCKED_API`
    当成了「公开集合」——**锁形态和鉴权是两回事**：`/api/parse` 是「不写 store
    所以不要锁」，不是「谁都能用」。按 spec 写等于把一个能触发 yt-dlp 的接口
    敞在公网上，所以 D1「同样行为」在这里压过 spec 的字面。
    """
    with Boot(password="hunter2") as srv:
        def fake_parse(url, library=None):
            raise AssertionError("未登录就不该跑到解析")

        with patched(library_routes, "parse_or_library", fake_parse):
            status, body = srv.request(
                "POST", "/api/parse", {"url": "https://youtu.be/x", "enrichDurations": False}
            )
        assert status == 401, (status, body)
        assert body == {"error": "未登录", "authRequired": True}, body

        for path in ("/api/library/import", "/api/library/enrich-durations",
                     "/api/export/md", "/api/sync/push"):
            status, body = srv.request("POST", path, {})
            assert status == 401, (path, status, body)
            assert body["authRequired"] is True, (path, body)
