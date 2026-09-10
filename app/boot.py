"""启动自检。从 `app/server.py` 原样搬来，逻辑一个字没改。

第一段建这个文件时 `server.py` 里那份还在，两份并存；第二段（下）删掉老壳之后，
**这里是唯一的一份**，唯一的调用点是 `app/__main__.py:main()`（每个进程一次）。

--------------------------------------------------------------------------
下面这两行 import 是**约束，不是风格**，改写法会静默拆掉 27 条测试的一半：

    from app import models          # 路径全局：必须在**调用时**才取
    from app.models import (...)    # 这几个名字：必须是**本模块的模块级属性**

`tests/test_db_guard.py` 用 `server.check_mirror_freshness = _locked` /
`server.adopt_mirror_fingerprint = _boom` 这种模块属性赋值来打桩
（`tests/test_db_guard.py:453` 起的两处）。第二段（下）已经把那些测试指到
`boot.*`，它们打的就是**这个模块**的属性——所以这两个名字必须在这里被
`from ... import` 绑成模块级名字，函数体里也必须直接用裸名字调用。

**反例，不许这么写**：`from app import models` 之后写 `models.check_mirror_freshness()`。
那样 patch `boot.check_mirror_freshness` 就没人读了，**补丁静默失效、测试照样绿**，
守的东西却没了——自动化验收看不出来，只能靠 review。

反过来 `models.DB_PATH` / `models.STORE_PATH` **必须**带 `models.` 前缀：
那两个要的正是「调用时才取」，测试靠改 `models.DB_PATH` 把整套 IO 挪进临时目录，
这是这些测试不碰真实 `data/` 的唯一手段。

两种写法各有各的用途。照抄，别统一。见 spec §13.2。
"""

from __future__ import annotations

import sqlite3
import sys

from app import models  # 路径全局要在调用时取，测试会 monkeypatch 它们
from app.models import (
    StaleDatabaseError,
    adopt_mirror_fingerprint,
    check_mirror_freshness,
    mirror_guard_unarmed,
)


