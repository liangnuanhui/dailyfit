"""P5 spec §9：把「会不会波及过去」写成一张表。

P4 五期的问题是：每一个新的写操作，都要靠**有人记得**去问一句「会不会波及过去」。
五次里有一次（P4-A 导入新片单，38/63 天被改写）没人问，上了线。

这里每一条注册的路由都必须在 `LEAK_TABLE` 里登记至少一个探针。探针在一份真实形状
的 store 上执行一次，然后断言：

    已固定的日子一格都不变——固定记录逐字节相同、每一天排到的课逐格相同。

`test_every_registered_route_has_a_probe` 枚举**真正注册**的路由（和
`tests/test_api_routes.py` 的 `SPEC_TABLE` 是同一个来源），**表里没登记的路由直接
失败**。所以以后新加的写操作，不登记过不了测试，登记了就必然被探针测过。

读路由、登录路由、静态文件也登记：它们不写 store，但「不写」本身就是要验的东西
（`GET /api/state` 就会顺带 `save_store`，`app/payloads.py`）。

spec §1.2（P4 那五道闸各自拦的操作）和 §1.3（回头改某一个过去的日子）里每一个
实测过的操作，都是下面的一行，行名里带着出处。

**只允许动的那一天**：打卡、备注、加练、改主课视频这几件事，spec §6 允许它们改
**被操作的那一天本身**的记录。探针用 `allow=` 点名那一天，其他已固定的日子照样
逐字节比。计划类操作在已固定的日子上必须 409（请求体不合法的 400），并且整份 store
一个字节都不许变。

**P6**：轨道路由和「补回」删了，表里跟着去掉；新增的 `PATCH /api/playlists/{pid}` 登记了
开关跟练、改勾选。P6-A 验收 §11 第 4 条点名的每一种操作（开关跟练、改排列、改勾选、
休息、改主课视频、交换）都是表里的一行，而且带着 `_future_course_changed`：探针必须
**真的改到了未来**，才证明「过去一格不变」不是因为什么都没做。
"""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
from typing import Any, Callable

from app import db, models, oauth_wechat, oauth_xiaohongshu, sms_auth, webhooks
from app.api import library as library_routes
from app.plan import is_recorded, plan_of
from app.schedule import build_schedule
from tests.boot import Boot, patched
from tests.test_api_routes import _registered
from tests.test_mcp_oauth import TEST_REDIRECT
from tests.test_settle_past import real_shaped

TODAY = date.today()


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


# real_shaped() 的形状（开练日 = 30 天前，s = -30）：
PAST_WORKOUT = _d(-20)          # 普通训练日、没打卡（= P5 spec §1.3 的 08-01）
PAST_WORKOUT_2 = _d(-18)        # 另一个普通训练日
PAST_REST = _d(-29)             # 休息（= P5 spec §1.3 的 07-25）
PAST_CHECKED = _d(-28)          # 打过卡的训练日
FUTURE, FUTURE_2 = _d(3), _d(4)

NEW_VIDEO = {"id": "yt:new", "title": "NEW", "durationSec": 900}
PLA, PLB, PLR = "yt%3APLA", "yt%3APLB", "yt%3APLR"


class Probe:
    """一次请求 + 期望。`allow` = spec §6 允许改动的那一天（它自己的记录）。"""

    def __init__(self, name: str, method: str, path: str | Callable[[dict], str],
                 body: Any = None, *, status: int | None = 200,
                 allow: str | None = None,
                 check: Callable[[dict, dict], None] | None = None,
                 patch: tuple | None = None,
                 headers: Callable[[], dict[str, str]] | None = None,
                 seed: Callable[[], dict] | None = None):
        self.name, self.method, self.path, self.body = name, method, path, body
        self.status, self.allow, self.check, self.patch = status, allow, check, patch
        self.headers = headers
        self.seed = seed        # 默认 `real_shaped()`；要特殊形状的过去时换一份


def _override_only_that_day(before: dict, after: dict) -> None:
    """改主课视频：只改这一天的记录（P5 spec §6）。"""
    slot = plan_of(after["days"][PAST_WORKOUT])["slots"][0]
    assert slot["videoId"] == "yt:new", slot
    old = plan_of(before["days"][PAST_WORKOUT])["slots"][0]
    assert {**slot, "videoId": old["videoId"]} == old


def _future_course_changed(day: str):
    """探针能过，不能是因为它什么都没做：从 `day` 起两周里至少有一天的课真的变了。"""
    def check(before: dict, after: dict) -> None:
        def courses(store):
            return [(r["date"], r.get("kind"),
                     tuple((m.get("video") or {}).get("id") for m in r.get("mains") or []))
                    for r in build_schedule(store) if day <= r["date"] < _d(14)]
        assert courses(after) != courses(before), f"{day} 起的课一节没变，探针什么都没测到"
    return check


