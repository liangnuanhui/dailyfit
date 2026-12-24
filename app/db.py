"""SQLite 数据层：schema、连接，以及 store dict 的整体落表 / 整体拼回。

设计说明：P2 的目的只是让 P3 能给每张表加 `user_id` 做隔离，不是让 SQL 能查到
day 的每个字段。所以是「实体一行 + JSON payload」而不是把 extras/queue 再拆
成子表——那是 handoff 文档警告过的过度设计。日历渲染要求 dict **精确往返**
（字段有无都不能变，比如没有 `plan` 的日子是自动行，补上一份就成了手动行），JSON payload
天然满足这个约束；`pos` 列保留 dict 插入顺序，因为前端展示顺序与
`/api/store/export` 的 diff 都依赖它。

`dump_store` 不管理自己的事务——调用方负责用 `with conn:` 包起来（这样上层
才能把多个写操作合并成一个原子提交）；`load_dump` 反过来自己开只读事务，因为
它的六个 SELECT 必须来自同一个快照，谁也不能替它保证这一点。

===========================================================================
# P3-A：五张数据表按 `user_id` 作用域

`settings / videos / playlists / tracks / days` 的主键是**复合键**
`(user_id, 原主键)`：两个用户可以各自有 `2026-09-01` 这一天，也可以各自收藏同一个
`yt:abc`。`dump_store` / `load_dump` 都**必须**收一个 `user_id`，而且是**必需参数
不是可选**——可选参数意味着漏传时静默读到别人的数据，那是这一层最危险的失败模式。

`meta` 表**不加** `user_id`：它存的是库级元数据（镜像指纹、owner 是谁），是整个库
的属性，不是某个用户的。`meta.version` 也留在这里：那是 store **dict 的形状版本**
（`app/migrations.py` 的 `STORE_VERSION`），由代码决定，全库所有用户共用一份。

`PRAGMA user_version` 是 **schema 版本**（这里的 `SCHEMA_VERSION`），和
`STORE_VERSION` 不是一回事，别混。

===========================================================================
# P3-B：登录用的三样东西

`users.email`（认亲键，唯一）、`identities`（provider 的身份 → 本站账号）、
`sessions`（会话，存**哈希**不存 token）。三样都由 `migrate_schema_v3` 建，
判据同样**看结构不看版本号**。

`identities` 的主键是 `(provider, provider_user_id)` —— 认亲**先认 provider 的
sub**，认不出来才轮到邮箱。sub 不变而邮箱会变，反过来做会在用户改了 Google
邮箱的那天把他变成陌生人。

**`users.email` 里只许存已验证过的邮箱**（`app/oauth.py` 的 `resolve_identity`
是唯一的写入口）。存一个未验证的进来，下一次真正的邮箱主人用已验证身份登录时
就会认到这一行——账号接管晚一步发生，仅此而已。
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

# SQLite 的 `PRAGMA user_version`：**表结构**的版本。
#   1 = P2a 的单用户 schema（五张表主键是裸 key）
#   2 = P3-A 的多用户 schema（复合主键 + users 表）
#   3 = P3-B 的登录 schema（users.email + identities + sessions）
#   4 = 用户名、密码、改名次数与验证来源
#   5 = body_metrics 身体指标表（Phase 4）
#   6 = user_webhooks 与 api_tokens 表（Phase 6）
#   7 = 首次注册方式
#   8 = 首次访问来源标记 (utm_source)
SCHEMA_VERSION = 8

# 用户表。**`email` 不写在这里**，由 `migrate_schema_v3` 的 `ALTER TABLE` 补上——
# 一个列只能有一个出处，两处写就会有一天对不上。新库照样走一遍那段迁移（列不在
# → 判据为真 → 加上），所以那条路径每天都在被走，不是只在升级时才第一次运行。
_USERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id           TEXT PRIMARY KEY,
    display_name TEXT,
    created_at   TEXT
);
"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta      (key  TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings  (user_id TEXT NOT NULL, key  TEXT NOT NULL, pos INTEGER NOT NULL, value   TEXT NOT NULL, PRIMARY KEY (user_id, key));
CREATE TABLE IF NOT EXISTS videos    (user_id TEXT NOT NULL, id   TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, id));
CREATE TABLE IF NOT EXISTS playlists (user_id TEXT NOT NULL, id   TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, id));
CREATE TABLE IF NOT EXISTS tracks    (user_id TEXT NOT NULL, id   TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, id));
CREATE TABLE IF NOT EXISTS days      (user_id TEXT NOT NULL, date TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, date));
"""

