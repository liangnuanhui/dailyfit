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
        print(f"\nForgeBoard 拒绝启动\n\n{e}", file=sys.stderr)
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
            f"库文件多半损坏或被截断（磁盘满、拷了一半、写坏了）。两条路，选一条再重启：\n\n"
            f"A. 用 JSON 镜像重新种子化——把库连同 -wal / -shm 改名，程序会拿\n"
            f"   {models.STORE_PATH} 重建一个新库：\n"
            f"     mv {models.DB_PATH} {models.DB_PATH}.stale\n"
            f"     mv {models.DB_PATH}-wal {models.DB_PATH}-wal.stale   # 文件不存在就跳过\n"
            f"     mv {models.DB_PATH}-shm {models.DB_PATH}-shm.stale   # 文件不存在就跳过\n\n"
            f"B. 从快照恢复——VPS 上 /opt/forgeboard-backups/ 里有部署前的\n"
            f"   forgeboard.db.predeploy-* 与每日的 store.json.daily-*：\n"
            f"     cp /opt/forgeboard-backups/forgeboard.db.predeploy-<时间戳> {models.DB_PATH}\n"
            f"   或者从 JSON 备份重建：\n"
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
