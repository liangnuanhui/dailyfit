"""REST bearer and OAuth MCP contract tests against the real HTTP server."""

import json
from contextlib import closing
from datetime import date, timedelta
from unittest.mock import patch

from app import db, mcp_oauth, models, webhooks
from tests.boot import Boot, PLAYLIST_A, ab_store
from tests.test_mcp_oauth import TEST_REDIRECT, _pkce_pair


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _credentials(srv, *, write=True, user_id=None):
    user_id = user_id or models.owner_user_id()
    status, client = srv.post("/oauth/register", {
        "client_name": "Parity test", "redirect_uris": [TEST_REDIRECT],
    })
    assert status == 201, client
    verifier, challenge = _pkce_pair()
    scope = mcp_oauth.SCOPE_READ
    if write:
        scope += " " + mcp_oauth.SCOPE_WRITE
    with closing(db.connect(models.DB_PATH)) as conn:
        rest = webhooks.create_api_token(conn, user_id, name="Parity REST",
                                         scope="read_write" if write else "read")
        code = mcp_oauth.create_authorization_code(
            conn, client_id=client["client_id"], user_id=user_id,
            redirect_uri=TEST_REDIRECT, scope=scope, code_challenge=challenge,
        )
    status, oauth = srv.post("/oauth/token", {
        "grant_type": "authorization_code", "client_id": client["client_id"],
        "redirect_uri": TEST_REDIRECT, "code": code, "code_verifier": verifier,
    })
    assert status == 200
    return _bearer(rest["token"]), _bearer(oauth["access_token"])


def _rpc(srv, headers, method, **params):
    return srv.request("POST", "/mcp", {
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    }, headers=headers)


def _call(srv, headers, name, arguments=None, *, error=None):
    status, envelope = _rpc(srv, headers, "tools/call", name=name, arguments=arguments or {})
    assert status == 200 and "result" in envelope, (status, envelope)
    result = envelope["result"]
    text = json.loads(result["content"][0]["text"])
    if error is not None:
        assert result["isError"] and text["status"] == error, result
    else:
        assert result["isError"] is False and text == result["structuredContent"], result
    return text


def _rest(srv, headers, method, path, body=None, *, status=200):
    actual, result = srv.request(method, path, body, headers=headers)
    assert actual == status, (method, path, actual, result)
    return result


def _seed():
    today = date.today()
    store = ab_store()
    store["settings"]["startDate"] = (today - timedelta(days=2)).isoformat()
    for vid, title, duration in [
        ("yt:a1", "Day 1 Upper Body", 600),
        ("bili:BV1parity", "Day 2 Mobility", None),
        ("yt:a3", "Day 3 Lower Body", 900),
    ]:
        store["library"]["videos"][vid] = {
            "id": vid, "title": title, "durationSec": duration,
            "url": f"https://example.test/{vid}", "sourceName": "Source name",
        }
    store["library"]["playlists"][PLAYLIST_A]["videoIds"] = list(store["library"]["videos"])
    legacy = models.ensure_day(store, (today - timedelta(days=2)).isoformat())
    legacy.update(completed=True, note="Legacy check-in")
    del legacy["completedAt"]
    day = models.ensure_day(store, today.isoformat())
    day.update(note="Existing note", rpe=4, extras=[
        {"id": "yt:a3", "custom": "preserved"},
        {"url": "https://youtu.be/a1"},
        {"title": "Foam rolling"},
    ])
    models.save_store(store, models.owner_user_id())


def _assert_day(mcp, row, record):
    assert mcp == {
        **{key: row.get(key) for key in (
            "date", "kind", "displayLabel", "restReason", "note", "completedAt",
            "status", "turns", "dateLabel",
        )},
        **{key: bool(row.get(key)) for key in ("completed", "settled", "extrasOnly", "overridden")},
        "rpe": record.get("rpe"),
        "muscles": row.get("muscles") or [],
        "extras": row["extras"],
        "courses": [{
            "videoId": entry["video"]["id"],
            "title": entry["video"].get("title"),
            "url": entry["video"].get("url"),
            "durationSec": entry["video"].get("durationSec"),
            "playlistId": entry["playlistId"],
            "playlistTitle": entry["playlistName"],
        } for entry in row["mains"]],
    }


