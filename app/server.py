"""ForgeBoard local HTTP server (stdlib only)."""

from __future__ import annotations

import json
import mimetypes
import os
import sqlite3
import sys
import traceback
from contextlib import nullcontext
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ContextManager
from urllib.parse import parse_qs, urlparse

from app import auth
from app.days_ops import (
    DuplicateExtra,
    add_day_extra,
    normalize_day_pin,
    replace_day_extras,
    swap_days,
)
from app.export_md import export_markdown
from app import models  # 路径全局要在调用时取，测试会 monkeypatch 它们
from app.models import (
    ROOT,
    StaleDatabaseError,
    adopt_mirror_fingerprint,
    check_mirror_freshness,
    ensure_day,
    load_store,
    mirror_guard_unarmed,
    save_store,
    store_lock,
)
from app.schedule import (
    build_schedule,
    find_day,
    hydrate_store_extras,
    review_months,
    review_weeks,
    track_progress,
)
from app.sync_github import SyncError, pull_store, push_store
from app.sync_github import status as sync_status
from app.providers import (
    ParseError,
    enrich_durations,
    merge_enriched_durations,
    parse_or_library,
    playlist_url,
    select_library_batch,
    split_id,
    watch_url,
)

HOST = os.environ.get("FORGEBOARD_HOST", "127.0.0.1")
PORT = int(os.environ.get("FORGEBOARD_PORT", "8765"))
STATIC_DIR = Path(__file__).resolve().parent / "static"

# paths that never require auth
PUBLIC_PREFIXES = (
    "/api/auth/status",
    "/api/auth/login",
)
PUBLIC_EXACT = frozenset({"/", "/index.html"})

# Two sets, two different meanings. Read the difference before adding to either:
# confusing them is a silent lost update, not an error anyone will see.
#
#   UNLOCKED_API     never read-modify-writes the store, so no part of the
#                    request needs the lock. /api/parse shells out to yt-dlp and
#                    can run for minutes without ever writing.
#   SELF_LOCKED_API  *does* write the store, but takes the lock itself so it can
#                    let go of it around a slow network call. The handler is
#                    responsible for its own `with store_lock():` blocks.
#
# A route that writes the store must never go into UNLOCKED_API. If it is slow
# enough that holding the lock hurts, it belongs in SELF_LOCKED_API and has to
# do the work: take a snapshot under the lock, release it, and after the slow
# call re-enter and re-`load_store()` before merging — never write the stale
# snapshot back wholesale (see docs/plans/2026-09-04-p2b05-hoist-locks.md §9).
UNLOCKED_API = frozenset(
    {"/api/parse", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}
)

SELF_LOCKED_API = frozenset(
    {"/api/library/import", "/api/library/enrich-durations", "/api/sync/push"}
)

# 并课 pulls this many courses onto one date. An unbounded value is always a
# typo or a probe — the real ceiling is a handful of short sessions.
MAX_COURSE_COUNT = 10