def _display_only(what: str, read: Callable[[dict], Any]):
    """只改显示的写：**证明它真的写进去了，而且一节课都没挪。**

    改名（`displayName`）和「引导展开过了」（`rotationHintSeen`）按设计不动任何一节课，
    所以 `_future_course_changed` 对它们用不上——那条检查问的是「未来变了没有」，
    这两个写路由的正确答案恰恰是「没变」。换成一对更严的：写的那个字段**确实变了**
    （不是什么都没做），而从今天起两周的课**一节都没变**（不是偷偷改了排课）。
    """
    def check(before: dict, after: dict) -> None:
        assert read(before) != read(after), f"{what} 没写进去，探针什么都没测到"

        # 比**整张**日历，不是前两周：取消勾选一节还没轮到的课，前两周可能一节都不变，
        # 那样这条检查就成了摆设（真拿这个变异试过）。
        def courses(store):
            return [(r["date"], r.get("kind"),
                     tuple((m.get("video") or {}).get("id") for m in r.get("mains") or []))
                    for r in build_schedule(store)]
        assert courses(after) == courses(before), f"{what} 居然挪了课"
    return check


def _still_settled(day: str):
    def check(before: dict, after: dict) -> None:
        assert is_recorded(after["days"][day]), f"{day} 取消打卡后不再固定了"
    return check


# 「放在前一天训练」挪进钉死日子的占位加练（`takesTurn`），落在一个真正过去、打过卡的
# 训练日上。那一天固定时 `settled.turns` 已经把它算进去了。
PAST_MOVED_IN = _d(-14)


def _with_a_moved_in_extra_in_the_past() -> dict:
    store = real_shaped()
    store["days"][PAST_MOVED_IN] = {
        "date": PAST_MOVED_IN, "status": "completed", "completed": True,
        "completedAt": f"{PAST_MOVED_IN}T09:00:00",
        "extras": [{"videoId": "yt:b39", "id": "yt:b39", "title": "B39",
                    "durationSec": 600, "takesTurn": True}],
    }
    return store


def _moved_in_extra_deleted_and_future_kept(before: dict, after: dict) -> None:
    """删掉了那条加练（探针真的做了事），它那天的固定记录一格不变，未来的轮转一格不错。

    未来比的是每一天轮到哪个片单、占几个位置，不是哪一节：那条加练删了，就是那天没练
    `yt:b39`，它在后面某一遍里重新排回来是对的（和删任何一条过去的加练一样）。
    `settled.turns` 被减掉的话，从今天起每一天轮到的片单都错开一位——这里咬的是那个。
    """
    assert plan_of(before["days"][PAST_MOVED_IN])["turns"] == 2, before["days"][PAST_MOVED_IN]
    assert after["days"][PAST_MOVED_IN]["extras"] == [], after["days"][PAST_MOVED_IN]
    assert plan_of(after["days"][PAST_MOVED_IN]) == plan_of(before["days"][PAST_MOVED_IN])

    def rotation(store: dict) -> list[tuple]:
        return [(r["date"], r.get("kind"), r.get("turns"),
                 tuple(m.get("playlistId") for m in r.get("mains") or []))
                for r in build_schedule(store) if r["date"] >= _d(0)]
    assert rotation(after) == rotation(before)


def _fake_parse(url, library=None):
    return {"type": "video", "title": "t", "url": url, "videos": []}


def _fake_enrich(videos, limit=None):
    return [{**v, "durationSec": 321} for v in videos]


# P7-A：同步那条路由的探针要打的是**真的删东西**那一趟。`real_shaped()` 的 `yt:PLB`
# 有 40 节（`yt:b1` … `yt:b40`，标题 `YT:BN`、`dayLabel` = N），这份假 YouTube：
#
#   * 少了 `yt:b40` —— YouTube 上没有了，被移出 `videoIds`（片库记录保留）；
#   * 多了 `yt:bnew` —— 接到末尾；
#   * `yt:b1` 改了标题，而且新标题里**没有 Day 数字** —— 重新抽一次 `dayLabel` 得到
#     `None`，于是它从队头挪到队尾。这就是 `_future_course_changed` 要的那半：
#     不这么设计，一个 40 节的片单只在尾巴上加减，前两周一节课都不会变，那条检查
#     就成了摆设（P6-B 的 `_display_only` 踩过同一个坑）。
#   * 其余每一节的标题 / 时长和片库里**一模一样** —— 「两边都有但没变」不该被算成
#     一次更新。
#
# 移除 1 节远低于 `bulk_removal_limit(40)` = 20，所以不需要 `allowBulkRemovals`。
def _fake_sync_parse(url):
    ids = [f"yt:b{i}" for i in range(1, 40)] + ["yt:bnew"]
    titles = {"yt:b1": "改过的标题，这次没有 Day 数字", "yt:bnew": "Day 99 新接进来的"}
    return {
        "type": "playlist",
        "playlistId": "yt:PLB",
        "title": "HIIT",
        "url": url,
        "videos": [
            {"id": vid, "title": titles.get(vid, vid.upper()), "durationSec": 600}
            for vid in ids
        ],
    }


def _sync_removed_b40(before: dict, after: dict) -> None:
    """同步**真的**把 `yt:b40` 移出了片单，而它的片库记录还在（spec §3.2.1）。"""
    pl = after["library"]["playlists"]["yt:PLB"]
    assert "yt:b40" not in pl["videoIds"], pl["videoIds"][-3:]
    assert "yt:b40" in after["library"]["videos"], "片库里那条记录被删了，已固定的日子要靠它"
    assert "yt:bnew" in pl["videoIds"], "新增那一节没接进来，探针什么都没测到"
    b1 = after["library"]["videos"]["yt:b1"]
    assert b1["title"] == "改过的标题，这次没有 Day 数字", b1
    assert b1["dayLabel"] is None, "标题变了没有重新抽 Day 数字（spec §3.2 第二行）"
    assert pl["lastSync"]["removed"] == 1, pl["lastSync"]
    assert pl["lastSync"]["updated"] == 1, pl["lastSync"]