def test_today_and_schedule_match_legacy_rest_contract():
    with Boot(password="hunter2", seed=_seed) as srv:
        rest, oauth = _credentials(srv)
        today = date.today().isoformat()
        state = _rest(srv, rest, "GET", "/api/state")
        legacy = _rest(srv, rest, "GET", "/api/agent/today")
        result = _call(srv, oauth, "get_today_workout")
        assert len(legacy["todayRow"]["mains"]) == 1
        assert legacy["todayRow"]["main"] == legacy["todayRow"]["mains"][0]["video"]
        assert len(legacy["todayRow"]["extras"]) == 3
        _assert_day(result["todayRow"], legacy["todayRow"], state["store"]["days"][today])
        assert {k: v for k, v in result.items() if k != "todayRow"} == {
            k: v for k, v in legacy.items() if k != "todayRow"
        }
        schedule = _call(srv, oauth, "get_schedule")
        assert len(schedule["days"]) == 14 and schedule["days"][0] == result["todayRow"]
        assert _call(srv, rest, "get_today_workout") == result
        first = (date.today() - timedelta(days=2)).isoformat()
        history = _call(srv, oauth, "get_schedule", {"startDate": first, "days": 65})
        assert len(history["days"]) == 60
        legacy_checkin = history["days"][0]
        assert legacy_checkin["settled"] and legacy_checkin["completed"]
        assert legacy_checkin["completedAt"] is None
        before = _dump()
        preview = _call(srv, oauth, "preview_rest_day", {"date": first})
        assert preview == _rest(srv, rest, "POST", "/api/agent/preview/rest", {"date": first})
        assert len(preview["affectedDays"]) == 7 and preview["affectedDays"][0]["kind"] == "rest"
        assert _dump() == before


def test_agent_weekly_review_includes_body_metrics_in_both_protocols():
    with Boot(password="hunter2", seed=_seed) as srv, patch("app.coach._utc_now_iso", return_value="2026-12-26T09:00:00+00:00"):
        rest, oauth = _credentials(srv)
        today = date.today().isoformat()
        written = _rest(srv, rest, "PUT", f"/api/metrics/{today}", {"weightKg": 68.5})
        assert written["summary"]["latestWeightKg"] == 68.5
        legacy = _rest(srv, rest, "GET", "/api/agent/summary")
        mcp = _call(srv, oauth, "get_workout_summary")
        assert mcp["weeklyCoach"]["context"]["bodyMetrics"]["latestWeightKg"] == 68.5
        assert legacy == mcp


def _dump(user_id=None):
    with closing(db.connect(models.DB_PATH)) as conn:
        return db.load_dump(conn, user_id or models.owner_user_id())


def _day_snapshot(srv, rest, oauth, days=14):
    state = _rest(srv, rest, "GET", "/api/state")
    start = (date.today() - timedelta(days=2)).isoformat()
    mcp = _call(srv, oauth, "get_schedule", {"startDate": start, "days": days})
    schedule = _rest(srv, rest, "GET", "/api/schedule")["schedule"]
    selected = [row for row in schedule if start <= row["date"] <= mcp["endDate"]]
    assert 0 < len(selected) == len(mcp["days"]) <= days
    for mcp_day, row in zip(mcp["days"], selected, strict=True):
        _assert_day(mcp_day, row, state["store"]["days"].get(row["date"], {}))
    return _dump(), selected


def _apply(srv, rest, oauth, protocol, method, path, body, tool, args=None, *, status=200):
    if protocol == "REST":
        return _rest(srv, rest, method, path, body, status=status)
    return _call(srv, oauth, tool, body if args is None else args,
                 error=None if status == 200 else status)


