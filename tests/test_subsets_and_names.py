"""P6-B：这一遍练哪几节（子集）、片单的短名字、首页三个数、第一次跟练两个片单的引导。

四件事共一个文件，因为它们共一套事实：**片单是排课和显示的唯一单位**。

* **§5 勾选**：取消勾选的节不排课、不算进「一遍」的总节数，练过的记录留着；
* **改名**：`displayName` 是用户起的短名字，没起就把 YouTube 全名截断。
  `short_source_name` 那张写死 FORGE / Level Up / HIIT Hard 的映射表删掉了——
  它只对原主人的三个片单成立，新导入的片单一律走截断；
* **首页三个数**：三个都要能用一句话说清楚，而且数的必须是用户看得懂的东西；
* **引导**：`settings.rotationHintSeen`，第一次出现两个以上跟练中片单时展开一次。

上面每一条都在 `docs/plans/2026-09-17-p6-follow-playlists.md` 的 §5 / §6.1 里，
和 P6-B 实现期的修订框里。
"""

from __future__ import annotations

import ast
import re
from copy import deepcopy
from pathlib import Path

from app import models
from app.migrations import has_no_display_name, run_migrations
from app.schedule import (
    build_schedule,
    playlist_display_name,
    playlist_progress,
    playlist_sequence,
    short_name,
    today_stats,
)
from tests.boot import Boot, ab_store
from tests.legacy_days import as_v9
from tests.playlist_store import add_playlist, d, ids, new_store, rec, two_playlists

ROOT = Path(__file__).resolve().parents[1]


def _card(store: dict, pid: str) -> dict:
    return next(c for c in playlist_progress(store) if c["id"] == pid)


# ---------------------------------------------------------------------------
# 一、勾选「这一遍练哪几节」（spec §5）
# ---------------------------------------------------------------------------


def test_unchecked_courses_are_not_scheduled():
    store = two_playlists(a=4, b=4)
    store["settings"]["playlistOrder"] = ["yt:PLA"]
    store["library"]["playlists"]["yt:PLB"]["following"] = False
    assert ids(store, 0, 4) == ["yt:a1", "yt:a2", "yt:a3", "yt:a4"]

    store["library"]["playlists"]["yt:PLA"]["excluded"] = ["yt:a2"]
    assert ids(store, 0, 4) == ["yt:a1", "yt:a3", "yt:a4", "yt:a1"]


def test_unchecked_courses_do_not_count_towards_a_round():
    store = two_playlists(a=5, b=5)
    assert _card(store, "yt:PLA")["total"] == 5
    store["library"]["playlists"]["yt:PLA"]["excluded"] = ["yt:a2", "yt:a5"]
    card = _card(store, "yt:PLA")
    assert (card["total"], card["totalCourses"]) == (3, 5)


def test_rechecking_brings_the_practised_record_straight_back():
    """练过的记录不因为取消勾选而消失：再勾上，立刻算回来（spec §5 第三条）。"""
    store = two_playlists(-1, a=4, b=4)
    store["settings"]["playlistOrder"] = ["yt:PLA"]
    store["library"]["playlists"]["yt:PLB"]["following"] = False
    # 昨天练的是 A Day1（写成「改主课视频」，这样取消勾选之后这一天不会跟着重排）
    rec(store, -1, completed=True, status="completed", mainOverrideVideoId="yt:a1")
    as_v9(store)
    before = _card(store, "yt:PLA")
    assert (before["done"], before["total"]) == (1, 4)

    store["library"]["playlists"]["yt:PLA"]["excluded"] = ["yt:a1"]
    narrowed = _card(store, "yt:PLA")
    assert (narrowed["done"], narrowed["total"]) == (0, 3)

    store["library"]["playlists"]["yt:PLA"]["excluded"] = []
    assert _card(store, "yt:PLA") == before