def guard_store_freshness() -> None:
    """启动自检：库里记的镜像指纹对不上磁盘上的 store.json 就拒绝启动。

    检查**每个进程一次**，不是每个请求；而且必须在 ``load_store()`` 与绑定端口
    之前——一旦 ``load_store`` 跑起来，陈旧的库就会把镜像刷掉，那 N 天记录就真
    没了。打到 stderr + ``sys.exit(1)``：这是给人看的运维信息，不是崩溃，所以
    不留 traceback。库损坏（截断、不是个数据库）走同一条路：``db.connect`` 抛
    的 ``sqlite3.DatabaseError`` 也在这里接住，否则运维拿到的正是我们想避免的
    那坨 traceback。

    检查通过之后顺手认领指纹：现役库是 P2a 建的、还没有指纹，不认领的话防呆对
    它永远不会响。

    只有两件事配拦住启动：**确证陈旧**，和**库确实坏了**。其余一律放行——
    ``OperationalError``（database is locked / busy / unable to open）是活性问题，
    不是陈旧问题：库好端端的，只是这一刻有别人拿着写锁。把它当损坏处理会给出
    「把库改名、从 JSON 重建」的指示，照做就丢掉持锁那位自上次刷镜像以来提交的
    一切。放行也不危险：服务器接下来自己要用同一个库，真有问题它会以自己的方式报。
    """
    try:
        check_mirror_freshness()
    except StaleDatabaseError as e:
        print(
            f"\nForgeBoard 拒绝启动\n\n{e}\n"
            f"──────────────────────────────────────────────────────────────\n"
            f"⚠️ 刚从 .db 备份恢复过的话，上面**选 B，不是 A**。\n"
            f"   B 就是这个情形的正解：库是对的，把镜像挪开，下一次写库自己会重刷\n"
            f"   出一份新的。A 是反的——它把你刚恢复的库改名换走，拿\n"
            f"   {models.STORE_PATH} 重建一个新库，而这份 JSON **只镜 owner 一个人**\n"
            f"   （P3-A 的 `_is_owner`）：第二个用户连同他的全部记录一起消失，新库还\n"
            f"   会生成一个新的 owner id，连 owner 自己的会话都对不上。A 只适用于\n"
            f"   「确实有人手动回滚过代码，而且这台机器上只有 owner 一个人」。\n\n"
            f"   下次别手动 cp 备份：旁边那个属于旧库的 -wal 会被重放到恢复出来的库\n"
            f"   上，把恢复静默撤销，而 PRAGMA integrity_check 照样说 ok。用恢复脚本——\n"
            f"   它会清掉 -wal / -shm、挪开 store.json、并把每个用户各有多少行打出来：\n"
            f"     cd /opt/forgeboard && docker compose down\n"
            f"     scripts/restore_backup.sh forgeboard.db.daily-<时间戳>\n"
            f"     docker compose up -d\n",
            file=sys.stderr,
        )
        sys.exit(1)
    except sqlite3.OperationalError as e:
        # 必须排在 DatabaseError 前面：OperationalError 是它的子类。
        print(f"[guard] 数据库这一刻打不开（{type(e).__name__}: {e}），"
              f"陈旧数据库自检本次跳过——这不是损坏，照常启动", file=sys.stderr)
        return
    except sqlite3.DatabaseError as e:
        print(
            f"\nForgeBoard 拒绝启动\n\n"
            f"数据库打不开：{models.DB_PATH}\n"
            f"  {type(e).__name__}: {e}\n\n"
            f"库文件多半损坏或被截断（磁盘满、拷了一半、写坏了）。两条路，A 是默认的那条：\n\n"
            f"A. 从 .db 备份恢复——VPS 上 /opt/forgeboard-backups/ 里有每日的\n"
            f"   forgeboard.db.daily-* 与部署前的 forgeboard.db.predeploy-*：\n"
            f"     cd /opt/forgeboard && docker compose down\n"
            f"     scripts/restore_backup.sh forgeboard.db.daily-<时间戳>\n"
            f"     docker compose up -d\n"
            f"   **别自己 cp 备份到 {models.DB_PATH} 上**：旁边那个 -wal 属于旧库，\n"
            f"   它会被重放到恢复出来的库上，把恢复静默撤销，而 integrity_check 照样\n"
            f"   说 ok。恢复脚本会清掉 -wal / -shm、挪开 store.json（否则镜像指纹自检\n"
            f"   会拦住下一次启动），并把每个用户各有多少行打出来给你核对。\n\n"
            f"B. **一份能用的 .db 备份都没有**，才轮到拿 JSON 镜像重建。\n"
            f"   ⚠️ {models.STORE_PATH} 只镜 owner 一个人（P3-A 的 `_is_owner`）：这样\n"
            f"   重建出来的新库里，**第二个用户和他的全部记录都不在**，而且会生成一个\n"
            f"   新的 owner id。认了这个代价再做——把库连同 -wal / -shm 改名，程序会拿\n"
            f"   那份 JSON 重建一个新库：\n"
            f"     mv {models.DB_PATH} {models.DB_PATH}.stale\n"
            f"     mv {models.DB_PATH}-wal {models.DB_PATH}-wal.stale   # 文件不存在就跳过\n"
            f"     mv {models.DB_PATH}-shm {models.DB_PATH}-shm.stale   # 文件不存在就跳过\n"
            f"   或者指定某一份 JSON 备份：\n"
            f"     python3 scripts/import_store_to_sqlite.py <备份.json> --db {models.DB_PATH} --force\n\n"
            f"改名不是删除：坏库先留着，实在不行还能拿去做取证。\n",
            file=sys.stderr,
        )
        sys.exit(1)

    # 认领是锦上添花：它失败的代价是「防呆晚一轮武装」，绝不该升级成「服务起不来」。
    # 所以这里捕获**所有**异常——认领是个写操作，撞上写锁是常态（这台机器上就同时
    # 跑着两个开发服）。
    try:
        if adopt_mirror_fingerprint():
            print("[guard] 已认领当前 store.json 的指纹，陈旧数据库防呆开始生效")
        elif mirror_guard_unarmed():
            print("[guard] 警告：库里没有镜像指纹，且磁盘上的 store.json 与库内容"
                  "**此刻就不一致**。\n"
                  "        陈旧数据库防呆未武装，这次启动不做保护；下一次保存会以"
                  "库为准覆盖镜像。\n"
                  f"        请人工确认哪边是对的：{models.DB_PATH} 还是 "
                  f"{models.STORE_PATH}。", file=sys.stderr)
    except Exception as e:
        print(f"[guard] 指纹认领失败，陈旧数据库防呆暂未武装："
              f"{type(e).__name__}: {e}", file=sys.stderr)


