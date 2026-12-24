"""片单练了几遍（P5-A3）。

用户定的规则，原话：

> 正确的定义应该是：一遍 = 片单里每一节都至少练过一次，按这个原则来算

用户自己追问过的反例，规则必须过得了这一关：

> 例如我特别喜欢 forge list 中的 day 5，这个视频连续练了 5 遍，那就会显示这个 list
> 练了 5 遍？

**答案是否。** 所以进度数的是「每一节练过几次」，取最少的那一节：

    练满的遍数   = min(每一节练过的次数)
    当前这一遍   = 练满的遍数 + 1
    这一遍的进度 = 练过次数 >= 当前这一遍 的节数 / 片单总节数

**为什么不再数课表。** 旧进度卡是「第 N 遍 · x/y」：把某条轨道课表里打了卡的格子
按「遍」切段来数。它默认一个片单的课表里只排这个片单的课，而用户的真实数据里不是：
FORGE 课表打了卡的 19 格里只有 10 格是 FORGE 视频，另有 9 天 FORGE 课是从 HIIT 的
课表里排出来的，FORGE Day 1–5 是 7 月自选的视频、根本没走课表。所以进度只看
**练了哪个视频**，不看它是从哪张课表里排出来的。

P6 删了轨道：卡片按片单出（片库里每个有课的片单一张，带 `following`，首页只显示跟练中的），
名字就是片单标题，「还差哪几节」按排课顺序（标题里的 Day 数字）列。
"""

from __future__ import annotations

import ast
import re
from datetime import date, timedelta
from pathlib import Path

from app import models
from app.schedule import (
    build_schedule,
    playlist_progress,
    practiced_counts,
)
from app.settle import settle_past
from tests.legacy_days import as_v9

ROOT = Path(__file__).resolve().parents[1]
START = date(2026, 7, 1)


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------


def _d(i: int) -> str:
    return (START + timedelta(days=i)).isoformat()


def _video(store: dict, vid: str, title: str | None = None) -> None:
    store["library"]["videos"][vid] = {
        "id": vid, "provider": "yt", "nativeId": vid.split(":", 1)[-1],
        "title": title or vid.upper(), "url": f"https://youtu.be/{vid}",
        "durationSec": 600, "keywords": [], "dayLabel": None, "sourceName": "",
    }


def _playlist(store: dict, pid: str, title: str, ids: list[str], *,
              following: bool = False) -> None:
    store["library"]["playlists"][pid] = {
        "id": pid, "title": title, "url": "", "videoIds": list(ids),
        "following": following, "excluded": []}
    for vid in ids:
        if vid not in store["library"]["videos"]:
            _video(store, vid)
    if following:
        store["settings"]["playlistOrder"].append(pid)


def _store() -> dict:
    store = models.empty_store()
    store["settings"]["startDate"] = START.isoformat()
    return store


def _custom(store: dict, i: int, vid: str, *, completed: bool = True) -> None:
    """一个自选视频的日子（改主课视频）。"""
    store["days"][_d(i)] = {"date": _d(i), "completed": completed, "extras": [], "note": "",
                            "plan": {"kind": "custom", "turns": 0, "manual": True,
                                     "slots": [{"playlistId": None, "videoId": vid}]}}


def _five() -> dict:
    """片单 P 五节 v1..v5，没有跟练：练的全是自选视频。"""
    store = _store()
    _playlist(store, "yt:P", "五节", [f"yt:v{i}" for i in range(1, 6)])
    return store


def _card(store: dict, pid: str) -> dict:
    cards = {c["id"]: c for c in playlist_progress(store)}
    return cards[pid]


def _line(card: dict) -> str:
    return f"{card['name']} · 第 {card['round']} 遍 · {card['done']}/{card['total']}"


# ---------------------------------------------------------------------------
# 一、用户的反例
# ---------------------------------------------------------------------------


def test_one_course_five_times_is_not_five_rounds():
    """其余各练 1 次、有一节练了 5 次 → 第 1 遍练满，第 2 遍只有那一节算。"""
    store = _five()
    i = 0
    for _ in range(5):
        _custom(store, i, "yt:v5")
        i += 1
    for vid in ["yt:v1", "yt:v2", "yt:v3", "yt:v4"]:
        _custom(store, i, vid)
        i += 1
    card = _card(store, "yt:P")
    assert _line(card) == "五节 · 第 2 遍 · 1/5"
    assert card["completedRounds"] == 1


