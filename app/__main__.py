"""`python3 -m app` —— **唯一**入口。guard → `uvicorn.run("app.asgi:app")`。

spec §10。P2b-1 第二段（下）把老壳删掉之后，这个文件是进程唯一的起点：
`app/server.py` 和 `app/reloader.py` 都不在了。

--------------------------------------------------------------------------
## 为什么 `guard_store_freshness()` 写在 `main()` 的第一行

陈旧库自检必须早于 `load_store()`、也早于 bind：`load_store` 一跑，陈旧的库就
把磁盘上的镜像刷掉，那 N 天记录就真没了；而端口一 bind，浏览器就能打进来。
`lifespan` 和 uvicorn 建 socket 的先后**不去赌**，用结构绕开——
所有会碰到 store 的东西都在这一行**之后**才 import 或调用，
`app.asgi` 更是以**字符串**交给 uvicorn（reload 模式下它只在子进程里 import）。

## 第二条自检：`guard_oauth_config()`

配了某个第三方登录却没给**它那条** `*_OAUTH_REDIRECT_URI`（Google 或 GitHub）
→ 同样 `exit 1`，一个端口都不开。**逐个 provider 独立判断**：只配了 Google 的
实例不会被问 `GITHUB_OAUTH_REDIRECT_URI`，否则线上那台机器下次重启就起不来。
它只读环境变量、不碰 store，所以排在陈旧库自检之后（那一条必须占着第一行）。
拦在启动这一刻的理由：那是个**不报错**的故障——缺省值一生效，线上就把一条
localhost 发给 Google，Google 照单全收，用户的浏览器被扔到 `localhost:8765`。
配置错误要在部署那一刻暴露，不能等某个真实用户点了登录按钮才暴露。
详见 `app/boot.py:guard_oauth_config()` 与 `app/oauth.py` 的模块注释。

## 不许绕过这个入口去直接调 uvicorn 命令行

`uvicorn app.asgi:app ...` 能起来，但它**跳过了上面这两次自检**——陈旧库会被
静默刷掉，漏配的 `*_OAUTH_REDIRECT_URI` 也不会被拦下（那种情况下只剩各 provider
自己 `redirect_uri()` 那道兜底，用户看到的是一个 400）。
Dockerfile、systemd、文档、脚本一律只能写 `python3 -m app`
（第三段把 `Dockerfile` 的 `CMD` 改成 `["python3", "-m", "app", "--no-reload"]`）。

## 自检从「两次」变成「一次」，这不是漏抄

老代码里 `guard_store_freshness()` 有**两个**调用点：`app/server.py:716` 的
`main()` 和 `app/__main__.py:13`。第二次是给**父**进程用的——老的
`app/reloader.py` 是父子两层，子进程走 `python -m app.server --no-reload`
一定经过 `main()`，父进程不自己查一次的话，子进程每次 exit(1)、父进程 0.8s
重启一轮，把那段运维说明刷屏。

**`app/reloader.py` 删掉之后这个理由消失了**：`reload=True` 交给 uvicorn 自带的
watchfiles，父进程在这里查过一次就直接 exit(1)，根本走不到起子进程那一步。
所以**单进程入口只需要查一次**。见 spec §10。

## `workers=1` 是写死的，不是默认值

`app/models.py` 的 `_STORE_LOCK` 是**进程内** `threading.RLock`：多开一个 worker
就打断丢更新防护（两个进程各拿各的锁，`load → 改 → save` 不再原子）。
`app/oauth.py` 的 `_STATES`（两个 provider 共用的那张一次性 `state` 表）同样是
进程内的：请求随机落到另一个进程 → 回调时 state 查不到 → 登录随机失败。

（**会话不再是这里的理由**：P3-B 把它搬进了 `sessions` 表，跨进程、跨重启都还在。）
多 worker 是把 `_STORE_LOCK` 换掉之后的事，那之前这个 1 不许动。

## handler 一律普通 `def`，不写 `async def`

底下全是阻塞调用（yt-dlp 子进程最长 120s、`urllib` 往返、`sqlite3`）。
普通 `def` 走 anyio 线程池，语义和老的 `ThreadingHTTPServer` 一致；
写成 `async def` 会把事件循环卡死，一次导入让全站转圈。这条约束的落点在
`app/api/*.py` 和 `app/asgi.py`，写在这里是因为入口是所有人第一眼看的地方。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

from app.boot import guard_oauth_config, guard_store_freshness

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent

HOST = os.environ.get("FORGEBOARD_HOST", "127.0.0.1")
PORT = int(os.environ.get("FORGEBOARD_PORT", "8765"))

# 老 reloader 监听的是 `app/` 与 `scripts/` 下的 .py + 前端三件套
# （`app/reloader.py:36`、`:88`）；uvicorn 默认只看 **CWD** 下的 `*.py`。
# 原样列出来，而且用绝对路径——从别的目录起服也要监听对的地方。
RELOAD_DIRS = [str(APP_DIR), str(ROOT / "scripts")]
RELOAD_INCLUDES = ["*.py", "*.js", "*.css", "*.html"]


def reload_enabled(argv: list[str] | None = None) -> bool:
    """热更新开关。语义与 `app/reloader.py:66` **逐字相同**，只是换了实现。

    优先级：`--no-reload` > `--reload` > `FORGEBOARD_RELOAD`（默认 `1`）。
    Docker 里是 `FORGEBOARD_RELOAD=0`。用户的开发习惯不能变，所以这三种写法
    一个都不能少。

    老实现还看一个 `FORGEBOARD_RELOAD_CHILD` 环境变量，用来让**自己派生的**子
    进程不再套一层 reloader。uvicorn 的 watchfiles 自己管子进程，没有这一层，
    那个变量随 `app/reloader.py` 一起消失。
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--no-reload" in argv:
        return False
    if "--reload" in argv:
        return True
    env = os.environ.get("FORGEBOARD_RELOAD", "1").strip().lower()
    return env not in {"0", "false", "no", "off"}


