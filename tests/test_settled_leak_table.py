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

from copy import deepcopy
from datetime import date, timedelta
from typing import Any, Callable

from app import models
from app.api import library as library_routes
from app.schedule import build_schedule, settled_of
from tests.boot import Boot, patched
from tests.test_api_routes import _registered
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
                 patch: tuple | None = None):
        self.name, self.method, self.path, self.body = name, method, path, body
        self.status, self.allow, self.check, self.patch = status, allow, check, patch


def _override_only_that_day(before: dict, after: dict) -> None:
    """改主课视频：只改这一天的记录（P5 spec §6）。"""
    slot = settled_of(after["days"][PAST_WORKOUT])["slots"][0]
    assert slot["videoId"] == "yt:new", slot
    old = settled_of(before["days"][PAST_WORKOUT])["slots"][0]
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
        assert settled_of(after["days"][day]) is not None, f"{day} 取消打卡后不再固定了"
    return check


def _fake_parse(url, library=None):
    return {"type": "video", "title": "t", "url": url, "videos": []}


def _fake_enrich(videos, limit=None):
    return [{**v, "durationSec": 321} for v in videos]


# ---------------------------------------------------------------------------
# 表：每条注册的路由 → 探针。**加路由必须在这里登记。**
# ---------------------------------------------------------------------------

LEAK_TABLE: dict[tuple[str, str], list[Probe]] = {
    # --- 不写 store 的路由：登记它们，验的就是「不写」 ---
    ("GET", "/"): [Probe("首页", "GET", "/", status=None)],
    ("GET", "/index.html"): [Probe("index.html", "GET", "/index.html", status=None)],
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
    ("POST", "/api/library/enrich-durations"): [
        Probe("补时长", "POST", "/api/library/enrich-durations", {},
              patch=(library_routes, "enrich_durations", _fake_enrich))],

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
    ],
}


def _settled_view(store: dict) -> dict[str, dict]:
    return {d: deepcopy(rec["settled"]) for d, rec in store["days"].items()
            if settled_of(rec) is not None}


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


def _seed() -> None:
    models.save_store(real_shaped(), models.owner_user_id())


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
    # P6-A 验收 §11 第 4 条点名的：开关跟练、改排列、改勾选、休息、改主课视频、交换
    for row in ("关掉跟练", "打开跟练", "调换顺序", "改勾选", "未来休息", "未来改主课视频",
                "两个未来的日子交换"):
        assert row in names, row
    # P6-B 新增的两种写：取消勾选一节、给片单改名。改名只改显示，所以它带的是
    # `_display_only`（写进去了 + 一节课都没挪），不是 `_future_course_changed`。
    for row in ("P6-B 取消勾选一节", "P6-B 给片单改名", "P6-B 记下"):
        assert row in names, row


def test_no_probe_changes_a_settled_day():
    failures: list[str] = []
    with Boot(seed=_seed) as app:
        for key, probes in LEAK_TABLE.items():
            for probe in probes:
                _seed()
                before = app.store()
                settled_before = _settled_view(before)
                lines_before = _lines(before)
                assert settled_before, "种子里没有已固定的日子，探针什么都测不到"

                path = probe.path(before) if callable(probe.path) else probe.path
                body = probe.body(before) if callable(probe.body) else probe.body
                if probe.patch:
                    with patched(*probe.patch):
                        status, resp = app.request(probe.method, path, body)
                else:
                    status, resp = app.request(probe.method, path, body)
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
