"""排课模式：轮流来（rotate）还是一个练完再练下一个（sequential）——P4-E 起，P6 按片单。

P4-E 这里守的是「换模式先冻前缀」和「sequential 扛得住改队列长度」。P6 删了轨道：
过去是固定记录，换模式够不着它们（`tests/test_settled_leak_table.py` 那一行探针）；
课表没有了，也就没有「队列长度」可改。

P6 之后 sequential 的意思要重新说清楚，因为**一遍练完会自动开始下一遍**（P6 spec §9 第
3 条）——「一个片单练完」不再有终点。现在的规则（`build_forward_schedule` 的 docstring）：

    先练「当前这一遍」最小的那个片单；一样小，先练这一遍已经开了头的；再一样，按排列。

于是两个片单各练一遍、交替进行：A 这一遍练完，换 B 这一遍，再回到 A 的下一遍。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from app import models
from app.settle import settle_past
from tests.boot import Boot
from tests.legacy_days import as_v9
from tests.playlist_store import ids, rec, two_playlists


def _seq(store, n=12):
    return "".join(v[3].upper() if v else "-" for v in ids(store, 0, n))


def test_a_store_without_the_key_is_rotate():
    store = two_playlists(a=3, b=3)
    assert "scheduleMode" not in store["settings"]
    assert _seq(store, 6) == "ABABAB"


def test_sequential_runs_a_round_of_one_then_a_round_of_the_other():
    store = two_playlists(a=3, b=2)
    store["settings"]["scheduleMode"] = "sequential"
    assert _seq(store, 10) == "AAABBAAABB"


def test_sequential_follows_the_order_the_user_put_the_playlists_in():
    store = two_playlists(a=2, b=2)
    store["settings"].update(scheduleMode="sequential", playlistOrder=["yt:PLB", "yt:PLA"])
    assert _seq(store, 8) == "BBAABBAA"


def test_sequential_ignores_repetitions_in_the_order():
    store = two_playlists(a=2, b=2)
    store["settings"].update(scheduleMode="sequential",
                             playlistOrder=["yt:PLA", "yt:PLA", "yt:PLB"])
    assert _seq(store, 8) == "AABBAABB"


def test_sequential_lets_a_playlist_that_is_behind_catch_up_first():
    """A 已经练满一遍、B 还没开始：先把 B 这一遍练完。"""
    store = two_playlists(start=-2, a=2, b=3)
    store["settings"]["scheduleMode"] = "sequential"
    rec(store, -2, completed=True, status="completed")
    rec(store, -1, completed=True, status="completed")
    settle_past(store)
    assert _seq(store, 7) == "BBBAABB"


def test_a_rest_and_a_merge_keep_their_meaning_in_sequential():
    store = two_playlists(a=3, b=3)
    store["settings"]["scheduleMode"] = "sequential"
    rec(store, 1, status="rest", restReason="休息")
    rec(store, 3, courseCount=2)
    as_v9(store)
    got = ids(store, 0, 5)
    assert got[:3] == ["yt:a1", "rest", "yt:a2"]
    assert got[3:] == ["yt:a3", "yt:b2"]          # 并课那天是 a3 + b1


def test_three_playlists_run_one_after_another():
    store = two_playlists(a=2, b=2)
    from tests.playlist_store import add_playlist
    add_playlist(store, "yt:PLC", ["yt:c1", "yt:c2"], title="C", days=True)
    store["settings"]["scheduleMode"] = "sequential"
    assert _seq(store, 12) == "AABBCCAABBCC"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def _seed_api() -> None:
    models.save_store(two_playlists(start=-12, a=10, b=10), models.owner_user_id())


def test_patching_the_mode_stores_it_and_leaves_the_past():
    with Boot(seed=_seed_api) as app:
        today = date.today().isoformat()
        before = [r for r in app.request("GET", "/api/schedule")[1]["schedule"]
                  if r["date"] < today]
        status, body = app.request("PATCH", "/api/settings", {"scheduleMode": "sequential"})
        assert status == 200, (status, body)
        store = app.store()
        assert store["settings"]["scheduleMode"] == "sequential"
        after = [r for r in body["schedule"] if r["date"] < today]
        assert after == before, "换模式把过去改掉了"


def test_an_unknown_mode_is_refused_before_it_touches_the_store():
    with Boot(seed=_seed_api) as app:
        status, body = app.request("PATCH", "/api/settings", {"scheduleMode": "zigzag"})
        assert status in (400, 422), (status, body)
        assert "scheduleMode" not in app.store()["settings"]


def test_patching_only_the_start_date_does_not_invent_a_mode():
    """部分更新：没传的字段一个都不许碰（`SettingsPatch` 的规矩）。"""
    def seed() -> None:
        models.save_store(two_playlists(start=0), models.owner_user_id())

    with Boot(seed=seed) as app:
        status, _ = app.request("PATCH", "/api/settings", {"startDate": "2026-07-01"})
        assert status == 200, status
        settings = app.store()["settings"]
        assert "scheduleMode" not in settings
        assert settings["playlistOrder"] == ["yt:PLA", "yt:PLB"]


def test_order_and_mode_can_be_changed_in_one_patch():
    with Boot(seed=_seed_api) as app:
        status, _ = app.request("PATCH", "/api/settings",
                                {"playlistOrder": ["yt:PLB", "yt:PLA"],
                                 "scheduleMode": "sequential"})
        assert status == 200, status
        store = app.store()
        assert store["settings"]["playlistOrder"] == ["yt:PLB", "yt:PLA"]
        assert store["settings"]["scheduleMode"] == "sequential"


def test_the_state_payload_carries_the_mode_so_the_page_can_show_it():
    with Boot(seed=_seed_api) as app:
        app.request("PATCH", "/api/settings", {"scheduleMode": "sequential"})
        _, state = app.request("GET", "/api/state")
        assert state["store"]["settings"]["scheduleMode"] == "sequential"


# ---------------------------------------------------------------------------
# 界面：② 那一步的五档
# ---------------------------------------------------------------------------


def test_the_plan_page_offers_the_fifth_mode():
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(
        encoding="utf-8")
    modes = js.split("function modeOptionsHtml(")[1].split("function manualOpen()")[0]
    assert '"sequential"' in modes, "模式选择器里没有第五档"
    for key in ("rotate", "weighted", "single", "manual"):
        assert f'"{key}"' in modes, f"原来的第 {key} 档没了"

    bind = js.split("function bindArrangeCard()")[1]
    assert "scheduleMode" in bind, "保存时没把 scheduleMode 发给服务端"
    assert "playlistOrder" in bind, "保存时发的还是 trackOrder"
    assert "引擎今天做不到" not in js