def test_the_library_list_keeps_unchecked_courses_in_the_scheduling_order():
    """片库那张勾选清单和排课是**同一套顺序**（Day 数字），取消勾选的仍在清单里。"""
    store = new_store()
    add_playlist(store, "yt:PL", ["yt:v3", "yt:v1", "yt:v2"], title="P")
    for vid, day in (("yt:v1", 1), ("yt:v2", 2), ("yt:v3", 3)):
        store["library"]["videos"][vid]["dayLabel"] = day
    store["library"]["playlists"]["yt:PL"]["excluded"] = ["yt:v2"]

    assert playlist_sequence(store, "yt:PL") == ["yt:v1", "yt:v3"]
    assert playlist_sequence(store, "yt:PL", include_excluded=True) == [
        "yt:v1", "yt:v2", "yt:v3"]
    card = _card(store, "yt:PL")
    assert [c["id"] for c in card["courses"]] == ["yt:v1", "yt:v2", "yt:v3"]
    assert [c["excluded"] for c in card["courses"]] == [False, True, False]


def test_a_course_whose_title_youtube_will_not_give_us_is_flagged():
    """线上 HIIT IT HARD 的第一个视频（`yt:ptjqXKyhOwY`）在片库里根本没有记录，
    `video_view` 只能拿 id 当标题。它照样会被排到课上，所以片库里必须**一眼认出来**，
    用户才能取消勾选（spec §5 的用途、§9 第 4 条「上线后用户自己看一眼再决定」）。"""
    store = new_store()
    add_playlist(store, "yt:PL", ["yt:known", "yt:ghost"], title="P")
    store["library"]["videos"].pop("yt:ghost")
    store["library"]["videos"]["yt:known"]["title"] = "Day 1 上肢"

    courses = {c["id"]: c for c in _card(store, "yt:PL")["courses"]}
    assert courses["yt:known"]["titleMissing"] is False
    assert courses["yt:ghost"]["titleMissing"] is True
    assert courses["yt:ghost"]["title"] == ""

    # 标题是空串的（导入时拿到了记录、标题却是空的）同样算
    store["library"]["videos"]["yt:known"]["title"] = ""
    assert {c["id"] for c in _card(store, "yt:PL")["courses"] if c["titleMissing"]} == {
        "yt:known", "yt:ghost"}


def test_unchecking_that_course_takes_it_off_the_calendar_and_out_of_the_round():
    """线上的那一节：取消勾选 → 未来不再排它，一遍的总数少一节；勾回来两样都回来。"""
    store = new_store()
    add_playlist(store, "yt:PL", [f"yt:v{i}" for i in range(1, 4)] + ["yt:ghost"], title="P")
    store["library"]["videos"].pop("yt:ghost")
    for i in range(1, 4):
        store["library"]["videos"][f"yt:v{i}"]["dayLabel"] = i

    assert "yt:ghost" in ids(store, 0, 4)
    assert _card(store, "yt:PL")["total"] == 4

    store["library"]["playlists"]["yt:PL"]["excluded"] = ["yt:ghost"]
    assert "yt:ghost" not in ids(store, 0, 8)
    assert _card(store, "yt:PL")["total"] == 3

    store["library"]["playlists"]["yt:PL"]["excluded"] = []
    assert "yt:ghost" in ids(store, 0, 4)
    assert _card(store, "yt:PL")["total"] == 4


def test_the_api_refuses_to_leave_a_playlist_with_nothing_to_practise():
    """全部取消勾选 → 400，而且 store 一个字节不变（后端 `app/api/plan.py`）。"""
    with Boot() as app:
        before = app.store()
        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"excluded": ["yt:a1", "yt:a2"]})
        assert status == 400, body
        assert "至少要留一节" in str(body)
        assert app.store() == before

        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"excluded": ["yt:a1"]})
        assert status == 200, body
        assert app.store()["library"]["playlists"]["yt:PLA"]["excluded"] == ["yt:a1"]