def test_one_course_five_times_with_one_never_practised_is_still_the_first_round():
    store = _five()
    i = 0
    for _ in range(5):
        _custom(store, i, "yt:v5")
        i += 1
    for vid in ["yt:v1", "yt:v2", "yt:v3"]:
        _custom(store, i, vid)
        i += 1
    card = _card(store, "yt:P")
    assert _line(card) == "五节 · 第 1 遍 · 4/5"
    assert card["completedRounds"] == 0
    assert [m["id"] for m in card["missing"]] == ["yt:v4"]
    assert card["percent"] == 80.0


def test_nothing_practised_is_the_first_round_at_zero():
    card = _card(_five(), "yt:P")
    assert _line(card) == "五节 · 第 1 遍 · 0/5"
    assert len(card["missing"]) == 5


def test_every_course_once_starts_the_second_round_at_zero():
    store = _five()
    for i, vid in enumerate(f"yt:v{n}" for n in range(1, 6)):
        _custom(store, i, vid)
    card = _card(store, "yt:P")
    assert _line(card) == "五节 · 第 2 遍 · 0/5"
    assert card["completedRounds"] == 1
    assert len(card["missing"]) == 5


def test_missing_courses_are_named_by_their_video_title():
    """FORGE 片单的 `videoIds` 顺序是倒的（最后一个是 Day 1），下标推不出 Day 几。"""
    store = _five()
    store["library"]["videos"]["yt:v4"]["title"] = "Day 4 · 腿"
    for i, vid in enumerate(["yt:v1", "yt:v2", "yt:v3", "yt:v5"]):
        _custom(store, i, vid)
    card = _card(store, "yt:P")
    assert card["missing"] == [{"id": "yt:v4", "title": "Day 4 · 腿"}]


def test_a_duplicate_id_in_a_playlist_is_one_course():
    store = _five()
    store["library"]["playlists"]["yt:P"]["videoIds"].append("yt:v1")
    assert _card(store, "yt:P")["total"] == 5


# ---------------------------------------------------------------------------
# 二、什么算「练过」
# ---------------------------------------------------------------------------


def test_an_extra_on_a_rest_day_counts_without_any_main_course():
    """「加了就算」：休息日有加练就算练过（`build_forward_schedule` 的 `rest_row`）。"""
    store = _five()
    store["days"][_d(0)] = {"date": _d(0), "plan": {"kind": "rest", "slots": [], "turns": 0, "restReason": "休息", "manual": True},
                            "completed": False, "note": "",
                            "extras": [{"videoId": "yt:v2", "title": "x"}]}
    assert practiced_counts(build_schedule(store))["yt:v2"] == 1
    assert _card(store, "yt:P")["done"] == 1


def test_extras_are_recognised_in_every_shape_extra_video_id_accepts():
    store = _five()
    store["days"][_d(0)] = {"date": _d(0), "plan": {"kind": "rest", "slots": [], "turns": 0, "restReason": "休息", "manual": True},
                            "completed": False, "note": "", "extras": [
                                {"videoId": "yt:v1"},
                                {"id": "yt:v2"},
                                {"url": "https://www.youtube.com/watch?v=v3"},
                                {"title": "https://youtu.be/v4"},
                            ]}
    card = _card(store, "yt:P")
    assert card["done"] == 4
    assert [m["id"] for m in card["missing"]] == ["yt:v5"]


def test_an_extra_on_a_completed_training_day_counts_too():
    store = _five()
    _custom(store, 0, "yt:v1")
    store["days"][_d(0)]["extras"] = [{"videoId": "yt:v2"}]
    assert _card(store, "yt:P")["done"] == 2


def test_a_day_that_was_not_ticked_off_does_not_count():
    """和周 / 月回顾同一个判据（`completed_duration_by_day` 只看 `completed`）。"""
    store = _five()
    _custom(store, 0, "yt:v1", completed=False)
    store["days"][_d(0)]["extras"] = [{"videoId": "yt:v2"}]
    assert _card(store, "yt:P")["done"] == 0


