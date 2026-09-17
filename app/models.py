"""Store load/save for ForgeBoard —— SQLite 是事实源，JSON 是镜像。

``data/forgeboard.db`` 保存全部状态；``data/store.json`` 每次写后同步刷新，
只作为回滚保险与备份格式（首次启动时它还是种子：空库会把它导入进来）。

===========================================================================
# P3-A：store 按用户作用域

``load_store(user_id)`` / ``save_store(store, user_id)`` 的 ``user_id`` 是
**必需参数，不是可选参数**。可选参数意味着漏传时**静默读到 / 写进别人的训练
记录**，不报错、不留痕迹——这是整个多用户改造里最危险的失败模式。
``tests/test_multiuser.py`` 有一条测试专门钉住它。

``data/store.json`` 这份遗留镜像只镜 **owner** 的 store（见 ``_is_owner``）：
它同时是空库种子、回滚保险和备份源，多用户之后只能属于一个人。这一期库里只有
owner，所以磁盘行为与今天逐字节相同。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app import db
from app.migrations import STORE_VERSION, run_migrations
from app.settle import settle_past

ROOT = Path(__file__).resolve().parent.parent

# 数据目录默认是仓库里的 ``data/``——**相对代码位置解析，和 cwd 无关**。
# 后果是：只要从仓库里起一个真实服务，就必然读写**真实的** data/。这条坑绊倒过
# 好几个验证脚本和 subagent，每次都是在明确知道「要用副本」的前提下——靠纪律解决
# 不了，所以给它一个机制上的出口。
#
# ``FORGEBOARD_DATA_DIR`` 的用途是**测试与本地验证**（起一个真实进程但让它的 IO
# 落在临时目录里），**不是部署配置**：Dockerfile / docker-compose.yml 都不设它，
# 默认值就是对的。
#
# 下面三个名字必须**保持模块级属性**。大量测试靠 monkeypatch ``models.DB_PATH`` /
# ``models.STORE_PATH`` 把整套 IO 挪进临时目录（``tests/boot.py``、
# ``tests/test_extras.py`` 等）。改成函数调用形式会让那些补丁**静默失效**——
# 测试照样绿，隔离却没了。见 app/boot.py 头部注释。
DATA_DIR = Path(os.environ.get("FORGEBOARD_DATA_DIR") or (ROOT / "data"))
STORE_PATH = DATA_DIR / "store.json"   # 遗留 JSON：空库启动时的导入源 + 每次写后的镜像
DB_PATH = DATA_DIR / "forgeboard.db"   # 事实源

# Every write is a read-modify-write over the whole store, and the server is
# threaded. save_store itself is atomic (one SQLite transaction), but two
# requests that load the same store and save it back would silently drop the
# first one's edit. Handlers that touch the store hold this for the whole cycle.
_STORE_LOCK = threading.RLock()


def store_lock() -> threading.RLock:
    """Guard a load_store -> mutate -> save_store cycle. Re-entrant."""
    return _STORE_LOCK


# 作用域指向一个库里不存在的用户。路由层把它变成 **404**（不是 403）——403 等于
# 承认「这东西存在，只是不归你」，本身就是一次泄露。见 `app/asgi.py`。
UnknownUserError = db.UnknownUserError


def owner_user_id(path: Path | None = None) -> str:
    """这个库的首个账号（owner）的 id，没有就建一个。幂等。

    这一期唯一的登录方式仍是环境变量口令 `FORGEBOARD_PASSWORD`，登录成功 =
    认成 owner；没配口令（本地开发常态）也认成 owner。所以「谁是 owner」是个
    **库级**事实，存在 `meta.owner_user_id` 里。

    `path` 默认取模块级 `DB_PATH` —— **调用时才取**，测试靠 monkeypatch 它把
    整套 IO 挪进临时目录。
    """
    conn = db.connect(Path(path or DB_PATH))
    try:
        return db.ensure_owner(conn)
    finally:
        conn.close()


def create_user(display_name: str | None = None,
                path: Path | None = None) -> str:
    """新建一个用户，返回它的 id。**不给它任何 store**——第一次
    `load_store(uid)` 才会种子化出一个空 store（绝不会导入 owner 的遗留 JSON，
    见 `_initial_store` 的调用点）。

    这一期没有任何登录方式会走到它；它存在是为了让「多用户」这件事**可被测试**，
    也给 P3-B/P3-C 的注册流程留好唯一的建号入口。
    """
    conn = db.connect(Path(path or DB_PATH))
    try:
        uid = db.new_user_id()
        with conn:
            db.create_user(conn, uid, display_name)
        return uid
    finally:
        conn.close()


DEFAULT_STORE: dict[str, Any] = {
    "version": STORE_VERSION,
    # ``startDate`` 这里**故意留空**：新 store 的开练日是它被建出来的那天，
    # 只有 ``empty_store()`` 知道那是哪天。别给它填一个具体日期——模块级常量在
    # import 时求值一次，填什么都只会是「某个人某一天」。
    "settings": {
        "startDate": "",
        "trackOrder": [],
    },
    "library": {"videos": {}, "playlists": {}},
    # 一条轨道都没有。**这里曾经预置 `FORGE` 和 `Level Up → HIIT Hard`**——
    # 原主人的两个 YouTube 播放列表名，写死在代码里，于是每个新注册的用户拿到的
    # 不是「空」，是**别人的空**。轨道现在由导入建（`app/api/library.py` 的
    # `ensure_track`），名字来自用户自己导入的那个片单。
    "tracks": {},
    "days": {},
}


def empty_store() -> dict[str, Any]:
    """一个全新的、**属于本人**的 store：没有轨道，开练日是今天。

    ``startDate`` 在这里取当天而不是写进 ``DEFAULT_STORE``：模块级常量只在
    import 时求值一次，进程跑过夜就会给第二天注册的人发前一天的日期，更别说
    写死一个 2026-07-24 那样的「原主人开练那天」。
    """
    store = deepcopy(DEFAULT_STORE)
    store["settings"]["startDate"] = date.today().isoformat()
    return store


def merge_defaults(data: dict[str, Any]) -> dict[str, Any]:
    """Soft-merge a raw store dict over the defaults.

    Lifted verbatim out of the old JSON ``load_store``: a hand-edited or
    partial store must not lose the keys it never mentioned, and an absent
    ``version`` means «v1, before versions existed» — not «current».
    """
    base = empty_store()
    base.update({k: data.get(k, base[k]) for k in base})
    if "settings" in data:
        base["settings"] = {**empty_store()["settings"], **data["settings"]}
    if "library" in data:
        base["library"] = {
            "videos": data["library"].get("videos", {}),
            "playlists": data["library"].get("playlists", {}),
        }
    if "tracks" in data:
        base["tracks"] = data["tracks"]
    if "days" in data:
        base["days"] = data["days"]
    base["version"] = data.get("version", 1)
    return base


def _mirror_path(db_path: Path | None) -> Path:
    """镜像永远躺在库旁边：``None`` 用全局 ``STORE_PATH``，否则用库所在目录。

    别小看这个函数。``load_store`` / ``save_store`` 都能收一个 ``db_path``，
    ``scripts/diff_render.py`` 正是这么用的（把线上 store 的副本导进一个 scratch
    库，再拿两条路径渲染日历比对）。镜像路径如果永远取全局，指着副本库跑的脚本
    就会去写**真实的** ``data/store.json``——`4a88f22` 那个 commit 关掉的正是这条
    缝，补刷镜像的分支差点把它开回来。跟着库走，最坏也只会写到副本旁边。
    """
    if db_path is None:
        return STORE_PATH
    return Path(db_path).parent / STORE_PATH.name


def _initial_store(store_path: Path) -> dict[str, Any]:
    """种子：有遗留 JSON 就导入它，否则一个空 store。只在空库时调用。"""
    if store_path.exists():
        with store_path.open("r", encoding="utf-8") as f:
            return merge_defaults(json.load(f))
    return empty_store()


def _mirror_bytes(store: dict[str, Any]) -> bytes:
    """镜像文件的**字节**——指纹算的就是这一串，不能是别的。

    与 ``_write_mirror`` 拆开，是因为 ``hashlib.sha256`` 必须喂给它磁盘上真正
    落下去的那些字节：先 dumps 再 hash 再写，中间任何一步换了编码或缩进，库里
    记的指纹就永远对不上磁盘。结尾那个 "\\n" 也是字节的一部分。
    """
    return (json.dumps(store, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_mirror(data: bytes, path: Path) -> None:
    """把镜像字节原子地写到 ``path`` —— 回滚保险，不是事实源。

    DB 才是唯一事实源，但每次写库后镜像都跟着刷新，所以这份 JSON 永远是新鲜
    的：真出事了，把代码回滚到 JSON 版本就能直接接管；备份 cron
    （scripts/backup_store.sh）和 CD 的 predeploy 快照也因此一行都不用改。

    路径**必须由调用方显式给**（见 ``_mirror_path``）：写死全局 ``STORE_PATH``
    的话，任何指着副本库跑的调用都会拐去改真实数据。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _disk_mirror_sha(path: Path) -> str | None:
    """磁盘上那份镜像**此刻**的 sha256；读不到就是 None。

    这就是 ``mirror_sha_prev`` 记的东西（见 ``save_store``）。

    读不到一律当「没有」：不只是文件不存在，权限、目录被换成别的东西之类的
    ``OSError`` 也算。指纹是**加固手段**，让它把一次正常的保存整个炸掉是本末倒置。

    **但「读不到」和「不存在」不是一回事，调用方必须自己分清。** 在
    ``save_store`` 里两者确实等价（后果只是 prev 记成 None，下次自检少一条豁免
    路径）；在 ``load_store`` 的补刷分支里就完全不同——把「读不到」当成「不见
    了」会去重写那个文件，把只存在于镜像里的记录静默抹掉。所以那边额外查了一次
    ``sp.exists()``，``check_mirror_freshness`` 则在读不到时直接放弃判断。
    """
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


