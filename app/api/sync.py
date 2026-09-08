"""同步与整库进出：`POST /api/{store/import,sync/push,sync/pull}`。

spec §5 第 19/20/21 行，**三条都要鉴权，锁形态两种**：

| 路由 | 锁 | 为什么 |
| --- | --- | --- |
| `POST /api/store/import` | 全程锁 | 读—改—写，整份覆盖 |
| `POST /api/sync/push` | **自管锁** | `push_store` 只读快照、从不回写，锁只罩取快照那一下 |
| `POST /api/sync/pull` | **全程锁** | P2b-0.5 **明确没挪它**：挪出锁会开一个静默丢数据的窗口，记为债务（P2b-0.5 §5.4、§14.1） |

`/api/sync/pull` 那条最容易被"顺手优化"：它看起来和 push 对称，其实不是——
push 只读，pull 要写。**这一段不许挪它。**

--------------------------------------------------------------------------
**是的，这些 handler 现在有两份**（`app/server.py:391-416` 一份、这里一份），
这是**有意的**：第二段上半段纯增量，老壳照常跑、老测试一条不改。
去重在下半段删 `server.py` 时做。

`push_store` / `pull_store` 绑成**本模块的模块级属性**：
`tests/test_lock_hoisting.py:315` 那条「上传期间锁是空的」打的就是这个属性。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app import auth
from app.api.deps import require_auth, self_locked, store_guard
from app.api.schemas import StoreImportIn, SyncPushIn
from app.models import load_store, save_store, store_lock
from app.payloads import state_payload
from app.sync_github import pull_store, push_store

router = APIRouter(tags=["sync"], dependencies=[Depends(require_auth)])


@router.post("/api/store/import")
@store_guard
def store_import(body: StoreImportIn, token: str | None = Depends(require_auth)):
    """`app/server.py:391-398`。

    「必须是 dict 且带 `tracks`」现在由 `StoreImportIn` 的校验器做，非法照样是
    400 + 中文（`app/asgi.py` 的 `RequestValidationError` handler）。
    """
    # `load_store()` 照旧无条件跑一次：它不是纯读（空库时导入遗留 JSON、跑迁移、
    # 补写镜像），跳过它就改变了这个请求做的事（`app/server.py:314-318`）。
    load_store()
    incoming = body.store
    save_store(incoming)
    payload = state_payload(incoming)
    payload["auth"] = auth.auth_status(token)
    return payload


@router.post("/api/sync/push")
@self_locked
def sync_push(body: SyncPushIn | None = None, token: str | None = Depends(require_auth)):
    """`app/server.py:400-408`。

    Self-locked, and the simplest of the three: push_store only reads
    the snapshot and never writes back, so there is nothing to merge
    and no reason to take the lock again afterwards. The lock was held
    just long enough to load `store` above. The upload may therefore
    carry a store that is a few seconds stale — a freshness question,
    not a correctness one, because nothing here is read-modify-write.
    """
    body = body or SyncPushIn()
    with store_lock():
        store = load_store()
    return push_store(store, message=body.message)


@router.post("/api/sync/pull")
@store_guard
def sync_pull(token: str | None = Depends(require_auth)):
    """`app/server.py:410-416`。**全程锁，别挪。**

    看起来和 push 对称，其实不是：push 只读，pull 要 `save_store` 整份覆盖。
    把它挪出锁会开一个静默丢数据的窗口——P2b-0.5 想过，明确决定不做（§5.4）。
    请求体照旧不读（前端发的是 `"{}"`）。
    """
    load_store()  # 同 store_import：不是纯读，照旧无条件跑
    remote = pull_store()
    save_store(remote)
    payload = state_payload(remote)
    payload["auth"] = auth.auth_status(token)
    payload["syncResult"] = {"ok": True, "action": "pull"}
    return payload