# (表名, 主键列名, 值列名)。迁移、清空、读回都按这张表走，改 schema 只改这一处。
SCOPED_TABLES: tuple[tuple[str, str, str], ...] = (
    ("settings",  "key",  "value"),
    ("videos",    "id",   "payload"),
    ("playlists", "id",   "payload"),
    ("tracks",    "id",   "payload"),
    ("days",      "date", "payload"),
)

OWNER_META_KEY = "owner_user_id"
OWNER_DISPLAY_NAME = "owner"


class UnknownUserError(LookupError):
    """作用域指向一个库里不存在的用户。

    调用方（`app/asgi.py`）把它变成 **404** 而不是 403：403 等于告诉对方
    「这东西存在，只是不归你」，本身就是一次泄露。
    """


def connect(path: Path) -> sqlite3.Connection:
    """打开（必要时创建）SQLite 数据库，建好父目录、schema、owner 用户，幂等。

    顺序有讲究：**先迁移旧 schema，再 `executescript(_SCHEMA)`**。
    `CREATE TABLE IF NOT EXISTS` 对一张已经存在的旧表是彻底的 no-op，它既不会
    报错也不会改主键——先跑它，旧库就会永远停在单用户 schema 上，而且一声不吭。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_USERS_SCHEMA)
    migrate_schema(conn)                  # 旧库：单用户 → 多用户（一个事务，幂等）
    migrate_schema_v3(conn)               # P3-B：email / identities / sessions
    migrate_schema_v4(conn)
    migrate_schema_v5(conn)               # Phase 4：body_metrics 表
    migrate_schema_v6(conn)               # Phase 6：user_webhooks / api_tokens 表
    migrate_schema_v7(conn)
    migrate_schema_v8(conn)
    conn.executescript(_SCHEMA)           # 新库：直接建成多用户形状
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    if version < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    ensure_owner(conn)
    claim_owner_email(conn)               # 一次性认领，没设环境变量就是 no-op
    return conn


# ---------------------------------------------------------------------------
# users / owner
# ---------------------------------------------------------------------------


def new_user_id() -> str:
    return uuid.uuid4().hex


_UTM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def normalize_utm_source(value: str | None) -> str | None:
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if _UTM_RE.fullmatch(cleaned) else None


def set_user_utm_source(conn: sqlite3.Connection, user_id: str, utm_source: str | None) -> None:
    """记录首次访问来源（仅当尚未记录时写入）。调用方负责事务。"""
    cleaned = normalize_utm_source(utm_source)
    if cleaned:
        conn.execute(
            "UPDATE users SET utm_source=? WHERE id=? AND utm_source IS NULL",
            (cleaned, user_id),
        )


def create_user(conn: sqlite3.Connection, user_id: str,
                display_name: str | None = None, *, signup_method: str | None = None,
                utm_source: str | None = None) -> str:
    """建一个用户，已存在就什么都不做。调用方负责事务（或用 autocommit）。"""
    inserted = conn.execute(
        "INSERT OR IGNORE INTO users(id, display_name, created_at) VALUES(?,?,?)",
        (user_id, display_name, datetime.now().isoformat(timespec="seconds")),
    )
    # 旧库升级时会在 v7 之前创建站主。
    if inserted.rowcount:
        if signup_method:
            conn.execute("UPDATE users SET signup_method=? WHERE id=?", (signup_method, user_id))
        cleaned_utm = normalize_utm_source(utm_source)
        if cleaned_utm:
            conn.execute("UPDATE users SET utm_source=? WHERE id=?", (cleaned_utm, user_id))
    return user_id


def user_exists(conn: sqlite3.Connection, user_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is not None


def require_user(conn: sqlite3.Connection, user_id: str) -> str:
    """作用域检查：不是库里的用户就抛 `UnknownUserError`（→ 404）。

    `user_id` 为空/None 也在此拦下：一个空作用域不是「全部」，是**错误**。
    """
    if not user_id or not isinstance(user_id, str):
        raise UnknownUserError("缺少 user_id：store 的读写必须指明作用域")
    if not user_exists(conn, user_id):
        raise UnknownUserError(user_id)
    return user_id


def owner_id(conn: sqlite3.Connection) -> str | None:
    """库的首个账号（`meta.owner_user_id`），还没有就是 None。"""
    row = conn.execute(
        "SELECT value FROM meta WHERE key=?", (OWNER_META_KEY,)).fetchone()
    return row[0] if row else None


def ensure_owner(conn: sqlite3.Connection) -> str:
    """返回 owner 的 id，没有就建一个。幂等。

    这一期只有一个登录方式（环境变量口令），登录成功 = 认成 owner；没配口令
    （本地开发常态）也认成 owner。所以每个库都必须有一个 owner，越早建越好。
    """
    existing = owner_id(conn)
    if existing and user_exists(conn, existing):
        return existing
    with conn:
        uid = existing or new_user_id()
        create_user(conn, uid, OWNER_DISPLAY_NAME)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
                     (OWNER_META_KEY, uid))
    return uid


# ---------------------------------------------------------------------------
# schema 迁移：单用户 → 多用户
# ---------------------------------------------------------------------------


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def needs_schema_migration(conn: sqlite3.Connection) -> bool:
    """还有哪张已存在的数据表没有 `user_id`？有就要迁移。

    判据是**表结构**而不是 `PRAGMA user_version`：版本号是个便签，结构才是事实。
    一个被改坏 / 迁移到一半的库，靠版本号会被判成「已经迁过了」，然后在第一次
    写入时炸在 SQL 上；靠结构则会把它修好。
    """
    for table, _key, _val in SCOPED_TABLES:
        cols = _table_columns(conn, table)
        if cols and "user_id" not in cols:
            return True
    return False


def _move_table(conn: sqlite3.Connection, table: str, key_col: str,
                value_col: str, user_id: str) -> None:
    """一张表：建新表 → 搬数据 → 换名。**SQLite 改不了主键，只能这么来。**

    `pos` 与 `payload` 原样搬，一个字节都不碰——搬完的 payload 必须逐字节等于
    搬之前的那一串，日历才会渲染出一模一样的东西。
    """
    tmp = f"{table}__p3a_new"
    conn.execute(f"DROP TABLE IF EXISTS {tmp}")     # 崩在半路留下的残骸
    conn.execute(
        f"CREATE TABLE {tmp} ("
        f"user_id TEXT NOT NULL, {key_col} TEXT NOT NULL, pos INTEGER NOT NULL, "
        f"{value_col} TEXT NOT NULL, PRIMARY KEY (user_id, {key_col}))"
    )
    conn.execute(
        f"INSERT INTO {tmp}(user_id, {key_col}, pos, {value_col}) "
        f"SELECT ?, {key_col}, pos, {value_col} FROM {table}",
        (user_id,),
    )
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")


def migrate_schema(conn: sqlite3.Connection) -> str | None:
    """单用户 schema → 多用户 schema。返回 owner 的 id，无需迁移时返回 None。

    ## 事务边界

    整段（**含 `PRAGMA user_version`**）跑在**一个** `BEGIN IMMEDIATE` 里：

        BEGIN IMMEDIATE
          建 users 行 + 写 meta.owner_user_id
          settings / videos / playlists / tracks / days：逐表 建新表→搬→DROP→RENAME
          PRAGMA user_version = 2
        COMMIT

    SQLite 的 DDL 是事务性的，`user_version` 写的是库头也一样跟着回滚，所以
    中途抛异常 = 整个库停在迁移前的状态，一行都不会半搬。`BEGIN IMMEDIATE`
    是为了一上来就拿写锁：DEFERRED 会让「读结构 → 判断 → 改结构」中间有缝。

    ## 幂等

    重入的判据是 `needs_schema_migration()`（看结构，不看版本号）。跑第二遍时
    五张表都已经有 `user_id` 了，函数直接返回 None，不会重复搬。
    """
    if not needs_schema_migration(conn):
        return None

    conn.execute("BEGIN IMMEDIATE")
    try:
        # meta 可能还不存在（理论上不会，但别让迁移依赖别处的执行顺序）。
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        uid = owner_id(conn) or new_user_id()
        create_user(conn, uid, OWNER_DISPLAY_NAME)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)",
                     (OWNER_META_KEY, uid))
        for table, key_col, value_col in SCOPED_TABLES:
            cols = _table_columns(conn, table)
            if not cols:
                continue                    # 表还不存在：_SCHEMA 会按新形状建
            if "user_id" in cols:
                continue                    # 已经是新形状
            _move_table(conn, table, key_col, value_col, uid)
        conn.execute("PRAGMA user_version=2")
        conn.execute("COMMIT")
        return uid
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------------------
# P3-B schema 迁移：加 users.email / identities / sessions
# ---------------------------------------------------------------------------

# 认亲键。`WHERE email IS NOT NULL` 是**部分索引**：没有邮箱的账号（今天线上的
# owner 就是）可以有任意多个，有邮箱的账号则全局唯一。少了这个 WHERE，第二个
# 没有邮箱的用户会直接撞唯一约束建不出来。
EMAIL_INDEX = "users_email_unique"

_IDENTITIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS identities (
    provider         TEXT NOT NULL,
    provider_user_id TEXT NOT NULL,
    user_id          TEXT NOT NULL,
    email            TEXT,
    created_at       TEXT NOT NULL,
    PRIMARY KEY (provider, provider_user_id)
);
"""

