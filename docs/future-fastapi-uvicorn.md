# 后续：迁移到 FastAPI + Uvicorn

> 状态：**待做**（先记方向，不立刻改）  
> 记录日期：2026-07-24  
> 触发：测试阶段讨论热更新 / 产品化与多人协作时的架构选择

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

## 现在不要做

- 不要为了迁移而大改排期逻辑  
- 开发期继续：`python3 -m app`（默认热更新）  

## 迁移时最小清单（备忘）

1. 增加依赖：`fastapi`、`uvicorn[standard]`（或等价）  
2. 用 FastAPI 路由一一对应现有 `/api/*`  
3. 静态页仍可由 FastAPI `StaticFiles` 挂载 `app/static`  
4. 启动改为：`uvicorn app.asgi:app --reload --host 127.0.0.1 --port 8765`  
5. 鉴权 / GitHub sync 改为依赖注入或 middleware  
6. 回归：现有 `tests/` + 手动改主课 / 休息 / 交换 / 导出  

## 参考说法

- FastAPI = 怎么写接口  
- Uvicorn = 怎么把接口挂到网上（Uvicorn 类服务器：Hypercorn / Daphne 等同层）  