def test_daily_writes_match_and_conflicts_never_partially_save():
    from datetime import datetime
    from app.api import days as routes

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.combine(date.today(), datetime.min.time(), tzinfo=tz)

    def exercise(protocol):
        with Boot(password="hunter2", seed=_seed) as srv, patch.object(routes, "datetime", FrozenDateTime):
            rest, oauth = _credentials(srv)
            today = date.today().isoformat()
            tomorrow = (date.today() + timedelta(days=1)).isoformat()
            later = (date.today() + timedelta(days=2)).isoformat()
            past = (date.today() - timedelta(days=1)).isoformat()
            snapshots = []

            def write(method, path, body, tool, args=None, *, status=200, target=None):
                before = _dump()
                with patch.object(routes, "save_store", wraps=routes.save_store) as save:
                    result = _apply(srv, rest, oauth, protocol, method, path, body, tool, args, status=status)
                    assert save.call_count == int(status == 200), (protocol, tool, status, save.call_count)
                if status != 200:
                    assert _dump() == before
                    return
                snapshot, rows = _day_snapshot(srv, rest, oauth)
                snapshots.append((snapshot, rows))
                if protocol == "REST":
                    assert result["auth"] == {"authRequired": True, "authenticated": False}
                    assert result["store"] == srv.store()
                elif target is not None:
                    row = next(row for row in rows if row["date"] == target)
                    _assert_day(result["day"], row, snapshot["days"].get(target, {}))

            def update(day, *, expected=200, **patch_body):
                write("PATCH", f"/api/days/{day}", patch_body, "update_day_plan",
                      {"date": day, **patch_body}, status=expected, target=day)

            update(today, note="Only the note changes")
            assert len(_dump()["days"][today]["extras"]) == 3
            update(today, completed=True, rpe=9, expected=400)
            update(today, extras=[], rpe=None)
            assert _dump()["days"][today]["extras"] == []
            update(today, courseCount=2)
            assert len(_call(srv, oauth, "get_today_workout")["todayRow"]["courses"]) == 2
            write("POST", "/api/days/complete", {"date": today}, "complete_workout", {}, target=today)
            day = _call(srv, oauth, "get_today_workout")["todayRow"]
            assert day["settled"] and day["completedAt"] == f"{today}T00:00:00"
            update(today, courseCount=1)
            update(today, completed=False)
            day = _call(srv, oauth, "get_today_workout")["todayRow"]
            assert not day["settled"] and day["completedAt"] is None
            update(past, status="rest", note="Do not save this", expected=409)
            update(past, note="Historical note", rpe=2)
            update(past, overrideVideo={"id": "yt:historical", "title": "Actual course"},
                   mainOverrideVideoId="yt:historical")
            update(today, status="rest", restReason="Recovery", completed=False)
            extra = {"title": "10 MIN Mobility", "id": "yt:extra", "durationSec": 600}
            update(today, addExtra=extra)
            rest_day = _call(srv, oauth, "get_today_workout")["todayRow"]
            assert rest_day["extrasOnly"] and not rest_day["courses"]
            update(today, note="Rolled back", addExtra=extra, expected=409)
            update(today, removeExtra=rest_day["extras"][0])
            update(today, removeExtra=rest_day["extras"][0], expected=400)
            update(today, status="planned")
            update(tomorrow, trainWithPreviousDay=True)
            update(tomorrow, restoreAuto=True)
            update(later, mainOverrideVideoId="yt:a3")
            update(later, mainOverrideVideoId=None)
            update(later, overrideVideo={"id": "yt:other", "title": "New lesson"})
            update(later, extras=[{"title": "Stretch", "custom": "kept"}])
            update(later, extras=None)
            write("POST", "/api/days/swap", {"date_a": tomorrow, "date_b": later},
                  "swap_days", {"dateA": tomorrow, "dateB": later})
            write("POST", "/api/days/insert", {"from": later, "to": tomorrow},
                  "insert_day", {"fromDate": later, "toDate": tomorrow})
            write("POST", "/api/days/swap", {"dateA": past, "dateB": later}, "swap_days", status=409)
            return snapshots

    # Past scheduling updates fail without changing the snapshot.
    assert exercise("REST") == exercise("MCP")


