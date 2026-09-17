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
逐字节比。计划类操作在已固定的日子上必须 409，并且整份 store 一个字节都不许变。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Any, Callable

from app import models
from app.api import library as library_routes
from app.schedule import build_schedule, settled_of, track_queue
from app.settle import missed_days
from tests.boot import Boot, patched
from tests.test_api_routes import _registered
from tests.test_settle_past import real_shaped

TODAY = date.today()


def _d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


# real_shaped() 的形状（开练日 = 30 天前，s = -30）：
PAST_WORKOUT = _d(-20)          # 普通训练日、没打卡（= spec §1.3 的 08-01）
PAST_WORKOUT_2 = _d(-18)        # 另一个普通训练日
PAST_REST = _d(-29)             # 休息·顺延（= spec §1.3 的 07-25）
PAST_CHECKED = _d(-28)          # 打过卡的训练日
FUTURE, FUTURE_2 = _d(3), _d(4)

NEW_VIDEO = {"id": "yt:new", "title": "NEW", "durationSec": 900}


class Probe:
    """一次请求 + 期望。`allow` = spec §6 允许改动的那一天（它自己的记录）。"""

    def __init__(self, name: str, method: str, path: str | Callable[[dict], str],
                 body: Any = None, *, status: int | None = 200,
                 allow: str | None = None,
                 check: Callable[[dict, dict], None] | None = None,
                 patch: tuple | None = None):
        self.name, self.method, self.path, self.body = name, method, path, body
        self.status, self.allow, self.check, self.patch = status, allow, check, patch


def _queues_unchanged(before: dict, after: dict) -> None:
    for tid, tr in before["tracks"].items():
        assert track_queue(after["tracks"][tid]) == track_queue(tr), tid


def _override_only_that_day(before: dict, after: dict) -> None:
    """改主课视频：只改这一天的记录，不动课表、不还格子（spec §6）。"""
    _queues_unchanged(before, after)
    slot = settled_of(after["days"][PAST_WORKOUT])["slots"][0]
    assert slot["videoId"] == "yt:new", slot
    old = settled_of(before["days"][PAST_WORKOUT])["slots"][0]
    assert {**slot, "videoId": old["videoId"]} == old


def _still_settled(day: str):
    def check(before: dict, after: dict) -> None:
        assert settled_of(after["days"][day]) is not None, f"{day} 取消打卡后不再固定了"
    return check


def _fake_parse(url, library=None):
    return {"type": "video", "title": "t", "url": url, "videos": []}


def _fake_enrich(videos, limit=None):
    return [{**v, "durationSec": 321} for v in videos]


