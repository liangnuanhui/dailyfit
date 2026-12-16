"""路由依赖：鉴权、token 提取，以及「全程锁」的标记。

spec §5（三种锁形态）、§6（鉴权从路径表变成依赖）。第一段建这些零件，
第二段上半段挂到 22 条路由上，下半段删掉老壳——下文的 `app/server.py:NNN`
从那时起就只是搬过来时的出处，不是活代码。

===========================================================================
# 三种锁形态，不许塌成两种

P2b-0.5 之后，锁**有三种形态**，D1 要求逐条搬过来、一条都不许改形状：

| 形态 | 现在（`app/server.py`） | 迁移后 |
| --- | --- | --- |
| **全程锁** | 不在两个 frozenset 里，`_store_guard` 返回 `store_lock()`（`:209`），罩住整个请求 | handler 上打 `@store_guard` |
| **自管锁** | 在 `SELF_LOCKED_API` 里（`:90-92`），`_store_guard` 对它返回 `nullcontext()`（`:207-208`），handler 自己 `with store_lock():` 只罩读—改—写那一小段 | handler 上打 `@self_locked`，**函数体里自己** `with store_lock():` |
| **无锁** | 在 `UNLOCKED_API` 里（`:86-88`），或压根不是 `/api/*`（`:201-202`） | handler 上打 `@unlocked`，函数体里**也不加锁** |

**⚠️ 给「自管锁」那两条（`/api/library/import`、`/api/library/enrich-durations`）
加上全程锁，就等于把 P2b-0.5 白做。**（原本是三条，`/api/sync/push` 随 P3-0 删掉
云同步一起没了。）锁会重新罩住整个请求，
一次导入又能冻住整站——而且**测试全绿、页面正常、`/docs` 里一条不少**，
只有真去导一个大 playlist 才会发现。它们要的是：慢调用在锁外做完，再进锁重新
`load_store()` 并按 id 合并（`app/server.py:343-362` 的 enrich、`:506-523` 的
import 就是这个形状）。

**⚠️ 反过来更严重：写 store 的路由绝不能当成无锁。** 「无锁」的**唯一**理由是
这条路由从头到尾不做「读—改—写」。一条会写 store 的路由被标成 `@unlocked`，
症状不是报错，是**丢失更新**——某次打卡被静默抹掉，没有异常、没有冲突、
没有任何痕迹（附录 A.1）。慢到不适合全程锁的，去做「自管锁」该做的功课，
不是降级成无锁。

===========================================================================
# 为什么 `store_guard` 是装饰器，不是 `Depends(...)`

**spec §4 / §6 写的是「`store_guard` 依赖」，那个形式在 FastAPI 上是坏的。**
实测（2026-09-08，fastapi 0.141.1 / uvicorn 0.52.4 / Python 3.14.7）：
把 `store_lock()` 放进一个 `yield` 型依赖里，并发下必然出事——

    ('handler', 6353940480, False)                    ← handler 拿不到锁，卡死
    ('guard', 6202503168, 6353940480,
     'RuntimeError: cannot release un-acquired lock') ← 锁再也放不掉，全站 wedge

原因：同步依赖的 `__enter__`、endpoint、`__exit__` 是**三次**独立的
`anyio.to_thread.run_sync`，落在**哪个** worker 线程上没有任何保证。而
`models._STORE_LOCK` 是 `threading.RLock`：

* 依赖在 A 线程持锁，handler 在 B 线程 `with store_lock():` → **永久死锁**
  （`app/server.py:329` 那次重入是被依赖的，见附录 A.4）；
* `__exit__` 落到 B 线程 → `release()` 抛 `RuntimeError`，锁**永不释放**。

串行请求时 anyio 恰好复用同一个 worker，所以**单线程跑测试一切正常**——
这正是最坏的失败模式：测试绿、开发机绿、上线之后有人一边导入一边点日历就 wedge。

装饰器没有这个问题：锁在**跑 handler 的那个线程上**取、在同一个线程上放，
重入语义和今天的 `ThreadingHTTPServer` 逐字一致。
"""

from __future__ import annotations

import contextlib
import functools
from pathlib import Path
from typing import Any, Callable, TypeVar

