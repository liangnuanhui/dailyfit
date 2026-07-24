"""ForgeBoard local HTTP server (stdlib only)."""

from __future__ import annotations

import json
import mimetypes
import traceback
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.export_md import export_markdown
from app.models import ROOT, ensure_day, load_store, save_store
from app.schedule import build_schedule, find_day, review_weeks, track_progress
from app.youtube import ParseError, enrich_durations, parse_url

HOST = "127.0.0.1"
PORT = 8765
STATIC_DIR = Path(__file__).resolve().parent / "static"


def json_response(handler: BaseHTTPRequestHandler, code: int, payload: Any) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(raw)


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    body = handler.rfile.read(length)
    return json.loads(body.decode("utf-8") or "{}")


def state_payload(store: dict[str, Any]) -> dict[str, Any]:
    schedule = build_schedule(store)
    today = date.today().isoformat()
    today_row = find_day(schedule, today)
    return {
        "store": store,
        "schedule": schedule,
        "progress": track_progress(store, schedule),
        "today": today,
        "todayRow": today_row,
        "reviewWeeks": review_weeks(store, 12),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[forgeboard] {self.address_string()} {fmt % args}")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PATCH,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._handle_get()
        except Exception as e:
            traceback.print_exc()
            json_response(self, 500, {"error": str(e)})

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._handle_post()
        except ParseError as e:
            json_response(self, 400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            json_response(self, 500, {"error": str(e)})

    def do_PATCH(self) -> None:  # noqa: N802
        try:
            self._handle_patch()
        except Exception as e:
            traceback.print_exc()
            json_response(self, 500, {"error": str(e)})

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/") :])
        if path.startswith("/api/"):
            return self._api_get(path, parse_qs(parsed.query))

        # allow /app.js style from root static
        candidate = STATIC_DIR / path.lstrip("/")
        if candidate.is_file():
            return self._serve_file(candidate)

        json_response(self, 404, {"error": "not found"})

    def _api_get(self, path: str, qs: dict[str, list[str]]) -> None:
        store = load_store()
        if path == "/api/state":
            return json_response(self, 200, state_payload(store))
        if path == "/api/schedule":
            return json_response(self, 200, {"schedule": build_schedule(store)})
        if path == "/api/review/weeks":
            n = int((qs.get("n") or ["12"])[0])
            return json_response(self, 200, {"weeks": review_weeks(store, n)})
        json_response(self, 404, {"error": "not found"})

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        data = read_json(self)
        store = load_store()

        if path == "/api/parse":
            url = (data.get("url") or "").strip()
            result = parse_url(url)
            # light duration fill from titles already done; optional enrich first 5
            if data.get("enrichDurations"):
                result["videos"] = enrich_durations(result["videos"], limit=8)
            return json_response(self, 200, result)

        if path == "/api/library/import":
            return json_response(self, 200, self._import(store, data))

        if path == "/api/export/md":
            text = export_markdown(store)
            return json_response(
                self, 200, {"path": str(ROOT / "workout.md"), "content": text}
            )

        if path == "/api/days/complete":
            # convenience
            date_str = data.get("date")
            if not date_str:
                return json_response(self, 400, {"error": "date required"})
            day = ensure_day(store, date_str)
            day["completed"] = True
            day["completedAt"] = datetime.now().isoformat(timespec="seconds")
            if day.get("status") == "rest":
                pass
            else:
                day["status"] = "completed"
            save_store(store)
            return json_response(self, 200, state_payload(store))

        json_response(self, 404, {"error": "not found"})

    def _handle_patch(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/days/"):
            return json_response(self, 404, {"error": "not found"})
        date_str = path[len("/api/days/") :].strip("/")
        if not date_str:
            return json_response(self, 400, {"error": "date required"})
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
        if "note" in data:
            day["note"] = data["note"]
        if "extras" in data:
            day["extras"] = data["extras"]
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

        # upsert override video into library if provided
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

        if data.get("addExtra"):
            extra = data["addExtra"]
            day.setdefault("extras", []).append(extra)
            vid = extra.get("videoId") or extra.get("id")
            if vid and extra.get("title"):
                store["library"]["videos"][vid] = {
                    **store["library"]["videos"].get(vid, {}),
                    "id": vid,
                    "title": extra.get("title"),
                    "url": extra.get("url"),
                    "durationSec": extra.get("durationSec"),
                    "keywords": extra.get("keywords") or [],
                    "dayLabel": extra.get("dayLabel"),
                    "sourceName": extra.get("sourceName") or "加练",
                }

        save_store(store)
        json_response(self, 200, state_payload(store))

    def _import(self, store: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
        videos = data.get("videos") or []
        action = data.get("action") or "library_only"
        track_id = data.get("trackId")  # A or B
        playlist = data.get("playlist") or {}

        if playlist.get("id"):
            store["library"]["playlists"][playlist["id"]] = {
                "id": playlist["id"],
                "title": playlist.get("title") or playlist["id"],
                "url": playlist.get("url")
                or f"https://www.youtube.com/playlist?list={playlist['id']}",
                "videoIds": [v["id"] for v in videos if v.get("id")],
            }

        ids = []
        for v in videos:
            vid = v.get("id")
            if not vid:
                continue
            store["library"]["videos"][vid] = {
                **store["library"]["videos"].get(vid, {}),
                "id": vid,
                "title": v.get("title") or vid,
                "url": v.get("url") or f"https://www.youtube.com/watch?v={vid}",
                "durationSec": v.get("durationSec"),
                "keywords": v.get("keywords") or [],
                "dayLabel": v.get("dayLabel"),
                "playlistId": v.get("playlistId") or playlist.get("id"),
                "sourceName": v.get("sourceName") or playlist.get("title") or "",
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
            # replace entire queue in P1 when cursor is 0; else append only unpushed
            tr["queue"] = ids
            tr["cursor"] = 0

        save_store(store)
        return state_payload(store)

    def _serve_static(self, rel: str) -> None:
        rel = rel or "index.html"
        target = (STATIC_DIR / rel).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())):
            return json_response(self, 403, {"error": "forbidden"})
        if not target.is_file():
            return json_response(self, 404, {"error": "not found"})
        self._serve_file(target)

    def _serve_file(self, path: Path) -> None:
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        raw = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main() -> None:
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    # ensure store exists
    load_store()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"ForgeBoard running at http://{HOST}:{PORT}")
    print("API: GET /api/state  POST /api/parse  PATCH /api/days/YYYY-MM-DD")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
        server.server_close()


if __name__ == "__main__":
    main()
