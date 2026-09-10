"""Slow calls must not hold the global store lock, and must not write back stale data.

Two halves, and they are the same bug seen from two sides:

* the *shape* — while a route is on the network, another thread has to be able
  to take ``store_lock()``. That is the whole point of the self-locked routes,
  and it is checked by actually trying to acquire the lock from a second thread
  while a faked-out slow call is running. (``_STORE_LOCK`` is re-entrant, so the
  probe is meaningless on the request's own thread — it must be a different one.)
* the *consequence* — once the slow call runs unlocked, the snapshot it started
  from is stale by however long the network took. Anything written back must be
  merged by id onto a freshly loaded store, never splatted over it.

No network here: every slow call is monkeypatched.

--------------------------------------------------------------------------
P2b-1 第二段（下）的两处改动：

1. 脚手架换成 `tests/boot.py` 那份共用的 uvicorn `Boot`（spec §13.1）。补丁目标
   跟着 handler 走：`server.enrich_durations` → `app.api.library`、
   `server.push_store` → `app.api.sync`、`server.save_store` → `app.api.days`。
2. **原来断言 `Handler._store_guard(path)` 返回值和两个 frozenset 成员关系的那
   两条不在了**，因为它们断言的东西（`UNLOCKED_API` / `SELF_LOCKED_API` /
   `_store_guard`）随 `app/server.py` 一起删掉了。接替它们的是
   `tests/test_api_routes.py::test_lock_shape_matches_the_spec_table`
   —— 逐行核对全部 21 条路由的锁形态，比原来的集合成员关系强（spec §13.3）。
   原名和接替关系记在这里，免得以后有人以为是删着玩的：

   | 原测试 | 接替者 |
   | --- | --- |
   | `test_the_two_lock_sets_do_not_overlap` | `test_lock_shape_matches_the_spec_table`（每条路由**恰好一个**锁形态标记，`lock_shape()` 不许是 `None`；重叠这个概念不再可能存在） |
   | `test_store_guard_only_stands_down_for_the_two_sets` | 同上（按「方法 + 路径」逐行对表，不再只看 path） |

   端到端那两条（`..._still_holds_the_lock_end_to_end`、
   `test_parse_still_reads_the_store_without_waiting_for_the_lock`）**原名照搬**，
   仍然在下面。
"""

from __future__ import annotations

from app import models
from app.api import days as days_routes
from app.api import library as library_routes
from app.api import sync as sync_routes
from app.providers import merge_enriched_durations, select_library_batch
from tests.boot import Boot, lock_is_free, patched

_lock_is_free = lock_is_free


# --------------------------------------------------------------------------
# the merge function itself (no HTTP, no threads)
# --------------------------------------------------------------------------


def _library(**overrides):
    lib = {
        "yt:a1": {
            "id": "yt:a1",
            "title": "新标题",
            "url": "https://youtu.be/fresh",
            "durationSec": None,
            "keywords": ["新关键词"],
            "sourceName": "新来源",
        }
    }
    lib["yt:a1"].update(overrides)
    return lib


def test_merge_writes_duration_and_nothing_else():
    """The enriched entry carries a whole stale record; only the duration lands."""
    lib = _library()
    stale = {
        "id": "yt:a1",
        "title": "旧标题",
        "url": "https://youtu.be/stale",
        "durationSec": 600,
        "keywords": ["旧关键词"],
        "sourceName": "旧来源",
    }
    filled = merge_enriched_durations(lib, [stale])

    assert filled == 1, filled
    v = lib["yt:a1"]
    assert v["durationSec"] == 600, v
    assert v["title"] == "新标题", v
    assert v["url"] == "https://youtu.be/fresh", v
    assert v["keywords"] == ["新关键词"], v
    assert v["sourceName"] == "新来源", v


def test_merge_does_not_resurrect_a_deleted_video():
    """Deleted while we were on the network: it stays deleted."""
    lib: dict[str, dict] = {}
    filled = merge_enriched_durations(
        lib, [{"id": "yt:a1", "title": "旧标题", "durationSec": 600}]
    )
    assert lib == {}, lib
    assert filled == 1, filled  # the enrich did find one; it just had nowhere to go


def test_merge_leaves_an_unknown_duration_alone():
    """A None duration means 'still unknown' and must not clobber a real one."""
    lib = _library(durationSec=42)
    filled = merge_enriched_durations(lib, [{"id": "yt:a1", "durationSec": None}])
    assert lib["yt:a1"]["durationSec"] == 42, lib
    assert filled == 0, filled


def test_select_library_batch_hands_out_copies():
    """The batch crosses the lock boundary, so it must not alias the store."""
    lib = _library()
    batch = select_library_batch(lib, None)
    batch[0]["title"] = "被改坏了"
    assert lib["yt:a1"]["title"] == "新标题", lib


def test_select_library_batch_skips_unknown_ids():
    lib = _library()
    assert select_library_batch(lib, ["yt:a1", "yt:nope"]) == [lib["yt:a1"]]


# --------------------------------------------------------------------------
# the routes: what happens to a write that lands while the slow call runs
# --------------------------------------------------------------------------


