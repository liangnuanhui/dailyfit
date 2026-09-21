"""P6 之后搭 store 的共用零件：片库里的片单、视频、日记录，日期相对今天现算。

不叫 `test_*.py`：`tests/run.py` 只把那种名字当测试文件收。
"""

from __future__ import annotations

from datetime import date, timedelta

from app import models
from app.schedule import build_schedule

TODAY = date.today()


def d(n: int) -> str:
    """n 天之后（负数 = 之前）。"""
    return (TODAY + timedelta(days=n)).isoformat()


def video(store: dict, vid: str, *, day: int | None = None, title: str | None = None,
          source: str = "", duration: int | None = 600) -> None:
    store["library"]["videos"][vid] = {
        "id": vid, "provider": vid.split(":", 1)[0], "nativeId": vid.split(":", 1)[-1],
        "title": title if title is not None else vid.upper(),
        "url": f"https://youtu.be/{vid.split(':', 1)[-1]}",
        "durationSec": duration, "keywords": [], "dayLabel": day, "sourceName": source,
    }


def add_playlist(store: dict, pid: str, ids: list[str], *, title: str | None = None,
                 following: bool = True, days: bool = False) -> None:
    """一个片单。`days=True`：第 i 个视频（从 1 数）标题带 Day i。"""
    for i, vid in enumerate(ids, start=1):
        if vid not in store["library"]["videos"]:
            video(store, vid, day=i if days else None)
    store["library"]["playlists"][pid] = {
        "id": pid, "title": title or pid, "url": "", "videoIds": list(ids),
        "following": following, "excluded": [], "displayName": "",
    }
    if following and pid not in store["settings"]["playlistOrder"]:
        store["settings"]["playlistOrder"].append(pid)


def new_store(start: int = 0) -> dict:
    """空 store，开练日 = `start` 天之后（负数 = 之前）。"""
    store = models.empty_store()
    store["settings"]["startDate"] = d(start)
    return store


def two_playlists(start: int = 0, a: int = 6, b: int = 6) -> dict:
    """A（`yt:a1..`）、B（`yt:b1..`）两个跟练中的片单，排列 `[A, B]`，Day 数字和导入顺序一致。"""
    store = new_store(start)
    add_playlist(store, "yt:PLA", [f"yt:a{i}" for i in range(1, a + 1)], title="A", days=True)
    add_playlist(store, "yt:PLB", [f"yt:b{i}" for i in range(1, b + 1)], title="B", days=True)
    return store


def rec(store: dict, n: int, **fields) -> dict:
    ds = d(n)
    store["days"][ds] = {"date": ds, **fields}
    return store["days"][ds]


def courses(store: dict, first: int = 0, count: int = 10, **kw) -> list[tuple[str, tuple]]:
    """从 `first` 天之后起 `count` 天：`(日期, 那天的主课 id 元组)`；休息是 `("rest",)`。"""
    rows = {r["date"]: r for r in build_schedule(store, **kw)}
    out = []
    for n in range(first, first + count):
        r = rows.get(d(n))
        if r is None:
            out.append((d(n), ()))
        elif r["kind"] == "rest":
            out.append((d(n), ("rest",)))
        else:
            out.append((d(n), tuple((m.get("video") or {}).get("id") for m in r["mains"])))
    return out


def ids(store: dict, first: int = 0, count: int = 10, **kw) -> list:
    """同 `courses`，只要每天的第一节（休息是 "rest"，没有行是 None）。"""
    return [c[0] if c else None for _d, c in courses(store, first, count, **kw)]