def parse_iso_date(value: Any) -> str:
    """Return a normalized YYYY-MM-DD string, or raise ValueError."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("需要日期 YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as e:
        raise ValueError(f"日期格式不对: {value!r}，需要 YYYY-MM-DD") from e


def json_response(
    handler: BaseHTTPRequestHandler,
    code: int,
    payload: Any,
    *,
    set_cookie: str | None = None,
    clear_cookie: bool = False,
) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-store")
    if set_cookie:
        handler.send_header(
            "Set-Cookie",
            f"{auth.COOKIE_NAME}={set_cookie}; Path=/; HttpOnly; SameSite=Lax; Max-Age={auth.SESSION_TTL_SEC}",
        )
    if clear_cookie:
        handler.send_header(
            "Set-Cookie",
            f"{auth.COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
        )
    handler.end_headers()
    handler.wfile.write(raw)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    body = handler.rfile.read(length)
    return json.loads(body.decode("utf-8") or "{}")


def state_payload(store: dict[str, Any]) -> dict[str, Any]:
    if hydrate_store_extras(store):
        save_store(store)
    schedule = build_schedule(store)
    today = date.today().isoformat()
    today_row = find_day(schedule, today)
    return {
        "store": store,
        "schedule": schedule,
        "progress": track_progress(store, schedule),
        "today": today,
        "todayRow": today_row,
        # Reuse schedule — avoid a second full simulation on every /api/state
        "reviewWeeks": review_weeks(store, 12, schedule),
        "reviewMonths": review_months(store, 12, schedule),
        "auth": auth.auth_status(None),  # filled by handler with real token
        "sync": sync_status(),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[forgeboard] {self.address_string()} {fmt % args}")

    def _token(self) -> str | None:
        return auth.parse_cookie(self.headers.get("Cookie"))

    def _require_auth(self, path: str, method: str) -> bool:
        """Return True if request may proceed."""
        if path.startswith("/static/") or path in PUBLIC_EXACT:
            return True
        if any(path.startswith(p) for p in PUBLIC_PREFIXES):
            return True
        # static assets by extension
        if path.endswith((".js", ".css", ".ico", ".png", ".svg", ".woff2")):
            return True
        if not auth.password_configured():
            return True
        if auth.valid_session(self._token()):
            return True
        # allow unauthenticated read of auth status only (already public)
        return False

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PATCH,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.end_headers()

    def _store_guard(self, path: str) -> ContextManager[Any]:
        """Hold the store lock for requests that read-modify-write it.

        Static files stay outside the lock so a long import cannot make the page
        itself unloadable.
        """
        if not path.startswith("/api/") or path in UNLOCKED_API:
            return nullcontext()
        # Self-locked routes still touch the store — they just take the lock
        # themselves, in shorter stretches, so a 20-minute import cannot freeze
        # the whole site. Every route outside both sets is guarded exactly as
        # before, for the whole request.
        if path in SELF_LOCKED_API:
            return nullcontext()
        return store_lock()

    def do_GET(self) -> None:  # noqa: N802
        try:
            with self._store_guard(urlparse(self.path).path):
                self._handle_get()
        except Exception as e:
            traceback.print_exc()
            json_response(self, 500, {"error": str(e)})

    def do_POST(self) -> None:  # noqa: N802
        try:
            with self._store_guard(urlparse(self.path).path):
                self._handle_post()
        except ParseError as e:
            json_response(self, 400, {"error": str(e)})
        except SyncError as e:
            json_response(self, 400, {"error": str(e)})
        except ValueError as e:
            json_response(self, 400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            json_response(self, 500, {"error": str(e)})

    def do_PATCH(self) -> None:  # noqa: N802
        try:
            with self._store_guard(urlparse(self.path).path):
                self._handle_patch()
        except ValueError as e:
            json_response(self, 400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            json_response(self, 500, {"error": str(e)})

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if not self._require_auth(path, "GET"):
            if path.startswith("/api/"):
                return json_response(self, 401, {"error": "未登录", "authRequired": True})
            # HTML shell still served so login UI can load
            if path in ("/", "/index.html"):
                return self._serve_static("index.html")
            return json_response(self, 401, {"error": "未登录", "authRequired": True})

        if path in ("/", "/index.html"):
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/") :])
        if path.startswith("/api/"):
            return self._api_get(path, parse_qs(parsed.query))

        # Bare asset paths (/favicon.svg, /app.js) also come out of static, and
        # go through the same containment check as /static/.
        return self._serve_static(path.lstrip("/"))

    def _api_get(self, path: str, qs: dict[str, list[str]]) -> None:
        if path == "/api/auth/status":
            return json_response(self, 200, auth.auth_status(self._token()))

        if not self._require_auth(path, "GET"):
            return json_response(self, 401, {"error": "未登录", "authRequired": True})

        store = load_store()
        if path == "/api/state":
            payload = state_payload(store)
            payload["auth"] = auth.auth_status(self._token())
            return json_response(self, 200, payload)
        if path == "/api/schedule":
            return json_response(self, 200, {"schedule": build_schedule(store)})
        if path == "/api/review/weeks":
            n = int((qs.get("n") or ["12"])[0])
            return json_response(self, 200, {"weeks": review_weeks(store, n)})
        if path == "/api/sync/status":
            return json_response(self, 200, sync_status())
        if path == "/api/store/export":
            return json_response(self, 200, {"store": store})
        json_response(self, 404, {"error": "not found"})

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        data = read_json(self)

        if path == "/api/auth/login":
            token = auth.login((data.get("password") or ""))
            if token is None:
                return json_response(self, 401, {"error": "密码错误"})
            return json_response(
                self,
                200,
                {"ok": True, **auth.auth_status(token)},
                set_cookie=token,
            )

        if path == "/api/auth/logout":
            auth.logout(self._token())
            return json_response(
                self, 200, {"ok": True, **auth.auth_status(None)}, clear_cookie=True
            )

        if not self._require_auth(path, "POST"):
            return json_response(self, 401, {"error": "未登录", "authRequired": True})

        # Still unconditional, on purpose. load_store() is not a pure read — on a
        # fresh box it imports the legacy JSON, runs migrations, and rewrites a
        # missing mirror — so skipping it for the branches that ignore `store`
        # would change what those requests do. Every branch below therefore sees
        # the same call, with the same value, in the same place, as before.
        #
        # Only the lock around it moved, and only for SELF_LOCKED_API. The guard
        # here reproduces today's state for everyone else:
        #   UNLOCKED_API      no lock, exactly as before — /api/parse must not
        #                     start blocking behind a writer just to read.
        #   self-locked       this is the only thing holding the lock; it is
        #                     released again before the slow call.
        #   everything else   do_POST's _store_guard is already holding it on
        #                     this thread, and store_lock() is re-entrant, so
        #                     this is a counter bump and nothing else.
        with nullcontext() if path in UNLOCKED_API else store_lock():
            store = load_store()

        if path == "/api/parse":
            url = (data.get("url") or "").strip()
            result = parse_or_library(url, store.get("library", {}).get("videos"))
            # default: enrich ALL durations unless explicitly false
            if data.get("enrichDurations", True):
                result["videos"] = enrich_durations(result["videos"], limit=None)
            return json_response(self, 200, result)

        if path == "/api/library/import":
            return json_response(self, 200, self._import(data))

        if path == "/api/library/enrich-durations":
            # Self-locked, two phases. The snapshot above says who needs a
            # duration; the enrich itself is the slow part and runs with no lock
            # held; then we re-enter, re-read, and merge by id onto the *fresh*
            # store. Writing `store` back here instead would undo every edit
            # made while we were on the network.
            ids = data.get("videoIds")  # optional subset
            batch = select_library_batch(store["library"]["videos"], ids)
            enriched = enrich_durations(batch, limit=None)
            with store_lock():
                store = load_store()
                filled = merge_enriched_durations(store["library"]["videos"], enriched)
                save_store(store)
                payload = state_payload(store)
            payload["auth"] = auth.auth_status(self._token())
            payload["enrichStats"] = {
                "requested": len(batch),
                "withDuration": filled,
            }
            return json_response(self, 200, payload)

        if path == "/api/export/md":
            text = export_markdown(store)
            return json_response(
                self, 200, {"path": str(ROOT / "workout.md"), "content": text}
            )

        if path == "/api/days/swap":
            a = parse_iso_date(data.get("dateA") or data.get("date_a"))
            b = parse_iso_date(data.get("dateB") or data.get("date_b"))
            swap_days(store, a, b)
            save_store(store)
            payload = state_payload(store)
            payload["auth"] = auth.auth_status(self._token())
            return json_response(self, 200, payload)

        if path == "/api/days/complete":
            date_str = parse_iso_date(data.get("date"))
            day = ensure_day(store, date_str)
            day["completed"] = True
            day["completedAt"] = datetime.now().isoformat(timespec="seconds")
            if day.get("status") != "rest":
                day["status"] = "completed"
            save_store(store)
            payload = state_payload(store)
            payload["auth"] = auth.auth_status(self._token())
            return json_response(self, 200, payload)

        if path == "/api/store/import":
            incoming = data.get("store")
            if not isinstance(incoming, dict) or "tracks" not in incoming:
                return json_response(self, 400, {"error": "无效的 store JSON"})
            save_store(incoming)
            payload = state_payload(incoming)
            payload["auth"] = auth.auth_status(self._token())
            return json_response(self, 200, payload)

        if path == "/api/sync/push":
            # Self-locked, and the simplest of the three: push_store only reads
            # the snapshot and never writes back, so there is nothing to merge
            # and no reason to take the lock again afterwards. The lock was held
            # just long enough to load `store` above. The upload may therefore
            # carry a store that is a few seconds stale — a freshness question,
            # not a correctness one, because nothing here is read-modify-write.
            result = push_store(store, message=data.get("message"))
            return json_response(self, 200, result)

        if path == "/api/sync/pull":
            remote = pull_store()
            save_store(remote)
            payload = state_payload(remote)
            payload["auth"] = auth.auth_status(self._token())
            payload["syncResult"] = {"ok": True, "action": "pull"}
            return json_response(self, 200, payload)

        json_response(self, 404, {"error": "not found"})

    def _handle_patch(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._require_auth(path, "PATCH"):
            return json_response(self, 401, {"error": "未登录", "authRequired": True})
        if not path.startswith("/api/days/"):
            return json_response(self, 404, {"error": "not found"})
        # An unvalidated date would create a days[] key the calendar never reads —
        # invisible junk rather than a visible error.
        date_str = parse_iso_date(path[len("/api/days/") :].strip("/"))
        data = read_json(self)
        store = load_store()
        day = ensure_day(store, date_str)

        if "status" in data:
            day["status"] = data["status"]
            if data["status"] == "rest":
                day["completed"] = False
        if "restReason" in data:
            day["restReason"] = data["restReason"]
        if "shiftSchedule" in data:
            day["shiftSchedule"] = bool(data["shiftSchedule"])
        if "mainOverrideVideoId" in data:
            day["mainOverrideVideoId"] = data["mainOverrideVideoId"]
        if "consumeTrack" in data:
            ct = data["consumeTrack"]
            day["consumeTrack"] = None if ct is None else bool(ct)
        if "courseCount" in data:
            # 并课: how many courses this date pulls. The mirror of 休息, which pulls
            # none — raising it moves the rest of the plan earlier.
            try:
                count = int(data["courseCount"])
            except (TypeError, ValueError):
                return json_response(self, 400, {"error": "courseCount 需要是整数"})
            if not 1 <= count <= MAX_COURSE_COUNT:
                return json_response(
                    self, 400, {"error": f"courseCount 需要在 1–{MAX_COURSE_COUNT} 之间"}
                )
            day["courseCount"] = count
        if "note" in data:
            day["note"] = data["note"]
        if "extras" in data:
            day["extras"] = replace_day_extras(store, data["extras"] or [])
        if "completed" in data:
            day["completed"] = bool(data["completed"])
            if day["completed"]:
                day["completedAt"] = datetime.now().isoformat(timespec="seconds")
                if day.get("status") != "rest":
                    day["status"] = "completed"
            else:
                day["completedAt"] = None
                if day.get("status") == "completed":
                    day["status"] = "planned"

        if data.get("overrideVideo"):
            v = data["overrideVideo"]
            vid = v.get("id")
            if vid:
                store["library"]["videos"][vid] = {
                    **store["library"]["videos"].get(vid, {}),
                    **v,
                    "id": vid,
                }
                day["mainOverrideVideoId"] = vid
                # Default: freestyle — do not burn the Track program. consumeTrack=true
                # is normalized below into an edit of the queue item itself.
                if "consumeTrack" in data:
                    ct = data["consumeTrack"]
                    day["consumeTrack"] = None if ct is None else bool(ct)
                elif day.get("consumeTrack") is None:
                    day["consumeTrack"] = False

        if data.get("addExtra"):
            try:
                add_day_extra(store, date_str, data["addExtra"])
            except DuplicateExtra as e:
                return json_response(self, 409, {"error": str(e)})

        # 改主课 · 推进 Track edits the program, not the date — see normalize_day_pin.
        normalize_day_pin(store, date_str)

        save_store(store)
        payload = state_payload(store)
        payload["auth"] = auth.auth_status(self._token())
        json_response(self, 200, payload)

    def _import(self, data: dict[str, Any]) -> dict[str, Any]:
        """Self-locked: enrich first with no lock held, then write under one.

        The enrich is the only slow part and it needs nothing from the store —
        `videos` comes straight off the request body and `enrich_durations`
        returns a brand-new list. So it runs first, outside the lock, and the
        store is not even loaded until the write loop is ready to run.
        """
        videos = data.get("videos") or []
        action = data.get("action") or "library_only"
        track_id = data.get("trackId")
        playlist = data.get("playlist") or {}
        # default enrich all durations on import
        if data.get("enrichDurations", True):
            videos = enrich_durations(videos, limit=None)

        with store_lock():
            return self._import_write(videos, action, track_id, playlist)

    def _import_write(
        self,
        videos: list[dict[str, Any]],
        action: str,
        track_id: Any,
        playlist: dict[str, Any],
    ) -> dict[str, Any]:
        """The read-modify-write half of an import. Call with the lock held.

        The store is loaded here, after the enrich, not before it: however long
        the network took, this is the store as it is right now.
        """
        store = load_store()

        if playlist.get("id"):
            store["library"]["playlists"][playlist["id"]] = {
                "id": playlist["id"],
                "title": playlist.get("title") or playlist["id"],
                "url": playlist.get("url")
                or playlist_url(playlist["id"]),
                "videoIds": [v["id"] for v in videos if v.get("id")],
            }

        ids = []
        for v in videos:
            vid = v.get("id")
            if not vid:
                continue
            prev = store["library"]["videos"].get(vid, {})
            # prefer new duration if present
            provider, native = split_id(vid)
            store["library"]["videos"][vid] = {
                **prev,
                "id": vid,
                "provider": provider,
                "nativeId": native,
                "title": v.get("title") or prev.get("title") or vid,
                "url": v.get("url")
                or prev.get("url")
                or watch_url(vid),
                "durationSec": v.get("durationSec")
                if v.get("durationSec") is not None
                else prev.get("durationSec"),
                "keywords": v.get("keywords") or prev.get("keywords") or [],
                "dayLabel": v.get("dayLabel")
                if v.get("dayLabel") is not None
                else prev.get("dayLabel"),
                "playlistId": v.get("playlistId") or playlist.get("id") or prev.get("playlistId"),
                "sourceName": v.get("sourceName")
                or playlist.get("title")
                or prev.get("sourceName")
                or "",
            }
            ids.append(vid)

        if action == "append_track" and track_id:
            tr = store["tracks"].setdefault(
                track_id,
                {"id": track_id, "name": track_id, "queue": [], "cursor": 0},
            )
            existing = set(tr.get("queue") or [])
            for vid in ids:
                if vid not in existing:
                    tr.setdefault("queue", []).append(vid)
                    existing.add(vid)

        if action == "replace_track_remaining" and track_id:
            tr = store["tracks"][track_id]
            tr["queue"] = ids
            tr["cursor"] = 0

        save_store(store)
        payload = state_payload(store)
        payload["auth"] = auth.auth_status(self._token())
        payload["importStats"] = {
            "count": len(ids),
            "withDuration": sum(
                1
                for i in ids
                if store["library"]["videos"].get(i, {}).get("durationSec") is not None
            ),
        }
        return payload

    def _serve_static(self, rel: str) -> None:
        """Serve `rel` from STATIC_DIR. `..` never escapes it.

        A prefix string compare would also accept a sibling like `static-evil/`,
        so containment is checked on the resolved path itself.
        """
        rel = rel or "index.html"
        root = STATIC_DIR.resolve()
        target = (root / rel.lstrip("/")).resolve()
        if not target.is_relative_to(root):
            return json_response(self, 403, {"error": "forbidden"})
        if not target.is_file():
            return json_response(self, 404, {"error": "not found"})
        self._serve_file(target)

    def _serve_file(self, path: Path) -> None:
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif path.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif path.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        raw = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        # Dev: avoid sticky cached JS/CSS while iterating
        if path.suffix in {".js", ".css", ".html", ".json"}:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


def guard_store_freshness() -> None:
    """启动自检：库里记的镜像指纹对不上磁盘上的 store.json 就拒绝启动。

    检查**每个进程一次**，不是每个请求；而且必须在 ``load_store()`` 与绑定端口
    之前——一旦 ``load_store`` 跑起来，陈旧的库就会把镜像刷掉，那 N 天记录就真
    没了。打到 stderr + ``sys.exit(1)``：这是给人看的运维信息，不是崩溃，所以
    不留 traceback。库损坏（截断、不是个数据库）走同一条路：``db.connect`` 抛
    的 ``sqlite3.DatabaseError`` 也在这里接住，否则运维拿到的正是我们想避免的
    那坨 traceback。

    检查通过之后顺手认领指纹：现役库是 P2a 建的、还没有指纹，不认领的话防呆对
    它永远不会响。

    只有两件事配拦住启动：**确证陈旧**，和**库确实坏了**。其余一律放行——
    ``OperationalError``（database is locked / busy / unable to open）是活性问题，
    不是陈旧问题：库好端端的，只是这一刻有别人拿着写锁。把它当损坏处理会给出
    「把库改名、从 JSON 重建」的指示，照做就丢掉持锁那位自上次刷镜像以来提交的
    一切。放行也不危险：服务器接下来自己要用同一个库，真有问题它会以自己的方式报。
    """
    try:
        check_mirror_freshness()
    except StaleDatabaseError as e:
        print(f"\nForgeBoard 拒绝启动\n\n{e}", file=sys.stderr)
        sys.exit(1)
    except sqlite3.OperationalError as e:
        # 必须排在 DatabaseError 前面：OperationalError 是它的子类。
        print(f"[guard] 数据库这一刻打不开（{type(e).__name__}: {e}），"
              f"陈旧数据库自检本次跳过——这不是损坏，照常启动", file=sys.stderr)
        return
    except sqlite3.DatabaseError as e:
        print(
            f"\nForgeBoard 拒绝启动\n\n"
            f"数据库打不开：{models.DB_PATH}\n"
            f"  {type(e).__name__}: {e}\n\n"
            f"库文件多半损坏或被截断（磁盘满、拷了一半、写坏了）。两条路，选一条再重启：\n\n"
            f"A. 用 JSON 镜像重新种子化——把库连同 -wal / -shm 改名，程序会拿\n"
            f"   {models.STORE_PATH} 重建一个新库：\n"
            f"     mv {models.DB_PATH} {models.DB_PATH}.stale\n"
            f"     mv {models.DB_PATH}-wal {models.DB_PATH}-wal.stale   # 文件不存在就跳过\n"
            f"     mv {models.DB_PATH}-shm {models.DB_PATH}-shm.stale   # 文件不存在就跳过\n\n"
            f"B. 从快照恢复——VPS 上 /opt/forgeboard-backups/ 里有部署前的\n"
            f"   forgeboard.db.predeploy-* 与每日的 store.json.daily-*：\n"
            f"     cp /opt/forgeboard-backups/forgeboard.db.predeploy-<时间戳> {models.DB_PATH}\n"
            f"   或者从 JSON 备份重建：\n"
            f"     python3 scripts/import_store_to_sqlite.py <备份.json> --db {models.DB_PATH} --force\n\n"
            f"改名不是删除：坏库先留着，实在不行还能拿去做取证。\n",
            file=sys.stderr,
        )
        sys.exit(1)

    # 认领是锦上添花：它失败的代价是「防呆晚一轮武装」，绝不该升级成「服务起不来」。
    # 所以这里捕获**所有**异常——认领是个写操作，撞上写锁是常态（这台机器上就同时
    # 跑着两个开发服）。
    try:
        if adopt_mirror_fingerprint():
            print("[guard] 已认领当前 store.json 的指纹，陈旧数据库防呆开始生效")
        elif mirror_guard_unarmed():
            print("[guard] 警告：库里没有镜像指纹，且磁盘上的 store.json 与库内容"
                  "**此刻就不一致**。\n"
                  "        陈旧数据库防呆未武装，这次启动不做保护；下一次保存会以"
                  "库为准覆盖镜像。\n"
                  f"        请人工确认哪边是对的：{models.DB_PATH} 还是 "
                  f"{models.STORE_PATH}。", file=sys.stderr)
    except Exception as e:
        print(f"[guard] 指纹认领失败，陈旧数据库防呆暂未武装："
              f"{type(e).__name__}: {e}", file=sys.stderr)


def main() -> None:
    # Allow: python -m app.server [--reload|--no-reload]
    # Default: reload ON in testing (same as python -m app)
    from app.reloader import reload_enabled, run_with_reloader

    guard_store_freshness()

    if reload_enabled():
        run_with_reloader()
        return

    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    load_store()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    auth_note = "密码已启用" if auth.password_configured() else "密码未设置（开放模式）"
    sync_note = "GitHub 同步已配置" if sync_status()["configured"] else "GitHub 同步未配置"
    reload_note = "热更新 OFF（本进程）"
    print(f"ForgeBoard running at http://{HOST}:{PORT}")
    print(f"  auth: {auth_note}")
    print(f"  sync: {sync_note}")
    print(f"  reload: {reload_note}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
        server.server_close()


if __name__ == "__main__":
    main()
