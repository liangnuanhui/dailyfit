# 后续：迁移到 FastAPI + Uvicorn

> 状态：**下一步就是它（P2b-1）**，仍未开工。存储那半边（P2a）与数据层加固（P2b-0）已经落地  
> 记录日期：2026-07-24 · 更新：2026-09-04  
> 触发：测试阶段讨论热更新 / 产品化与多人协作时的架构选择  
> 上下文与验收标准见 `docs/plans/2026-09-03-handoff.md` §6 P2b（P2a 的记录在 §5）

## 决定

本地 P1 继续用 **stdlib `http.server` + 自研 reloader**。  
**后续产品化 / 多人协作**时，HTTP 层迁移到：

| 组件 | 作用 |
| --- | --- |
| **FastAPI** | Web 框架：路由、请求体校验、OpenAPI 文档、中间件 |
| **Uvicorn** | ASGI 应用服务器：监听端口、并发、官方 `--reload` 热更新 |

业务核心（`schedule` / `store.json` / keywords / days_ops / yt-dlp）**尽量原样复用**，主要替换 `app/server.py` 的 HTTP 外壳。

## 为什么以后迁

- 接口变多、多人改同一套 API 时，手写 `if path == ...` 难维护  
- 热更新、进程管理、上云反向代理，Uvicorn 更成熟  
- 自动 API 文档便于前后端对齐  

## 2026-09-03 补充：迁移不只是换 HTTP 框架

这份文档原本只谈 HTTP 层。真正的动因已经变了——目标是**多用户**，
而挡路的是**存储**不是框架：`data/store.json` 每次写都要整份读进来、改、整份写回去，
一把全局锁串行所有请求。再往上加用户，就是把 N 个人的数据塞进同一个文件同一把锁。

所以 P2 是**两件事一起做**：`store.json` → SQLite，`http.server` → FastAPI。
先换存储、后换框架也行，但不能只换框架。

能原样复用的（它们只吃 dict，不认识 HTTP，也不认识存储）：
`app/schedule.py`、`app/keywords.py`、`app/days_ops.py`、`app/providers/`。
要重写的基本只有 `app/server.py` 和 `app/models.py`。

**验收的硬杠：** 用线上 store 的副本导入 SQLite，新代码渲染的日历必须与旧代码**逐行完全一致**。
v2 和 v3 两次迁移都是这么验的（v3 是 88 行全等）。**先写好这个 diff 脚本再动数据层。**

## 2026-09-03 更新：P2a（存储）已落地，只剩 HTTP 层

上面那节说「P2 是两件事一起做」。实际拆成了两步，**第一步已经做完了**：

- **P2a ✅ `store.json` → SQLite。** `data/forgeboard.db` 是事实源（`app/db.py`，六张表），
  `data/store.json` 降级成每次写后刷新的 JSON 镜像兼首启种子。
  验收：真实 store 副本的日历渲染**逐行 123 行全等**，测试 119 → 139 全绿，页面零改动。
  详见 `docs/plans/2026-09-03-p2a-sqlite.md` 与交接文档 §5。
- **P2b ⬜ `http.server` → FastAPI + Uvicorn。** 就是这份文档剩下的内容。

### 2026-09-04 再更新：P2b 又拆成了三段，P2b-0 已完成

- **P2b-0 ✅ 数据层加固。** 迁 HTTP 层之前先补掉 P2a 留下的洞：**陈旧数据库防呆**
  （库里记镜像的 sha256，手动回滚后启动直接拒绝并打处置说明，而不是静默覆盖掉那几天记录）、
  首次健康启动认领指纹、库损坏不再抛 traceback、`load_store` 在镜像缺失时补写一份、
  `db.connect` 不再无条件覆写 `user_version`、CD 预部署快照改 `sqlite3 .backup` 且失败会告警。
  测试 139 → **164 全绿**，页面零改动。详见交接文档 §5「P2b-0」。
- **P2b-1 ⬜ HTTP 层换 FastAPI + Uvicorn。** 就是下面这些内容。
- **P2b-2 ⬜ 整体 dump 拆成按表增量写**，全局写锁才能退役。

`user_version` 那条尤其和 P2b-1 相关：现在它只在新库时写 1，可以放心当 schema 版本标记用了。

**所以迁 FastAPI 时不用再碰存储了。** `app/models.py` 已经是 SQLite，
它对外的接口没变（`load_store()` / `save_store()` / `store_lock()` 仍然收发同一个 store dict），
FastAPI 那边直接调就行。下面「最小清单」里的第 7 条已完成，第 8 条也已结掉：
`app/migrations.py` 保留着，在从库里读出 store 之后跑。

真正剩下的是：路由外壳、鉴权、依赖注入，以及**把整体 dump 拆成按表增量写**——
全局写锁能不能退役取决于后者，换存储本身并没有解掉它。

## 现在不要做

- 不要为了迁移而大改排期逻辑  
- 不要顺手改 UI：P2 做完页面应该看起来一模一样  
- 开发期继续：`python3 -m app`（默认热更新）  

## 迁移时最小清单（备忘）

1. 增加依赖：`fastapi`、`uvicorn[standard]`（或等价）  
2. 用 FastAPI 路由一一对应现有 `/api/*`  
3. 静态页仍可由 FastAPI `StaticFiles` 挂载 `app/static`  
4. 启动改为：`uvicorn app.asgi:app --reload --host 127.0.0.1 --port 8765`；
   **别忘了把 `server.main()` 第一行的 `guard_store_freshness()` 搬到新入口**，仍然早于 `load_store()` 与 bind  
5. 鉴权 / GitHub sync 改为依赖注入或 middleware  
6. 回归：现有 `tests/`（当前 164 个）+ 手动改主课 / 休息 / 交换 / 导出  
7. ~~数据层：设计表，写一次性 `store.json` → SQLite 导入脚本~~ **✅ P2a 已完成**：
   实际落成六张表（`meta` / `settings` / `videos` / `playlists` / `tracks` / `days`，
   `track_items` / `day_extras` 没有拆出来——payload 仍存 JSON，够用且让整体 dump 保持简单），
   导入脚本是 `scripts/import_store_to_sqlite.py`  
8. ~~`app/migrations.py` 的版本链怎么办~~ **✅ P2a 已定**：保留，不搬到 schema 版本上。
   `load_store()` 从库里读出 store 之后跑迁移，跑过了才重新落库并刷镜像  
9. 仍待办（P2b-2）：把整体 dump 拆成按表增量写，全局写锁 `models.store_lock()` 才能退役  

## 参考说法

- FastAPI = 怎么写接口  
- Uvicorn = 怎么把接口挂到网上（Uvicorn 类服务器：Hypercorn / Daphne 等同层）  