def _sync_wrote_nothing(before: dict, after: dict) -> None:
    """dry-run：片库**一个字节都不改**，连「上次检查」都不写（spec §6.1）。

    比的是 `store["library"]`，不是整份 store：`state_payload` 对**任何**请求都会
    先 `hydrate_store_extras` 一次，把加练缺的 `url` / `keywords` 补齐再落盘
    （`app/payloads.py`）。那次写和同步没关系，`GET /api/state` 那条探针也会触发
    它。这里要证的是「dry-run 没动片单和片库」，所以就比那一块。
    """
    assert after["library"] == before["library"], "dry-run 改了片库"


# ---------------------------------------------------------------------------
# 表：每条注册的路由 → 探针。**加路由必须在这里登记。**
# ---------------------------------------------------------------------------

HOOK = {"url": "https://example.org/workout", "events": ["workout.completed"]}


def _new_hook_path(_store: dict) -> str:
    with closing(db.connect(models.DB_PATH)) as conn:
        hook = webhooks.create_webhook(conn, models.owner_user_id(), **HOOK)
    return f"/api/integrations/webhooks/{hook['id']}"


def _new_token() -> dict:
    with closing(db.connect(models.DB_PATH)) as conn:
        return webhooks.create_api_token(conn, models.owner_user_id(), name="probe")


def _agent_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_new_token()['token']}"}