# ---------------------------------------------------------------------------
# 二、片单的短名字
# ---------------------------------------------------------------------------


LONG = "FORGE | 8 Week Strength Training Program | Build Muscle at Home"


def test_a_playlist_without_a_name_of_its_own_falls_back_to_the_truncated_title():
    assert playlist_display_name({"title": "HIIT"}) == "HIIT"
    assert playlist_display_name({"title": LONG}) == short_name(LONG)
    assert short_name(LONG).endswith("…") and len(short_name(LONG)) == 30


def test_the_hardcoded_forge_level_up_hiit_table_is_gone():
    """`short_source_name` 那张表只对原主人的三个片单成立：新导入的片单一律走截断，
    所以同一个页面上有的片单有短名字、有的没有，而用户改不了。换成可编辑的短名字之后，
    写死的分支必须删干净——留着它，改名对这三个片单就是无效的。"""
    assert playlist_display_name({"title": LONG}) != "FORGE"
    assert playlist_display_name({"title": "NEW LEVEL UP 2.0 CHALLENGE 💦"}) != "Level Up"
    assert playlist_display_name({"title": "HIIT IT HARD - The Comeback"}) != "HIIT Hard"

    # 那张表的三个**输出**在代码里一个都不许再出现（两个例外，各有理由）：
    #
    # * `app/keywords.py`：从标题抽关键词的正则，清理的是视频标题，和片单叫什么名字无关；
    # * `app/migrations.py` 里 `_LEGACY_DISPLAY_NAMES` 那一个赋值：v8 拿它把「今天屏幕上
    #   已经是什么」固化成初始的 `displayName`（见那里的注释）。它是**一次性的历史包袱**，
    #   只活在迁移里——所以只豁免这一个赋值语句，`migrations.py` 的其余部分照样禁。
    banned = {"FORGE", "Level Up", "HIIT Hard", "HIIT IT HARD", "LEVEL UP"}
    offenders = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path.name == "keywords.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.ClassDef))
                and getattr(n, "body", None) and isinstance(n.body[0], ast.Expr)
                and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
        legacy = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
                  and path.name == "migrations.py"
                  and any(isinstance(t, ast.Name) and t.id == "_LEGACY_DISPLAY_NAMES"
                          for t in n.targets)]
        exempt = {id(n) for a in legacy for n in ast.walk(a)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docs and id(node) not in exempt
                    and node.value.strip() in banned):
                offenders.append((str(path.relative_to(ROOT)), node.lineno, node.value))
    assert offenders == [], offenders

    # 豁免必须窄到只有那一张表：显示路径上一个片单名都不许有。
    import app.schedule as schedule_mod

    sched_src = (ROOT / "app" / "schedule.py").read_text(encoding="utf-8")
    assert "_LEGACY_DISPLAY_NAMES" not in sched_src, "映射表又长回显示路径了"
    assert not hasattr(schedule_mod, "short_source_name")

    from tests.test_playlist_progress import _js_code_lines
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    js_offenders = [(no, line.strip()) for no, line in _js_code_lines(js)
                    if re.search(r"FORGE(?!BOARD)|forgeboard-store|LEVEL UP|HIIT|COMEBACK",
                                 line, re.I)
                    and "FORGEBOARD_PASSWORD" not in line
                    and "forgeboard-store-" not in line]
    assert js_offenders == [], js_offenders


def test_the_name_shows_up_everywhere_a_playlist_is_named():
    """进度卡、日历标签、今日页的片单名都走同一个短名字。"""
    store = two_playlists(a=3, b=3)
    store["library"]["playlists"]["yt:PLA"]["title"] = LONG
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows[d(0)]["displayLabel"] == f"{short_name(LONG)} Day1"

    store["library"]["playlists"]["yt:PLA"]["displayName"] = "力量"
    assert _card(store, "yt:PLA")["name"] == "力量"
    assert _card(store, "yt:PLA")["title"] == LONG
    rows = {r["date"]: r for r in build_schedule(store)}
    assert rows[d(0)]["displayLabel"] == "力量 Day1"
    assert rows[d(0)]["mains"][0]["label"] == "力量 Day1"


