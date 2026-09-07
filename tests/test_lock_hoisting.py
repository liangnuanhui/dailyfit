"""Slow calls must not hold the global store lock, and must not write back stale data.

Two halves, and they are the same bug seen from two sides:

* the *shape* — while a route is on the network, another thread has to be able
  to take ``store_lock()``. That is the whole point of SELF_LOCKED_API, and it
  is checked by actually trying to acquire the lock from a second thread while
  a faked-out slow call is running. (``_STORE_LOCK`` is re-entrant, so the probe
  is meaningless on the request's own thread — it must be a different one.)
* the *consequence* — once the slow call runs unlocked, the snapshot it started
  from is stale by however long the network took. Anything written back must be
  merged by id onto a freshly loaded store, never splatted over it.

No network here: every slow call is monkeypatched.
"""

from __future__ import annotations

import json
import socket
import tempfile
import threading
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from app import models, server
from app.providers import merge_enriched_durations, select_library_batch


def _free_port() -> int:
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _lock_is_free(timeout: float = 5.0) -> bool:
    """Can *another* thread take the store lock right now?

    ``threading.RLock`` will not tell us whether it is held, and asking on this
    thread always says yes because it is re-entrant. So ask from a fresh thread,
    with a timeout, and report whether it got in.
    """
    got: list[bool] = []

    def probe() -> None:
        lock = models.store_lock()
        acquired = lock.acquire(timeout=timeout)
        got.append(acquired)
        if acquired:
            lock.release()

    t = threading.Thread(target=probe)
    t.start()
    t.join(timeout=timeout + 5)
    return bool(got) and got[0]


def _seed_store() -> None:
    store = models.empty_store()
    for vid, title, duration in (
        ("yt:a1", "A1", None),
        ("yt:a2", "A2", None),
    ):
        store["library"]["videos"][vid] = {
            "id": vid,
            "provider": "yt",
            "nativeId": vid.split(":", 1)[1],
            "title": title,
            "url": f"https://youtu.be/{vid.split(':', 1)[1]}",
            "durationSec": duration,
            "keywords": ["原始"],
            "dayLabel": None,
            "sourceName": "A",
        }
    store["tracks"]["A"]["queue"] = ["yt:a1", "yt:a2"]
    models.save_store(store)


class Boot:
    """The real handler, a throwaway store, an ephemeral port."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self._old_db, self._old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = tmp / "forgeboard.db"
        models.STORE_PATH = tmp / "store.json"
        _seed_store()
        self.port = _free_port()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        models.DB_PATH, models.STORE_PATH = self._old_db, self._old_store
        self._tmp.cleanup()
        return False

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 30):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        raw = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if raw else {}
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, json.loads(payload or b"{}")

    def store(self) -> dict:
        return models.load_store()


class patched:
    """Swap a module attribute for the duration of a ``with`` block."""

    def __init__(self, module, name: str, value):
        self.module, self.name, self.value = module, name, value

    def __enter__(self):
        self.old = getattr(self.module, self.name)
        setattr(self.module, self.name, self.value)
        return self.value

    def __exit__(self, *exc):
        setattr(self.module, self.name, self.old)
        return False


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

        with patched(server, "enrich_durations", slow_enrich):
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

        with patched(server, "enrich_durations", slow_enrich):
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
        with patched(server, "enrich_durations", slow_enrich):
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
        with patched(server, "enrich_durations", slow_enrich):
            status, payload = app.request("POST", "/api/library/import", body)
        assert status == 200, payload
        assert seen == [True], "import held the store lock across the enrich"


def test_enrich_durations_does_not_hold_the_lock_while_enriching():
    with Boot() as app:
        seen: list[bool] = []

        def slow_enrich(videos, limit=None):
            seen.append(_lock_is_free())
            return [{**v, "durationSec": 300} for v in videos]

        with patched(server, "enrich_durations", slow_enrich):
            status, payload = app.request("POST", "/api/library/enrich-durations", {})
        assert status == 200, payload
        assert seen == [True], "enrich-durations held the store lock across the enrich"


def test_sync_push_does_not_hold_the_lock_while_uploading():
    with Boot() as app:
        seen: list[bool] = []

        def slow_push(store, message=None):
            seen.append(_lock_is_free())
            return {"ok": True, "commit": "deadbeef", "path": "p", "repo": "r"}

        with patched(server, "push_store", slow_push):
            status, payload = app.request("POST", "/api/sync/push", {})
        assert status == 200, payload
        assert payload["commit"] == "deadbeef", payload
        assert seen == [True], "sync/push held the store lock across the upload"


# --------------------------------------------------------------------------
# everything outside the two sets keeps today's behavior
# --------------------------------------------------------------------------


def test_the_two_lock_sets_do_not_overlap():
    """UNLOCKED_API means 'never touches the store'; SELF_LOCKED_API means 'writes
    it, but takes the lock itself'. A path in both would be a contradiction."""
    assert not (server.UNLOCKED_API & server.SELF_LOCKED_API)


def test_store_guard_only_stands_down_for_the_two_sets():
    handler = server.Handler.__new__(server.Handler)  # no socket needed
    lock = models.store_lock()

    for path in ("/api/state", "/api/days/complete", "/api/sync/pull", "/api/store/import"):
        assert handler._store_guard(path) is lock, path
    for path in sorted(server.UNLOCKED_API | server.SELF_LOCKED_API) + ["/static/app.js", "/"]:
        assert handler._store_guard(path) is not lock, path


def test_a_route_outside_both_sets_still_holds_the_lock_end_to_end():
    """The counterpart to the three probes above: PATCH is untouched, so the lock
    must still be held all the way through its write."""
    with Boot() as app:
        seen: list[bool] = []
        real_save = models.save_store

        def watching_save(store, path=None):
            if not seen:
                seen.append(_lock_is_free(timeout=0.3))
            return real_save(store, path)

        with patched(server, "save_store", watching_save):
            status, payload = app.request("PATCH", "/api/days/2026-08-01", {"note": "hi"})
        assert status == 200, payload
        assert seen == [False], "PATCH no longer holds the store lock while writing"
        assert app.store()["days"]["2026-08-01"]["note"] == "hi"


def test_parse_still_reads_the_store_without_waiting_for_the_lock():
    """/api/parse is in UNLOCKED_API and stays there.

    _handle_post now guards its load_store(), and the easy mistake is to guard
    it unconditionally: /api/parse would then start blocking behind whatever
    writer happens to hold the lock — the exact stall it was exempted from.
    """
    with Boot() as app:
        def fake_parse(url, library=None):
            return {"type": "video", "title": "t", "url": url, "videos": []}

        lock = models.store_lock()
        assert lock.acquire(timeout=5), "could not take the store lock to set up"
        try:
            with patched(server, "parse_or_library", fake_parse):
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