def test_playlist_settings_and_starter_writes_match():
    starter = "starter:home-beginner-7d"

    def exercise(protocol):
        with Boot(password="hunter2", seed=_seed) as srv:
            rest, oauth = _credentials(srv)
            snapshots = []

            def modify(method, path, body, name, args=None, *, status=200):
                before = _dump()
                result = _apply(srv, rest, oauth, protocol, method, path, body, name, args, status=status)
                if status == 200:
                    snapshots.append(_day_snapshot(srv, rest, oauth))
                else:
                    assert _dump() == before
                return result

            index = _call(srv, oauth, "list_playlists")
            assert index["playlistOrder"] == ab_store()["settings"]["playlistOrder"]
            assert [p["id"] for p in index["playlists"]] == list(_dump()["library"]["playlists"])
            assert _call(srv, oauth, "list_starter_playlists") == _rest(
                srv, rest, "GET", "/api/library/starters",
            )
            body = {"displayName": "力量", "excluded": ["yt:a1"], "order": ["yt:a3", "bili:BV1parity", "yt:a1"]}
            modify("PATCH", f"/api/playlists/{PLAYLIST_A}", body, "update_playlist",
                   {"playlistId": PLAYLIST_A, **body})
            view = _call(srv, oauth, "get_playlist_videos", {"playlistId": PLAYLIST_A})
            assert view["playlist"]["displayName"] == "力量" and view["playlist"]["following"]
            assert [v["videoId"] for v in view["videos"]] == body["order"]
            assert [v["excluded"] for v in view["videos"]] == [False, False, True]
            duplicate = {"order": ["yt:a3", "yt:a3"], "displayName": "Never saved"}
            modify("PATCH", f"/api/playlists/{PLAYLIST_A}", duplicate, "update_playlist",
                   {"playlistId": PLAYLIST_A, **duplicate}, status=400)
            modify("PATCH", "/api/settings", {"startDate": date.today().isoformat()},
                   "update_schedule_settings", status=409)
            modify("PATCH", f"/api/playlists/{PLAYLIST_A}", {"following": False},
                   "update_playlist", {"playlistId": PLAYLIST_A, "following": False})
            modify("PATCH", f"/api/playlists/{PLAYLIST_A}", {"following": True},
                   "update_playlist", {"playlistId": PLAYLIST_A, "following": True})
            modify("PATCH", "/api/settings", {"scheduleMode": "sequential", "playlistOrder": [
                PLAYLIST_A, PLAYLIST_A, "yt:PLB",
            ]}, "update_schedule_settings")
            modify("POST", f"/api/library/starters/{starter}/import", {},
                   "import_starter_playlist", {"starterId": starter})
            assert _dump()["library"]["playlists"][starter]["following"]
            return snapshots

    assert exercise("REST") == exercise("MCP")


def test_body_metric_windows_replacement_and_deletion_match():
    def exercise(protocol):
        with Boot(password="hunter2", seed=_seed) as srv, patch("app.metrics._utc_now_iso", return_value="2026-12-26T08:30:00+00:00"):
            rest, oauth = _credentials(srv)
            today = date.today().isoformat()
            path = f"/api/metrics/{today}?days=90"
            snapshots = []
            for body in ({"weightKg": 68.5, "bodyFat": 19.1, "note": "morning"}, {"bodyFat": 18.8}):
                result = _apply(srv, rest, oauth, protocol, "PUT", path, body, "log_body_metric",
                                {"date": today, "days": 90, **body})
                assert result["items"][0]["bodyFat"] == body["bodyFat"]
                rest_view = _rest(srv, rest, "GET", "/api/metrics?days=90")
                assert _call(srv, oauth, "get_body_metrics", {"days": 90}) == rest_view
                snapshots.append(rest_view)
            item = snapshots[-1]["items"][0]
            assert (item["weightKg"], item["bodyFat"], item["note"]) == (None, 18.8, None)
            _apply(srv, rest, oauth, protocol, "PUT", path, {"bodyFat": 999}, "log_body_metric",
                   {"date": today, "bodyFat": 999}, status=400)
            assert _rest(srv, rest, "GET", "/api/metrics?days=90") == snapshots[-1]
            for _ in range(2):
                _apply(srv, rest, oauth, protocol, "DELETE", path, None,
                       "delete_body_metric", {"date": today, "days": 90})
                assert _call(srv, oauth, "get_body_metrics")["items"] == []
            return snapshots

    assert exercise("REST") == exercise("MCP")


