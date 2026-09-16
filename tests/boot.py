"""共用的 HTTP 测试脚手架：真 uvicorn、真 socket、临时端口、临时 store。

spec §13.1。老壳时代有**三份** `Boot`（`tests/test_server_guards.py:42`、
`tests/test_import_flow.py:28`、`tests/test_lock_hoisting.py:81`），都直接
`ThreadingHTTPServer(("127.0.0.1", port), server.Handler)`；`app/server.py`
一删它们同时全断。这里是合并后的那一份，`tests/test_api_routes.py` 第二段上半段
先写出来的那份也并了进来。

**这个文件不叫 `test_boot.py` 是故意的**：`tests/run.py:20` 按 `test_*.py` 收集
suite，叫那个名字它会被当成一个测试文件跑。

--------------------------------------------------------------------------
## 三条不许改的性质

1. **真实 socket + stdlib `http.client`**，不引入 httpx / pytest。
   这套测试要验的正是「请求从网卡进来之后发生了什么」，用 in-process 的
   TestClient 就把要验的那一层短路掉了（路径归一化、405、静态文件……）。
2. **`models.DB_PATH` / `models.STORE_PATH` 两个模块属性必须被 monkeypatch 进
   临时目录**（`tests/test_server_guards.py:47-52` 的写法）。这是这些测试不碰
   真实 `data/` 的**唯一**手段——`app/models.py` 里所有 IO 都在调用时才读这两个
   全局，改掉它们，整套 IO 就跟着进了临时目录。删掉这两行 = 拿用户真实的训练
   记录跑测试。
3. **先 bind 拿到空闲端口，再把端口交给 server**，然后等 `server.started`。
   老脚手架靠「bind 完就能连」，uvicorn 是异步起的，所以多一步轮询就绪。

## `FORGEBOARD_PASSWORD` 由 `Boot` 管

默认清空（多数用例要的是开放模式）。开发机上恰好设了这个变量的话，不管这件事的
测试会整套 401 而不是报出真正的原因。传 `password=` 才开登录墙。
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

from app import models
from app.asgi import app as asgi_app


def free_port() -> int:
    """先 bind 一次拿个没人用的端口，关掉，再交给 server。"""
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def lock_is_free(timeout: float = 5.0) -> bool:
    """Can *another* thread take the store lock right now?

    ``threading.RLock`` will not tell us whether it is held, and asking on this
    thread always says yes because it is re-entrant. So ask from a fresh thread,
    with a timeout, and report whether it got in.
    （`tests/test_lock_hoisting.py:38-57` 原样搬来。）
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


# ---------------------------------------------------------------------------
# 种子：三份老脚手架各有各的，原样保留，由 `Boot(seed=...)` 挑
# ---------------------------------------------------------------------------


def ab_store() -> dict:
    """一个**已有用户**的 store：两条轨道 A / B，`trackOrder` 是 `["B", "A"]`。

    这曾经是 `models.DEFAULT_STORE` 的内容，每个新 store 一出生就带着它。
    P4-A 把它从默认值里拿掉了（那两个名字是原主人的 YouTube 播放列表名，新用户
    没道理拿到），于是需要它的测试就在这里显式地要一份。

    **这不是「默认值换了个地方放」**：它现在的身份是「一个已经在用的用户长什么
    样」，下面那些 HTTP 用例要的正是这个——一个有轨道、有数据的账号。
    """
    store = models.empty_store()
    store["settings"]["startDate"] = "2026-07-24"
    store["settings"]["trackOrder"] = ["B", "A"]
    store["tracks"] = {
        "A": _track("A", "FORGE"),
        "B": _track("B", "Level Up → HIIT Hard"),
    }
    return store


def _track(tid: str, name: str, queue: list | None = None) -> dict:
    """store v4 的轨道：一叠「遍」，不再是一条扁平队列（P4-B）。"""
    return {
        "id": tid, "name": name, "playlistId": None, "archived": False,
        "rounds": [{"n": 1, "queue": list(queue or []), "cursor": 0,
                    "done": False, "finishedAt": None}],
    }


def track_queue_of(store: dict, tid: str) -> list:
    """各遍首尾相接的那条流水线——老 `tracks[tid]["queue"]` 的替身。"""
    from app.schedule import track_queue

    return track_queue(store["tracks"][tid])


def seed_two_videos() -> None:
    """`tests/test_api_routes.py` / `tests/test_lock_hoisting.py` 的种子。

    `yt:a2` 的 `durationSec` 是 None —— enrich 的用例靠它有东西可填。
    """
    store = ab_store()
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
    store["tracks"]["A"]["rounds"][0]["queue"] = ["yt:a1", "yt:a2"]
    models.save_store(store, models.owner_user_id())


def seed_one_video() -> None:
    """`tests/test_server_guards.py:27-39` 的种子，逐字保留。"""
    store = ab_store()
    store["library"]["videos"]["yt:a1"] = {
        "id": "yt:a1",
        "title": "A1",
        "url": "https://youtu.be/a1",
        "durationSec": 600,
        "keywords": [],
        "dayLabel": 1,
        "sourceName": "A",
    }
    store["tracks"]["A"]["rounds"][0]["queue"] = ["yt:a1"]
    models.save_store(store, models.owner_user_id())


def seed_empty() -> None:
    """`tests/test_import_flow.py:37` 的种子：什么都没有，导入自己填。"""
    models.save_store(models.empty_store(), models.owner_user_id())


class Boot:
    """真的 uvicorn、真的 socket、临时端口、临时 store。

    `password=None` → 开放模式（清掉 `FORGEBOARD_PASSWORD`）；
    `seed=` 挑种子函数，默认 `seed_two_videos`。
    """

    def __init__(self, password: str | None = None, seed=seed_two_videos):
        self.password = password
        self.seed = seed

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
        models.STORE_PATH = tmp / "store.json"   # mirror also into the tempdir
        self.seed()

        self.port = free_port()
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
        """(status, headers, bytes)。`path` 逐字发出去 —— `..` 不做客户端归一化。"""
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
        """(status, 解析后的 JSON)。不是 JSON 就装进 `{"_raw": ...}`。"""
        status, _, payload = self.raw(method, path, body, headers, timeout)
        try:
            return status, json.loads(payload or b"{}")
        except ValueError:
            return status, {"_raw": payload}

    def bytes(self, method: str, path: str, body=None, timeout: float = 30):
        """(status, bytes)。静态文件那几条要看的是字节，不是 JSON。"""
        status, _, payload = self.raw(method, path, body, timeout=timeout)
        return status, payload

    def post(self, path: str, body: dict, timeout: float = 30):
        """`tests/test_import_flow.py:52` 的写法。"""
        return self.request("POST", path, body, timeout=timeout)

    def store(self) -> dict:
        return models.load_store(models.owner_user_id())


class patched:
    """Swap a module attribute for the duration of a ``with`` block
    （`tests/test_lock_hoisting.py:119-132` 原样搬来）。"""

    def __init__(self, module, name: str, value):
        self.module, self.name, self.value = module, name, value

    def __enter__(self):
        self.old = getattr(self.module, self.name)
        setattr(self.module, self.name, self.value)
        return self.value

    def __exit__(self, *exc):
        setattr(self.module, self.name, self.old)
        return False