def main() -> None:
    # ↓ 第一件事。这一行之前不许出现任何会碰 store 的 import 或调用（见模块注释）。
    guard_store_freshness()

    # 配置自检：配了哪个第三方登录，就必须显式给出它那条 *_OAUTH_REDIRECT_URI。
    # 排在陈旧库自检**之后**（那一条必须是第一行）、`load_store()` 与 bind
    # **之前**——它只读环境变量，不碰 store，但它拦下来的时候同样要一个端口都不开。
    guard_oauth_config()

    # 自检过了才轮到它们：`app.models` 一 import 就有可能被人顺手调到 load_store。
    from app import auth
    from app.models import load_store, owner_user_id

    # 老 `main()` 在 bind 之前跑过一次（`app/server.py:723`）：迁移在这里发生，
    # 迁移炸了要在**没人连得上**的时候炸，而不是在第一个请求里炸。原样保留。
    # P3-A：schema 迁移（单用户 → 多用户）也在这里发生——`owner_user_id()` 里
    # 那次 `db.connect()` 就是它的触发点，同样在 bind 之前。
    load_store(owner_user_id())

    reload = reload_enabled()
    auth_note = "密码已启用" if auth.password_configured() else "密码未设置（开放模式）"
    print(f"ForgeBoard running at http://{HOST}:{PORT}")
    print(f"  auth: {auth_note}")
    print(f"  reload: {'热更新 ON（uvicorn watchfiles）' if reload else '热更新 OFF'}")

    uvicorn.run(
        # **字符串，不是对象**：reload 模式下 uvicorn 要在子进程里重新 import 它，
        # 传对象会报错；顺带也保证了 `app.asgi` 不会在 guard 之前被 import。
        "app.asgi:app",
        host=HOST,
        port=PORT,
        workers=1,  # 写死，理由见模块注释
        reload=reload,
        reload_dirs=RELOAD_DIRS if reload else None,
        reload_includes=RELOAD_INCLUDES if reload else None,
    )


if __name__ == "__main__":
    main()