def test_empty_library_boundaries_and_cross_week_review():
    from contextlib import ExitStack
    from tests.boot import seed_empty

    class Saturday(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 26)

    with ExitStack() as stack:
        for module in ("api.integrations", "mcp_server", "metrics", "schedule", "settle", "payloads"):
            stack.enter_context(patch(f"app.{module}.date", Saturday))
        stack.enter_context(patch("app.coach._utc_now_iso", return_value="2026-12-26T09:00:00+00:00"))
        srv = stack.enter_context(Boot(password="hunter2", seed=seed_empty))
        rest, oauth = _credentials(srv)
        today = _call(srv, oauth, "get_today_workout")
        assert today == _rest(srv, rest, "GET", "/api/agent/today") and today["todayRow"] is None
        assert _call(srv, oauth, "list_playlists")["playlists"] == []
        schedule = _call(srv, oauth, "get_schedule", {"startDate": "9999-12-31", "days": 100})
        assert schedule["endDate"] == "9999-12-31" and schedule["days"] == []
        summary = _rest(srv, rest, "GET", "/api/agent/summary")
        assert summary == _call(srv, oauth, "get_workout_summary")
        assert summary["weeklyCoach"]["context"]["bodyMetrics"]["latestWeightKg"] is None
        _rest(srv, rest, "PUT", "/api/metrics/2026-10-26", {"weightKg": 90})
        assert _call(srv, oauth, "get_workout_summary") == summary
        _rest(srv, rest, "PUT", "/api/metrics/2026-12-18", {"weightKg": 71})
        _rest(srv, rest, "PUT", "/api/metrics/2026-12-24", {"weightKg": 70})
        summary = _call(srv, oauth, "get_workout_summary")
        assert summary == _rest(srv, rest, "GET", "/api/agent/summary")
        assert summary["weeklyCoach"]["context"]["bodyMetrics"]["latestWeightKg"] == 70
        before = _dump()
        args = {"date": "2026-12-27"}
        preview = _call(srv, oauth, "preview_rest_day", args)
        assert preview == _rest(srv, rest, "POST", "/api/agent/preview/rest", args)
        assert _dump() == before


def test_read_scope_blocks_each_write_and_revoked_oauth_is_rejected():
    from app.mcp_server import TOOLS

    with Boot(password="hunter2", seed=_seed) as srv:
        rest, oauth = _credentials(srv)
        read_rest, read_oauth = _credentials(srv, write=False)
        status, result = _rpc(srv, oauth, "tools/list")
        assert status == 200 and len(result["result"]["tools"]) == 23
        status, result = _rpc(srv, read_oauth, "tools/list")
        read_tools = result["result"]["tools"]
        assert status == 200 and len(read_tools) == 10
        assert all(t["annotations"]["readOnlyHint"] and "_write" not in t for t in read_tools)
        before = _dump()
        for tool in TOOLS:
            annotations = tool["annotations"]
            assert annotations["readOnlyHint"] is not tool["_write"]
            assert "idempotentHint" in annotations and "destructiveHint" in annotations
            if tool["_write"]:
                _call(srv, read_oauth, tool["name"], error=403)
                _call(srv, read_rest, tool["name"], error=403)
        assert _dump() == before
        assert _rpc(srv, {}, "tools/list")[0] == 401
        _rest(srv, {}, "GET", "/api/agent/summary", status=401)
        with closing(db.connect(models.DB_PATH)) as conn:
            assert mcp_oauth.revoke_token(conn, oauth["Authorization"].split()[1])
        assert _rpc(srv, oauth, "tools/list")[0] == 401
        assert _rpc(srv, rest, "tools/list")[0] == 200
        assert _rpc(srv, read_oauth, "tools/list")[0] == 200