from fastapi import HTTPException, Request

from app import auth, db, models, webhooks
from app.models import store_lock

F = TypeVar("F", bound=Callable[..., Any])

# handler 上的锁形态标记。§13.3 要求「遍历全部 22 条路由，断言每条的锁形态与
# spec §5 那张表逐行一致」——这个属性就是那条断言读的东西。
LOCK_ATTR = "__forgeboard_lock__"

FULL_LOCK = "full"
SELF_LOCKED = "self"
UNLOCKED = "none"


def token_from(request: Request) -> str | None:
    """Session cookie，没有就是 None。"""
    return request.cookies.get(auth.COOKIE_NAME)


def bearer_token_from(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = token.strip()
    prefix, _, value = token.partition(" ")
    return value.strip() if prefix.lower() == "bearer" else token


def require_auth(request: Request) -> str:
    """挂在需要登录的 router 上：`APIRouter(dependencies=[Depends(require_auth)])`。

    **P3-A 起返回 `user_id`，不再返回 token。** handler 从它拿 store 的作用域：
    `load_store(user_id)` / `save_store(store, user_id)`。还要 token 的 handler
    （填 `payload["auth"]`）自己再 `Depends(token_from)` 拿一次——那是**会话**的
    标识，和**作用域**是两件事，混在一个返回值里迟早会有人把 token 当 user_id 用。

    没配口令时 `session_user` 返回 owner，等价于今天的「直接放行」；配了口令而
    没有有效会话就 401。

    401 的响应体形状由 `app/asgi.py` 的 `HTTPException` handler 保证是
    `{"error": "未登录", "authRequired": true}` —— 前端 `app/static/app.js:217`
    靠 `data.authRequired` 决定弹不弹登录框，这两个键一个都不能少。
    """
    user_id = auth.session_user(token_from(request))
    if user_id is not None:
        return user_id
    raw = bearer_token_from(request)
    if raw and not request.url.path.startswith("/api/integrations/"):
        with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
            resolved = webhooks.resolve_api_token(conn, raw)
        if resolved is not None:
            if request.method in ("GET", "HEAD", "OPTIONS") or resolved.get("scope") == "read_write":
                return str(resolved["userId"])
            raise HTTPException(403, {"error": "当前 API Token 为只读权限，无法修改数据"})
    raise HTTPException(401, {"error": "未登录", "authRequired": True})


def store_guard(fn: F) -> F:
    """**全程锁**：整个 handler 罩在 `store_lock()` 里。

    对应今天 `_store_guard` 返回 `store_lock()` 的那一支（`app/server.py:209`）。
    锁在跑 handler 的那个线程上取和放，所以 handler 内部再 `with store_lock():`
    仍然只是一次计数器加一（`RLock` 可重入），和现在完全一样。

    用法（**装饰器，不是 `Depends`**，理由见模块 docstring）：

        @router.get("/api/state")
        @store_guard
        def get_state(token: str | None = Depends(require_auth)): ...

    顺序要紧：`@store_guard` 必须在 `@router.*` **下面**，否则路由注册的是没上锁
    的那层。
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with store_lock():
            return fn(*args, **kwargs)

    setattr(wrapper, LOCK_ATTR, FULL_LOCK)
    return wrapper  # type: ignore[return-value]


def self_locked(fn: F) -> F:
    """**自管锁**标记：handler 自己在函数体里 `with store_lock():`。

    纯标记，不加任何锁——加了就把 P2b-0.5 白做（见模块 docstring 的警告）。
    存在的意义是让锁形态**可被断言**，而不是靠读代码猜。
    """
    setattr(fn, LOCK_ATTR, SELF_LOCKED)
    return fn


def unlocked(fn: F) -> F:
    """**无锁**标记：这条路由从头到尾不做「读—改—写」。

    打这个标记等于签字：这个 handler 不写 store。写 store 的路由标成无锁 =
    丢失更新（见模块 docstring 的第二条警告）。
    """
    setattr(fn, LOCK_ATTR, UNLOCKED)
    return fn


def lock_shape(fn: Any) -> str | None:
    """handler 的锁形态，没标记就是 None（§13.3 的表断言用）。"""
    return getattr(fn, LOCK_ATTR, None)