LEAK_TABLE: dict[tuple[str, str], list[Probe]] = {
    ("GET", "/api/demo/state"): [Probe("演示", "GET", "/api/demo/state")],
    ("GET", "/api/library/starters"): [Probe("入门片单", "GET", "/api/library/starters")],
    ("POST", "/api/library/starters/{starter_id}/import"): [
        Probe("导入入门片单", "POST", "/api/library/starters/starter:home-beginner-7d/import",
              check=_future_course_changed(_d(0)))],
    ("GET", "/api/exercises"): [Probe("动作库", "GET", "/api/exercises")],
    ("GET", "/api/exercises/recommend"): [
        Probe("动作推荐", "GET", "/api/exercises/recommend")],
    ("GET", "/api/metrics"): [Probe("体征", "GET", "/api/metrics")],
    ("PUT", "/api/metrics/{date_str}"): [
        Probe("记录体重", "PUT", f"/api/metrics/{PAST_WORKOUT}", {"weightKg": 60})],
    ("DELETE", "/api/metrics/{date_str}"): [
        Probe("删除体重", "DELETE", f"/api/metrics/{PAST_WORKOUT}")],
    ("GET", "/api/coach/weekly"): [Probe("周报", "GET", "/api/coach/weekly")],
    ("GET", "/api/integrations/webhooks"): [
        Probe("查询 Webhook", "GET", "/api/integrations/webhooks")],
    ("POST", "/api/integrations/webhooks"): [
        Probe("创建 Webhook", "POST", "/api/integrations/webhooks", HOOK)],
    ("DELETE", "/api/integrations/webhooks/{webhook_id}"): [
        Probe("删除 Webhook", "DELETE", _new_hook_path)],
    ("GET", "/api/integrations/tokens"): [
        Probe("查询令牌", "GET", "/api/integrations/tokens")],
    ("POST", "/api/integrations/tokens"): [
        Probe("创建令牌", "POST", "/api/integrations/tokens", {"name": "test"})],
    ("DELETE", "/api/integrations/tokens/{token_id}"): [
        Probe("吊销令牌", "DELETE", lambda _: f"/api/integrations/tokens/{_new_token()['id']}")],
    ("PATCH", "/api/integrations/tokens/{token_id}"): [
        Probe("重命名令牌", "PATCH", lambda _: f"/api/integrations/tokens/{_new_token()['id']}",
              {"name": "Renamed assistant"})],
    ("GET", "/api/integrations/mcp/grants"): [
        Probe("查询 MCP 授权", "GET", "/api/integrations/mcp/grants")],
    ("DELETE", "/api/integrations/mcp/grants/{grant_id}"): [
        Probe("吊销不存在的 MCP 授权", "DELETE", "/api/integrations/mcp/grants/nonexistent",
              status=404)],
    ("PATCH", "/api/integrations/mcp/grants/{grant_id}"): [
        Probe("重命名不存在的 MCP 授权", "PATCH", "/api/integrations/mcp/grants/nonexistent",
              {"name": "Renamed assistant"}, status=404)],
    ("GET", "/.well-known/oauth-protected-resource"): [
        Probe("OAuth 受保护资源元数据", "GET", "/.well-known/oauth-protected-resource")],
    ("GET", "/.well-known/oauth-protected-resource/mcp"): [
        Probe("MCP 资源元数据", "GET", "/.well-known/oauth-protected-resource/mcp")],
    ("GET", "/.well-known/oauth-authorization-server"): [
        Probe("OAuth 授权服务器元数据", "GET", "/.well-known/oauth-authorization-server")],
    ("GET", "/.well-known/openid-configuration"): [
        Probe("OIDC 发现元数据", "GET", "/.well-known/openid-configuration")],
    ("POST", "/oauth/register"): [
        Probe("OAuth 动态客户端注册", "POST", "/oauth/register",
              {"client_name": "Probe MCP", "redirect_uris": [TEST_REDIRECT]},
              status=201)],
    ("GET", "/oauth/authorize"): [
        Probe("OAuth 授权页缺少参数", "GET", "/oauth/authorize", status=400)],
    ("POST", "/oauth/authorize"): [
        Probe("OAuth 授权提交缺少 CSRF", "POST", "/oauth/authorize", {}, status=400)],
    ("POST", "/oauth/token"): [
        Probe("OAuth 令牌端点非法 grant_type", "POST", "/oauth/token",
              {"grant_type": "invalid"}, status=400)],
    ("POST", "/oauth/revoke"): [
        Probe("OAuth 吊销令牌", "POST", "/oauth/revoke", {"token": "nonexistent"})],
    ("GET", "/mcp"): [
        Probe("MCP GET 端点", "GET", "/mcp", headers=_agent_headers, status=405)],
    ("DELETE", "/mcp"): [
        Probe("MCP DELETE 端点", "DELETE", "/mcp", headers=_agent_headers, status=204)],
    ("POST", "/mcp"): [
        Probe("MCP 工具列表", "POST", "/mcp",
              {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
              headers=_agent_headers)],
    ("GET", "/api/agent/today"): [
        Probe("今日训练", "GET", "/api/agent/today", headers=_agent_headers)],
    ("GET", "/api/agent/summary"): [
        Probe("训练摘要", "GET", "/api/agent/summary", headers=_agent_headers)],
    ("GET", "/api/agent/skill.md"): [
        Probe("Agent 接入说明", "GET", "/api/agent/skill.md")],
    ("POST", "/api/agent/preview/rest"): [
        Probe("预览休息日", "POST", "/api/agent/preview/rest", {"date": FUTURE},
              headers=_agent_headers)],
    # --- 不写 store 的路由：登记它们，验的就是「不写」 ---
    ("GET", "/"): [Probe("首页", "GET", "/", status=None)],
    ("GET", "/api/owner/analytics"): [Probe("站点统计", "GET", "/api/owner/analytics", status=401)],
    ("POST", "/api/owner/analytics"): [Probe("刷新站点统计", "POST", "/api/owner/analytics", status=401)],
    ("GET", "/index.html"): [Probe("index.html", "GET", "/index.html", status=None)],
    ("GET", "/demo"): [Probe("演示", "GET", "/demo", status=200)],
    ("GET", "/demo/"): [Probe("演示斜杠", "GET", "/demo/", status=200)],
    ("GET", "/en/demo"): [Probe("英文演示", "GET", "/en/demo", status=200)],
    ("GET", "/en/demo/"): [Probe("英文演示斜杠", "GET", "/en/demo/", status=200)],
    ("GET", "/zh/demo"): [Probe("中文演示", "GET", "/zh/demo", status=200)],
    ("GET", "/zh/demo/"): [Probe("中文演示斜杠", "GET", "/zh/demo/", status=200)],
    ("GET", "/en"): [Probe("英文首页", "GET", "/en", status=None)],
    ("GET", "/en/"): [Probe("英文首页斜杠", "GET", "/en/", status=None)],
    ("GET", "/en/{page}"): [Probe("英文公开页", "GET", "/en/about.html", status=None)],
    ("GET", "/zh"): [Probe("中文首页", "GET", "/zh", status=None)],
    ("GET", "/zh/"): [Probe("中文首页斜杠", "GET", "/zh/", status=None)],
    ("GET", "/zh/{page}"): [Probe("中文公开页", "GET", "/zh/about.html", status=None)],
    ("GET", "/{rel:path}"): [Probe("裸路径兜底", "GET", "/app.js", status=None)],
    ("GET", "/api/auth/status"): [Probe("登录状态", "GET", "/api/auth/status")],
    ("GET", "/api/auth/oauth/google"): [
        Probe("Google 登录跳转", "GET", "/api/auth/oauth/google", status=None)],
    ("GET", "/api/auth/callback/google"): [
        Probe("Google 回调", "GET", "/api/auth/callback/google?code=x&state=y", status=None)],
    ("GET", "/api/auth/oauth/github"): [
        Probe("GitHub 登录跳转", "GET", "/api/auth/oauth/github", status=None)],
    ("GET", "/api/auth/callback/github"): [
        Probe("GitHub 回调", "GET", "/api/auth/callback/github?code=x&state=y", status=None)],
    ("GET", "/api/auth/oauth/wechat"): [
        Probe("未配置微信登录", "GET", "/api/auth/oauth/wechat", status=404,
              patch=(oauth_wechat, "wechat_configured", lambda: False))],
    ("GET", "/api/auth/callback/wechat"): [
        Probe("未配置微信回调", "GET", "/api/auth/callback/wechat", status=404,
              patch=(oauth_wechat, "wechat_configured", lambda: False))],
    ("POST", "/api/auth/oauth/xiaohongshu/start"): [
        Probe("未配置小红书扫码", "POST", "/api/auth/oauth/xiaohongshu/start", {}, status=404,
              patch=(oauth_xiaohongshu, "xhs_configured", lambda: False))],
    ("GET", "/api/auth/oauth/xiaohongshu/poll"): [
        Probe("未配置小红书轮询", "GET", "/api/auth/oauth/xiaohongshu/poll", status=404,
              patch=(oauth_xiaohongshu, "xhs_configured", lambda: False))],
    ("POST", "/api/auth/sms/send"): [
        Probe("未配置短信发送", "POST", "/api/auth/sms/send", {"phone": "13900000001"}, status=404,
              patch=(sms_auth, "sms_configured", lambda: False))],
    ("POST", "/api/auth/sms/verify"): [
        Probe("未配置短信核验", "POST", "/api/auth/sms/verify",
              {"challengeId": "example", "phone": "13900000001", "code": "000000"}, status=404,
              patch=(sms_auth, "sms_configured", lambda: False))],
    **{("POST", "/api/auth/" + route): [
        Probe("账号功能关闭", "POST", "/api/auth/" + route, {}, status=404)
    ] for route in (
        "password/check-username", "password/register", "password/login", "signup/confirm",
        "signup/cancel", "username", "unlink", "password/bind", "password/change",
        "password/reset", "avatar", "avatar/reset",
    )},
    ("POST", "/api/auth/login"): [
        Probe("登录", "POST", "/api/auth/login", {"password": "x"}, status=None)],
    ("POST", "/api/auth/logout"): [Probe("登出", "POST", "/api/auth/logout", {}, status=None)],
    ("POST", "/api/parse"): [
        Probe("解析链接", "POST", "/api/parse", {"url": "https://youtu.be/x"},
              patch=(library_routes, "parse_or_library", _fake_parse))],

    # --- 读路由：`GET /api/state` 会顺带 save_store ---
    ("GET", "/api/state"): [Probe("读整页状态", "GET", "/api/state")],
    ("GET", "/api/schedule"): [Probe("读日历", "GET", "/api/schedule")],
    ("GET", "/api/review/weeks"): [Probe("读周统计", "GET", "/api/review/weeks")],
    ("GET", "/api/store/export"): [Probe("导出", "GET", "/api/store/export")],

    # --- 片库 ---
    ("POST", "/api/library/import"): [
        Probe("§1.2 P4-A 导入一个新片单", "POST", "/api/library/import",
              {"videos": [NEW_VIDEO], "enrichDurations": False,
               "playlist": {"id": "yt:PLnew", "title": "新片单"}}),
        Probe("往跟练中的片单里重新导入（多一节课）", "POST", "/api/library/import",
              {"videos": [NEW_VIDEO], "enrichDurations": False,
               "playlist": {"id": "yt:PLB", "title": "HIIT"}}),
        Probe("只进片库", "POST", "/api/library/import",
              {"videos": [NEW_VIDEO], "enrichDurations": False}),
    ],
    ("POST", "/api/library/bili-import"): [
        Probe("手动导入 B 站视频", "POST", "/api/library/bili-import",
              {"scope": "manual", "title": "练习片单",
               "videos": [{"url": "https://www.bilibili.com/video/BV1MB4y1r7fu",
                           "title": "Day 1"}]}),
    ],
    ("POST", "/api/library/enrich-durations"): [
        Probe("补时长", "POST", "/api/library/enrich-durations", {},
              patch=(library_routes, "enrich_durations", _fake_enrich))],
    # P7-A：**这一期唯一会真的删线上数据的写路由**（spec §6.1）。两条探针：
    # 真写那一趟要「过去一格不变 + 未来真的变了」，dry-run 那一趟要「什么都没写」。
    ("POST", "/api/library/sync"): [
        Probe("P7-A 同步片单（移除 YouTube 上已经没有的那一节）", "POST",
              "/api/library/sync",
              {"playlistId": "yt:PLB", "dryRun": False},
              patch=(library_routes, "parse_url", _fake_sync_parse),
              check=_sync_removed_b40),
        Probe("P7-A 同步片单（真的改到了未来的课）", "POST", "/api/library/sync",
              {"playlistId": "yt:PLB", "dryRun": False},
              patch=(library_routes, "parse_url", _fake_sync_parse),
              check=_future_course_changed(_d(0))),
        Probe("P7-A 同步的 dry-run 一个字节都不写", "POST", "/api/library/sync",
              {"playlistId": "yt:PLB"},
              patch=(library_routes, "parse_url", _fake_sync_parse),
              check=_sync_wrote_nothing),
        Probe("同步一个片库里没有的片单", "POST", "/api/library/sync",
              {"playlistId": "yt:PLnope"}, status=404),
    ],

    # --- 日子：spec §1.3 那张表逐行 ---
    ("PATCH", "/api/days/{date_str}"): [
        Probe("§1.3 改成「休息」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"status": "rest", "restReason": "休息", "completed": False}, status=409),
        Probe("§1.3 改成「并课 ×2」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"courseCount": 2}, status=409),
        Probe("§1.3 过去的休息日「取消休息」", "PATCH", f"/api/days/{PAST_REST}",
              {"status": "planned", "restReason": ""}, status=409),
        Probe("§1.3「改主课视频」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"overrideVideo": NEW_VIDEO, "mainOverrideVideoId": "yt:new"},
              allow=PAST_WORKOUT, check=_override_only_that_day),
        Probe("§1.3 只补打卡", "PATCH", f"/api/days/{PAST_WORKOUT}", {"completed": True},
              allow=PAST_WORKOUT),
        Probe("取消过去的打卡（仍然固定）", "PATCH", f"/api/days/{PAST_CHECKED}",
              {"completed": False}, allow=PAST_CHECKED,
              check=_still_settled(PAST_CHECKED)),
        Probe("拆课（并课那天改回 1 节）", "PATCH", f"/api/days/{_d(-25)}",
              {"courseCount": 1}, status=409),
        Probe("单独清掉过去某天的改主课视频", "PATCH", f"/api/days/{_d(-23)}",
              {"mainOverrideVideoId": None}, status=409),
        Probe("P6 删掉的字段（跳过 / 占不占课表）", "PATCH", f"/api/days/{FUTURE}",
              {"shiftSchedule": False}, status=400),
        Probe("备注", "PATCH", f"/api/days/{PAST_WORKOUT}", {"note": "补记"},
              allow=PAST_WORKOUT),
        Probe("加练", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"addExtra": {"videoId": "yt:x1", "id": "yt:x1", "title": "X1",
                            "durationSec": 300}}, allow=PAST_WORKOUT),
        # 没有 `allow=`：这一天的固定记录也必须逐字节不变（extras 不在固定记录里）。
        Probe("删掉过去一天「放在前一天训练」挪来的占位加练", "PATCH",
              f"/api/days/{PAST_MOVED_IN}", {"extras": []},
              seed=_with_a_moved_in_extra_in_the_past,
              check=_moved_in_extra_deleted_and_future_kept),
        Probe("P6 今天（没打卡）休息", "PATCH", f"/api/days/{_d(0)}",
              {"status": "rest", "restReason": "休息"}, check=_future_course_changed(_d(0))),
        Probe("P6 未来休息", "PATCH", f"/api/days/{FUTURE}",
              {"status": "rest", "restReason": "休息"}, check=_future_course_changed(FUTURE_2)),
        Probe("P6 未来改主课视频（跟练中片单的课）", "PATCH", f"/api/days/{FUTURE}",
              {"overrideVideo": {"id": "yt:b30"}, "mainOverrideVideoId": "yt:b30"},
              check=_future_course_changed(FUTURE)),
        Probe("P6 未来改主课视频（不跟练的片单）", "PATCH", f"/api/days/{FUTURE}",
              {"overrideVideo": {"id": "yt:new"}, "mainOverrideVideoId": "yt:new"},
              check=_future_course_changed(FUTURE_2)),
        Probe("今天打卡", "PATCH", f"/api/days/{_d(0)}", {"completed": True}),
        Probe("P6 未来并课", "PATCH", f"/api/days/{FUTURE}", {"courseCount": 2},
              check=_future_course_changed(FUTURE)),
        # P9-C「恢复自动排课」（P9 spec §6 第 3 条）：过去的日子 409；未来的休息日（手动行）
        # 恢复之后这一天真的又排上了课。
        Probe("P9-C 过去的训练日「恢复自动排课」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"restoreAuto": True}, status=409),
        Probe("P9-C 过去的自选视频日「恢复自动排课」", "PATCH", f"/api/days/{_d(-23)}",
              {"restoreAuto": True}, status=409),
        Probe("P9-C 未来的休息日「恢复自动排课」", "PATCH", f"/api/days/{_d(5)}",
              {"restoreAuto": True}, check=_future_course_changed(_d(5))),
    ],
    ("POST", "/api/days/swap"): [
        Probe("§1.3 交换两个过去的训练日", "POST", "/api/days/swap",
              {"dateA": PAST_WORKOUT, "dateB": PAST_WORKOUT_2}, status=409),
        Probe("过去和未来交换", "POST", "/api/days/swap",
              {"dateA": PAST_WORKOUT, "dateB": FUTURE}, status=409),
        Probe("P6 两个未来的日子交换", "POST", "/api/days/swap",
              {"dateA": FUTURE, "dateB": FUTURE_2}, check=_future_course_changed(FUTURE)),
        Probe("P6 今天和未来的休息日交换", "POST", "/api/days/swap",
              {"dateA": _d(0), "dateB": _d(5)}, check=_future_course_changed(_d(0))),
    ],
    # P9-B 插入（P9 spec §3.2）：区间里任何一天过去了就 409，store 一个字节不变；两个
    # 未来的日子之间插入，过去照样一格不变，而且这一段真的变了。
    ("POST", "/api/days/insert"): [
        Probe("P9-B 插入：两个过去的日子", "POST", "/api/days/insert",
              {"from": PAST_WORKOUT_2, "to": PAST_WORKOUT}, status=409),
        Probe("P9-B 插入：过去插到未来", "POST", "/api/days/insert",
              {"from": PAST_WORKOUT, "to": FUTURE}, status=409),
        Probe("P9-B 插入：未来插到过去", "POST", "/api/days/insert",
              {"from": FUTURE, "to": PAST_WORKOUT}, status=409),
        Probe("P9-B 插入：两个未来的日子", "POST", "/api/days/insert",
              {"from": _d(6), "to": FUTURE}, check=_future_course_changed(FUTURE)),
        Probe("P9-B 插入：今天插到未来", "POST", "/api/days/insert",
              {"from": _d(0), "to": _d(5)}, check=_future_course_changed(_d(0))),
    ],
    ("POST", "/api/days/complete"): [
        Probe("§1.3 只补打卡（complete 路由）", "POST", "/api/days/complete",
              {"date": PAST_WORKOUT}, allow=PAST_WORKOUT),
        Probe("今天打卡（complete 路由）", "POST", "/api/days/complete", {"date": _d(0)}),
    ],

    # --- 编排：P5 spec §1.2 那几道闸拦的操作，P6 换成片单之后的样子 ---
    ("PATCH", "/api/settings"): [
        Probe("§1.2 P4-C 调换顺序", "PATCH", "/api/settings",
              {"playlistOrder": ["yt:PLA", "yt:PLB"]}, check=_future_course_changed(_d(0))),
        Probe("§1.2 P4-C 重复一个片单", "PATCH", "/api/settings",
              {"playlistOrder": ["yt:PLB", "yt:PLA", "yt:PLA"]},
              check=_future_course_changed(_d(1))),
        Probe("§1.2 P4-E 改排课模式", "PATCH", "/api/settings",
              {"scheduleMode": "sequential"}, check=_future_course_changed(_d(0))),
        Probe("挪开练日", "PATCH", "/api/settings", {"startDate": _d(-10)}, status=409),
        Probe("P6-B 记下「怎么轮着来」展开过了", "PATCH", "/api/settings",
              {"rotationHintSeen": True},
              check=_display_only("rotationHintSeen",
                                  lambda s: s["settings"].get("rotationHintSeen"))),
    ],
    ("PATCH", "/api/playlists/{pid}"): [
        Probe("§1.2 P4-C 关掉跟练（旧：归档）", "PATCH", f"/api/playlists/{PLA}",
              {"following": False}, check=_future_course_changed(_d(1))),
        Probe("P6 打开跟练（旧：新建轨道）", "PATCH", f"/api/playlists/{PLR}",
              {"following": True}, check=_future_course_changed(_d(2))),
        Probe("§1.2 P4-D 改勾选（旧：替换课表剩下的）", "PATCH", f"/api/playlists/{PLB}",
              {"excluded": [f"yt:b{i}" for i in range(1, 11)]},
              check=_future_course_changed(_d(0))),
        Probe("关掉一个本来就没跟练的片单", "PATCH", f"/api/playlists/{PLR}",
              {"following": False}),
        Probe("P6-B 取消勾选一节（跟练中的片单）", "PATCH", f"/api/playlists/{PLB}",
              {"excluded": ["yt:b1"]}, check=_future_course_changed(_d(0))),
        Probe("P6-B 给片单改名", "PATCH", f"/api/playlists/{PLA}",
              {"displayName": "力量"},
              check=_display_only("displayName",
                                  lambda s: s["library"]["playlists"]["yt:PLA"]
                                  .get("displayName"))),
        # P7-A 手动排序（spec §3.3）。倒着排 `yt:PLA` 的 20 节：它今天按 Day 数字
        # 排的是 a1 → a20，手动排成 a20 → a1，未来的课必然变。
        Probe("P7-A 手动排序（整份倒过来）", "PATCH", f"/api/playlists/{PLA}",
              {"order": [f"yt:a{i}" for i in range(20, 0, -1)]},
              check=_future_course_changed(_d(0))),
        Probe("P7-A 撤掉手动排序（空数组）", "PATCH", f"/api/playlists/{PLA}",
              {"order": []}),
        Probe("P7-A 手动排序里有不属于这个片单的课", "PATCH", f"/api/playlists/{PLA}",
              {"order": ["yt:a1", "yt:b1"]}, status=400),
        Probe("P7-A 手动排序里有重复", "PATCH", f"/api/playlists/{PLA}",
              {"order": ["yt:a1", "yt:a1"]}, status=400),
    ],
}


def _settled_view(store: dict) -> dict[str, dict]:
    return {d: deepcopy(rec["plan"]) for d, rec in store["days"].items()
            if is_recorded(rec)}


def _lines(store: dict) -> dict[str, tuple]:
    """每一天的「课」：排到了什么、占几个轮转位置、是什么日子、打没打卡。

    **不含**标题 / 时长 / 片单名 / 标签：补时长、改片单名改的是片库的元数据，过去那几天
    跟着显示新名字、新时长是对的——它们没有换课。
    """
    return {
        r["date"]: (
            r.get("kind"), r.get("status"), r.get("restReason"), r.get("playlistId"),
            r.get("overridden"), r.get("turns"), (r.get("main") or {}).get("id"),
            tuple((m.get("playlistId"), (m.get("video") or {}).get("id"))
                  for m in r.get("mains") or []),
            r.get("completed"),
        )
        for r in build_schedule(store)
    }


def _seed(make: Callable[[], dict] | None = None) -> None:
    models.save_store((make or real_shaped)(), models.owner_user_id())


def test_every_registered_route_has_a_probe():
    """没登记的路由直接失败。登记了却没有探针的，也失败。"""
    registered = set(_registered())
    assert set(LEAK_TABLE) == registered, {
        "注册了却没登记探针": sorted(registered - set(LEAK_TABLE)),
        "登记了却没注册": sorted(set(LEAK_TABLE) - registered),
    }
    assert all(LEAK_TABLE.values()), [k for k, v in LEAK_TABLE.items() if not v]


def test_spec_rows_1_2_and_1_3_are_all_in_the_table():
    names = " ".join(p.name for probes in LEAK_TABLE.values() for p in probes)
    # P6：「跳过」和「替换课表里这节」随轨道删了（P6 spec §4.5、§9 第 1 条），两种改主课
    # 视频只剩一种；归档 → 关掉跟练，替换课表剩下的 → 改勾选。
    for row in ("§1.2 P4-A", "§1.2 P4-C 调换", "§1.2 P4-C 重复", "§1.2 P4-C 关掉跟练",
                "§1.2 P4-D", "§1.2 P4-E",
                "§1.3 改成「休息」", "§1.3 改成「并课 ×2」", "§1.3 过去的休息日",
                "§1.3「改主课视频」",
                "§1.3 交换两个过去的训练日", "§1.3 只补打卡"):
        assert row in names, row
    # P9-B 插入：过去的两种方向都要 409，未来的那一趟要真的改到了课。
    for row in ("P9-B 插入：过去插到未来", "P9-B 插入：未来插到过去", "P9-B 插入：两个未来的日子"):
        assert row in names, row
    # P9-C 恢复自动排课：过去的 409，未来的那一趟要真的改到了课。
    for row in ("P9-C 过去的训练日「恢复自动排课」", "P9-C 未来的休息日「恢复自动排课」"):
        assert row in names, row
    # P6-A 验收 §11 第 4 条点名的：开关跟练、改排列、改勾选、休息、改主课视频、交换
    for row in ("关掉跟练", "打开跟练", "调换顺序", "改勾选", "未来休息", "未来改主课视频",
                "两个未来的日子交换"):
        assert row in names, row
    # P6-B 新增的两种写：取消勾选一节、给片单改名。改名只改显示，所以它带的是
    # `_display_only`（写进去了 + 一节课都没挪），不是 `_future_course_changed`。
    for row in ("P6-B 取消勾选一节", "P6-B 给片单改名", "P6-B 记下"):
        assert row in names, row
    # P7-A 这一期唯一会**真的删数据**的写（spec §6.1 点名要求登记探针），加上手动排序。
    # 「同步」那条必须同时有两半：真写那一趟带 `_future_course_changed`（证明过去
    # 不变不是因为什么都没做），dry-run 那一趟证明它一个字节都不写。
    for row in ("P7-A 同步片单（移除", "P7-A 同步片单（真的改到了未来",
                "P7-A 同步的 dry-run", "P7-A 手动排序（整份倒过来）",
                "P7-A 撤掉手动排序"):
        assert row in names, row


def test_no_probe_changes_a_settled_day():
    failures: list[str] = []
    with Boot(seed=_seed) as app:
        for key, probes in LEAK_TABLE.items():
            for probe in probes:
                _seed(probe.seed)
                before = app.store()
                settled_before = _settled_view(before)
                lines_before = _lines(before)
                assert settled_before, "种子里没有已固定的日子，探针什么都测不到"

                path = probe.path(before) if callable(probe.path) else probe.path
                body = probe.body(before) if callable(probe.body) else probe.body
                headers = probe.headers() if probe.headers else None
                if probe.patch:
                    with patched(*probe.patch):
                        status, resp = app.request(probe.method, path, body, headers=headers)
                else:
                    status, resp = app.request(probe.method, path, body, headers=headers)
                after = app.store()
                tag = f"{key[0]} {key[1]} · {probe.name}"

                if probe.status is not None and status != probe.status:
                    failures.append(f"{tag}: 状态码 {status}，期望 {probe.status}：{resp}")
                    continue
                if status in (400, 409):
                    if after != before:
                        failures.append(f"{tag}: 409 了却改了 store")
                    continue

                settled_after = _settled_view(after)
                lines_after = _lines(after)
                for d, rec in settled_before.items():
                    if d == probe.allow:
                        continue
                    got = dict(settled_after.get(d) or {})
                    if got != rec:
                        failures.append(f"{tag}: {d} 的固定记录变了")
                    if lines_after.get(d) != lines_before.get(d):
                        failures.append(f"{tag}: {d} 的日历行变了")
                if probe.check:
                    try:
                        probe.check(before, after)
                    except AssertionError as e:
                        failures.append(f"{tag}: {e!r}")
    assert not failures, "\n".join(failures)


def test_the_table_bites_without_settling():
    """反面：同一个「调换顺序」，如果过去**没有**固定，表里的比较就会报出改写。
    证明这张表的比较方法咬得住，不是永远绿。"""
    store = real_shaped()
    before = _lines(store)
    store["settings"]["playlistOrder"] = ["yt:PLA", "yt:PLB"]
    after = _lines(store)
    past = [d for d in before if d < _d(0)]
    assert any(after.get(d) != before[d] for d in past)