def test_library_preview_import_sync_and_enrich_match():
    from app.api import library
    from tests.boot import lock_is_free, seed_empty

    youtube_url = "https://www.youtube.com/playlist?list=PL_parity"
    single_url = "https://youtu.be/parityone"
    bili_url = "https://www.bilibili.com/video/BV1abcdefghj"
    source = {"id": "yt:PL_parity", "title": "YouTube lessons", "url": youtube_url}
    yt_videos = [
        {"id": "yt:parityone", "url": single_url, "title": "Day 1 Upper", "durationSec": None},
        {"id": "yt:paritytwo", "url": "https://youtu.be/paritytwo", "title": "Day 2 Lower", "durationSec": 300},
    ]
    bili_videos = [
        {"id": "bili:BV1abcdefghj", "url": bili_url, "title": "Bilibili 1", "durationSec": 200},
        {"id": "bili:BV1bcdefghjk", "url": "https://www.bilibili.com/video/BV1bcdefghjk",
         "title": "Bilibili 2", "durationSec": 300},
    ]
    bili_playlist = {"type": "playlist", "playlistId": "bili:season:42",
                     "title": "Mobility series", "url": "https://space.bilibili.com/1/lists/42",
                     "videos": bili_videos}
    fixed_time = "2026-12-26T08:30:00+00:00"

    def parse(url, _videos):
        assert lock_is_free()
        if url == single_url:
            return {"type": "video", "url": url, "title": yt_videos[0]["title"],
                    "playlistId": None, "videos": yt_videos[:1]}
        assert url == youtube_url
        return {"type": "playlist", "playlistId": source["id"], "title": source["title"],
                "url": url, "videos": yt_videos}

    def parse_bili(url):
        assert url == bili_url and lock_is_free()
        return {"type": "video", "videos": bili_videos[:1], "collection": bili_playlist}

    def load_source(url):
        assert url == youtube_url and lock_is_free()
        return {**parse(url, {}), "videos": yt_videos[1:]}

    def enrich(batch, limit=None):
        assert lock_is_free()
        return [{**video, "durationSec": video.get("durationSec") or 420} for video in batch]

    def exercise(protocol):
        snapshots = []
        with (
            Boot(password="hunter2", seed=seed_empty) as srv,
            patch.object(library, "_previews", {}),
            patch.object(library, "bili_auto_enabled", return_value=True),
            patch.object(library, "parse_or_library", parse),
            patch.object(library.bilibili, "preview_url", parse_bili),
            patch.object(library, "parse_url", load_source),
            patch.object(library, "enrich_durations", enrich),
            patch("app.sync_playlists._now", return_value=fixed_time),
        ):
            rest, oauth = _credentials(srv)

            def preview(url):
                before = _dump()
                result = _apply(srv, rest, oauth, protocol, "POST", "/api/parse",
                                {"url": url, "intent": "library", "enrichDurations": False},
                                "preview_library_link", {"url": url, "enrichDurations": False})
                assert _dump() == before
                return result

            def import_normal(parsed, body):
                with patch.object(library, "save_store", wraps=library.save_store) as save:
                    result = _apply(srv, rest, oauth, protocol, "POST", "/api/library/import",
                                    {**body, "enrichDurations": False}, "import_library_preview",
                                    {"previewToken": parsed.get("previewToken"),
                                     "videoIds": [video["id"] for video in body["videos"]]})
                    assert save.call_count == 1
                snapshots.append((_dump(), result["importStats"]))

            single = preview(single_url)
            assert single["type"] == "video" and len(single["videos"]) == 1
            import_normal(single, {"videos": single["videos"]})
            collection = preview(youtube_url)
            assert collection["playlistId"] == source["id"] and len(collection["videos"]) == 2
            import_normal(collection, {"videos": collection["videos"], "playlist": source})
            assert _dump()["library"]["playlists"][source["id"]]["following"] is False

            bili = preview(bili_url)
            assert bili["type"] == "video" and len(bili["collection"]["videos"]) == 2
            for payload in (
                {"scope": "single"},
                {"scope": "subset", "destinationId": "custom:default", "videoIds": [bili_videos[1]["id"]]},
                {"scope": "full"},
            ):
                args = {**payload, "previewToken": bili["previewToken"]}
                result = _apply(srv, rest, oauth, protocol, "POST", "/api/library/bili-import",
                                args, "import_bili_preview")
                snapshots.append((_dump(), result["importStats"]))

            pid = source["id"]
            before = _dump()
            preview_plan = _apply(srv, rest, oauth, protocol, "POST", "/api/library/sync",
                                  {"playlistId": pid}, "preview_playlist_sync")
            assert preview_plan["syncPlan"]["dryRun"] is True
            assert [row["id"] for row in preview_plan["syncPlan"]["removed"]] == ["yt:parityone"]
            assert _dump() == before
            result = _apply(srv, rest, oauth, protocol, "POST", "/api/library/sync",
                            {"playlistId": pid, "dryRun": False}, "sync_playlist", {"playlistId": pid})
            assert not result["syncPlan"]["dryRun"]
            assert _dump()["library"]["playlists"][pid]["videoIds"] == ["yt:paritytwo"]
            snapshots.append((_dump(), result["syncPlan"]))

            result = _apply(srv, rest, oauth, protocol, "POST", "/api/library/enrich-durations",
                            {"videoIds": ["yt:parityone"]}, "enrich_library_durations")
            assert result["enrichStats"] == {"requested": 1, "withDuration": 1}
            assert _dump()["library"]["videos"]["yt:parityone"]["durationSec"] == 420
            snapshots.append((_dump(), result["enrichStats"]))
        return snapshots

    assert exercise("REST") == exercise("MCP")