def _missed(store: dict) -> list[str]:
    return missed_days(store)[:3]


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
              {"videos": [NEW_VIDEO], "action": "append_track", "enrichDurations": False,
               "playlist": {"id": "yt:PLnew", "title": "新片单"}}),
        Probe("§1.2 P4-D 替换轨道剩下的（replace_track_remaining）", "POST",
              "/api/library/import",
              {"videos": [NEW_VIDEO], "action": "replace_track_remaining",
               "trackId": "B", "enrichDurations": False}),
        Probe("只进片库", "POST", "/api/library/import",
              {"videos": [NEW_VIDEO], "enrichDurations": False}),
    ],
    ("POST", "/api/library/enrich-durations"): [
        Probe("补时长", "POST", "/api/library/enrich-durations", {},
              patch=(library_routes, "enrich_durations", _fake_enrich))],

    # --- 日子：spec §1.3 那张表逐行 ---
    ("PATCH", "/api/days/{date_str}"): [
        Probe("§1.3 改成「休息·顺延」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"status": "rest", "restReason": "休息", "shiftSchedule": True,
               "completed": False}, status=409),
        Probe("§1.3 改成「并课 ×2」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"courseCount": 2}, status=409),
        Probe("§1.3 过去的休息日「取消休息」", "PATCH", f"/api/days/{PAST_REST}",
              {"status": "planned", "restReason": "", "shiftSchedule": True}, status=409),
        Probe("§1.3「改主课」·不占课表", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"overrideVideo": NEW_VIDEO, "mainOverrideVideoId": "yt:new",
               "consumeTrack": False},
              allow=PAST_WORKOUT, check=_override_only_that_day),
        Probe("§1.3 改成「跳过」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"status": "rest", "restReason": "跳过", "shiftSchedule": False,
               "completed": False}, status=409),
        Probe("§1.3「替换课表里这节」", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"overrideVideo": NEW_VIDEO, "mainOverrideVideoId": "yt:new",
               "consumeTrack": True},
              allow=PAST_WORKOUT, check=_override_only_that_day),
        Probe("§1.3 只补打卡", "PATCH", f"/api/days/{PAST_WORKOUT}", {"completed": True},
              allow=PAST_WORKOUT),
        Probe("取消过去的打卡（仍然固定）", "PATCH", f"/api/days/{PAST_CHECKED}",
              {"completed": False}, allow=PAST_CHECKED,
              check=_still_settled(PAST_CHECKED)),
        Probe("拆课（并课那天改回 1 节）", "PATCH", f"/api/days/{_d(-25)}",
              {"courseCount": 1}, status=409),
        Probe("单独改 consumeTrack", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"consumeTrack": False}, status=409),
        Probe("备注", "PATCH", f"/api/days/{PAST_WORKOUT}", {"note": "补记"},
              allow=PAST_WORKOUT),
        Probe("加练", "PATCH", f"/api/days/{PAST_WORKOUT}",
              {"addExtra": {"videoId": "yt:x1", "id": "yt:x1", "title": "X1",
                            "durationSec": 300}}, allow=PAST_WORKOUT),
        Probe("今天（没打卡）改成休息", "PATCH", f"/api/days/{_d(0)}",
              {"status": "rest", "shiftSchedule": True}),
        Probe("今天打卡", "PATCH", f"/api/days/{_d(0)}", {"completed": True}),
        Probe("未来改成并课", "PATCH", f"/api/days/{FUTURE}", {"courseCount": 2}),
    ],
    ("POST", "/api/days/swap"): [
        Probe("§1.3 交换两个过去的训练日", "POST", "/api/days/swap",
              {"dateA": PAST_WORKOUT, "dateB": PAST_WORKOUT_2}, status=409),
        Probe("过去和未来交换", "POST", "/api/days/swap",
              {"dateA": PAST_WORKOUT, "dateB": FUTURE}, status=409),
        Probe("两个未来的日子交换", "POST", "/api/days/swap",
              {"dateA": FUTURE, "dateB": FUTURE_2}),
    ],
    ("POST", "/api/days/complete"): [
        Probe("§1.3 只补打卡（complete 路由）", "POST", "/api/days/complete",
              {"date": PAST_WORKOUT}, allow=PAST_WORKOUT),
        Probe("今天打卡（complete 路由）", "POST", "/api/days/complete", {"date": _d(0)}),
    ],
    ("POST", "/api/days/restore"): [
        Probe("§6.1 补回错过的课", "POST", "/api/days/restore",
              lambda s: {"dates": _missed(s)}),
        Probe("补回一个不是错过的日子", "POST", "/api/days/restore",
              {"dates": [PAST_CHECKED]}, status=409),
    ],

    # --- 编排：spec §1.2 ---
    ("PATCH", "/api/settings"): [
        Probe("§1.2 P4-C 调换顺序", "PATCH", "/api/settings", {"trackOrder": ["A", "B"]}),
        Probe("§1.2 P4-C 重复一个片单", "PATCH", "/api/settings",
              {"trackOrder": ["B", "A", "A"]}),
        Probe("§1.2 P4-E 改排课模式", "PATCH", "/api/settings",
              {"scheduleMode": "sequential"}),
        Probe("挪开练日", "PATCH", "/api/settings", {"startDate": _d(-10)}, status=409),
    ],
    ("POST", "/api/tracks"): [Probe("新建空轨道", "POST", "/api/tracks", {"name": "新轨道"})],
    ("PATCH", "/api/tracks/{tid}"): [
        Probe("§1.2 P4-C 归档一个片单", "PATCH", "/api/tracks/A", {"archived": True}),
        Probe("改名", "PATCH", "/api/tracks/A", {"name": "改过名"}),
    ],
    ("DELETE", "/api/tracks/{tid}"): [
        Probe("删一个练过的片单", "DELETE", "/api/tracks/A", status=409)],
    ("POST", "/api/tracks/{tid}/rounds"): [
        Probe("开新一遍", "POST", "/api/tracks/B/rounds", {}),
        Probe("标记为已练 2 节", "POST", "/api/tracks/A/rounds", {"skipCourses": 2}),
        Probe("跳到下一遍", "POST", "/api/tracks/A/rounds", {"skipRemaining": True}),
    ],
    ("PATCH", "/api/tracks/{tid}/rounds/current"): [
        Probe("队列编辑器：往当前这遍加课", "PATCH", "/api/tracks/B/rounds/current",
              lambda s: {"queue": s["tracks"]["B"]["rounds"][-1]["queue"] + ["yt:new"]}),
    ],
}