def test_renaming_moves_no_course_and_touches_no_settled_day():
    """改名只影响显示：排到的课、进度、已固定的日子一个都不变。"""
    store = two_playlists(-10, a=6, b=6)
    rec(store, -9, completed=True, status="completed")
    before_courses = ids(store, -10, 25)
    before_days = deepcopy(store["days"])
    before_round = [(c["id"], c["round"], c["done"], c["total"])
                    for c in playlist_progress(store)]

    store["library"]["playlists"]["yt:PLA"]["displayName"] = "力量"
    assert ids(store, -10, 25) == before_courses
    assert store["days"] == before_days
    assert [(c["id"], c["round"], c["done"], c["total"])
            for c in playlist_progress(store)] == before_round


def test_the_api_takes_a_name_and_gives_it_back_empty():
    with Boot() as app:
        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"displayName": "  力量  "})
        assert status == 200, body
        assert app.store()["library"]["playlists"]["yt:PLA"]["displayName"] == "力量"
        assert body["playlistProgress"][0]["name"] == "力量"

        status, body = app.request("PATCH", "/api/playlists/yt%3APLA", {"displayName": ""})
        assert status == 200, body
        assert app.store()["library"]["playlists"]["yt:PLA"]["displayName"] == ""

        status, body = app.request("PATCH", "/api/playlists/yt%3APLA",
                                   {"displayName": "名" * 41})
        assert status == 400, body


def test_reimporting_a_playlist_keeps_the_name_and_the_unchecked_courses():
    with Boot() as app:
        app.request("PATCH", "/api/playlists/yt%3APLA",
                    {"displayName": "力量", "excluded": ["yt:a1"]})
        status, body = app.request("POST", "/api/library/import", {
            "enrichDurations": False,
            "videos": [{"id": "yt:a3", "title": "A3", "durationSec": 600}],
            "playlist": {"id": "yt:PLA", "title": "FORGE 改了名字"},
        })
        assert status == 200, body
        pl = app.store()["library"]["playlists"]["yt:PLA"]
        assert pl["displayName"] == "力量"
        assert pl["excluded"] == ["yt:a1"]
        assert pl["videoIds"] == ["yt:a1", "yt:a2", "yt:a3"]


# ---------------------------------------------------------------------------
# 三、首页那三个数
# ---------------------------------------------------------------------------


def test_the_three_numbers_are_about_practice_not_about_the_render_window():
    """三个数：**这一遍还剩**（跟练中的片单这一遍还没练的节数）、**练过的课**、
    **练过的加练**。

    旧的三个数各有各的毛病，见下面两条测试：第一格数的是整个渲染窗口里的课，
    窗口有多长就有多大；第二格漏掉改过主课视频的日子；第三格连还没到的日子上
    预先写好的加练都数进去。
    """
    store = two_playlists(-3, a=5, b=5)
    rec(store, -3, completed=True, status="completed")        # A Day1
    rec(store, -2, completed=True, status="completed",        # 改主课视频 + 打卡
        mainOverrideVideoId="yt:b5")
    rec(store, -1, completed=True, status="completed",
        extras=[{"videoId": "yt:a5", "id": "yt:a5", "title": "A5", "durationSec": 300}])
    rec(store, 3, extras=[{"videoId": "yt:b4", "id": "yt:b4", "title": "B4",
                           "durationSec": 300}])              # 未来预先写的加练

    stats = today_stats(store)
    # A 练过 Day1（-3）+ -1 那天排到的一节；B 练过 Day5（改主课视频那天）
    assert stats["practicedCourses"] == 3
    assert stats["practicedExtras"] == 1
    assert stats["remainingThisRound"] == sum(
        c["total"] - c["done"] for c in playlist_progress(store) if c["following"])
    assert stats["remainingThisRound"] == 10 - 4