def test_preview_ownership_expiry_and_account_isolation():
    from app.api import library

    url = "https://youtu.be/parity-isolation"
    parsed = {"type": "video", "title": "Isolation", "url": url, "playlistId": None,
              "videos": [{"id": "yt:isolation", "title": "Isolation", "durationSec": 123, "url": url}]}
    other = "parity-other-user"
    with (
        Boot(password="hunter2", seed=_seed) as srv,
        patch.object(library, "_previews", {}),
        patch.object(library, "parse_or_library", return_value=parsed),
        patch.object(library, "monotonic", return_value=1000) as clock,
    ):
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            db.create_user(conn, other)
        rest, oauth = _credentials(srv)
        other_rest, other_oauth = _credentials(srv, user_id=other)
        _, read_oauth = _credentials(srv, write=False)
        assert _call(srv, other_oauth, "list_playlists")["playlists"] == []
        assert _rest(srv, other_rest, "GET", "/api/state")["store"]["library"]["playlists"] == {}
        _call(srv, other_oauth, "get_playlist_videos", {"playlistId": PLAYLIST_A}, error=404)
        preview = _call(srv, read_oauth, "preview_library_link", {"url": url, "enrichDurations": False})
        args = {"previewToken": preview["previewToken"]}
        before = _dump()
        before_other = _dump(other)
        _call(srv, other_oauth, "import_library_preview", args, error=400)
        _call(srv, oauth, "import_library_preview", {**args, "videoIds": ["yt:unknown"]}, error=400)
        clock.return_value = 1000 + library._PREVIEW_TTL
        _call(srv, oauth, "import_library_preview", args, error=400)
        assert _dump() == before and _dump(other) == before_other
        today = date.today().isoformat()
        _call(srv, other_oauth, "update_day_plan", {"date": today, "note": "Other user's note"})
        assert _dump() == before
        assert _dump(other)["days"][today]["note"] == "Other user's note"
        _call(srv, other_oauth, "update_day_plan", {"date": today, "note": "Bad", "userId": models.owner_user_id()},
              error=400)
        assert _dump(other)["days"][today]["note"] == "Other user's note"
        assert _rest(srv, rest, "GET", "/api/agent/today")["todayRow"]["note"] == "Existing note"


def test_mcp_library_slow_operations_preserve_concurrent_edits_and_preview_is_read_only():
    from app.api import library
    from app.providers import ParseError
    from tests.boot import lock_is_free

    with (
        Boot(password="hunter2", seed=_seed) as srv,
        patch.object(library, "bili_auto_enabled", return_value=True),
    ):
        rest, oauth = _credentials(srv)
        _, read_oauth = _credentials(srv, write=False)
        target = date.today().isoformat()

        def edit_during_enrich(batch, limit=None):
            assert lock_is_free()
            _rest(srv, rest, "PATCH", f"/api/days/{target}", {"note": "saved during network"})
            with models.store_lock():
                store = srv.store()
                del store["library"]["videos"]["bili:BV1parity"]
                models.save_store(store, models.owner_user_id())
            return [{**video, "durationSec": 480} for video in batch]

        requested = {"videoIds": ["yt:a1", "bili:BV1parity"]}
        with patch.object(library, "enrich_durations", edit_during_enrich):
            assert _call(srv, oauth, "enrich_library_durations", requested)["enrichStats"]["requested"] == 2
        assert _dump()["days"][target]["note"] == "saved during network"
        assert "bili:BV1parity" not in _dump()["library"]["videos"]
        assert _dump()["library"]["videos"]["yt:a1"]["durationSec"] == 480

        before = _dump()
        with patch.object(library, "parse_url", side_effect=ParseError("Mock unavailable")):
            _call(srv, read_oauth, "preview_playlist_sync", {"playlistId": PLAYLIST_A}, error=502)
        assert _dump() == before

        def edit_during_sync(url):
            assert lock_is_free()
            with models.store_lock():
                store = srv.store()
                store["library"]["playlists"][PLAYLIST_A]["videoIds"].remove("yt:a1")
                models.save_store(store, models.owner_user_id())
            return {"type": "playlist", "playlistId": PLAYLIST_A,
                    "videos": [{"id": "yt:a1", "title": "Old video"}]}

        with patch.object(library, "parse_url", edit_during_sync):
            _call(srv, oauth, "sync_playlist", {"playlistId": PLAYLIST_A}, error=409)
        playlist = _dump()["library"]["playlists"][PLAYLIST_A]
        assert "yt:a1" not in playlist["videoIds"] and "lastSync" not in playlist