def guard_oauth_config() -> None:
    """启动自检：配了哪个第三方登录，就必须显式给出**它那条** `*_OAUTH_REDIRECT_URI`。

    这条守的是一个**不会报错的**故障。`app/oauth.py` 里曾经有一个
    `DEFAULT_REDIRECT_URI = "http://localhost:8765/..."`：本地对，线上错，而且
    错得毫无声响——线上 `.env` 漏了这个变量，我们就把一条 localhost 发给 provider；
    用户在控制台里两条 URI 都登记过，provider 于是照单全收，然后把他的浏览器重定向
    到 `localhost:8765`。手机上打不开，电脑上撞进本地开发服。没有 4xx、没有异常、
    日志干净，只有用户说「点了登录没反应」。

    所以拦在**启动**这一刻：配置错误应该在部署时暴露，而不是等某个真实用户点了
    登录按钮才暴露。和陈旧库自检同一个体例——打中文处置说明到 stderr、
    `sys.exit(1)`，不留 traceback（这是给人看的运维信息，不是崩溃）。

    **逐个 provider 独立判断**（P3-C）：只配了 Google 的实例一个字都不会被问
    `GITHUB_OAUTH_REDIRECT_URI`，反之亦然。写成「任何一个配了就两个都得给」，
    今天线上那台只配 Google 的机器下次重启就起不来了。

    **一个第三方登录都没配的实例一个字都不检查**，直接返回：这不是「配置错误」，
    是这条登录路径不存在，和 `YOUTUBE_API_KEY` 没配就走 yt-dlp 是同一个套路。
    """
    # 局部 import：`app.oauth` 会把 `app.db` 拖进来，而这个模块是在
    # `guard_store_freshness()` 之前就被 import 的。这一层与 store 无关的检查
    # 不值得改变谁在什么时候被 import。
    from app import oauth, oauth_github

    _guard_one_provider(
        label="Google",
        configured=oauth.google_configured(),
        redirect_given=oauth.redirect_uri_configured(),
        client_id_env=oauth.CLIENT_ID_ENV,
        client_secret_env=oauth.CLIENT_SECRET_ENV,
        redirect_env=oauth.REDIRECT_URI_ENV,
        callback_path="/api/auth/callback/google",
        console_hint=(
            "⚠️ 它必须和 Google Cloud Console →「API 和服务」→「凭据」→ 你那个 OAuth 客户端\n"
            "   →「已获授权的重定向 URI」里登记的那条**逐字符相同**：协议、域名大小写、\n"
            "   端口、结尾斜杠，差一个字符 Google 就拒绝（redirect_uri_mismatch）。\n"
        ),
    )
    _guard_one_provider(
        label="GitHub",
        configured=oauth_github.github_configured(),
        redirect_given=oauth_github.redirect_uri_configured(),
        client_id_env=oauth_github.CLIENT_ID_ENV,
        client_secret_env=oauth_github.CLIENT_SECRET_ENV,
        redirect_env=oauth_github.REDIRECT_URI_ENV,
        callback_path="/api/auth/callback/github",
        console_hint=(
            "⚠️ 它必须和 GitHub → Settings → Developer settings → OAuth Apps → 你那个 App\n"
            "   →「Authorization callback URL」里登记的那条对得上：协议、域名、端口、路径，\n"
            "   对不上 GitHub 就拒绝（redirect_uri_mismatch）。\n"
        ),
    )


def _guard_one_provider(*, label: str, configured: bool, redirect_given: bool,
                        client_id_env: str, client_secret_env: str,
                        redirect_env: str, callback_path: str,
                        console_hint: str) -> None:
    """一个 provider 的那道检查。配了却没给回调地址 → 打处置说明并 `exit 1`。

    参数全是**关键字**：七个位置参数排成一行，谁跟谁调换了没人看得出来，而调换
    `client_id_env` 和 `redirect_env` 的后果是运维照着一段错的说明去改配置。
    """
    if not configured or redirect_given:
        return

    print(
        f"\nForgeBoard 拒绝启动\n\n"
        f"配了 {label} 登录（{client_id_env} 和 {client_secret_env} 都在），\n"
        f"却没有 {redirect_env}。\n\n"
        f"这个变量**没有缺省值，也不该有**。缺省成 http://localhost:8765/... 在本地是对的，\n"
        f"在线上却是一个不报错的故障：{label} 会照单全收（那条 localhost 多半也登记在\n"
        f"控制台里），然后把用户的浏览器重定向到 localhost:8765——手机上打不开，\n"
        f"电脑上撞进本地开发服。没有 4xx、没有异常、日志干净，只有用户说\n"
        f"「点了登录没反应」。所以这里宁可拦住启动。\n\n"
        f"改法——在 .env（VPS 上是 /opt/forgeboard/.env）里加一行，然后重启：\n\n"
        f"    {redirect_env}=https://<你的域名>{callback_path}\n\n"
        f"      cd /opt/forgeboard\n"
        f"      echo '{redirect_env}=https://<你的域名>{callback_path}' >> .env\n"
        f"      docker compose up -d --force-recreate\n\n"
        f"值的形状是死的：`https://` + 你的域名 + 逐字符的 `{callback_path}`，\n"
        f"结尾**没有**斜杠。本地开发写\n"
        f"    {redirect_env}=http://localhost:8765{callback_path}\n\n"
        f"{console_hint}\n"
        f"不想要 {label} 登录，就把 {client_id_env} 和 {client_secret_env}\n"
        f"一起删掉——没配 {label} 的实例根本不检查这个变量。\n",
        file=sys.stderr,
    )
    sys.exit(1)