# 会话表。`token_hash` 存的是 token 的 sha256 十六进制串，**token 本身不落库**——
# 库泄露（备份、快照、一次 `.dump`）不该顺带等于所有人的会话被接管。
# `expires_at` 是 epoch 秒（float），和 `time.time()` 同一把尺子。
_SESSIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at REAL NOT NULL
);
"""


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
        (name,)).fetchone() is not None


def needs_schema_v3(conn: sqlite3.Connection) -> bool:
    """P3-B 的四样结构缺了任何一样就要迁移。

    判据和 P3-A 一样是**结构**，不是 `PRAGMA user_version`：一个在 `ALTER TABLE`
    和 `CREATE TABLE identities` 之间断电的库，版本号会谎报「已经是 3 了」，而
    `identities` 根本不存在——下一次登录就炸在 SQL 上，而且是登录时才炸。
    看结构则会把它补完。
    """
    if "email" not in _table_columns(conn, "users"):
        return True
    if not _index_exists(conn, EMAIL_INDEX):
        return True
    return not (_table_exists(conn, "identities") and _table_exists(conn, "sessions"))


def migrate_schema_v3(conn: sqlite3.Connection) -> bool:
    """多用户 schema → 带登录的 schema。迁过了返回 False。

    ## 事务边界

    整段（**含 `PRAGMA user_version`**）跑在**一个** `BEGIN IMMEDIATE` 里：

        BEGIN IMMEDIATE
          ALTER TABLE users ADD COLUMN email TEXT
          CREATE UNIQUE INDEX users_email_unique ON users(email) WHERE email IS NOT NULL
          CREATE TABLE identities / CREATE TABLE sessions
          PRAGMA user_version = 3
        COMMIT

    SQLite 的 DDL 是事务性的，`user_version` 写的是库头也照样跟着回滚，所以中途
    抛异常 = 整个库停在迁移前的状态，不会留下「列加了、表没建」的半套。
    `BEGIN IMMEDIATE` 一上来就拿写锁，「读结构 → 判断 → 改结构」中间没有缝。

    ## 幂等

    重入判据是 `needs_schema_v3()`（看结构）。每一步自己也是幂等的
    （`IF NOT EXISTS` / 先查列再 ALTER），所以**半迁移的库**重跑会被补完，
    而不是在「列已存在」上炸掉。

    这段**不搬任何一行数据**：只加列、加表、加索引。已有的五张数据表一个字节
    都不碰。
    """
    if not needs_schema_v3(conn):
        return False

    conn.execute("BEGIN IMMEDIATE")
    try:
        # ⚠️ 全程用 `execute`，**一次 `executescript` 都不许有**：sqlite3 的
        # `executescript()` 会在跑脚本前先 COMMIT 掉当前事务（stdlib 的行为，不是
        # bug）。在这里用它，上面那句 `BEGIN IMMEDIATE` 当场就没了，整段迁移退化
        # 成一串各自提交的 DDL —— 失败时留下半套库，而「整体回滚」那条测试仍然
        # 可能是绿的（它只在某一步失败时才看得出来）。
        conn.execute(_USERS_SCHEMA)         # 理论上已经在了；别让迁移依赖调用顺序
        if "email" not in _table_columns(conn, "users"):
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
        conn.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {EMAIL_INDEX} "
            f"ON users(email) WHERE email IS NOT NULL")
        conn.execute(_IDENTITIES_SCHEMA)
        conn.execute(_SESSIONS_SCHEMA)
        if conn.execute("PRAGMA user_version").fetchone()[0] < 3:
            conn.execute("PRAGMA user_version=3")
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------------------
# 账号名与登录凭据
# ---------------------------------------------------------------------------


def migrate_schema_v4(conn: sqlite3.Connection) -> None:
    """旧 display_name 可能是邮箱或重名。在用户首次登录时分配唯一昵称。"""
    tables = {
        "account_names": """user_id TEXT PRIMARY KEY, name_key TEXT UNIQUE NOT NULL,
            password_hash TEXT, month TEXT NOT NULL, changes INTEGER NOT NULL DEFAULT 0""",
        "pending_signups": """token_hash TEXT PRIMARY KEY, provider TEXT NOT NULL,
            subject TEXT NOT NULL, email TEXT, verified INTEGER NOT NULL, expires REAL NOT NULL""",
        "unlinked_providers": """user_id TEXT NOT NULL, provider TEXT NOT NULL,
            PRIMARY KEY(user_id, provider)""",
        "auth_attempts": "bucket TEXT NOT NULL, ts REAL NOT NULL",
    }
    columns = {
        "sessions": {"method": "TEXT", "verified_at": "REAL"},
        "account_names": {"auto_name": "INTEGER NOT NULL DEFAULT 0",
                          "avatar_style": "INTEGER NOT NULL DEFAULT 0", "avatar": "BLOB"},
    }
    if (all(fields.keys() <= _table_columns(conn, t) for t, fields in columns.items())
            and all(_table_exists(conn, k) for k in tables)
            and _index_exists(conn, "auth_attempts_bucket")):
        return
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for table, fields in tables.items():
            conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({fields})")
        conn.execute("CREATE INDEX IF NOT EXISTS auth_attempts_bucket ON auth_attempts(bucket, ts)")
        for table, fields in columns.items():
            present = _table_columns(conn, table)
            for col, kind in fields.items():
                if col not in present:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
        if conn.execute("PRAGMA user_version").fetchone()[0] < 4:
            conn.execute("PRAGMA user_version=4")


def migrate_schema_v5(conn: sqlite3.Connection) -> bool:
    """Phase 4 schema 迁移：建 body_metrics 表。看表结构而非仅看版本号，幂等。"""
    if _table_exists(conn, "body_metrics"):
        return False
    from app.metrics import ensure_metrics_table

    conn.execute("BEGIN IMMEDIATE")
    try:
        ensure_metrics_table(conn)
        if conn.execute("PRAGMA user_version").fetchone()[0] < 5:
            conn.execute("PRAGMA user_version=5")
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def migrate_schema_v6(conn: sqlite3.Connection) -> bool:
    """Phase 6 schema 迁移：建 user_webhooks 与 api_tokens 表。看表结构而非仅看版本号，幂等。"""
    if _table_exists(conn, "user_webhooks") and _table_exists(conn, "api_tokens"):
        return False
    from app.webhooks import ensure_integration_tables

    conn.execute("BEGIN IMMEDIATE")
    try:
        ensure_integration_tables(conn)
        if conn.execute("PRAGMA user_version").fetchone()[0] < 6:
            conn.execute("PRAGMA user_version=6")
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def migrate_schema_v7(conn: sqlite3.Connection) -> None:
    """仅升级时推断旧账号的注册方式，后续绑定与解绑不再影响归属。"""
    if "signup_method" in _table_columns(conn, "users"):
        return
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if "signup_method" in _table_columns(conn, "users"):
            return
        conn.execute("ALTER TABLE users ADD COLUMN signup_method TEXT")
        # 第三方注册在同一事务写入身份，秒级时间戳可能跨秒。
        conn.execute("""
            WITH initial AS (
                SELECT u.id, min(i.provider) AS method
                FROM identities i JOIN users u ON u.id=i.user_id
                WHERE strftime('%s', i.created_at) - strftime('%s', u.created_at) BETWEEN 0 AND 1
                GROUP BY u.id HAVING count(DISTINCT i.provider)=1
            )
            UPDATE users SET signup_method=(SELECT method FROM initial WHERE initial.id=users.id)
        """)
        conn.execute("""
            UPDATE users SET signup_method='password'
            WHERE signup_method IS NULL
              AND id IN (SELECT user_id FROM account_names WHERE password_hash IS NOT NULL)
              AND id NOT IN (SELECT user_id FROM unlinked_providers)
              AND id NOT IN (SELECT user_id FROM identities)
        """)
        if conn.execute("PRAGMA user_version").fetchone()[0] < 7:
            conn.execute("PRAGMA user_version=7")


def migrate_schema_v8(conn: sqlite3.Connection) -> None:
    """为 users 表添加 utm_source 列，用于记录首次访问来源转化。"""
    if "utm_source" in _table_columns(conn, "users"):
        return
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if "utm_source" in _table_columns(conn, "users"):
            return
        conn.execute("ALTER TABLE users ADD COLUMN utm_source TEXT")
        if conn.execute("PRAGMA user_version").fetchone()[0] < 8:
            conn.execute("PRAGMA user_version=8")


def normalize_email(value: str | None) -> str | None:
    """规范化认亲键：去空白 + 转小写。空的返回 None。

    `Alice@Example.com` 和 `alice@example.com` 在 Google 那边是同一个人，在
    `users.email` 的唯一索引这边必须也是同一行——否则同一个人第二次登录会被当成
    陌生人，看不见自己的记录。**存进去和查出来必须走同一个函数**。
    """
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned or None


def user_by_email(conn: sqlite3.Connection, email: str | None) -> str | None:
    """按邮箱找账号。**调用方必须先确认这个邮箱是已验证的**——见
    `app/oauth.py:resolve_identity`。"""
    key = normalize_email(email)
    if key is None:
        return None
    row = conn.execute("SELECT id FROM users WHERE email=?", (key,)).fetchone()
    return row[0] if row else None


def set_user_email(conn: sqlite3.Connection, user_id: str, email: str | None) -> None:
    """给账号盖上邮箱。调用方负责事务。"""
    conn.execute("UPDATE users SET email=? WHERE id=?",
                 (normalize_email(email), user_id))


def user_email(conn: sqlite3.Connection, user_id: str) -> str | None:
    row = conn.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
    return row[0] if row else None


OWNER_EMAIL_ENV = "FORGEBOARD_OWNER_EMAIL"


def claim_owner_email(conn: sqlite3.Connection) -> str | None:
    """一次性认领：把 `FORGEBOARD_OWNER_EMAIL` 盖到 owner 那一行的空 `email` 上。

    返回真的盖上去的那个邮箱，什么都没做时返回 None。

    **为什么需要它**：线上那个 owner 账号没有邮箱，而它挂着用户全部的训练记录。
    不认领的话，他用 Google 登录时会走「按已验证邮箱找账号 → 找不到 → 建新账号」，
    得到一个空日历，自己的 81 个视频 / 48 天记录反而看不见了。盖上之后他走的是
    **普通的那条认亲路径**，找到的正是那一行——登录代码里**没有任何特例分支**。

    三条硬规矩：

    1. **没设环境变量 → 什么都不做**（本地开发的常态）；
    2. **owner 那行已经有邮箱 → 绝不覆盖**（否则一次误设的环境变量就能把
       owner 的认亲键改掉，那等于把账号交给别人）；
    3. 这个邮箱已经属于**另一个**账号 → 什么都不做（不然撞唯一索引，一次启动
       就变成一次崩溃）。

    放在 `connect()` 里而不是塞进迁移函数：迁移是幂等的、只跑一次，而这个变量
    很可能是**迁移之后**才被设上去的（先发版、再去改 `.env`）——写在迁移里的话
    那种顺序下它永远不会生效，而且不报错。用完可以把变量删掉。
    """
    import os

    wanted = normalize_email(os.environ.get(OWNER_EMAIL_ENV))
    if wanted is None:
        return None
    uid = owner_id(conn)
    if not uid or not user_exists(conn, uid):
        return None
    if normalize_email(user_email(conn, uid)) is not None:
        return None                       # 已经有邮箱：不覆盖
    holder = user_by_email(conn, wanted)
    if holder is not None and holder != uid:
        return None                       # 别人的认亲键：不抢
    with conn:
        set_user_email(conn, uid, wanted)
    return wanted


# ---------------------------------------------------------------------------
# identities：provider 的身份 → 本站账号
# ---------------------------------------------------------------------------


class IdentityConflictError(ValueError):
    """这个登录身份已经绑定在另一个账号上了，拒绝串号或覆盖。"""


def identity_user(conn: sqlite3.Connection, provider: str,
                  provider_user_id: str) -> str | None:
    """这个 `(provider, sub)` 已经绑过哪个账号？没绑过就是 None。"""
    row = conn.execute(
        "SELECT user_id FROM identities WHERE provider=? AND provider_user_id=?",
        (provider, provider_user_id)).fetchone()
    return row[0] if row else None


def user_identities(conn: sqlite3.Connection, user_id: str) -> list[dict[str, str | None]]:
    """列出某个账号已经绑定的全部登录方式（供账号页展示）。"""
    rows = conn.execute(
        "SELECT provider, provider_user_id, email, created_at FROM identities "
        "WHERE user_id=? ORDER BY created_at, provider",
        (user_id,),
    ).fetchall()
    return [
        {
            "provider": r[0],
            "providerUserId": r[1],
            "email": r[2],
            "createdAt": r[3],
        }
        for r in rows
    ]


def bind_identity(conn: sqlite3.Connection, provider: str, provider_user_id: str,
                  user_id: str, email: str | None = None) -> None:
    """把 `(provider, sub)` 绑定到已登录账号上。调用方负责事务（推荐 BEGIN IMMEDIATE）。

    * 已被**同一个**账号绑定：幂等刷新 `email`（不报错）。
    * 已被**另一个**账号绑定：抛 `IdentityConflictError`，绝不改双方数据。
    * 并发竞争时 `(provider, provider_user_id)` 主键唯一约束兜底，同样转成冲突错误。
    """
    require_user(conn, user_id)
    existing = identity_user(conn, provider, provider_user_id)
    if existing is not None and user_exists(conn, existing):
        if existing != user_id:
            raise IdentityConflictError("该登录方式已绑定到其他账号，无法重复绑定")
        conn.execute(
            "UPDATE identities SET email=? WHERE provider=? AND provider_user_id=?",
            (email, provider, provider_user_id))
        return
    try:
        conn.execute(
            "INSERT INTO identities(provider, provider_user_id, user_id, email, created_at) "
            "VALUES(?,?,?,?,?)",
            (provider, provider_user_id, user_id, email,
             datetime.now().isoformat(timespec="seconds")))
    except sqlite3.IntegrityError:
        holder = identity_user(conn, provider, provider_user_id)
        if holder != user_id:
            raise IdentityConflictError("该登录方式已绑定到其他账号，无法重复绑定") from None


def link_identity(conn: sqlite3.Connection, provider: str, provider_user_id: str,
                  user_id: str, email: str | None) -> None:
    """把 `(provider, sub)` 绑到账号上。已绑过就只刷新 `email`（provider 那边
    改了邮箱时留个痕迹）。**`identities.email` 只是审计用的记录，不是认亲键**
    ——认亲键是 `users.email`，那一列只收已验证的邮箱。调用方负责事务。"""
    row = conn.execute(
        "SELECT user_id FROM identities WHERE provider=? AND provider_user_id=?",
        (provider, provider_user_id)).fetchone()
    if row:
        conn.execute(
            "UPDATE identities SET email=? WHERE provider=? AND provider_user_id=?",
            (email, provider, provider_user_id))
        return
    conn.execute(
        "INSERT INTO identities(provider, provider_user_id, user_id, email, created_at) "
        "VALUES(?,?,?,?,?)",
        (provider, provider_user_id, user_id, email,
         datetime.now().isoformat(timespec="seconds")))


# ---------------------------------------------------------------------------
# sessions：会话表（存哈希，不存 token）
# ---------------------------------------------------------------------------


def create_session(conn: sqlite3.Connection, token_hash: str, user_id: str,
                   expires_at: float) -> None:
    """写一行会话。调用方负责事务，并且只传 **token 的哈希**。"""
    conn.execute(
        "INSERT OR REPLACE INTO sessions(token_hash, user_id, created_at, expires_at) "
        "VALUES(?,?,?,?)",
        (token_hash, user_id, datetime.now().isoformat(timespec="seconds"),
         float(expires_at)))


def session_row(conn: sqlite3.Connection, token_hash: str) -> tuple[str, float] | None:
    """(user_id, expires_at)，没有这行就是 None。过期与否由调用方判。"""
    row = conn.execute(
        "SELECT user_id, expires_at FROM sessions WHERE token_hash=?",
        (token_hash,)).fetchone()
    return (row[0], float(row[1])) if row else None


def touch_session(conn: sqlite3.Connection, token_hash: str,
                  expires_at: float) -> None:
    conn.execute("UPDATE sessions SET expires_at=? WHERE token_hash=?",
                 (float(expires_at), token_hash))


def delete_session(conn: sqlite3.Connection, token_hash: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))


def purge_sessions(conn: sqlite3.Connection, now: float) -> int:
    """删掉所有过期行，返回删了几行。**不起后台线程**——登录时顺手调一次就够。"""
    cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (float(now),))
    return cur.rowcount or 0


# ---------------------------------------------------------------------------
# store dict ⇄ 表
# ---------------------------------------------------------------------------


def dump_store(conn: sqlite3.Connection, store: dict, user_id: str) -> None:
    """把 store dict 整体写入五张数据表：先清空**这个用户的**行，再插入。

    调用方负责事务。`user_id` 是**必需参数**——漏传时静默写进别人的作用域是这一
    层最危险的失败模式，所以宁可 `TypeError`。

    `meta` **不再被清空**（它现在还存着 `owner_user_id`，清掉就把库的 owner 弄丢
    了）：`version` 用 `INSERT OR REPLACE` 覆盖，镜像指纹由 `write_mirror_sha`
    自己覆盖。原来「必须在 `dump_store` 之前读指纹」的时序要求随之作废，但
    `save_store` / `import_store_to_sqlite` 仍然照旧在 dump 之后写指纹，语义不变。
    """
    require_user(conn, user_id)
    for table, _key, _val in SCOPED_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('version', ?)",
                 (str(store.get("version", 1)),))
    for pos, (k, v) in enumerate((store.get("settings") or {}).items()):
        conn.execute(
            "INSERT INTO settings(user_id, key, pos, value) VALUES(?,?,?,?)",
            (user_id, k, pos, json.dumps(v, ensure_ascii=False)))
    lib = store.get("library") or {}
    for table, entries in (("videos", lib.get("videos") or {}),
                           ("playlists", lib.get("playlists") or {}),
                           ("tracks", store.get("tracks") or {})):
        for pos, (key, v) in enumerate(entries.items()):
            conn.execute(
                f"INSERT INTO {table}(user_id, id, pos, payload) VALUES(?,?,?,?)",
                (user_id, key, pos, json.dumps(v, ensure_ascii=False)))
    for pos, (day, v) in enumerate((store.get("days") or {}).items()):
        conn.execute(
            "INSERT INTO days(user_id, date, pos, payload) VALUES(?,?,?,?)",
            (user_id, day, pos, json.dumps(v, ensure_ascii=False)))


def read_mirror_sha(conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """返回 (mirror_sha, mirror_sha_prev)，没有记录的返回 (None, None)。

    ``mirror_sha`` = 「本次落库之后要写出的那份 store.json 长什么样」；
    ``mirror_sha_prev`` = 「落库那一刻，磁盘上的镜像长什么样」（不是上一个
    ``mirror_sha``，别被 prev 这个名字带偏——见 ``models.save_store``）。

    旧代码只认 JSON、碰不到数据库，所以它改了镜像也没法更新这里——磁盘上的镜像
    对不上库里的指纹，就说明有人绕过新代码写过它（见
    ``models.check_mirror_freshness``）。

    镜像是**遗留的单用户产物**，镜的是 owner 的 store（见 ``models._is_owner``），
    所以这两个指纹和 owner 一样是**库级**的，留在 meta 里不带 user_id。
    """
    rows = dict(conn.execute(
        "SELECT key, value FROM meta WHERE key IN ('mirror_sha', 'mirror_sha_prev')"))
    return rows.get("mirror_sha"), rows.get("mirror_sha_prev")


def write_mirror_sha(conn: sqlite3.Connection, sha: str, prev: str | None) -> None:
    """把这两个指纹写进 meta 表。调用方负责事务。

    ``prev`` 传的是**落库这一刻磁盘上镜像的 sha**（文件不在就传 None）。

    **必须在 ``dump_store`` 之后调用**（两步同一个事务，中途崩溃不能留下半套
    指纹）。
    """
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('mirror_sha', ?)",
                 (sha,))
    if prev is None:
        conn.execute("DELETE FROM meta WHERE key='mirror_sha_prev'")
    else:
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('mirror_sha_prev', ?)",
            (prev,))


def has_rows(conn: sqlite3.Connection, user_id: str) -> bool:
    """这个用户在五张表里有没有任何一行。

    「这个用户还没有 store」的判据。不能用 `meta.version`：那是**库级**的
    dict 形状版本，第二个用户进来时它早就写好了，拿它判会让新用户直接读到一个
    空壳而不是被种子化。
    """
    for table, _key, _val in SCOPED_TABLES:
        if conn.execute(f"SELECT 1 FROM {table} WHERE user_id=? LIMIT 1",
                        (user_id,)).fetchone():
            return True
    return False


def load_dump(conn: sqlite3.Connection, user_id: str) -> dict | None:
    """把某个用户的五张表拼回 store dict；这个用户还没有数据就返回 None。

    五个 SELECT 必须落在同一个快照上，所以这里自己开一个只读事务：传统隔离
    模式下 SELECT 走 autocommit（不触发隐式 BEGIN），写者只要在两个 SELECT
    之间提交，拼出来的就是 settings 来自旧快照、days 来自新快照的撕裂 store。
    调用方已经在事务里时（比如把读包进自己的写事务）不重复开、也不替它收尾。
    只读事务 COMMIT 即释放快照，与 ROLLBACK 等价。

    `user_id` 是**必需参数**，而且必须是库里真有的用户（否则 `UnknownUserError`
    → 404）。可选参数会让漏传变成「静默读到别人的数据」。
    """
    require_user(conn, user_id)
    own_tx = not conn.in_transaction
    if own_tx:
        conn.execute("BEGIN")
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        if row is None or not has_rows(conn, user_id):
            return None

        def table(name, key_col):
            return {k: json.loads(payload) for k, payload in conn.execute(
                f"SELECT {key_col}, payload FROM {name} WHERE user_id=? ORDER BY pos",
                (user_id,))}

        return {
            "version": int(row[0]),
            "settings": {k: json.loads(v) for k, v in conn.execute(
                "SELECT key, value FROM settings WHERE user_id=? ORDER BY pos",
                (user_id,))},
            "library": {"videos": table("videos", "id"),
                        "playlists": table("playlists", "id")},
            "days": table("days", "date"),
            # P6 删了轨道：只有还没迁移到 v7 的库里才有这张表的行，读出来留给迁移。
            # 迁移之后 `dump_store` 不再写它，这里也就不再带出一个空的 `tracks` 键。
            **({"tracks": tracks} if (tracks := table("tracks", "id")) else {}),
        }
    finally:
        # in_transaction 复查：SQLite 遇到 FULL/IOERR 一类错误会自动回滚，
        # 那时再 COMMIT 会抛异常盖掉真正的报错。
        if own_tx and conn.in_transaction:
            conn.execute("COMMIT")