def test_the_number_that_is_left_counts_only_playlists_you_follow():
    store = two_playlists(a=5, b=5)
    assert today_stats(store)["remainingThisRound"] == 10
    store["library"]["playlists"]["yt:PLB"]["following"] = False
    store["settings"]["playlistOrder"] = ["yt:PLA"]
    assert today_stats(store)["remainingThisRound"] == 5
    store["library"]["playlists"]["yt:PLA"]["excluded"] = ["yt:a5"]
    assert today_stats(store)["remainingThisRound"] == 4


def test_a_day_whose_video_was_changed_still_counts_as_a_course_practised():
    """旧的「已完成主课」只数 `kind == "workout"` 的行，改过主课视频的日子
    （`kind == "custom"`）一节都不算——线上 16 天是这样练的，一天都没被数进去。"""
    store = two_playlists(-1, a=5, b=5)
    rec(store, -1, completed=True, status="completed", mainOverrideVideoId="yt:a3")
    as_v9(store)
    sched = build_schedule(store)
    row = next(r for r in sched if r["date"] == d(-1))
    assert row["kind"] == "custom" and row["completed"]
    assert today_stats(store, sched)["practicedCourses"] == 1


def test_an_extra_written_on_a_future_day_is_not_counted_yet():
    store = two_playlists(a=5, b=5)
    rec(store, 4, extras=[{"videoId": "yt:a4", "id": "yt:a4", "title": "A4",
                           "durationSec": 300}])
    assert today_stats(store)["practicedExtras"] == 0


def test_state_payload_carries_the_three_numbers():
    from unittest.mock import patch

    from app.payloads import state_payload

    store = two_playlists(a=3, b=3)
    with patch("app.payloads.save_store"):
        payload = state_payload(store, "u")
    assert payload["todayStats"] == today_stats(store)
    assert set(payload["todayStats"]) == {
        "remainingThisRound", "practicedCourses", "practicedExtras"}


def test_the_today_page_shows_those_three_and_not_the_render_window():
    from tests.test_playlist_progress import _js_code_lines

    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "countCourses(schedule())" not in js, "第一格还在数整个渲染窗口里的课"
    stats = js.split("function todayStatsHtml(")[1].split("\n  function ")[0]
    for key in ("remainingThisRound", "practicedCourses", "practicedExtras"):
        assert key in stats, key
    assert "todayStatsHtml(" in js.split("function renderToday()")[1]
    # 三格里不许再出现「计划总节数」这种数窗口的说法
    assert not [line for _no, line in _js_code_lines(js) if "计划总节数" in line]


# ---------------------------------------------------------------------------
# 四、第一次同时跟练两个以上片单
# ---------------------------------------------------------------------------


def test_the_hint_flag_starts_off_and_can_be_set_once():
    with Boot() as app:
        assert app.store()["settings"].get("rotationHintSeen") is False
        status, body = app.request("PATCH", "/api/settings", {"rotationHintSeen": True})
        assert status == 200, body
        assert app.store()["settings"]["rotationHintSeen"] is True
        assert body["store"]["settings"]["rotationHintSeen"] is True


def test_setting_the_hint_flag_moves_no_course():
    store = ab_store()
    store["library"]["playlists"]["yt:PLA"]["videoIds"] = ["yt:a1"]
    store["library"]["videos"]["yt:a1"] = {"id": "yt:a1", "title": "A1", "url": "",
                                           "durationSec": 600, "keywords": [],
                                           "dayLabel": 1, "sourceName": "A"}
    before = [r["displayLabel"] for r in build_schedule(store)]
    store["settings"]["rotationHintSeen"] = True
    assert [r["displayLabel"] for r in build_schedule(store)] == before