def test_a_scheduled_day_counts_the_video_it_actually_served():
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1", "yt:p2"], following=True)
    store["days"][_d(0)] = {"date": _d(0), "completed": True, "extras": [], "note": ""}
    card = _card(store, "yt:P")
    assert (card["done"], [m["id"] for m in card["missing"]]) == (1, ["yt:p2"])


def test_every_course_of_a_merged_day_counts():
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1", "yt:p2", "yt:p3"], following=True)
    store["days"][_d(0)] = {"date": _d(0), "courseCount": 2, "completed": True,
                            "extras": [], "note": ""}
    as_v9(store)
    assert _card(store, "yt:P")["done"] == 2


def test_a_settled_day_counts_the_video_its_record_says_was_practised():
    """P5-A：已固定的日子改主课只改那天的记录（P9 起是 `plan.slots[*].videoId`）。"""
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1", "yt:p2"], following=True)
    store["days"][_d(0)] = {"date": _d(0), "completed": True, "extras": [], "note": ""}
    settle_past(store, today=START + timedelta(days=3))
    store["days"][_d(0)]["plan"]["slots"][0]["videoId"] = "yt:p2"
    card = _card(store, "yt:P")
    assert [m["id"] for m in card["missing"]] == ["yt:p1"]


# ---------------------------------------------------------------------------
# 三、算视频，不算从哪里排出来
# ---------------------------------------------------------------------------


def test_a_video_in_two_playlists_counts_for_both():
    store = _store()
    _playlist(store, "yt:X", "X", ["yt:shared", "yt:x2"])
    _playlist(store, "yt:Y", "Y", ["yt:shared", "yt:y2"])
    _custom(store, 0, "yt:shared")
    assert _card(store, "yt:X")["done"] == 1
    assert _card(store, "yt:Y")["done"] == 1


def test_a_course_of_one_followed_playlist_practised_as_another_days_override_counts():
    store = _store()
    _playlist(store, "yt:X", "X", ["yt:x1", "yt:x2"], following=True)
    _playlist(store, "yt:Y", "Y", ["yt:y1", "yt:y2"], following=True)
    _custom(store, 0, "yt:y2")
    store["days"][_d(1)] = {"date": _d(1), "completed": True, "extras": [], "note": ""}
    rows = build_schedule(store)
    assert rows[1]["playlistId"] == "yt:X" and rows[1]["main"]["id"] == "yt:x1"
    assert (_card(store, "yt:X")["done"], _card(store, "yt:Y")["done"]) == (1, 1)


# ---------------------------------------------------------------------------
# 四、卡片上有哪些片单
# ---------------------------------------------------------------------------


def test_every_playlist_with_courses_has_a_card_that_says_whether_it_is_followed():
    """P6 spec §6.1 / §6.2：首页只显示跟练中的，片库页每个片单都显示「第 N 遍 · x/y」——
    关掉跟练，练过的记录不会消失。空片单没有「一遍」可言，不出卡片。"""
    store = _store()
    _playlist(store, "yt:Followed", "跟练", ["yt:a1"], following=True)
    _playlist(store, "yt:Imported", "只导入", ["yt:d1"])
    _playlist(store, "yt:Empty", "空片单", [])
    cards = playlist_progress(store)
    assert [(c["id"], c["following"]) for c in cards] == [
        ("yt:Followed", True), ("yt:Imported", False)]


def test_the_card_is_named_after_the_playlist():
    store = _store()
    _playlist(store, "yt:X", "X 的很长很长的片单标题", ["yt:x1"], following=True)
    assert [(c["name"], c["title"]) for c in playlist_progress(store)] == [
        ("X 的很长很长的片单标题", "X 的很长很长的片单标题")]


def test_missing_courses_are_listed_in_scheduling_order():
    """「还差哪几节」按排课顺序（Day 数字），不按导入顺序（线上 FORGE 存的是倒序）。"""
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:v3", "yt:v2", "yt:v1"])
    for n in (1, 2, 3):
        store["library"]["videos"][f"yt:v{n}"]["dayLabel"] = n
    assert [m["id"] for m in _card(store, "yt:P")["missing"]] == ["yt:v1", "yt:v2", "yt:v3"]


