"""P6 之前的「轨道」排课引擎，**冻结**在这里，只给迁移用。

P6（`docs/plans/2026-09-17-p6-follow-playlists.md`）删掉了轨道：排课直接按片单的
「练过几次」来推。但迁移链上还有两处必须按**旧规则**读旧数据：

* v1 → v2（`migrate_date_pins_to_queue`）要知道每一天当初吃掉的是哪条轨道的第几格，
  只能拿旧规则模拟一遍；
* v7（`migrate_tracks_into_playlists`）要知道一条没关联片单的轨道「还有哪些课没排出去」，
  用的是旧的「各遍首尾相接」那条流水线。

**一个迁移读的是它迁出的那个版本的数据，就得按那个版本的规则读**，所以这份代码
不跟着新引擎改，也不许被 `app/` 里迁移以外的地方 import（`tests/test_follow_playlists.py`
钉着）。它是 `ae3c782`（P5-A3）`app/schedule.py` 的排课部分原样搬过来的，去掉了
编排入口（冻结前缀、改顺序、改模式）和进度卡。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.legacy_schedule import course_count, is_rest, settled_of
from app.schedule import (
    day_record,
    extras_view,
    fmt_date_cn,
    is_completed,
    main_display_label,
    parse_date,
    video_view,
)


class LegacySettledHistoryError(RuntimeError):
    """旧引擎读到对不上的固定记录。只在迁移测试里可能出现。"""


def track_rounds(track: dict[str, Any]) -> list[dict[str, Any]]:
    """这条轨道的各「遍」。没有 ``rounds`` 的（v3 及更早）当场合成一遍，持有原队列本身。"""
    rounds = track.get("rounds")
    if isinstance(rounds, list) and rounds:
        return rounds
    queue = track.get("queue")
    return [{
        "n": 1,
        "queue": queue if isinstance(queue, list) else [],
        "cursor": int(track.get("cursor") or 0),
        "done": False,
    }]


def track_queue(track: dict[str, Any]) -> list[Any]:
    """各遍首尾相接的那条流水线（每遍的 ``cursor`` 之前的格子不在上面）。"""
    out: list[Any] = []
    for rnd in track_rounds(track):
        queue = rnd.get("queue")
        if not isinstance(queue, list):
            continue
        start = max(0, min(int(rnd.get("cursor") or 0), len(queue)))
        out.extend(queue[start:])
    return out


def is_freestyle_day(rec: dict[str, Any]) -> bool:
    """旧规则：有改主课视频、且 ``consumeTrack`` 不是 True → 不占轨道。"""
    if not rec.get("mainOverrideVideoId"):
        return False
    return rec.get("consumeTrack") is not True


def _main_entry(store, video_id, track_id=None, track_name=None):
    video = video_view(store, video_id)
    entry = {"trackId": track_id, "trackName": track_name,
             "scheduledVideoId": video_id if track_id else None, "video": video}
    entry["label"] = main_display_label({"main": video, "playlistName": track_name})
    return entry


def build_forward_schedule(store: dict[str, Any], *, horizon_days: int = 400,
                           until: date | None = None) -> list[dict[str, Any]]:
    """旧引擎：按 ``trackOrder``（和 ``trackOrderPrefix`` / ``scheduleMode``）轮转取格子。

    行的形状是旧的（``trackId`` / ``consumesTrack`` / ``consumedSlots``……），只给迁移和
    迁移测试读。
    """
    settings = store.get("settings", {})
    start = parse_date(settings.get("startDate") or "2026-07-24")
    order: list[str] = list(settings.get("trackOrder") or [])
    prefix = settings.get("trackOrderPrefix")
    prefix = list(prefix) if isinstance(prefix, list) else []
    mode = settings.get("scheduleMode")
    mode = mode if mode in ("rotate", "sequential") else "rotate"
    tracks = store.get("tracks") or {}

    involved = list(dict.fromkeys(order + prefix))
    cursors = {tid: 0 for tid in involved}
    queues = {tid: track_queue(tracks.get(tid, {})) for tid in involved}

    out: list[dict[str, Any]] = []
    d = start
    workout_i = 0
    end_limit = until or (start + timedelta(days=horizon_days))
    safety = 0

    def candidates() -> list[str]:
        if workout_i < len(prefix):
            preferred = prefix[workout_i]
        elif not order:
            return []
        elif mode == "sequential":
            preferred = next((t for t in order if cursors.get(t, 0) < len(queues.get(t, []))),
                             order[0])
        else:
            preferred = order[workout_i % len(order)]
        return [preferred] + [t for t in order if t != preferred]

    def exhausted() -> bool:
        if workout_i < len(prefix):
            tid = prefix[workout_i]
            if cursors.get(tid, 0) < len(queues.get(tid, [])):
                return False
        return all(cursors.get(t, 0) >= len(queues.get(t, [])) for t in order)

    def take() -> tuple[str, str] | None:
        nonlocal workout_i
        for tid in candidates():
            q, c = queues.get(tid, []), cursors.get(tid, 0)
            if c < len(q):
                cursors[tid] = c + 1
                workout_i += 1
                return tid, q[c]
        return None

    def base(date_str, d, rec):
        return {"date": date_str, "dateLabel": fmt_date_cn(d),
                "extras": extras_view(store, rec.get("extras") or []),
                "completedAt": rec.get("completedAt"), "note": rec.get("note") or ""}

    def custom_row(date_str, d, rec):
        main = video_view(store, rec.get("mainOverrideVideoId"))
        row = {**base(date_str, d, rec), "kind": "custom",
               "status": "completed" if is_completed(rec) else (rec.get("status") or "planned"),
               "restReason": "", "trackId": None, "trackName": None,
               "scheduledVideoId": None, "overridden": True, "consumesTrack": False,
               "main": main, "mains": [_main_entry(store, rec.get("mainOverrideVideoId"))] if main else [],
               "coursesConsumed": 0, "extrasOnly": False, "completed": is_completed(rec),
               "shiftSchedule": True}
        row["displayLabel"] = main_display_label({"main": main})
        return row

    def workout_row(date_str, d, rec, mains):
        first = mains[0]
        row = {**base(date_str, d, rec), "kind": "workout",
               "status": "completed" if is_completed(rec) else (rec.get("status") or "planned"),
               "restReason": "", "trackId": first["trackId"], "trackName": first["trackName"],
               "scheduledVideoId": first["scheduledVideoId"], "overridden": False,
               "consumesTrack": True, "main": first["video"], "mains": mains,
               "coursesConsumed": len(mains), "extrasOnly": False,
               "completed": is_completed(rec), "shiftSchedule": True}
        row["displayLabel"] = first["label"]
        return row

    def rest_row(date_str, d, rec, eaten):
        shift = rec.get("shiftSchedule", True)
        extras = extras_view(store, rec.get("extras") or [])
        return {**base(date_str, d, rec), "kind": "rest", "status": "rest",
                "restReason": rec.get("restReason") or ("跳过" if shift is False else "休息"),
                "trackId": None, "trackName": None, "main": None, "mains": [],
                "coursesConsumed": 1 if shift is False else 0,
                "consumesTrack": shift is False, "consumedSlots": eaten,
                "extras": extras, "extrasOnly": bool(extras),
                "completed": is_completed(rec) or bool(extras),
                "shiftSchedule": shift is not False}

    def take_settled(slot, date_str):
        nonlocal workout_i
        tid, idx = slot.get("trackId"), slot.get("index")
        if tid not in cursors:
            cursors[tid] = 0
            queues[tid] = track_queue(tracks.get(tid, {}))
        if idx != cursors[tid]:
            raise LegacySettledHistoryError(f"{date_str}: 轨道 {tid} 第 {idx} 格不连续")
        cursors[tid] += 1
        workout_i += 1
        return tid, slot.get("videoId")

    simulated_one = False
    while d <= end_limit and safety < horizon_days + 50:
        safety += 1
        rec = day_record(store, d)
        date_str = d.isoformat()
        settled = settled_of(rec)
        if settled is not None:
            if simulated_one:
                raise LegacySettledHistoryError(f"{date_str} 已固定，但前面有没固定的日子")
            kind = settled.get("kind")
            slots = list(settled.get("slots") or [])
            if kind == "workout":
                mains = []
                for slot in slots:
                    tid, vid = take_settled(slot, date_str)
                    name = (tracks.get(tid) or {}).get("name") or slot.get("trackName") or tid
                    mains.append(_main_entry(store, vid, tid, name))
                row = workout_row(date_str, d, rec, mains)
            elif kind == "rest":
                row = rest_row(date_str, d, rec, [
                    dict(zip(("trackId", "videoId"), take_settled(s, date_str))) for s in slots])
            elif kind == "custom":
                row = custom_row(date_str, d, rec)
            elif kind == "empty":
                if exhausted():
                    break
                if rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"):
                    row = custom_row(date_str, d, rec)
                else:
                    d += timedelta(days=1)
                    continue
            else:
                raise LegacySettledHistoryError(f"{date_str}: kind {kind!r}")
            row["settled"] = True
            out.append(row)
            d += timedelta(days=1)
            continue
        simulated_one = True

        if is_rest(rec):
            eaten = []
            if rec.get("shiftSchedule", True) is False and not exhausted():
                taken = take()
                if taken is not None:
                    eaten.append({"trackId": taken[0], "videoId": taken[1]})
            out.append(rest_row(date_str, d, rec, eaten))
        elif is_freestyle_day(rec):
            out.append(custom_row(date_str, d, rec))
        elif exhausted():
            if rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"):
                out.append(custom_row(date_str, d, rec))
            else:
                break
        else:
            mains = []
            while len(mains) < course_count(rec):
                picked = take()
                if picked is None:
                    break
                tid, vid = picked
                mains.append(_main_entry(store, vid, tid, tracks.get(tid, {}).get("name", tid)))
            if not mains:
                break
            out.append(workout_row(date_str, d, rec, mains))
        d += timedelta(days=1)
    return out


def consuming_slots(schedule: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    """旧行上每一格被吃掉的课：``(date, trackId, 这条轨道的第几格)``。

    顺延（跳过）那天吃掉一格却不出课，记在 ``consumedSlots`` 里，也要数。
    """
    counters: dict[str, int] = {}
    out: list[tuple[str, str, int]] = []
    for row in schedule:
        if not row.get("consumesTrack", True):
            continue
        mains = row.get("mains") or []
        tids = ([m["trackId"] for m in mains if m.get("trackId")] if mains
                else [s["trackId"] for s in row.get("consumedSlots") or [] if s.get("trackId")])
        for tid in tids:
            idx = counters.get(tid, 0)
            counters[tid] = idx + 1
            out.append((row["date"], tid, idx))
    return out
