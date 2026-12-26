r"""P2b-1 第二段（上）：路由抄进 `app/api/*.py` 之后的形状和行为。

`SPEC_TABLE` 枚举应用实际注册的 `APIRoute`，包括 `app/asgi.py` 的三个兜底。
`/static` 是 `Mount`，由测试单独检查。

**这个文件需要 fastapi / uvicorn，所以整套测试要用 `.venv/bin/python -m tests.run` 跑。**

写于第二段上半段（纯增量，老壳还在）。**下半段删掉 `app/server.py` 之后，这里
就是唯一的实现了**：`tests/test_lock_hoisting.py` 的脚手架也换成了同一份
`tests/boot.py`，两个文件守的是同一个壳的同一批不变量。

三类断言，按重要性排：

1. **对表**（spec §13.3，本段最重要的一条）：遍历真正注册的路由，用
   `deps.lock_shape()` 读锁形态，和 spec §5 那张表（写时 22 行，今天 21 行）逐行比。
   `_store_guard` 是 P2b-0.5 那个锁形状的唯一自动化守卫，而 P2b-1 要删掉它——
   下面这张 `SPEC_TABLE` 就是它的替身，也是那张表的可执行版本。
2. **锁真的按那个形态在跑**：自管锁那三条在慢调用期间**不持锁**，全程锁那条
   在写入期间**持锁**。锁形态标记只是个属性，标记对了而函数体写错了，
   1 那条断言看不出来——只有探针能。
3. **行为**：只改备注的 PATCH 不许动别的、enrich 的合并不许写回陈旧快照。

**绝不碰真实 `data/`**：`Boot`（`tests/boot.py`）把 `models.DB_PATH` /
`models.STORE_PATH` 指进临时目录，并且顺手把 `FORGEBOARD_PASSWORD` 清掉——
不然开发机上设了口令，这一整套就全 401。
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

from fastapi.routing import APIRoute
from starlette.routing import Mount

from app import models
from app.api import days as days_routes
from app.api import deps
from app.api import library as library_routes
from app.asgi import app as asgi_app
from app.schedule import build_schedule, find_day

# P5-A 起，开练日（种子里是 2026-07-24）到昨天的日子都是**已固定**的：休息 / 并课 /
# 交换在它们上面一律 409。下面这些用例测的是 PATCH / swap 本身的机械行为，与「过去」
# 无关，所以用一个一定还没到的日子。原先写死的 `2026-08-01` 在写它的那天是未来。
DAY = (date.today() + timedelta(days=30)).isoformat()
NEXT_DAY = (date.today() + timedelta(days=31)).isoformat()

FULL = deps.FULL_LOCK
SELF = deps.SELF_LOCKED
FREE = deps.UNLOCKED


# ---------------------------------------------------------------------------
# spec §5 那张表，逐行抄成字面量。**改这里之前先改 spec。**
# ---------------------------------------------------------------------------
#
# 这张表的账，从 spec §5 那 22 行一路加减到今天（**改路由必须同步改这里**）：
#
#   spec §5 原本            22 行（`app/api/` 18 + `app/asgi.py` 3 + `/static` 1）
#   P3-0 删掉 5 条          17 行（`GET /api/sync/status`、`POST /api/export/md`、
#                                 `POST /api/store/import`、`POST /api/sync/push`、
#                                 `POST /api/sync/pull`）
#   P3-B Google 登录 +2     19 行
#   P3-C GitHub 登录 +2     21 行
#   P4-C 编排 +5            26 行
#   P4-D 队列编辑 +1        27 行
#   P5-A 补回错过的课 +1    28 行
#   P6-A 去掉轨道 -6 +1     23 行（删 `POST /api/tracks`、`PATCH/DELETE
#                                 /api/tracks/{tid}`、`POST /api/tracks/{tid}/rounds`、
#                                 `PATCH /api/tracks/{tid}/rounds/current`、
#                                 `POST /api/days/restore`；加 `PATCH /api/playlists/{pid}`）
#   P7-A 同步片单 +1         24 行（加 `POST /api/library/sync`）
#   P9-B 插入 +1             25 行（加 `POST /api/days/insert`）
#   B 站导入 +1              26 行
#   多渠道认证 +6            32 行（短信、微信及小红书）
#
#   演示、片单、动作、体征、周报和集成 +18（见 2026-12-16 路线图）
# `/static/<rel>` 是 `StaticFiles` 挂载，没有 endpoint 函数，所以它不在这个
# dict 里，由 `test_every_route_in_the_spec_table_is_registered` 单独断言。
# 原编号保留，缺号处即删掉的那几条；P3-B 之后新增的用 `+n` 编号。
SPEC_TABLE: dict[tuple[str, str], str] = {
    ("GET", "/api/owner/analytics"): FREE,
    ("POST", "/api/owner/analytics"): FREE,
    # #   方法      路径                              鉴权  锁
    ("GET", "/"): FREE,                                 # 1  否  无锁   asgi
    ("GET", "/index.html"): FREE,                       # 2  否  无锁   asgi
    ("GET", "/demo"): FREE,
    ("GET", "/demo/"): FREE,
    ("GET", "/en/demo"): FREE,
    ("GET", "/en/demo/"): FREE,
    ("GET", "/zh/demo"): FREE,
    ("GET", "/zh/demo/"): FREE,
    ("GET", "/en"): FREE,                               # i18n 否 无锁 asgi
    ("GET", "/en/"): FREE,                              # i18n 否 无锁 asgi
    ("GET", "/en/{page}"): FREE,                        # i18n 否 无锁 asgi
    ("GET", "/zh"): FREE,                               # i18n 否 无锁 asgi
    ("GET", "/zh/"): FREE,                              # i18n 否 无锁 asgi
    ("GET", "/zh/{page}"): FREE,                        # i18n 否 无锁 asgi
    ("GET", "/{rel:path}"): FREE,                       # 4  否  无锁   asgi（必须最后注册）
    ("GET", "/api/auth/status"): FREE,                  # 5  否  无锁   api/auth
    # P3-B 新增的两条 Google 登录路由。**路径逐字符不许改**——已经登记在 Google
    # 控制台里。两条都不鉴权（正是给没登录的人走的）、都无锁（不碰 store dict）。
    ("GET", "/api/auth/oauth/google"): FREE,            # +1 否  无锁   api/auth
    ("GET", "/api/auth/callback/google"): FREE,         # +2 否  无锁   api/auth
    # P3-C 新增的两条 GitHub 登录路由，性质与上面两条逐字相同：路径已经登记在
    # GitHub 那个 OAuth App 的 Authorization callback URL 里，不许改。
    ("GET", "/api/auth/oauth/github"): FREE,            # +3 否  无锁   api/auth
    ("GET", "/api/auth/callback/github"): FREE,         # +4 否  无锁   api/auth
    # 认证路由使用独立的 SQLite 事务，不持有训练数据的锁。
    ("GET", "/api/auth/oauth/wechat"): FREE,
    ("GET", "/api/auth/callback/wechat"): FREE,
    ("POST", "/api/auth/oauth/xiaohongshu/start"): FREE,
    ("GET", "/api/auth/oauth/xiaohongshu/poll"): FREE,
    ("POST", "/api/auth/sms/send"): FREE,
    ("POST", "/api/auth/sms/verify"): FREE,
    ("POST", "/api/auth/password/check-username"): FREE,
    ("POST", "/api/auth/password/register"): FREE,
    ("POST", "/api/auth/password/login"): FREE,
    ("POST", "/api/auth/signup/confirm"): FREE,
    ("POST", "/api/auth/signup/cancel"): FREE,
    ("POST", "/api/auth/username"): FREE,
    ("POST", "/api/auth/unlink"): FREE,
    ("POST", "/api/auth/avatar"): FREE,
    ("POST", "/api/auth/avatar/reset"): FREE,
    ("POST", "/api/auth/password/bind"): FREE,
    ("POST", "/api/auth/password/change"): FREE,
    ("POST", "/api/auth/password/reset"): FREE,
    ("GET", "/api/state"): FULL,                        # 6  是  全程锁 api/state
    ("GET", "/api/schedule"): FULL,                     # 7  是  全程锁 api/state
    ("GET", "/api/review/weeks"): FULL,                 # 8  是  全程锁 api/state
    ("GET", "/api/store/export"): FULL,                 # 10 是  全程锁 api/state
    ("POST", "/api/auth/login"): FREE,                  # 11 否  无锁   api/auth
    ("POST", "/api/auth/logout"): FREE,                 # 12 否  无锁   api/auth
    ("POST", "/api/parse"): FREE,                       # 13 是* 无锁   api/library
    #  * spec 第 13 行的「鉴权」列写的是「否」，和代码对不上，按代码走 —— 见下面
    #    test_parse_still_needs_a_login_even_though_it_needs_no_lock。锁形态照 spec。
    ("POST", "/api/library/import"): SELF,              # 14 是  自管锁 api/library
    ("POST", "/api/library/bili-import"): SELF,          # B 站导入在写入阶段自行加锁
    ("POST", "/api/library/enrich-durations"): SELF,    # 15 是  自管锁 api/library
    # P7-A 唯一的新路由。**自管锁**：它要上网（`parse_url`），和 import / enrich 同
    # 一个两段式。标成全程锁 = 一次同步冻住整站，而且测试全绿、页面正常。
    ("POST", "/api/library/sync"): SELF,                # +13 是 自管锁 api/library
    ("POST", "/api/days/swap"): FULL,                   # 17 是  全程锁 api/days
    # P9-B 插入（P9 spec §3.2）：和交换同一套，纯本地读—改—写，全程锁。
    ("POST", "/api/days/insert"): FULL,                 # +14 是 全程锁 api/days
    ("POST", "/api/days/complete"): FULL,               # 18 是  全程锁 api/days
    ("PATCH", "/api/days/{date_str}"): FULL,            # 22 是  全程锁 api/days
    #                     ↑ spec 里写作 `/api/days/<date>`
    # 编排（P4-C 起；P6 删了轨道那五条，加了片单那一条）。**全是全程锁**：纯本地读—改—写，
    # 没有任何网络调用，所以既没有理由自管锁，更不许无锁——它们条条写 store，标成无锁
    # 就是静默的丢失更新。
    ("PATCH", "/api/settings"): FULL,                   # +5 是  全程锁 api/plan
    ("PATCH", "/api/playlists/{pid}"): FULL,            # +12 是 全程锁 api/plan（P6-A）
    ("GET", "/api/demo/state"): FREE,
    ("GET", "/api/library/starters"): FREE,
    ("POST", "/api/library/starters/{starter_id}/import"): FULL,
    ("GET", "/api/exercises"): FREE,
    ("GET", "/api/exercises/recommend"): FREE,
    ("GET", "/api/metrics"): FULL,
    ("PUT", "/api/metrics/{date_str}"): FULL,
    ("DELETE", "/api/metrics/{date_str}"): FULL,
    ("GET", "/api/coach/weekly"): FULL,
    ("GET", "/api/integrations/webhooks"): FULL,
    ("POST", "/api/integrations/webhooks"): FULL,
    ("DELETE", "/api/integrations/webhooks/{webhook_id}"): FULL,
    ("GET", "/api/integrations/tokens"): FULL,
    ("POST", "/api/integrations/tokens"): FULL,
    ("DELETE", "/api/integrations/tokens/{token_id}"): FULL,
    ("PATCH", "/api/integrations/tokens/{token_id}"): FULL,
    ("GET", "/api/agent/today"): FREE,
    ("GET", "/api/agent/summary"): FREE,
    ("GET", "/api/agent/skill.md"): FREE,
    ("POST", "/api/agent/preview/rest"): FREE,
    # 统一 MCP Streamable HTTP + OAuth 2.1（RFC 9728 / RFC 8414 / RFC 7591）
    ("GET", "/.well-known/oauth-protected-resource"): FREE,
    ("GET", "/.well-known/oauth-protected-resource/mcp"): FREE,
    ("GET", "/.well-known/oauth-authorization-server"): FREE,
    ("GET", "/.well-known/openid-configuration"): FREE,
    ("POST", "/oauth/register"): FREE,
    ("GET", "/oauth/authorize"): FREE,
    ("POST", "/oauth/authorize"): FREE,
    ("POST", "/oauth/token"): FREE,
    ("POST", "/oauth/revoke"): FREE,
    ("POST", "/mcp"): SELF,
    ("GET", "/mcp"): FREE,
    ("DELETE", "/mcp"): FREE,
    ("GET", "/api/integrations/mcp/grants"): FULL,
    ("DELETE", "/api/integrations/mcp/grants/{grant_id}"): FULL,
    ("PATCH", "/api/integrations/mcp/grants/{grant_id}"): FULL,
}

# fastapi 自己注册的四条文档路由，不是我们的路由，不在表里。
FASTAPI_OWN = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _iter_api_routes(router) -> list[APIRoute]:
    """真正注册的 `APIRoute`，展平到底。

    fastapi 0.141 的 `include_router` **不再把子路由复制进 `app.routes`**，
    而是塞一个惰性的 `_IncludedRouter`（`fastapi/routing.py:1586`），
    `getattr(route, "path")` 是 None。直接遍历 `app.routes` 只会看见三条静态
    路由，对表断言就会「什么都没查到、照样绿」——所以这里按 `original_router`
    递归展开。私有类名不写死，只认这个属性。
    """
    found: list[APIRoute] = []
    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found.extend(_iter_api_routes(inner))
        elif isinstance(route, APIRoute):
            found.append(route)
    return found


def _registered() -> dict[tuple[str, str], APIRoute]:
    out: dict[tuple[str, str], APIRoute] = {}
    for route in _iter_api_routes(asgi_app.router):
        if route.path in FASTAPI_OWN:
            continue
        for method in route.methods or ():
            if method in ("HEAD", "OPTIONS"):
                continue
            out[(method, route.path)] = route
    return out


# ---------------------------------------------------------------------------
# 脚手架 —— 共用的那份在 `tests/boot.py`（spec §13.1）
# ---------------------------------------------------------------------------
#
# 这一份原来是本文件自己的第四份 `Boot`。第二段（下）把老壳那三份
# （`test_server_guards.py` / `test_import_flow.py` / `test_lock_hoisting.py`）
# 合并进 `tests/boot.py` 时，把这份也一并并了进去 —— 否则合并只做了一半，
# 仓库里还是两份 uvicorn 脚手架各自漂移。

from tests.boot import PLAYLIST_A, Boot, lock_is_free, patched, seed_two_videos  # noqa: E402

_lock_is_free = lock_is_free
_seed_store = seed_two_videos


# ---------------------------------------------------------------------------
# 1. 对表（spec §5 / §13.3）—— 本文件最重要的两条
# ---------------------------------------------------------------------------


def test_lock_shape_matches_the_spec_table():
    """每条路由的锁形态与 spec §5 那张表**逐行一致**，且没有一条漏打标记。

    这条是 `tests/test_lock_hoisting.py:343`
    `test_store_guard_only_stands_down_for_the_two_sets` 的翻译版，而且更强：
    它是按「方法 + 路径」比的，不像老的 `_store_guard(path)` 只看路径
    （handoff §8 记的那笔债，迁到 per-route 之后自动还掉）。

    **它拦的是这一段最容易犯、而且测试全绿的错**：给自管锁那三条打
    `@store_guard`。那样锁会重新罩住整个请求，一次导入又能冻住整站——页面正常、
    `/docs` 里路由一条不少，只有真去导一个大 playlist 才会发现（spec §5 的警告）。
    """
    got = {key: deps.lock_shape(route.endpoint) for key, route in _registered().items()}

    missing = sorted(k for k, v in got.items() if v is None)
    assert not missing, f"这些路由没有锁形态标记（三个装饰器必须挑一个）：{missing}"

    assert got == SPEC_TABLE, {
        "只在实现里": sorted(set(got) - set(SPEC_TABLE)),
        "只在 spec 表里": sorted(set(SPEC_TABLE) - set(got)),
        "形态对不上": {k: (got[k], SPEC_TABLE[k]) for k in set(got) & set(SPEC_TABLE)
                        if got[k] != SPEC_TABLE[k]},
    }


def test_full_lock_routes_actually_wrap_the_handler():
    """`@store_guard` 是唯一**真的加锁**的那个，它必然包了一层。

    `@self_locked` / `@unlocked` 是纯标记，原样返回函数。所以「标了全程锁却没有
    wrapper」= 有人把 `store_guard` 也写成了纯标记，那把全程锁那 12 条全变成了
    无锁——丢失更新，没有任何痕迹（`app/api/deps.py` 的第二条警告）。
    """
    for key, route in _registered().items():
        shape = deps.lock_shape(route.endpoint)
        wrapped = hasattr(route.endpoint, "__wrapped__")
        if shape == FULL:
            assert wrapped, f"{key} 标了全程锁却没有真的把 handler 罩起来"
        else:
            assert not wrapped, f"{key} 是纯标记，不该包一层"


def test_every_route_in_the_spec_table_is_registered():
    """应用路由必须逐条登记在 `SPEC_TABLE`，`/static` 挂载单独检查。

    §6 点名的迁移风险就是「路由是一条条手抄的，容易漏掉某个 `if path ==` 分支」。
    """
    assert set(_registered()) == set(SPEC_TABLE)

    # 第 3 行：`/static/<rel>` 是 StaticFiles 挂载，没有 endpoint，单独查。
    mounts = [r for r in asgi_app.routes if isinstance(r, Mount) and r.path == "/static"]
    assert len(mounts) == 1, [getattr(r, "path", None) for r in asgi_app.routes]


def test_routers_are_registered_before_the_bare_path_fallback():
    """`/{rel:path}` 匹配一切。router 挂晚了，`GET /api/state` 会去 static 目录里
    找一个叫 `api/state` 的文件（404），而不是进 handler。"""
    paths = [getattr(r, "path", None) for r in asgi_app.routes]
    assert paths[-1] == "/{rel:path}", paths

    with Boot() as srv:
        status, body = srv.request("GET", "/api/state")
        assert status == 200, (status, body)
        assert "schedule" in body, sorted(body)

        status, body = srv.request("GET", "/api/nope")
        assert status == 404 and body == {"error": "not found"}, (status, body)


# ---------------------------------------------------------------------------
# 2. 锁真的按那个形态在跑（`tests/test_lock_hoisting.py` 的探针，搬到新壳上）
# ---------------------------------------------------------------------------


def test_import_does_not_hold_the_lock_while_enriching():
    with Boot() as srv:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [dict(v) for v in videos]

        body = {"videos": [{"id": "yt:new", "title": "新课", "durationSec": 120}]}
        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = srv.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert seen == [True], "import held the store lock across the enrich"


def test_enrich_durations_does_not_hold_the_lock_while_enriching():
    with Boot() as srv:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = srv.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, payload
        assert seen == [True], "enrich-durations held the store lock across the enrich"


def test_a_full_lock_route_still_holds_the_lock_end_to_end():
    """自管锁那三条的反面：PATCH 是全程锁，写入期间探针必须**拿不到**锁。

    锁形态标记只是个属性——标了 `@store_guard` 而装饰器没真加锁，对表那条断言
    照样绿。这条是拦那种情况的。
    """
    with Boot() as srv:
        seen: list[bool] = []
        real_save = models.save_store

        def watching_save(store, user_id, path=None):
            if not seen:
                seen.append(_lock_is_free(timeout=0.3))
            return real_save(store, user_id, path)

        with patched(days_routes, "save_store", watching_save):
            status, payload = srv.request("PATCH", "/api/days/2026-08-01", {"note": "hi"})
        assert status == 200, payload
        assert seen == [False], "PATCH no longer holds the store lock while writing"
        assert srv.store()["days"]["2026-08-01"]["note"] == "hi"


def test_parse_still_reads_the_store_without_waiting_for_the_lock():
    """`/api/parse` 是无锁的，别人持着锁它也得立刻返回。

    它 shell out 给 yt-dlp、可以跑几分钟，而且从头到尾不写 store。让它去等锁，
    「导入的时候页面还能用」就没了。
    """
    with Boot() as srv:
        def fake_parse(url, library=None):
            return {"type": "video", "title": "t", "url": url, "videos": []}

        lock = models.store_lock()
        assert lock.acquire(timeout=5), "could not take the store lock to set up"
        try:
            with patched(library_routes, "parse_or_library", fake_parse):
                status, body = srv.request(
                    "POST",
                    "/api/parse",
                    {"url": "https://youtu.be/x", "enrichDurations": False},
                    timeout=5,
                )
        finally:
            lock.release()
        assert status == 200, body
        assert body["title"] == "t", body


# ---------------------------------------------------------------------------
# 3. 行为：慢调用跑完之后写回去的是**合并**，不是那份陈旧快照（spec §9 的 TOCTOU）
# ---------------------------------------------------------------------------


def test_enrich_keeps_an_edit_made_during_the_wait():
    """有人在 enrich 期间改了标题。合并不许把它撤销。"""
    with Boot() as srv:
        def slow_enrich(videos, limit=None):
            # stand in for another request arriving while we are on the network
            s = models.load_store(models.owner_user_id())
            s["library"]["videos"]["yt:a1"]["title"] = "改过的标题"
            s["days"].setdefault("2026-08-01", {"date": "2026-08-01"})["note"] = "并发写"
            models.save_store(s, models.owner_user_id())
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, body = srv.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, body
        assert body["enrichStats"] == {"requested": 2, "withDuration": 2}, body

        store = srv.store()
        assert store["library"]["videos"]["yt:a1"]["title"] == "改过的标题", store
        assert store["library"]["videos"]["yt:a1"]["durationSec"] == 300, store
        assert store["days"]["2026-08-01"]["note"] == "并发写", store["days"]


def test_enrich_does_not_resurrect_a_video_deleted_during_the_wait():
    with Boot() as srv:
        def slow_enrich(videos, limit=None):
            s = models.load_store(models.owner_user_id())
            del s["library"]["videos"]["yt:a2"]
            models.save_store(s, models.owner_user_id())
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, body = srv.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, body

        videos = srv.store()["library"]["videos"]
        assert "yt:a2" not in videos, sorted(videos)
        assert videos["yt:a1"]["durationSec"] == 300, videos["yt:a1"]


def test_import_keeps_an_edit_made_during_the_wait():
    """两段式的意义：import 在 enrich **之后**才 `load_store()`，而不是把开头那份
    快照写回去。合成一个函数就会红在这里。"""
    with Boot() as srv:
        def slow_enrich(videos, limit=None):
            s = models.load_store(models.owner_user_id())
            s["days"].setdefault("2026-08-01", {"date": "2026-08-01"})["note"] = "并发写"
            models.save_store(s, models.owner_user_id())
            return [dict(v) for v in videos]

        body = {
            "playlist": {"id": PLAYLIST_A, "title": "FORGE"},
            "videos": [
                {
                    "id": "yt:new",
                    "title": "新课",
                    "url": "https://youtu.be/new",
                    "durationSec": 120,
                }
            ],
        }
        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = srv.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert payload["importStats"]["count"] == 1, payload["importStats"]

        store = srv.store()
        assert store["days"]["2026-08-01"]["note"] == "并发写", store["days"]
        assert "yt:new" in store["library"]["videos"], sorted(store["library"]["videos"])
        assert store["library"]["playlists"][PLAYLIST_A]["videoIds"][-1] == "yt:new", \
            store["library"]["playlists"][PLAYLIST_A]


# ---------------------------------------------------------------------------
# 4. `DayPatch` 的 `exclude_unset` —— 整次迁移最容易静默毁数据的一处
# ---------------------------------------------------------------------------


def test_patching_only_the_note_leaves_the_rest_of_the_day_alone():
    """只发 `{"note": "..."}` 的 PATCH，当天的 `status` / `mainOverrideVideoId` /
    `extras` / `courseCount` 必须**一个都不变**。

    少了 `model_dump(exclude_unset=True)`，没传的字段全是 `None`，这一次 PATCH
    会把 extras 清空、把 status 抹掉——不报错、不冲突、没有任何痕迹（spec §7.1）。
    """
    with Boot() as srv:
        store = srv.store()
        store["days"][DAY] = {
            "date": DAY,
            "plan": {"kind": "rest", "slots": [], "turns": 1, "restReason": "腰疼",
                     "manual": True},
            "extras": [{"videoId": "yt:a1", "title": "A1", "durationSec": 600}],
            "completed": False,
            "completedAt": None,
            "note": "旧备注",
        }
        models.save_store(store, models.owner_user_id())

        status, payload = srv.request("PATCH", f"/api/days/{DAY}", {"note": "新备注"})
        assert status == 200, payload

        day = srv.store()["days"][DAY]
        assert day["note"] == "新备注", day
        assert day["plan"] == {"kind": "rest", "slots": [], "turns": 1, "restReason": "腰疼",
                               "manual": True}, day
        assert [e.get("videoId") for e in day["extras"]] == ["yt:a1"], day["extras"]


def test_patch_takes_an_explicit_null_as_a_value():
    """`null` 和「没传」必须区分得开：`mainOverrideVideoId: null` 是「清掉改主课视频」，
    不是「别动它」。（P6 之前这条钉的是 `consumeTrack: null`，那个字段删了。）"""
    with Boot() as srv:
        srv.request("PATCH", f"/api/days/{DAY}", {"mainOverrideVideoId": "yt:a2"})
        assert srv.store()["days"][DAY]["plan"]["slots"][0]["videoId"] == "yt:a2"

        status, payload = srv.request("PATCH", f"/api/days/{DAY}", {"note": "x"})
        assert srv.store()["days"][DAY]["plan"]["slots"][0]["videoId"] == "yt:a2"

        status, payload = srv.request(
            "PATCH", f"/api/days/{DAY}", {"mainOverrideVideoId": None}
        )
        assert status == 200, payload
        assert "plan" not in srv.store()["days"][DAY]


def test_patch_fields_are_applied_in_order_not_alphabetically():
    """`status` 先落、`completed` 再覆盖它。一次发全套的结果必须和老壳逐字段等价
    （前端「休息」一次就发 `status` / `restReason` / `completed` 三个）。"""
    with Boot() as srv:
        status, payload = srv.request(
            "PATCH",
            f"/api/days/{DAY}",
            {"status": "planned", "restReason": "", "completed": True},
        )
        assert status == 200, payload
        day = srv.store()["days"][DAY]
        # completed=True 把 status 从 planned 顶成 completed
        assert find_day(build_schedule(srv.store()), DAY)["status"] == "completed", day
        assert day["completed"] is True and day["completedAt"], day

        # 反过来：completed=False 又把它退回 planned
        srv.request("PATCH", f"/api/days/{DAY}", {"completed": False})
        day = srv.store()["days"][DAY]
        assert find_day(build_schedule(srv.store()), DAY)["status"] == "planned", day
        assert day["completedAt"] is None, day


def test_patch_rejects_an_illegal_date_without_creating_a_day():
    """非法日期要 400。凭空造出来的 `days[]` 键日历永远不读——那是看不见的垃圾，
    不是看得见的错误（`app/server.py:427-429`）。"""
    with Boot() as srv:
        status, body = srv.request("PATCH", "/api/days/2026-13-99", {"note": "x"})
        assert status == 400, (status, body)
        assert "日期格式不对" in body["error"], body
        assert "2026-13-99" not in srv.store()["days"]


def test_course_count_out_of_range_is_400_chinese():
    """越界照旧是 400 + 中文 + `error` 键（不是 422、不是 `detail`）。"""
    with Boot() as srv:
        for bad in (0, 11, "abc"):
            status, body = srv.request(
                "PATCH", f"/api/days/{DAY}", {"courseCount": bad}
            )
            assert status == 400, (bad, status, body)
            assert set(body) == {"error"}, (bad, body)
            assert any("一" <= ch <= "鿿" for ch in body["error"]), (bad, body)
        assert "plan" not in srv.store()["days"].get(DAY, {})

        status, body = srv.request("PATCH", f"/api/days/{DAY}", {"courseCount": 10})
        assert status == 200, body
        assert len(srv.store()["days"][DAY]["plan"]["slots"]) == 10


def test_add_extra_twice_is_409_and_writes_nothing():
    with Boot() as srv:
        status, payload = srv.request(
            "PATCH", "/api/days/2026-08-01", {"addExtra": {"videoId": "yt:a1"}}
        )
        assert status == 200, payload

        status, body = srv.request(
            "PATCH", "/api/days/2026-08-01", {"addExtra": {"videoId": "yt:a1"}}
        )
        assert status == 409, (status, body)
        assert body == {"error": "该视频已加练"}, body
        assert len(srv.store()["days"]["2026-08-01"]["extras"]) == 1


# ---------------------------------------------------------------------------
# 5. 其余路由的端到端形状
# ---------------------------------------------------------------------------


def test_read_routes_answer_with_the_shape_the_frontend_expects():
    with Boot() as srv:
        status, body = srv.request("GET", "/api/state")
        assert status == 200 and body["today"], body.keys()
        for key in ("store", "schedule", "playlistProgress", "todayRow", "reviewWeeks",
                    "reviewMonths", "auth"):
            assert key in body, (key, sorted(body))

        status, body = srv.request("GET", "/api/schedule")
        assert status == 200 and isinstance(body["schedule"], list), body

        status, body = srv.request("GET", "/api/review/weeks?n=3")
        assert status == 200 and len(body["weeks"]) == 3, body

        status, body = srv.request("GET", "/api/store/export")
        assert status == 200 and "playlists" in body["store"]["library"], sorted(body)


def test_store_export_carries_the_whole_store_not_just_the_right_shape():
    """`GET /api/store/export` 是**唯一幸存的用户数据导出路径**——P3-0 删掉
    `POST /api/store/import` 之后，跑过导出内容的
    `test_store_export_then_import_round_trips` 也跟着没了，只剩上面那条
    形状断言。

    形状断言抓不到导出这一路最要命的三类错：**少导了一张表**、**导出的是空壳**、
    **导出的是别人的数据**。这条把三张表（library / days / settings）的
    关键内容逐项钉在种子上，所以三类错都会红。

    P3 要把这条路由改成「按用户作用域」，改的时候这条测试就是那面照妖镜：
    作用域写错、少 join 一张表、回退成默认空 store，都在这里现形。

    不做 round-trip：import 已经删了，**不要为了测试把它加回来**。
    """
    with Boot() as srv:                      # seed_two_videos：library（两个跟练中的片单）
        # 种子的 days 是空的。先端到端写出一天来，三张表才都有真东西可比，
        # 顺带证明导出读的是**当前**的库，不是启动时的快照。
        status, payload = srv.request(
            "PATCH",
            "/api/days/2026-08-01",
            {"note": "导出要带上这句", "addExtra": {"videoId": "yt:a1"}},
        )
        assert status == 200, payload

        status, body = srv.request("GET", "/api/store/export")
        assert status == 200, body
        assert sorted(body) == ["store"], sorted(body)
        exported = body["store"]

        # 一张表都不许少（少导一张 → 这里红）
        assert "tracks" not in exported, sorted(exported)      # P6 删了轨道
        for table in ("settings", "library", "days"):
            assert table in exported, sorted(exported)
            assert exported[table], f"{table} 导出成了空壳：{exported[table]!r}"

        # library：种子那两条，逐字段
        videos = exported["library"]["videos"]
        assert sorted(videos) == ["yt:a1", "yt:a2"], sorted(videos)
        assert videos["yt:a1"]["title"] == "A1", videos["yt:a1"]
        assert videos["yt:a1"]["durationSec"] == 600, videos["yt:a1"]
        assert videos["yt:a1"]["keywords"] == ["原始"], videos["yt:a1"]
        # yt:a2 没被上面那次加练碰过，所以种子里的 url 逐字还在
        # （yt:a1 的 url 会被 addExtra 归一成 watch?v= 写回库里，那是既有行为）
        assert videos["yt:a2"]["url"] == "https://youtu.be/a2", videos["yt:a2"]
        # enrich 的用例靠这个 None 有东西可填——导出不许顺手替它编一个数
        assert videos["yt:a2"]["durationSec"] is None, videos["yt:a2"]

        # playlists：两个片单都在，视频、跟练开关原样（P6 之前这里是两条轨道的队列）
        playlists = exported["library"]["playlists"]
        assert sorted(playlists) == ["yt:PLA", "yt:PLB"], sorted(playlists)
        assert playlists["yt:PLA"]["videoIds"] == ["yt:a1", "yt:a2"], playlists["yt:PLA"]
        assert playlists["yt:PLA"]["title"] == "FORGE", playlists["yt:PLA"]
        assert playlists["yt:PLA"]["following"] is True, playlists["yt:PLA"]
        assert playlists["yt:PLB"]["videoIds"] == [], playlists["yt:PLB"]

        # days：刚写进去的那天，备注和加练都要带出来
        # P5-A：开练日到昨天的日子会被固定，没有记录的那些天多出只有
        # `date` + `settled` 两个键的记录（P5 spec §4.1）。它们不是这次写出来的那天。
        written = sorted(d for d, rec in exported["days"].items()
                         if set(rec) - {"date", "plan"})
        assert written == ["2026-08-01"], written
        day = exported["days"]["2026-08-01"]
        assert day["note"] == "导出要带上这句", day
        assert [(e.get("videoId") or e.get("id")) for e in day["extras"]] == ["yt:a1"], day
        assert day["extras"][0]["title"] == "A1", day["extras"][0]

        # settings + version：默认值也是用户数据，丢了同样是丢数据
        assert exported["settings"]["startDate"] == "2026-07-24", exported["settings"]
        assert exported["settings"]["playlistOrder"] == ["yt:PLB", "yt:PLA"], exported["settings"]
        assert exported["version"] == models.STORE_VERSION, exported["version"]

        # 收口：导出的就是库里那一份，一字不差。上面漏钉的字段由这条兜住，
        # 「导出的是别人的数据」也在这条上红。
        assert exported == srv.store(), {
            "只在导出里": sorted(set(exported) - set(srv.store())),
            "只在库里": sorted(set(srv.store()) - set(exported)),
        }


def test_swap_and_complete_round_trip():
    with Boot() as srv:
        status, payload = srv.request("POST", "/api/days/complete", {"date": DAY})
        assert status == 200, payload
        day = srv.store()["days"][DAY]
        assert day["completed"] is True, day
        assert find_day(build_schedule(srv.store()), DAY)["status"] == "completed", day

        # 两种日期写法都要收（`app/server.py:371-372` 的兜底）
        status, payload = srv.request(
            "POST", "/api/days/swap", {"date_a": DAY, "date_b": NEXT_DAY}
        )
        assert status == 200, payload
        status, payload = srv.request(
            "POST", "/api/days/swap", {"dateA": DAY, "dateB": NEXT_DAY}
        )
        assert status == 200, payload

        status, body = srv.request("POST", "/api/days/swap", {"dateA": "nope", "dateB": "x"})
        assert status == 400 and "error" in body, (status, body)


def test_login_unlocks_the_guarded_routes_and_logout_locks_them_again():
    """顺带钉住 `payload["auth"]` 用的是**真实 token**：`state_payload` 里填的是
    `auth_status(None)` 占位，handler 不覆盖的话登录状态永远显示未登录
    （`app/server.py:276`）。"""
    with Boot(password="hunter2") as srv:
        status, body = srv.request("GET", "/api/state")
        assert status == 401, (status, body)
        assert body == {"error": "未登录", "authRequired": True}, body

        # 未登录也必须问得到「要不要登录」
        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200, body
        assert body == {
            "authRequired": True,
            "authenticated": False,
            "providers": [],
            "ownerLoginEnabled": True,
            "registrationMode": "open",
            "smsEnabled": False,
            "smsPaused": False,
            "xhsEnabled": False,
            "identities": [],
        }, body

        status, body = srv.request("POST", "/api/auth/login", {"password": "nope"})
        assert status == 401 and body == {"error": "密码错误"}, (status, body)

        status, headers, raw = srv.raw("POST", "/api/auth/login", {"password": "hunter2"})
        assert status == 200, raw
        cookie = {k.lower(): v for k, v in headers.items()}["set-cookie"]
        assert cookie.startswith("fb_session="), cookie
        for part in ("Path=/", "HttpOnly", "SameSite=Lax", "Max-Age="):
            assert part in cookie, cookie
        token = cookie.split(";")[0].split("=", 1)[1]

        head = {"Cookie": f"fb_session={token}"}
        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, (status, body)
        assert body["auth"] == {"authRequired": True, "authenticated": True}, body["auth"]

        status, headers, _ = srv.raw("POST", "/api/auth/logout", {}, headers=head)
        assert status == 200
        assert "Max-Age=0" in {k.lower(): v for k, v in headers.items()}["set-cookie"]

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 401, (status, body)


def test_disabling_owner_login_rejects_the_correct_password_and_keeps_the_gate():
    with patch.dict("os.environ", {"FORGEBOARD_OWNER_LOGIN_ENABLED": "0"}), Boot(password="hunter2") as srv:
        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200 and body["ownerLoginEnabled"] is False, (status, body)

        status, headers, _ = srv.raw("POST", "/api/auth/login", {"password": "hunter2"})
        assert status == 401, status
        assert "set-cookie" not in {key.lower() for key in headers}, headers

        status, body = srv.request("GET", "/api/state")
        assert status == 401 and body["authRequired"] is True, (status, body)

        with patch.dict("os.environ", {"FORGEBOARD_PASSWORD": ""}):
            status, body = srv.request("GET", "/api/state")
            assert status == 401 and body["authRequired"] is True, (status, body)


def test_parse_still_needs_a_login_even_though_it_needs_no_lock():
    """**spec §5 第 13 行和 §6 与代码对不上，这里按代码走。**

    那两处写「`/api/parse` 鉴权 = 否」，但老壳的豁免表 `PUBLIC_PREFIXES`
    （`app/server.py:65-68`）只有 status 和 login 两条，`/api/parse` 照常在
    `:311` 被拦（实测未登录 → 401）。spec 多半把「无锁集合」`UNLOCKED_API`
    当成了「公开集合」——**锁形态和鉴权是两回事**：`/api/parse` 是「不写 store
    所以不要锁」，不是「谁都能用」。按 spec 写等于把一个能触发 yt-dlp 的接口
    敞在公网上，所以 D1「同样行为」在这里压过 spec 的字面。
    """
    with Boot(password="hunter2") as srv:
        def fake_parse(url, library=None):
            raise AssertionError("未登录就不该跑到解析")

        with patched(library_routes, "parse_or_library", fake_parse):
            status, body = srv.request(
                "POST", "/api/parse", {"url": "https://youtu.be/x", "enrichDurations": False}
            )
        assert status == 401, (status, body)
        assert body == {"error": "未登录", "authRequired": True}, body

        for path in ("/api/library/import", "/api/library/enrich-durations"):
            status, body = srv.request("POST", path, {})
            assert status == 401, (path, status, body)
            assert body["authRequired"] is True, (path, body)


def test_no_route_writes_a_legacy_day_key():
    """Review Focus 第 2 条：写回一个旧字段（或者加练上的 `takesTurn`），下次读取就会触发
    v9 重跑（`app/migrations.has_legacy_day_fields`）。每一条写日子的路由走一遍。"""
    from app.plan import LEGACY_DAY_KEYS

    later = (date.today() + timedelta(days=32)).isoformat()
    with Boot() as srv:
        for body in ({"status": "rest", "restReason": "外出", "completed": False},
                     {"restReason": "出差"},
                     {"status": "planned", "restReason": ""},
                     {"overrideVideo": {"id": "yt:a1", "title": "A1"},
                      "mainOverrideVideoId": "yt:a1"},
                     {"mainOverrideVideoId": None},
                     {"courseCount": 2},
                     {"courseCount": 1},
                     {"note": "hi"},
                     {"extras": [{"videoId": "yt:a2", "id": "yt:a2", "title": "A2",
                                  "takesTurn": True}]},
                     {"completed": True},
                     {"completed": False},
                     {"restoreAuto": True}):
            status, payload = srv.request("PATCH", f"/api/days/{DAY}", body)
            assert status == 200, (body, payload)
        status, payload = srv.request("PATCH", f"/api/days/{later}", {"trainWithPreviousDay": True})
        assert status == 200, payload
        status, payload = srv.request("POST", "/api/days/complete", {"date": DAY})
        assert status == 200, payload
        status, payload = srv.request("POST", "/api/days/swap", {"dateA": DAY, "dateB": later})
        assert status == 200, payload
        status, payload = srv.request("POST", "/api/days/insert", {"from": later, "to": DAY})
        assert status == 200, payload
        for ds, rec in srv.store()["days"].items():
            assert not set(rec) & set(LEGACY_DAY_KEYS), (ds, rec)
            assert not any("takesTurn" in e for e in rec.get("extras") or []), (ds, rec)
