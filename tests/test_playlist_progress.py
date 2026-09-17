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
"""

from __future__ import annotations

import ast
import re
from datetime import date, timedelta
from pathlib import Path

from app import models
from app.schedule import (
    active_playlist_ids,
    build_schedule,
    playlist_progress,
    practiced_counts,
    track_progress,
)
from app.settle import settle_past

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


def _playlist(store: dict, pid: str, title: str, ids: list[str]) -> None:
    store["library"]["playlists"][pid] = {
        "id": pid, "title": title, "url": "", "videoIds": list(ids)}
    for vid in ids:
        if vid not in store["library"]["videos"]:
            _video(store, vid)


def _track(store: dict, tid: str, queue: list[str], *, playlist_id=None,
           archived: bool = False, name: str | None = None) -> None:
    store["tracks"][tid] = {
        "id": tid, "name": name or tid, "playlistId": playlist_id, "archived": archived,
        "rounds": [{"n": 1, "queue": list(queue), "cursor": 0,
                    "done": False, "finishedAt": None}],
    }
    for vid in queue:
        if vid not in store["library"]["videos"]:
            _video(store, vid)
    if not archived:
        store["settings"].setdefault("trackOrder", []).append(tid)


def _store() -> dict:
    store = models.empty_store()
    store["settings"]["startDate"] = START.isoformat()
    store["settings"]["trackOrder"] = []
    return store


def _custom(store: dict, i: int, vid: str, *, completed: bool = True) -> None:
    """一个自选视频的日子：不走任何课表。"""
    store["days"][_d(i)] = {"date": _d(i), "mainOverrideVideoId": vid,
                            "consumeTrack": False, "completed": completed,
                            "extras": [], "note": ""}


def _five() -> dict:
    """片单 P 五节 v1..v5，一条轨道 T 引用它，但课表是空的：练的全是自选视频。"""
    store = _store()
    _playlist(store, "yt:P", "五节片单", [f"yt:v{i}" for i in range(1, 6)])
    _track(store, "T", [], playlist_id="yt:P", name="五节")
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
    store["days"][_d(0)] = {"date": _d(0), "status": "rest", "shiftSchedule": True,
                            "completed": False, "note": "",
                            "extras": [{"videoId": "yt:v2", "title": "x"}]}
    assert practiced_counts(build_schedule(store))["yt:v2"] == 1
    assert _card(store, "yt:P")["done"] == 1


def test_extras_are_recognised_in_every_shape_extra_video_id_accepts():
    store = _five()
    store["days"][_d(0)] = {"date": _d(0), "status": "rest", "shiftSchedule": True,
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
    _playlist(store, "yt:P", "P", ["yt:p1", "yt:p2"])
    _track(store, "T", ["yt:p1", "yt:p2"], playlist_id="yt:P")
    store["days"][_d(0)] = {"date": _d(0), "completed": True, "extras": [], "note": ""}
    card = _card(store, "yt:P")
    assert (card["done"], [m["id"] for m in card["missing"]]) == (1, ["yt:p2"])


def test_every_course_of_a_merged_day_counts():
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1", "yt:p2", "yt:p3"])
    _track(store, "T", ["yt:p1", "yt:p2", "yt:p3"], playlist_id="yt:P")
    store["days"][_d(0)] = {"date": _d(0), "courseCount": 2, "completed": True,
                            "extras": [], "note": ""}
    assert _card(store, "yt:P")["done"] == 2


def test_a_settled_day_counts_the_video_its_record_says_was_practised():
    """P5-A：已固定的日子改主课只改那天的 `settled.slots[*].videoId`，不动课表。"""
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1", "yt:p2"])
    _track(store, "T", ["yt:p1"], playlist_id="yt:P")
    store["days"][_d(0)] = {"date": _d(0), "completed": True, "extras": [], "note": ""}
    settle_past(store, today=START + timedelta(days=3))
    store["days"][_d(0)]["settled"]["slots"][0]["videoId"] = "yt:p2"
    card = _card(store, "yt:P")
    assert [m["id"] for m in card["missing"]] == ["yt:p1"]


# ---------------------------------------------------------------------------
# 三、课表混在一起：算视频，不算课表
# ---------------------------------------------------------------------------


def test_a_video_served_from_another_playlists_queue_counts_for_its_own_playlist():
    """片单 X 的课表里排出了片单 Y 的视频 → 算 Y，不算 X。"""
    store = _store()
    _playlist(store, "yt:X", "X", ["yt:x1", "yt:x2"])
    _playlist(store, "yt:Y", "Y", ["yt:y1", "yt:y2"])
    _track(store, "TX", ["yt:y1", "yt:x1"], playlist_id="yt:X")
    _track(store, "TY", ["yt:y2"], playlist_id="yt:Y")
    store["settings"]["trackOrder"] = ["TX", "TY"]
    store["days"][_d(0)] = {"date": _d(0), "completed": True, "extras": [], "note": ""}
    row = build_schedule(store)[0]
    assert row["trackId"] == "TX" and row["main"]["id"] == "yt:y1"
    assert _card(store, "yt:X")["done"] == 0
    assert _card(store, "yt:Y")["done"] == 1


def test_a_video_in_two_playlists_counts_for_both():
    store = _store()
    _playlist(store, "yt:X", "X", ["yt:shared", "yt:x2"])
    _playlist(store, "yt:Y", "Y", ["yt:shared", "yt:y2"])
    _track(store, "TX", [], playlist_id="yt:X")
    _track(store, "TY", [], playlist_id="yt:Y")
    _custom(store, 0, "yt:shared")
    assert _card(store, "yt:X")["done"] == 1
    assert _card(store, "yt:Y")["done"] == 1


# ---------------------------------------------------------------------------
# 四、卡片上有哪些片单
# ---------------------------------------------------------------------------


def test_cards_are_the_playlists_the_plan_uses():
    """引用 = 没有「不练了」的轨道 `playlistId` 指着它，或者课表里有它的课。

    只认 `playlistId` 不够：真实库「HIIT It Hard」那条轨道的 `playlistId` 是 None
    （P4-B 迁移按覆盖率 >= 90% 判，那时它的课表里 HIIT 不够 90%），可它的课表里
    排的几乎全是 HIIT。"""
    store = _store()
    _playlist(store, "yt:ByPointer", "指针", ["yt:a1"])
    _playlist(store, "yt:ByQueue", "课表", ["yt:b1", "yt:b2"])
    _playlist(store, "yt:ArchivedOnly", "不练了", ["yt:c1"])
    _playlist(store, "yt:Unused", "只导入", ["yt:d1"])
    _playlist(store, "yt:Empty", "空片单", [])
    _track(store, "T1", [], playlist_id="yt:ByPointer")
    _track(store, "T2", ["yt:b1", "yt:z9"], playlist_id=None)
    _track(store, "T3", ["yt:c1"], playlist_id="yt:ArchivedOnly", archived=True)
    assert active_playlist_ids(store) == ["yt:ByPointer", "yt:ByQueue"]
    assert [c["id"] for c in playlist_progress(store)] == ["yt:ByPointer", "yt:ByQueue"]


def test_a_playlist_used_by_both_an_archived_and_an_active_track_keeps_its_card():
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1"])
    _track(store, "Old", ["yt:p1"], playlist_id="yt:P", archived=True)
    _track(store, "New", ["yt:p1"])
    assert active_playlist_ids(store) == ["yt:P"]


def test_the_card_is_named_after_the_track_that_came_from_the_playlist():
    """片单标题往往很长（「FORGE | 8 Week Strength Training Program | …」），轨道名是
    用户自己可改的短名。没有轨道从这个片单来（`playlistId` 为空）时退回片单标题。"""
    store = _store()
    _playlist(store, "yt:X", "X 的很长很长的片单标题", ["yt:x1"])
    _playlist(store, "yt:Y", "Y 的片单标题", ["yt:y1"])
    _track(store, "TX", [], playlist_id="yt:X", name="X")
    _track(store, "TY", ["yt:y1"], playlist_id=None, name="改过名的轨道")
    assert [c["name"] for c in playlist_progress(store)] == ["X", "Y 的片单标题"]


# ---------------------------------------------------------------------------
# 五、旧的按轨道算的进度字段删掉了
# ---------------------------------------------------------------------------


def test_track_progress_no_longer_reports_rounds():
    """「遍」以后只表示「练了几遍」。轨道上按课表分段报的那几个数一个都不留，
    免得哪天又被哪个界面拿去显示成「第 N 遍」。"""
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1"])
    _track(store, "T", ["yt:p1"], playlist_id="yt:P")
    p = track_progress(store)["T"]
    for gone in ("roundCount", "roundNumber", "roundCompletedCount",
                 "roundQueueLen", "roundPercent"):
        assert gone not in p, gone
    for kept in ("queueLen", "next", "archived", "consumedCount", "deletable",
                 "editableRound", "editableFrom", "skippableCount"):
        assert kept in p, kept


def test_skippable_count_is_what_skip_remaining_would_drop():
    """「剩下的不排了」只去掉**模拟此刻站着的那一段**里没排出去的课（`current_round`）。
    确认框要报出这个数：真实库 FORGE 那一段只剩 2 节，后面还有 24 节，不说数字的话
    用户会以为 26 节都去掉。"""
    store = _store()
    _playlist(store, "yt:P", "P", ["yt:p1"])
    _track(store, "T", ["yt:p1", "yt:p2", "yt:p3"], playlist_id="yt:P")
    store["tracks"]["T"]["rounds"][0]["done"] = True
    store["tracks"]["T"]["rounds"].append(
        {"n": 2, "queue": ["yt:p1", "yt:p2"], "cursor": 0, "done": False, "finishedAt": None})
    store["settings"]["startDate"] = date.today().isoformat()
    store["days"][date.today().isoformat()] = {"date": date.today().isoformat(),
                                               "completed": True, "extras": [], "note": ""}
    p = track_progress(store)["T"]
    assert p["consumedCount"] == 1
    assert p["skippableCount"] == 2


def test_state_payload_carries_the_playlist_cards():
    from unittest.mock import patch

    from app.payloads import state_payload

    store = _five()
    _custom(store, 0, "yt:v1")
    with patch("app.payloads.save_store"):
        payload = state_payload(store, "u")
    assert [c["id"] for c in payload["playlistProgress"]] == ["yt:P"]
    assert payload["playlistProgress"][0]["done"] == 1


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


def test_the_page_only_says_bian_on_the_progress_card():
    """排课编辑器、计划页的片单卡、片库页曾经用「第 N 遍」指课表的分段，和进度卡的
    「第 N 遍」（练了几遍）同时出现。用户：「对于用户而言，多一个需要理解的词语，
    就是一种负担」。"""
    text = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    start = text.index("function playlistProgressHtml(")
    end = text.index("\n  }\n", start)
    card_lines = range(text[:start].count("\n") + 1, text[:end].count("\n") + 2)
    offenders = [(no, line.strip()) for no, line in _js_code_lines(text)
                 if "遍" in line and no not in card_lines]
    assert offenders == [], offenders
    assert any("遍" in line for no, line in _js_code_lines(text) if no in card_lines)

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
