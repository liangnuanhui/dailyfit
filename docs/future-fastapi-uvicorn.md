# 后续：迁移到 FastAPI + Uvicorn

> 状态：**下一步就是它（P2）**，仍未开工  
> 记录日期：2026-07-24 · 更新：2026-09-03  
> 触发：测试阶段讨论热更新 / 产品化与多人协作时的架构选择  
> 上下文与验收标准见 `docs/plans/2026-09-03-handoff.md` §6 P2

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

## 现在不要做

- 不要为了迁移而大改排期逻辑  
- 不要顺手改 UI：P2 做完页面应该看起来一模一样  
- 开发期继续：`python3 -m app`（默认热更新）  

## 迁移时最小清单（备忘）

1. 增加依赖：`fastapi`、`uvicorn[standard]`（或等价）  
2. 用 FastAPI 路由一一对应现有 `/api/*`  
3. 静态页仍可由 FastAPI `StaticFiles` 挂载 `app/static`  
4. 启动改为：`uvicorn app.asgi:app --reload --host 127.0.0.1 --port 8765`  
5. 鉴权 / GitHub sync 改为依赖注入或 middleware  
6. 回归：现有 `tests/`（当前 119 个）+ 手动改主课 / 休息 / 交换 / 导出  
7. 数据层：设计表（`videos` / `playlists` / `tracks` / `track_items` / `days` /
   `day_extras` / `settings`），写一次性 `store.json` → SQLite 导入脚本  
8. `app/migrations.py` 的版本链要么搬到 SQLite 的 schema 版本上，要么保留它做
   「JSON 进 SQLite 之前先升到 v3」的前置步骤——**不要直接删**，线上那份 store
   是真人的训练记录，导入前必须先跑完迁移  

## 参考说法

- FastAPI = 怎么写接口  
- Uvicorn = 怎么把接口挂到网上（Uvicorn 类服务器：Hypercorn / Daphne 等同层）  