def test_the_plan_page_opens_the_rotation_step_once_and_remembers():
    """spec §6.1：**不做一步一步的引导**。只有第一次出现两个以上跟练中片单时，
    排课页把「怎么轮着来」主动展开一次；展开过就记下来，不再每次弹。"""
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    fn = js.split("function rotationHintDue(")[1].split("\n  function ")[0]
    assert "followedPlaylists().length > 1" in fn, "判据不是「两个以上跟练中片单」"
    assert "rotationHintSeen" in fn, "没看记号，每次都会展开"
    arrange = js.split("function arrangeCardHtml()")[1].split("function bindArrangeCard()")[0]
    assert "rotationHintDue()" in arrange, "排课卡没用这个判据"
    bind = js.split("function bindArrangeCard()")[1].split("\n  function ")[0]
    assert "rotationHintSeen" in bind, "展开之后没把记号存回去"


# ---------------------------------------------------------------------------
# 五、迁移 v8
# ---------------------------------------------------------------------------


# 线上四个片单的真实标题。前三个在 P6-B 之前由那张写死的映射表改名，屏幕上分别是
# 「FORGE」「HIIT Hard」「Level Up」；第四个认不出来，走的就是截断。
PROD_TITLES = {
    "yt:PL1": LONG,
    "yt:PL2": "HIIT IT HARD - The Comeback Challenge",
    "yt:PL3": "NEW LEVEL UP 2.0 CHALLENGE 💦",
    "yt:PL4": "🔥 PROJECT ROX 🔥|  HYROX at Home | Hybrid Training",
}
# 迁移前这四个片单在日历格子、进度卡上显示的名字（空 = 那时候就是截断）。
ON_SCREEN_BEFORE = {
    "yt:PL1": "FORGE",
    "yt:PL2": "HIIT Hard",
    "yt:PL3": "Level Up",
    "yt:PL4": "",
}


def _v7_store() -> dict:
    store = models.empty_store()
    store["version"] = 7
    store["settings"] = {"startDate": "2026-07-14", "playlistOrder": ["yt:PL1"]}
    store["library"]["playlists"] = {
        pid: {"id": pid, "title": title, "url": "", "videoIds": [f"yt:v{pid[-1]}"],
              "following": pid == "yt:PL1", "excluded": []}
        for pid, title in PROD_TITLES.items()
    }
    return store


def test_v8_keeps_the_name_that_is_already_on_the_screen():
    """**迁移前后页面一个字不变。** 那张写死的映射表（FORGE / Level Up / HIIT Hard）
    删得对——它只认原主人当时的三个片单，用户一个字都改不了。但删掉它的同时不把结论
    写进数据，上线那一刻每一格日历、每张进度卡都会从「FORGE」变成
    「FORGE | 8 Week Strength Train…」，用户得先手动改三个片单才能回到前一天的样子。
    所以 v8 拿它再用最后一次：**固化的是已经在屏幕上的东西**，而且从此可改。"""
    store = _v7_store()
    stats = run_migrations(store, stop_at=8)       # 测的是 v8 这一步
    assert store["version"] == 8
    named = stats["displayNames"]
    assert (named["playlists"], named["named"], named["kept"]) == (4, 3, 0)

    for pid, before in ON_SCREEN_BEFORE.items():
        pl = store["library"]["playlists"][pid]
        assert pl["displayName"] == before, pid
        # 显示出来的名字就是迁移前屏幕上那个；认不出来的照旧回退到截断。
        assert playlist_display_name(pl) == (before or short_name(PROD_TITLES[pid]))
    assert store["settings"]["rotationHintSeen"] is False


def test_v8_leaves_the_calendar_label_of_an_unrecognised_playlist_alone():
    """认不出来的片单（PROJECT ROX，以及以后导入的任何片单）留空 —— 和今天一样走截断，
    迁移**没有**替它编一个名字。"""
    store = _v7_store()
    run_migrations(store)
    rox = store["library"]["playlists"]["yt:PL4"]
    assert rox["displayName"] == ""
    assert playlist_display_name(rox) == short_name(PROD_TITLES["yt:PL4"])