def test_enrich_route_keeps_an_edit_made_during_the_wait():
    """Someone renames a video mid-enrich. The merge must not undo it."""
    with Boot() as app:
        def slow_enrich(videos, limit=None):
            # stand in for another request arriving while we are on the network
            s = models.load_store()
            s["library"]["videos"]["yt:a1"]["title"] = "改过的标题"
            s["days"]["2026-08-01"] = {"date": "2026-08-01", "note": "并发写"}
            models.save_store(s)
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, body = app.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, body
        assert body["enrichStats"] == {"requested": 2, "withDuration": 2}, body

        store = app.store()
        assert store["library"]["videos"]["yt:a1"]["title"] == "改过的标题", store
        assert store["library"]["videos"]["yt:a1"]["durationSec"] == 300, store
        assert store["days"]["2026-08-01"]["note"] == "并发写", store["days"]


def test_enrich_route_does_not_resurrect_a_video_deleted_during_the_wait():
    with Boot() as app:
        def slow_enrich(videos, limit=None):
            s = models.load_store()
            del s["library"]["videos"]["yt:a2"]
            models.save_store(s)
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, body = app.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, body

        videos = app.store()["library"]["videos"]
        assert "yt:a2" not in videos, sorted(videos)
        assert videos["yt:a1"]["durationSec"] == 300, videos["yt:a1"]


def test_import_route_keeps_an_edit_made_during_the_wait():
    """The import reloads the store after the enrich instead of writing its snapshot back."""
    with Boot() as app:
        def slow_enrich(videos, limit=None):
            s = models.load_store()
            s["days"]["2026-08-01"] = {"date": "2026-08-01", "note": "并发写"}
            models.save_store(s)
            return [dict(v) for v in videos]

        body = {
            "action": "append_track",
            "trackId": "A",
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
            status, payload = app.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert payload["importStats"]["count"] == 1, payload["importStats"]

        store = app.store()
        assert store["days"]["2026-08-01"]["note"] == "并发写", store["days"]
        assert "yt:new" in store["library"]["videos"], sorted(store["library"]["videos"])


# --------------------------------------------------------------------------
# the shape: is the lock actually free while the slow call runs?
# --------------------------------------------------------------------------


def test_import_does_not_hold_the_lock_while_enriching():
    with Boot() as app:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [dict(v) for v in videos]

        body = {"videos": [{"id": "yt:new", "title": "新课", "durationSec": 120}]}
        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = app.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert seen == [True], "import held the store lock across the enrich"


def test_enrich_durations_does_not_hold_the_lock_while_enriching():
    with Boot() as app:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [{**v, "durationSec": 300} for v in videos]

        with patched(library_routes, "enrich_durations", slow_enrich):
            status, payload = app.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, payload
        assert seen == [True], "enrich-durations held the store lock across the enrich"


def test_sync_push_does_not_hold_the_lock_while_uploading():
    with Boot() as app:
        seen: list[bool] = []

        def slow_push(store, message=None):
            seen.append(_lock_is_free())
            return {"ok": True, "commit": "deadbeef", "path": "p", "repo": "r"}

        with patched(sync_routes, "push_store", slow_push):
            status, payload = app.request("POST", "/api/sync/push", {})
        assert status == 200, payload
        assert payload["commit"] == "deadbeef", payload
        assert seen == [True], "sync/push held the store lock across the upload"


# --------------------------------------------------------------------------
# everything outside the two sets keeps today's behavior
# --------------------------------------------------------------------------


def test_a_route_outside_both_sets_still_holds_the_lock_end_to_end():
    """The counterpart to the three probes above: PATCH is untouched, so the lock
    must still be held all the way through its write.

    「两个集合之外」现在读作「打的是 `@store_guard`（全程锁）而不是
    `@self_locked` / `@unlocked`」——同一件事，换了个说法（spec §5 的三值表）。
    """
    with Boot() as app:
        seen: list[bool] = []
        real_save = models.save_store

        def watching_save(store, path=None):
            if not seen:
                seen.append(_lock_is_free(timeout=0.3))
            return real_save(store, path)

        with patched(days_routes, "save_store", watching_save):
            status, payload = app.request("PATCH", "/api/days/2026-08-01", {"note": "hi"})
        assert status == 200, payload
        assert seen == [False], "PATCH no longer holds the store lock while writing"
        assert app.store()["days"]["2026-08-01"]["note"] == "hi"


def test_parse_still_reads_the_store_without_waiting_for_the_lock():
    """/api/parse is unlocked and stays that way.

    老壳的 `_handle_post` 会先 guard 自己那次 `load_store()`，容易犯的错是无条件
    guard：`/api/parse` 就会开始堵在别的写请求后面——正是它被豁免掉的那个卡顿。
    新壳里同一个坑长这样：给 `/api/parse` 打上 `@store_guard`，或者在函数体里
    自己 `with store_lock():`。这条测试对两种写法都会红。
    """
    with Boot() as app:
        def fake_parse(url, library=None):
            return {"type": "video", "title": "t", "url": url, "videos": []}

        lock = models.store_lock()
        assert lock.acquire(timeout=5), "could not take the store lock to set up"
        try:
            with patched(library_routes, "parse_or_library", fake_parse):
                status, body = app.request(
                    "POST",
                    "/api/parse",
                    {"url": "https://youtu.be/x", "enrichDurations": False},
                    timeout=5,
                )
        finally:
            lock.release()
        assert status == 200, body
        assert body["title"] == "t", body