def _settled_view(store: dict) -> dict[str, dict]:
    return {d: deepcopy(rec["settled"]) for d, rec in store["days"].items()
            if settled_of(rec) is not None}


def _lines(store: dict) -> dict[str, tuple]:
    """每一天的「课」：排到了什么、消耗了几格、是什么日子、打没打卡。

    **不含**标题 / 时长 / 片单名 / 标签：补时长、改片单名改的是片库和轨道的元数据，
    过去那几天跟着显示新名字、新时长是对的——它们没有换课。`render_lines` 那套全列
    指纹用在「不做任何改动时逐行不变」的验收上（`tests/test_settle_past.py`）。
    """
    return {
        r["date"]: (
            r.get("kind"), r.get("status"), r.get("restReason"), r.get("trackId"),
            r.get("scheduledVideoId"), r.get("overridden"), r.get("consumesTrack"),
            (r.get("main") or {}).get("id"),
            tuple((m.get("trackId"), m.get("scheduledVideoId")) for m in r.get("mains") or []),
            r.get("coursesConsumed"), r.get("completed"), r.get("shiftSchedule"),
            tuple((x.get("trackId"), x.get("videoId")) for x in r.get("consumedSlots") or []),
        )
        for r in build_schedule(store) if not r.get("fromHistory")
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
    for row in ("§1.2 P4-A", "§1.2 P4-C 调换", "§1.2 P4-C 重复", "§1.2 P4-C 归档",
                "§1.2 P4-D", "§1.2 P4-E",
                "§1.3 改成「休息·顺延」", "§1.3 改成「并课 ×2」", "§1.3 过去的休息日",
                "§1.3「改主课」·不占课表", "§1.3 改成「跳过」", "§1.3「替换课表里这节」",
                "§1.3 交换两个过去的训练日", "§1.3 只补打卡"):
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
                if status == 409:
                    if after != before:
                        failures.append(f"{tag}: 409 了却改了 store")
                    continue

                settled_after = _settled_view(after)
                lines_after = _lines(after)
                for d, rec in settled_before.items():
                    if d == probe.allow:
                        continue
                    # 补回只许在被补的那几天上翻 `restored`，课一格不动
                    got = dict(settled_after.get(d) or {})
                    if key == ("POST", "/api/days/restore") and got:
                        got["restored"] = rec["restored"]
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


def test_the_restore_probe_really_restores_something():
    """探针能过，不能是因为它什么都没做。"""
    with Boot(seed=_seed) as app:
        store = app.store()
        dates = _missed(store)
        assert len(dates) == 3, dates
        status, resp = app.request("POST", "/api/days/restore", {"dates": dates})
        assert status == 200, resp
        assert resp["restoreStats"]["inserted"] >= 1, resp["restoreStats"]
        assert not set(dates) & set(missed_days(app.store()))


def test_the_table_bites_without_settling():
    """反面：同一个「调换顺序」，如果过去**没有**固定、又绕过了 `set_track_order`，
    表里的比较就会报出改写。证明这张表的比较方法咬得住，不是永远绿。"""
    store = real_shaped()
    before = _lines(store)
    store["settings"]["trackOrder"] = ["A", "B"]
    after = _lines(store)
    past = [d for d in before if d < _d(0)]
    assert any(after.get(d) != before[d] for d in past)