def test_state_payload_carries_the_playlist_cards():
    from unittest.mock import patch

    from app.payloads import state_payload

    store = _five()
    _custom(store, 0, "yt:v1")
    with patch("app.payloads.save_store"):
        payload = state_payload(store, "u")
    assert [c["id"] for c in payload["playlistProgress"]] == ["yt:P"]
    assert payload["playlistProgress"][0]["done"] == 1
    assert "progress" not in payload


# ---------------------------------------------------------------------------
# 六、「遍」这个字只留在进度卡上
# ---------------------------------------------------------------------------


def _js_code_lines(text: str) -> list[tuple[int, str]]:
    """app.js 里不是注释的行。块注释整段去掉；`//` 开头的行去掉。"""
    out = []
    in_block = False
    for no, line in enumerate(text.splitlines(), start=1):
        s = line.strip()
        if in_block:
            if "*/" in s:
                in_block = False
            continue
        if s.startswith("/*"):
            in_block = "*/" not in s
            continue
        if s.startswith("//") or s.startswith("*"):
            continue
        out.append((no, line))
    return out


def test_the_page_only_says_bian_about_how_many_times_a_playlist_was_practised():
    """排课编辑器、计划页的片单卡曾经用「第 N 遍」指课表的分段，和进度卡的「第 N 遍」
    （练了几遍）同时出现。用户：「对于用户而言，多一个需要理解的词语，就是一种负担」。

    P6：「第 N 遍 · x/y」只由 `roundText` 一处拼出来，首页进度卡和片库的片单卡都调它
    （P6 spec §6.1 要片库卡片也显示）。别处的 `遍` 一律不许。

    **P6-B 多了两处**：首页第一格「这一遍还剩」（`todayStatsHtml`）、片库那张勾选
    清单「这一遍练哪几节」（`libraryPlaylistsHtml`）。两处都不是破例——它们说的
    「这一遍」和进度卡逐字同义（片单里每一节都至少练过一次算一遍），数的也是同一套
    `playlist_progress`。这条测试守的是**「遍」这个字只有一个意思**，不是「只在一个
    函数里出现」。

    **P7-B 又多一处**：回顾页「一遍用了多久」（`reviewRoundsHtml`）。同一个意思——
    判定哪天练满一遍用的就是 P5-A3 那个 `min(每一节练过的次数)`（服务端
    `schedule.review_rounds`，和 `playlist_progress` 的 `completedRounds` 同一个
    `min`）。这里说「这一遍从哪天到哪天」，用户不用学第二个词。"""
    text = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    allowed: set[int] = set()
    for fn in ("function roundText(", "function playlistProgressHtml(",
               "function todayStatsHtml(", "function libraryPlaylistsHtml(",
               "function reviewRoundsHtml("):
        start = text.index(fn)
        end = text.index("\n  }\n", start)
        allowed.update(range(text[:start].count("\n") + 1, text[:end].count("\n") + 2))
    offenders = [(no, line.strip()) for no, line in _js_code_lines(text)
                 if "遍" in line and no not in allowed]
    assert offenders == [], offenders
    assert 't("today.roundText"' in text[text.index("function roundText("):text.index("\n  }\n", text.index("function roundText("))]

    zh_text = (ROOT / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")
    zh_bian_keys = {k for k, v in re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', zh_text) if "遍" in v}
    allowed_zh_keys = {
        "today.statRemaining", "today.statRemainingSub", "today.roundText", "today.missingCount",
        "review.roundsTitle", "review.roundsNth", "review.roundsMore", "review.roundsEmpty",
        "lib.picksSummary", "lib.picksNote",
    }
    assert zh_bian_keys and zh_bian_keys <= allowed_zh_keys, zh_bian_keys - allowed_zh_keys

    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "遍" not in re.sub(r"<!--.*?-->", "", html, flags=re.S)


def test_server_messages_do_not_say_bian():
    """报错会原样弹在页面上（`toast(e.message)`）。只查字符串字面量，不查 docstring。"""
    offenders = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", [])
                if body and isinstance(body[0], ast.Expr) and isinstance(
                        getattr(body[0], "value", None), ast.Constant):
                    docstrings.add(id(body[0].value))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings and "遍" in node.value):
                offenders.append((str(path.relative_to(ROOT)), node.lineno, node.value))
    assert offenders == [], offenders