def test_v8_leaves_every_calendar_label_exactly_as_it_was():
    """逐格比：迁移之后日历上的标签，就是迁移之前屏幕上的那几个字。"""
    store = _v7_store()
    store["settings"]["playlistOrder"] = ["yt:PL1", "yt:PL2", "yt:PL3"]
    for pid in ("yt:PL1", "yt:PL2", "yt:PL3"):
        store["library"]["playlists"][pid]["following"] = True
        vid = f"yt:{pid[-1]}v1"
        store["library"]["playlists"][pid]["videoIds"] = [vid]
        store["library"]["videos"][vid] = {
            "id": vid, "title": "Day 1", "url": "", "durationSec": 600,
            "keywords": [], "dayLabel": 1, "sourceName": PROD_TITLES[pid]}
    run_migrations(store)
    labels = {r["displayLabel"] for r in build_schedule(store)[:9] if r.get("main")}
    assert labels == {"FORGE Day1", "HIIT Hard Day1", "Level Up Day1"}
    assert {c["name"] for c in playlist_progress(store) if c["following"]} == {
        "FORGE", "HIIT Hard", "Level Up"}


def test_v8_does_not_overwrite_a_name_the_user_already_typed():
    store = _v7_store()
    store["library"]["playlists"]["yt:PL1"]["displayName"] = "力量"
    stats = run_migrations(store)["displayNames"]
    assert (stats["playlists"], stats["kept"]) == (3, 1)
    assert store["library"]["playlists"]["yt:PL1"]["displayName"] == "力量"


def test_v8_twice_is_the_same_as_once():
    store = _v7_store()
    run_migrations(store)
    store["library"]["playlists"]["yt:PL1"]["displayName"] = "力量"
    store["settings"]["rotationHintSeen"] = True
    once = deepcopy(store)
    assert run_migrations(store) is None
    assert store == once
    # 连形状补跑那条路也走一遍：形状说「都有了」，一个字都不该动。
    assert not has_no_display_name(store)
    run_migrations(store)
    assert store == once


def test_v8_never_refills_a_name_the_user_cleared():
    """用户把「FORGE」删掉、回到全名截断，是一个有效的选择。形状判据问的是
    **键在不在**，不是值空不空——所以重跑（包括新导入一个片单触发的形状补跑）
    不会把他刚删掉的名字又填回去。"""
    store = _v7_store()
    run_migrations(store)
    store["library"]["playlists"]["yt:PL1"]["displayName"] = ""
    assert not has_no_display_name(store)
    assert run_migrations(store) is None

    # 新导入一个片单、代码还没给它补上键：形状补跑只补这个新的，清空过的那个不动。
    store["library"]["playlists"]["yt:PL9"] = {
        "id": "yt:PL9", "title": "FORGE 2", "url": "", "videoIds": [],
        "following": False, "excluded": []}
    assert has_no_display_name(store)
    run_migrations(store)
    assert store["library"]["playlists"]["yt:PL1"]["displayName"] == ""


def test_v8_runs_again_for_a_store_stamped_v8_that_never_got_the_field():
    """`meta.version` 是**整个库**一份（交接文档 §8）：owner 迁到 v8 之后，别的用户的
    store 读出来已经标着 v8，迁移不会为它跑。所以按**形状**再认一次——和 v7 一样
    （P6-A 修订框）。"""
    store = _v7_store()
    store["version"] = 8
    assert has_no_display_name(store)
    stats = run_migrations(store)
    assert stats is not None and stats["displayNames"]["playlists"] == 4
    assert not has_no_display_name(store)
    assert {pid: pl["displayName"]
            for pid, pl in store["library"]["playlists"].items()} == ON_SCREEN_BEFORE