class StaleDatabaseError(RuntimeError):
    """库里记的镜像指纹与磁盘上的 ``store.json`` 对不上：有人绕过新代码写过镜像。"""


def check_mirror_freshness(db_path: Path | None = None,
                           store_path: Path | None = None) -> None:
    """库里记的镜像指纹与磁盘上的 store.json 对不上就抛 StaleDatabaseError。

    防的是**手动回滚**：有人在 VPS 上直接检出 P2a 之前的旧代码树（或跑一个旧
    镜像），旧代码只认 ``store.json``，往它写了 N 天训练记录，数据库原封不动。
    前滚回新代码后，「DB 是唯一事实源」的规矩会直接加载那个陈旧的库、再把它刷
    回镜像——那 N 天被静默丢弃。指纹能识破它，正因为旧代码碰不到数据库。

    四种放行情形一个都不能少，否则会误伤：没有 JSON、空库、老库（还没有指纹）、
    以及**磁盘 sha == mirror_sha_prev**（落库成功了，但镜像没能跟着落盘：进程
    挂了、或者 ``_write_mirror`` 抛异常后又重试了一次。磁盘还停在落库前那一份，
    库比镜像新，是安全方向）。少了最后一条，一次崩溃或一次磁盘满就会让服务起不来。

    本函数**只读、不写**：判断而已，认领指纹是 ``adopt_mirror_fingerprint``
    的事，两件事分开才好推理。
    """
    p = Path(db_path or DB_PATH)
    sp = Path(store_path) if store_path else _mirror_path(db_path)

    if not sp.exists():
        return                      # 1. 无据可查：库会重新刷出镜像
    if not p.exists():
        return                      # 1b. 库还不存在：别用 db.connect() 把它建出来

    conn = db.connect(p)
    try:
        # 镜像是**遗留的单用户产物**，镜的是 owner 的 store（见 `_is_owner`），
        # 所以自检也只看 owner 的作用域。
        if db.load_dump(conn, db.ensure_owner(conn)) is None:
            return                  # 2. 空库：首启，会从 JSON 种子化
        sha_db, sha_prev = db.read_mirror_sha(conn)
    finally:
        conn.close()

    if sha_db is None:
        return                      # 3. 老库没有指纹：下次写入时补上

    disk_sha = _disk_mirror_sha(sp)
    if disk_sha is None:
        return                      # 3b. 镜像存在却读不出来（权限、坏扇区）：
                                    # 判不了就别判。裸 read_bytes() 会让
                                    # PermissionError 一路冒到启动流程，变成
                                    # 一个 traceback——正是自检要消除的东西。
    if disk_sha == sha_db:
        return                      # 4. 正常
    if sha_prev is not None and disk_sha == sha_prev:
        return                      # 5. 落库成功但镜像没落盘：库更新，安全

    mtime = datetime.fromtimestamp(sp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    raise StaleDatabaseError(
        f"检测到陈旧数据库：{p} 记录的镜像指纹与 {sp} 对不上。\n"
        f"\n"
        f"  库里 mirror_sha      : {sha_db[:12]}   （库最后写出的镜像长这样）\n"
        f"  库里 mirror_sha_prev : {(sha_prev or '无')[:12]}   （最后一次落库时，磁盘上是这样）\n"
        f"  磁盘 store.json sha  : {disk_sha[:12]}   （现在磁盘上是这样）\n"
        f"  store.json 修改时间  : {mtime}\n"
        f"\n"
        f"最可能的原因有两种：\n"
        f"  ① 有人用 P2a 之前的旧代码写过 {sp.name}（手动回滚、或跑了旧镜像），\n"
        f"     那段时间的改动只进了 JSON、没进数据库；\n"
        f"  ② 刚从 .db 备份恢复了 {p.name}——恢复出来的库停在备份生成那一刻，\n"
        f"     磁盘上的 {sp.name} 却还是恢复之前、一直在被写的那一份。\n"
        f"两种情形都是一方陈旧、一方新，直接启动会用陈旧的一方覆盖掉新的一方，\n"
        f"所以进程拒绝启动。二选一处理完再重启：\n"
        f"\n"
        f"A. 只对应情形①——确实有人用旧代码手动回滚过——才选这条：\n"
        f"   把数据库连同 -wal / -shm 一起改名，程序会拿 JSON 重新种子化：\n"
        f"     mv {p} {p}.stale\n"
        f"     mv {p}-wal {p}-wal.stale   # 文件不存在就跳过\n"
        f"     mv {p}-shm {p}-shm.stale   # 文件不存在就跳过\n"
        f"   改名不是删除：万一 JSON 也有问题，{p.name}.stale 那份还能用\n"
        f"     python3 scripts/import_store_to_sqlite.py <备份.json> --db {p} --force\n"
        f"   捞回来（或者把 .stale 改回原名）。\n"
        f"   ⚠️ 代价：{sp.name} 只镜 owner 一个人，拿它重建会让第二个用户连同\n"
        f"   他的全部记录一起消失，新库还会生成一个新的 owner id，连 owner 自己\n"
        f"   都会撞上 UnknownUserError。\n"
        f"\n"
        f"B. 情形②（刚从 .db 备份恢复）就是这一条——库是对的，只是镜像还没追上：\n"
        f"   把镜像改名或删掉，程序启动时会用库重新刷出一份：\n"
        f"     mv {sp} {sp}.bak\n"
    )


def adopt_mirror_fingerprint(db_path: Path | None = None,
                             store_path: Path | None = None) -> bool:
    """库里没有指纹、且磁盘镜像与库内容逐字节相等时，认领这个 sha。返回是否认领了。

    P2a 建的现役库没有指纹，走的是 ``check_mirror_freshness`` 的「豁免 3」——
    意味着防呆对它**永远不会响**：第一次写入时 ``load_store`` 已经读出了陈旧库
    的内容，紧接着 ``save_store`` 就把镜像覆盖了，丢数据的正是那一次写入。所以
    要在健康启动时主动补上指纹。

    门槛是**严格字节相等**：``_mirror_bytes(库里的 store) == 磁盘上的字节``。
    只有这样才能证明「库与镜像此刻讲的是同一件事」。绝不能退而求其次去记磁盘
    文件的 sha、或无条件记库内容的 sha——那等于给一个可能已经陈旧的库永久盖章，
    比现在更糟：运维会以为自己受保护了。

    不相等就**什么都不做、正常启动**（失败放行）。第一次部署后因为一个空白字符
    的差异就拒绝启动，是不可接受的。

    诚实的局限：认领保护的是**下一次**回滚。要是部署之前就已经发生过回滚，这次
    认领会因为字节不等而放弃、静默放行——和没有防呆时一样。

    读—判断—写整段跑在 ``BEGIN IMMEDIATE`` 里，一次就拿到写锁。``with conn:``
    不够：Python 的 sqlite3 默认 DEFERRED，它压根不 BEGIN，而 ``load_dump`` 读完
    会自己 COMMIT 掉只读事务，中间那道缝里别的进程（这台机器上就同时跑着两个开发
    服）完全可能落一次 ``save_store``——认领就会把人家刚写好的正确指纹改写成陈旧
    的、还顺手删掉 ``mirror_sha_prev``，下次启动误报「有人手动回滚过」。
    """
    p = Path(db_path or DB_PATH)
    sp = Path(store_path) if store_path else _mirror_path(db_path)
    if not p.exists() or not sp.exists():
        return False

    conn = db.connect(p)
    try:
        # 拿不到锁就别等了：认领是可有可无的，为它把启动卡满 db.connect 那 10 秒
        # 超时（比如另一个进程正在写）是本末倒置——放弃就是了，下次启动再来。
        conn.execute("PRAGMA busy_timeout=2000")
        owner = db.ensure_owner(conn)       # 镜像镜的是 owner 的 store
        conn.execute("BEGIN IMMEDIATE")     # 写锁先拿到手，再读再判断再写
        try:
            store = db.load_dump(conn, owner)   # 外层已开事务，它不会自己 COMMIT
            if store is None:
                return False                    # 空库：首启会自己写指纹
            if db.read_mirror_sha(conn)[0] is not None:
                return False                    # 已经有了，防呆已武装
            data = _mirror_bytes(store)
            if data != sp.read_bytes():
                return False                    # 对不上：不盖章，放行
            db.write_mirror_sha(conn, hashlib.sha256(data).hexdigest(), None)
            conn.commit()
            return True
        finally:
            if conn.in_transaction:         # 任何一条 return False / 异常都走这里
                conn.rollback()
    finally:
        conn.close()


def mirror_guard_unarmed(db_path: Path | None = None,
                         store_path: Path | None = None) -> bool:
    """库非空、镜像也在，但库里没有指纹——防呆响不了。给启动日志报个信。"""
    p = Path(db_path or DB_PATH)
    sp = Path(store_path) if store_path else _mirror_path(db_path)
    if not p.exists() or not sp.exists():
        return False
    conn = db.connect(p)
    try:
        return (db.load_dump(conn, db.ensure_owner(conn)) is not None
                and db.read_mirror_sha(conn)[0] is None)
    finally:
        conn.close()


def _is_owner(conn, user_id: str) -> bool:
    """这个作用域是不是库的首个账号？

    ``data/store.json`` 是**遗留的单用户产物**：它既是空库的种子，也是每次写后
    刷新的回滚镜像，还是 ``backup_store.sh`` 备份的东西。多用户之后它只能镜一个
    人的 store，所以规矩定死为「镜 owner 的」：

    * **种子**只对 owner 生效——新用户绝不能把 owner 的训练记录当成自己的初始库
      （P3-1 把这份 JSON 从仓库里删掉，防的就是同一件事）；
    * **刷镜像 / 写指纹**也只对 owner 生效——否则第二个用户随手一次保存就会把
      owner 的镜像覆盖成自己的，而备份脚本会照单全收。

    这一期库里只有一个用户，所以线上行为与今天逐字节相同。镜像本身的退役留给
    后面两期。
    """
    return user_id == db.owner_id(conn)


def load_store(user_id: str, path: Path | None = None) -> dict[str, Any]:
    """从 SQLite 读出**某个用户的** store（``path`` 是 **DB 路径**）。

    ``user_id`` 是**必需的第一个位置参数，不是可选参数**。这不是风格问题：给它
    一个默认值，任何一处漏传都会静默地读到别人的训练记录，而且不报错、不留痕迹
    ——这是整个多用户改造里最危险的失败模式。宁可 ``TypeError``。
    ``tests/test_multiuser.py`` 有一条测试专门钉住这个约定。

    这个用户还没有数据 = 第一次跑：种子化并落库。owner 的种子是遗留 JSON
    （没有就是空 store），**其他用户一律空 store**（见 ``_is_owner``）。迁移在
    load_dump 之后跑；跑过了（或刚种子化）就重新落库并刷新 JSON 镜像。

    镜像字节在事务里算好（指纹是库的状态，跟着事务一起提交），文件在
    ``conn.close()`` **之后**才落盘（那是文件状态，不该占着库锁做 IO）。镜像
    **存在**时的纯读一个字节都不写：``data/store.json`` 的 mtime 不许被碰。

    镜像**不存在**时补写一份（第三个条件）。这是防呆报错里 B 方向的兑现——
    「把 store.json 改名，程序会用库重新刷出一份」必须真的发生：少了它，
    backup_store.sh 没东西可备，等于把一个可恢复的状态变成坏掉的部署。
    文件都不在，也就没有 mtime 要保。
    **镜像跟着 ``path`` 走**（见 ``_mirror_path``）：
    补刷这条分支让 load_store 也成了写镜像的途径，路径要是取全局，指着副本库跑的
    ``scripts/diff_render.py`` 就会拐去写真实的 ``data/store.json``。
    """
    p = Path(path or DB_PATH)
    sp = _mirror_path(path)
    on_disk = _disk_mirror_sha(sp)      # 落库这一刻磁盘上的镜像（不在就是 None）
    conn = db.connect(p)
    try:
        owner = _is_owner(conn, user_id)
        mirror_data: bytes | None = None
        with conn:
            store = db.load_dump(conn, user_id)      # 未知 user → UnknownUserError
            fresh = store is None
            if fresh:
                store = _initial_store(sp) if owner else empty_store()
                db.dump_store(conn, store, user_id)
            else:
                store = merge_defaults(store)
            migrated = run_migrations(store) is not None
            if migrated or fresh:
                db.dump_store(conn, store, user_id)
                if owner:
                    mirror_data = _mirror_bytes(store)
                    db.write_mirror_sha(
                        conn, hashlib.sha256(mirror_data).hexdigest(), on_disk)
            elif owner and on_disk is None and not sp.exists():
                # 只是镜像文件不见了：补文件、补指纹，但**不重写库**——
                # merge_defaults 是读时软合并，那些默认值不许回写进库。
                #
                # `not sp.exists()` 这半句是必须的。`on_disk is None` 有两种成因：
                # 文件不存在，或者存在但**读不了**（权限、坏扇区）。只认前半句的话，
                # 一份读不出来的镜像会被当成「不见了」，而 _write_mirror 只要目录可写
                # 就能 os.replace 掉它——里面那些只存在于镜像里的记录就这么没了，
                # 而且一声不吭。对一个专门防止镜像被静默覆盖的功能来说，方向反了。
                # 读不了就什么都别做：文件留在原地，人能看见它、能修权限。
                mirror_data = _mirror_bytes(store)
                db.write_mirror_sha(
                    conn, hashlib.sha256(mirror_data).hexdigest(), None)
    finally:
        conn.close()
    if mirror_data is not None:
        _write_mirror(mirror_data, sp)
    # P5-A：把已经过去的日子固定下来。**只在内存里**，不单独写盘——哪个请求后面
    # 保存了，固定下来的记录就跟着落盘。必须在这里而不是 `save_store`：固定要基于
    # 改动**之前**的状态，save 时拿到的已经是 handler 改过的 store（spec P5 §5.1）。
    # 放在库事务和镜像之后，所以上面那几次「迁移 / 种子化之后落库」写的仍然是
    # 没固定的 store，指纹也和它对得上。
    settle_past(store)
    return store


def save_store(store: dict[str, Any], user_id: str,
               path: Path | None = None) -> None:
    """把 store 整体写回**某个用户的**作用域（``path`` 是 DB 路径），然后刷新镜像。

    ``user_id`` **必需**，理由同 ``load_store``：漏传 = 静默写进别人的作用域。

    JSON 镜像只跟着 **owner** 走（见 ``_is_owner``）：别的用户保存时只写库，
    不碰 ``store.json``、不动指纹。这一期库里只有 owner，所以磁盘行为与今天完全
    一致。

    两个指纹的含义：``mirror_sha`` = 这次将要落盘的那串字节；``mirror_sha_prev``
    = **落库这一刻磁盘上镜像的真实 sha**（不是「上一个 mirror_sha」）。

    差别很要命。``_write_mirror`` 抛异常（磁盘满、权限）**不会杀死进程**：
    handler 返回 500，进程还活着，同一个保存重试一次。若 prev 记的是「上一个
    mirror_sha」，第二次落库会把 prev 改成第一次尝试的 sha，而磁盘上还停在两次
    尝试之前那一份——两个指纹都不等，下次重启就会拒绝启动，其实什么都没丢。
    记「落库那一刻磁盘上是什么」则天然免疫：磁盘没变，prev 就还是它。

    代价是每次读写各多读一次镜像文件（几十 KB），可以忽略。

    prev 那次磁盘读放在 ``db.connect()`` **之前**，不在写事务里。诚实的限定：
    只有「同一时刻只有一个进程拥有 ``data/``」时两种写法才等价——Python 的
    sqlite3 默认 DEFERRED，``with conn:`` 并不 BEGIN，写锁要等 ``dump_store``
    第一条 DELETE 才真正拿到，所以「事务里、dump_store 之前读」和「connect 之前
    读」差的只是一次 connect 的时间，两边都罩不住第二个进程。``store_lock()``
    也帮不上：它是 ``threading.RLock``，只排除同进程的别的线程，而且 SQLite 的
    写锁从来不覆盖镜像**文件**——``_write_mirror`` 按设计就在提交之后跑。真正的
    解法是 ``BEGIN IMMEDIATE``（``adopt_mirror_fingerprint`` 已经这么做了），
    整条写路径改用它留给 P2b-2 退役全局锁时一起做（见交接文档 §8）。

    顺序仍然有讲究：指纹写在 ``dump_store`` 之后，两步同一个事务；镜像文件等
    事务提交完才落盘，路径跟着 ``path`` 走。
    """
    p = Path(path or DB_PATH)
    sp = _mirror_path(path)
    data = _mirror_bytes(store)
    sha = hashlib.sha256(data).hexdigest()
    on_disk = _disk_mirror_sha(sp)
    conn = db.connect(p)
    try:
        owner = _is_owner(conn, user_id)
        with conn:
            db.dump_store(conn, store, user_id)   # 未知 user → UnknownUserError
            if owner:
                db.write_mirror_sha(conn, sha, on_disk)
    finally:
        conn.close()
    if owner:
        _write_mirror(data, sp)


def ensure_day(store: dict[str, Any], date_str: str) -> dict[str, Any]:
    days = store.setdefault("days", {})
    if date_str not in days:
        days[date_str] = {
            "date": date_str,
            "status": "planned",
            "restReason": "",
            "shiftSchedule": True,
            "mainOverrideVideoId": None,
            # True  = 这一天仍从 Track 队列取一节（可改视频但推进计划）
            # False = 自定义主课，不消耗 Track 队列、不计入 Track 进度
            # None  = 未设置：有 override 时由 schedule 按规则推断
            "consumeTrack": None,
            "extras": [],
            "completed": False,
            "completedAt": None,
            "note": "",
        }
    return days[date_str]