def test_v8_does_not_read_todays_date_and_moves_no_course():
    store = _v7_store()
    store["library"]["videos"]["yt:v1"] = {"id": "yt:v1", "title": "Day 1", "url": "",
                                           "durationSec": 600, "keywords": [],
                                           "dayLabel": 1, "sourceName": LONG}
    before = [(r["date"], (r.get("main") or {}).get("id")) for r in build_schedule(store)]
    run_migrations(store)
    assert [(r["date"], (r.get("main") or {}).get("id"))
            for r in build_schedule(store)] == before

# ---------------------------------------------------------------------------
# 六、片库卡要安静
# ---------------------------------------------------------------------------


def _library_card_js() -> str:
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    return js.split("function libraryPlaylistsHtml()")[1].split(
        "function bindLibraryPlaylists(")[0]


def test_the_library_card_says_nothing_about_renaming_unless_it_has_to():
    """四张卡片、四行「起个短名字，页面各处都用它」，全是噪音——尤其名字被迁移填好
    之后，那一行一个字的信息量都没有。一眼扫过去该看到的是：片单名 + 跟练开关 +
    进度 + 节数。只有真的需要提醒时（没起名字、而全名长到日历格子放不下）才说话。"""
    card = _library_card_js()
    zh = (ROOT / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")
    zh_map = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', zh))
    assert "起个短名字，页面各处都用它" not in card, "常驻那行说明还在"
    assert "起个短名字，页面各处都用它" not in zh, "常驻那行说明还在语言包里"
    # 唯一还留着的那句提醒必须挂在条件上，不是常驻。
    hint_key = 't("lib.renameTooLong")'
    assert hint_key in card
    assert "这个名字在日历格子里放不下" in zh_map["lib.renameTooLong"]
    before = card.split(hint_key)[0]
    assert re.search(r"tooLong\s*\?", before[-200:]), \
        "提醒没有挂在「放不下」这个条件上"
    assert "const tooLong = !p.displayName" in card and "CELL_NAME_MAX" in card


def test_the_rename_box_only_shows_up_when_you_ask_for_it():
    """改名输入框留着，但平时不占位置——想用的时候点一下「改名」才出来。"""
    card = _library_card_js()
    assert "data-rename-open" in card, "没有把改名叫出来的入口"
    assert "state.openRename.includes(p.id) || tooLong" in card, \
        "输入框不是按需出现（或者「放不下」时没有主动展开）"
    assert card.index("renaming") < card.index('data-rename="'), \
        "输入框没有挂在 renaming 上"

    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "openRename: []" in js, "state 里没有记住展开的卡（重渲染会自己合上）"
    bind = js.split("function bindLibraryPlaylists(")[1].split("\n  function ")[0]
    assert "data-rename-open" in bind, "「改名」没有绑事件"
    assert "state.openRename.filter" in bind, "改完没有收回去"


def test_the_card_is_quiet_until_you_open_something():
    """判据：安静状态下卡片上一行说明都没有。片单名 + 跟练开关 + 进度 + 节数，完。

    卡片模板里现在有两段 `class="note"`：一段挂在「放不下」这个条件上，另一段在
    「这一遍练哪几节」那个收起的 `<details>` 里面。两段都不是常驻——这条就是在钉
    这件事，谁再往卡片上加一句常驻说明都会红。
    """
    card = _library_card_js()
    picks_at = card.index('<details class="picks"')
    at = card.find('class="note"')
    seen = 0
    while at >= 0:
        seen += 1
        if at < picks_at:  # 在收起的清单外面 —— 必须挂在「放不下」那个条件上
            assert "tooLong" in card[max(0, at - 160):at], card[max(0, at - 160):at + 60]
        at = card.find('class="note"', at + 1)
    assert seen == 2, seen
    assert card.count('<div class="rename-row">') == 1
