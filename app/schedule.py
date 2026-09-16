"""Derive calendar from tracks + day overrides."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.providers import (
    ParseError,
    looks_like_url,
    parse_url,
    quick_lookup,
    video_id_from_url,
    watch_url,
)


def parse_date(s: str) -> date:
    return date.fromisoformat(s)


def fmt_date_cn(d: date) -> str:
    wd = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return f"{d.month}月{d.day}日（{wd[d.weekday()]}）"


def extra_video_id(extra: dict[str, Any] | None) -> str | None:
    extra = extra or {}
    vid = extra.get("videoId") or extra.get("id")
    if vid:
        return str(vid)
    for key in ("url", "title"):
        val = extra.get(key)
        if isinstance(val, str) and val.strip():
            found = video_id_from_url(val.strip())
            if found:
                return found
    return None


def _looks_like_url(value: Any) -> bool:
    return looks_like_url(value)


def hydrate_extra(store: dict[str, Any], extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fill title/duration/id from the video library when an extra is a bare URL."""
    extra = dict(extra or {})
    vid = extra_video_id(extra)
    if not vid:
        return extra
    extra["id"] = vid
    extra["videoId"] = vid
    extra["url"] = watch_url(vid, extra.get("url"))
    lib = (store.get("library") or {}).get("videos") or {}
    libv = lib.get(vid)
    if not libv:
        return extra
    if not extra.get("title") or _looks_like_url(extra.get("title")):
        extra["title"] = libv.get("title") or extra.get("title")
    if extra.get("durationSec") is None and libv.get("durationSec") is not None:
        extra["durationSec"] = libv.get("durationSec")
    if not extra.get("keywords"):
        extra["keywords"] = list(libv.get("keywords") or [])
    if extra.get("dayLabel") is None and libv.get("dayLabel") is not None:
        extra["dayLabel"] = libv.get("dayLabel")
    return extra


def extras_view(store: dict[str, Any], extras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [hydrate_extra(store, ex) for ex in extras or []]


def extra_needs_fetch(extra: dict[str, Any] | None) -> bool:
    extra = extra or {}
    if not extra_video_id(extra) and not _looks_like_url(extra.get("url") or extra.get("title")):
        return False
    if not extra.get("title") or _looks_like_url(extra.get("title")):
        return True
    return extra.get("durationSec") is None


def ensure_extra_duration(extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fill durationSec from the title ('35 MIN') when still missing."""
    extra = dict(extra or {})
    if extra.get("durationSec") is not None:
        return extra
    from app.keywords import duration_from_title

    sec = duration_from_title(extra.get("title") or "")
    if sec is not None:
        extra["durationSec"] = sec
    return extra


def _remember_library_video(store: dict[str, Any], video: dict[str, Any]) -> None:
    vid = video.get("id")
    if not vid:
        return
    lib = store.setdefault("library", {}).setdefault("videos", {})
    prev = lib.get(vid, {})
    merged = {**prev, **{k: video[k] for k in video if video.get(k) is not None}, "id": vid}
    if _looks_like_url(merged.get("title")):
        return
    lib[vid] = merged


def apply_fetched_video(
    store: dict[str, Any], extra: dict[str, Any], video: dict[str, Any]
) -> dict[str, Any]:
    extra = dict(extra)
    vid = video.get("id") or extra_video_id(extra)
    if vid:
        extra["id"] = vid
        extra["videoId"] = vid
    if not extra.get("title") or _looks_like_url(extra.get("title")):
        extra["title"] = video.get("title") or extra.get("title")
    if extra.get("durationSec") is None and video.get("durationSec") is not None:
        extra["durationSec"] = video.get("durationSec")
    if not extra.get("keywords"):
        extra["keywords"] = list(video.get("keywords") or [])
    if extra.get("dayLabel") is None and video.get("dayLabel") is not None:
        extra["dayLabel"] = video.get("dayLabel")
    extra["url"] = watch_url(vid, extra.get("url") or video.get("url"))
    if vid:
        _remember_library_video(store, {**video, "id": vid, "url": watch_url(vid, extra.get("url"))})
    return extra


def fetch_and_fill_extra(store: dict[str, Any], extra: dict[str, Any] | None) -> dict[str, Any]:
    """Library first, then yt-dlp for extras that still lack a real title or duration."""
    extra = ensure_extra_duration(hydrate_extra(store, extra))
    if not extra_needs_fetch(extra):
        return extra
    url = extra.get("url") if _looks_like_url(extra.get("url")) else None
    if not url and extra_video_id(extra):
        url = watch_url(extra_video_id(extra))
    if not url:
        return ensure_extra_duration(extra)
    oe = quick_lookup(url)
    if oe:
        extra = apply_fetched_video(store, extra, oe)
        extra = ensure_extra_duration(extra)
        if not extra_needs_fetch(extra):
            return extra
    try:
        result = parse_url(url)
    except ParseError:
        return ensure_extra_duration(extra)
    videos = result.get("videos") or []
    if not videos:
        return ensure_extra_duration(extra)
    return ensure_extra_duration(apply_fetched_video(store, extra, videos[0]))


def hydrate_store_extras(store: dict[str, Any]) -> int:
    """Library + title-duration only. No YouTube network. Returns extras changed."""
    changed = 0
    for rec in (store.get("days") or {}).values():
        extras = rec.get("extras") or []
        if not extras:
            continue
        repaired = [ensure_extra_duration(hydrate_extra(store, ex)) for ex in extras]
        if repaired != extras:
            rec["extras"] = repaired
            changed += sum(1 for a, b in zip(repaired, extras) if a != b)
    return changed


def repair_store_extras(store: dict[str, Any]) -> int:
    """Persist title/duration onto URL-only extras. Returns extras changed."""
    changed = 0
    for rec in (store.get("days") or {}).values():
        extras = rec.get("extras") or []
        if not extras:
            continue
        repaired = [fetch_and_fill_extra(store, ex) for ex in extras]
        if repaired != extras:
            rec["extras"] = repaired
            changed += sum(1 for a, b in zip(repaired, extras) if a != b)
    return changed


def video_view(store: dict[str, Any], video_id: str | None) -> dict[str, Any] | None:
    if not video_id:
        return None
    v = store.get("library", {}).get("videos", {}).get(video_id)
    if not v:
        return {
            "id": video_id,
            "title": video_id,
            "url": watch_url(video_id),
            "durationSec": None,
            "keywords": [],
            "dayLabel": None,
            "sourceName": "",
        }
    return v


def short_source_name(source_name: str) -> str:
    """Map long playlist titles to short series labels."""
    s = (source_name or "").strip()
    if not s:
        return ""
    u = s.upper()
    if "FORGE" in u:
        return "FORGE"
    if "LEVEL UP" in u:
        return "Level Up"
    if "HIIT IT HARD" in u or "HIIT HARD" in u:
        return "HIIT Hard"
    return s if len(s) <= 32 else s[:29] + "…"


def main_display_label(row: dict[str, Any]) -> str:
    """
    Human label for a schedule row's main session.

    The video's own series wins. A track is only the slot a course was drawn from —
    after a 交换 it may well hold a course from the other series, and Track B is two
    playlists glued together ("Level Up → HIIT Hard"), so its name says less than the
    video does. Fall back to the track only when the video carries no series.
    """
    main = row.get("main") or {}
    day = main.get("dayLabel")
    day_s = f" Day{day}" if day is not None else ""

    src = short_source_name(main.get("sourceName") or "")
    if src:
        return f"{src}{day_s}"

    track = (row.get("trackName") or "").strip()
    if day is not None and track:
        return f"{track}{day_s}"

    title = (main.get("title") or "").strip()
    if title:
        return title[:72]
    return track or "—"


def main_entry(
    store: dict[str, Any],
    video_id: str | None,
    *,
    track_id: str | None = None,
    track_name: str | None = None,
) -> dict[str, Any]:
    """One main session on a day. A day holds a list of these — usually just one."""
    video = video_view(store, video_id)
    entry = {
        "trackId": track_id,
        "trackName": track_name,
        "scheduledVideoId": video_id if track_id else None,
        "video": video,
    }
    entry["label"] = main_display_label({"main": video, "trackName": track_name})
    return entry


def course_count(rec: dict[str, Any]) -> int:
    """
    How many courses this date pulls off the queues. 1 unless 并课 raised it.

    Reads the *store* field ``courseCount``. Schedule rows report what was actually
    taken as ``coursesConsumed``, which differs at the end of the program and is 0
    for 休息 and 自定义主课 days.
    """
    try:
        return max(1, int(rec.get("courseCount") or 1))
    except (TypeError, ValueError):
        return 1


def day_record(store: dict[str, Any], d: date) -> dict[str, Any]:
    return store.get("days", {}).get(d.isoformat(), {})


def is_rest(rec: dict[str, Any]) -> bool:
    return rec.get("status") == "rest"


def is_completed(rec: dict[str, Any]) -> bool:
    return bool(rec.get("completed"))


def is_freestyle_day(rec: dict[str, Any]) -> bool:
    """
    Custom main that does NOT pull a Track queue item.

    Explicit consumeTrack=False → freestyle.
    Explicit consumeTrack=True  → still a track slot (swap / skip-and-advance).
    Missing consumeTrack + override → freestyle (safe default for pasted URLs).
    """
    override = rec.get("mainOverrideVideoId")
    if not override:
        return False
    flag = rec.get("consumeTrack")
    if flag is True:
        return False
    if flag is False:
        return True
    # unset: freestyle (do not burn the program just because the video was swapped)
    return True


def build_history_rows(store: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Sessions completed before dual-track startDate (e.g. Level Up 1–7, FORGE 1–2).

    Stored on each track as:
      history: [{ "date": "YYYY-MM-DD", "videoId": "...", "completed": true }]
    Not simulated via queue alternation — real past block training.
    """
    tracks = store.get("tracks", {})
    rows: list[dict[str, Any]] = []
    for tid, tr in tracks.items():
        name = tr.get("name", tid)
        for h in tr.get("history") or []:
            date_str = h.get("date")
            vid = h.get("videoId") or h.get("id")
            if not date_str or not vid:
                continue
            try:
                d = parse_date(date_str)
            except ValueError:
                continue
            main = video_view(store, vid)
            completed = h.get("completed", True)
            row = {
                "date": date_str,
                "dateLabel": fmt_date_cn(d),
                "kind": "workout",
                "status": "completed" if completed else "planned",
                "restReason": "",
                "trackId": tid,
                "trackName": name,
                "scheduledVideoId": vid,
                "overridden": False,
                "consumesTrack": True,
                "fromHistory": True,
                "main": main,
                "mains": [main_entry(store, vid, track_id=tid, track_name=name)] if main else [],
                "coursesConsumed": 1 if main else 0,
                "extras": extras_view(store, h.get("extras") or []),
                "extrasOnly": False,
                "completed": bool(completed),
                "completedAt": h.get("completedAt") or (f"{date_str}T12:00:00" if completed else None),
                "note": h.get("note") or "历史完成（计划开始前）",
                "shiftSchedule": True,
            }
            # Prefer series+day label over long combined track name for history
            src = short_source_name((main or {}).get("sourceName") or "")
            day = (main or {}).get("dayLabel")
            if src and day is not None:
                row["displayLabel"] = f"{src} Day{day}"
            else:
                row["displayLabel"] = main_display_label(row)
            rows.append(row)
    rows.sort(key=lambda r: r["date"])
    return rows


# ---------------------------------------------------------------------------
# 「遍」—— 一条轨道是一叠遍，不是一条扁平队列（P4-B，store v4）
# ---------------------------------------------------------------------------


def track_rounds(track: dict[str, Any]) -> list[dict[str, Any]]:
    """这条轨道的各「遍」，按顺序。

    没有 ``rounds`` 的轨道（v3 及更早）当场合成一遍。**这个兜底不是为了让老形状
    永远能用**，是因为迁移链本身要用：``migrate_date_pins_to_queue``（v1→v2）就在
    一个还没分遍的 store 上跑 ``build_forward_schedule``。合成的那一遍持有
    ``track["queue"]`` **本身**（不是副本），所以 ``days_ops`` 的写入照样落回去。
    """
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


def materialize_rounds(track: dict[str, Any]) -> list[dict[str, Any]]:
    """写路径专用：就地把老形状转成 ``rounds``，扁平的两个键随之退场。"""
    if not (isinstance(track.get("rounds"), list) and track["rounds"]):
        track["rounds"] = track_rounds(track)
        track.pop("queue", None)
        track.pop("cursor", None)
    return track["rounds"]


def open_round(track: dict[str, Any]) -> dict[str, Any] | None:
    """还能往里加课的那一遍 —— ``rounds`` 里最后一个 ``done`` 为假的。

    ``done`` 的含义是**封存：不许再编排**（spec §7 「改已封存的遍 → 不提供入口」），
    **不是**「模拟看不见它」。两者的区别在真实数据上是一整本训练记录：轨道 A 第 1 遍
    22 格，模拟今天才走到第 21 格，而第 2 遍早就被用户排在队列后面了。封存的遍要是
    退出模拟，7 月 24 日以来每一个 A 日都会换成另一个视频，不报错、无声无息。
    所以 ``track_slots`` 照样把每一遍首尾相接地走完。
    """
    for rnd in reversed(track_rounds(track)):
        if not rnd.get("done"):
            return rnd
    return None


def track_slots(track: dict[str, Any]) -> list[tuple[list[Any], int]]:
    """模拟会取到的每一格，按顺序，表示成 ``(那一遍的 queue, 下标)``。

    返回的是 queue **列表本身**，所以调用方可以顺手改写它（``days_ops`` 的交换 /
    改主课就是这么用的）。每遍的 ``cursor`` 还是老意思：模拟从这一遍的第几格开始。
    """
    out: list[tuple[list[Any], int]] = []
    for rnd in track_rounds(track):
        queue = rnd.get("queue")
        if not isinstance(queue, list):
            continue
        start = max(0, min(int(rnd.get("cursor") or 0), len(queue)))
        out.extend((queue, i) for i in range(start, len(queue)))
    return out


def track_queue(track: dict[str, Any]) -> list[Any]:
    """各遍首尾相接的那条流水线 —— 模拟真正吃的东西。"""
    return [queue[i] for queue, i in track_slots(track)]


def build_forward_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = 400,
    until: date | None = None,
    cursors_out: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """
    Simulate calendar from startDate.
    Rest days do not consume track queues.
    Freestyle days (override with consumeTrack=False) do not consume track queues
    and do not count toward Track progress — only toward the training log.
    Work days pull next item from alternating tracks in settings.trackOrder.

    ``cursors_out``：模拟结束时每条轨道吃到第几格，写进调用方给的 dict。
    ``consumed_index()`` 要的就是这个数，而它**只能**从这一次模拟里拿——顺延
    （``shiftSchedule: False``）吃掉一格却不出任何一行课，照着返回的日历行数一遍
    的推算法会在那里少算一格。
    """
    settings = store.get("settings", {})
    start = parse_date(settings.get("startDate", "2026-07-24"))
    order: list[str] = list(settings.get("trackOrder", ["B", "A"]))
    tracks = store.get("tracks", {})

    # working cursors (index into the round-by-round stream). 每遍的 cursor 已经在
    # `track_queue` 里吃掉了，所以这里从 0 起算。
    cursors = {tid: 0 for tid in order}
    queues = {tid: track_queue(tracks.get(tid, {})) for tid in order}

    out: list[dict[str, Any]] = []
    d = start
    workout_i = 0
    end_limit = until or (start + timedelta(days=horizon_days))
    safety = 0

    def tracks_exhausted() -> bool:
        return all(cursors.get(tid, 0) >= len(queues.get(tid, [])) for tid in order)

    def pull_course() -> tuple[str, str] | None:
        """Take the next course off the alternating queues. None once all are spent."""
        nonlocal workout_i
        preferred = order[workout_i % len(order)]
        for tid in [preferred] + [t for t in order if t != preferred]:
            q = queues.get(tid, [])
            c = cursors.get(tid, 0)
            if c < len(q):
                cursors[tid] = c + 1
                workout_i += 1
                return tid, q[c]
        return None

    def emit_custom(date_str: str, d: date, rec: dict[str, Any]) -> dict[str, Any]:
        main = video_view(store, rec.get("mainOverrideVideoId"))
        mains = [main_entry(store, rec.get("mainOverrideVideoId"))] if main else []
        custom = {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
            "kind": "custom",
            "status": "completed" if is_completed(rec) else (rec.get("status") or "planned"),
            "restReason": "",
            "trackId": None,
            "trackName": None,
            "scheduledVideoId": None,
            "overridden": True,
            "consumesTrack": False,
            "fromHistory": False,
            "main": main,
            "mains": mains,
            "coursesConsumed": 0,
            "extras": extras_view(store, rec.get("extras") or []),
            "extrasOnly": False,
            "completed": is_completed(rec),
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
            "shiftSchedule": True,
        }
        custom["displayLabel"] = main_display_label(custom)
        return custom

    while d <= end_limit and safety < horizon_days + 50:
        safety += 1
        rec = day_record(store, d)
        date_str = d.isoformat()

        if is_rest(rec):
            # shiftSchedule True (default): rest freezes queues → later workouts push out.
            # shiftSchedule False: skip one queue slot so the plan does not stretch.
            shift = rec.get("shiftSchedule", True)
            if shift is False and not tracks_exhausted():
                preferred = order[workout_i % len(order)]
                candidates = [preferred] + [t for t in order if t != preferred]
                for tid in candidates:
                    q = queues.get(tid, [])
                    c = cursors.get(tid, 0)
                    if c < len(q):
                        cursors[tid] = c + 1
                        workout_i += 1
                        break
            # 加了就算: a rest day carrying 加练 counts as training on its own,
            # no manual 标记完成 needed. Derived here only — the store record and
            # the queue semantics (顺延 / 跳过) stay exactly as they were.
            rest_extras = extras_view(store, rec.get("extras") or [])
            extras_only = bool(rest_extras)
            out.append(
                {
                    "date": date_str,
                    "dateLabel": fmt_date_cn(d),
                    "kind": "rest",
                    "status": "rest",
                    "restReason": rec.get("restReason") or ("跳过" if shift is False else "休息"),
                    "trackId": None,
                    "trackName": None,
                    "main": None,
                    "mains": [],
                    "coursesConsumed": 1 if shift is False else 0,
                    "consumesTrack": shift is False,
                    "extras": rest_extras,
                    "extrasOnly": extras_only,
                    "completed": is_completed(rec) or extras_only,
                    "completedAt": rec.get("completedAt"),
                    "note": rec.get("note") or "",
                    "shiftSchedule": shift is not False,
                }
            )
            d += timedelta(days=1)
            continue

        # Freestyle / custom main: log the session, leave Track queues untouched
        if is_freestyle_day(rec):
            out.append(emit_custom(date_str, d, rec))
            d += timedelta(days=1)
            continue

        # if all tracks done, stop unless there are future day records with overrides/extras
        if tracks_exhausted():
            if rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"):
                out.append(emit_custom(date_str, d, rec))
                d += timedelta(days=1)
                continue
            break

        # The course is whatever sits in the queue slot. Nothing is pinned to a date
        # any more (see days_ops.normalize_day_pin), so 休息/顺延 can slide the whole
        # program without stranding a video on the day it was parked on.
        # 并课 (courseCount > 1) pulls several in a row — the mirror of 休息, which
        # pulls none: the plan moves earlier instead of later.
        mains = []
        while len(mains) < course_count(rec):
            picked = pull_course()
            if picked is None:
                break
            tid, vid = picked
            mains.append(
                main_entry(
                    store,
                    vid,
                    track_id=tid,
                    track_name=tracks.get(tid, {}).get("name", tid),
                )
            )
        if not mains:
            break

        first = mains[0]
        status = "completed" if is_completed(rec) else (rec.get("status") or "planned")
        row = {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
            "kind": "workout",
            "status": status,
            "restReason": "",
            "trackId": first["trackId"],
            "trackName": first["trackName"],
            "scheduledVideoId": first["scheduledVideoId"],
            # Courses are not attached to dates, so a day cannot be "overridden".
            # Only a 自定义主课 row (kind "custom") carries its video on the date.
            "overridden": False,
            "consumesTrack": True,
            "fromHistory": False,
            "main": first["video"],
            "mains": mains,
            "coursesConsumed": len(mains),
            "extras": extras_view(store, rec.get("extras") or []),
            "extrasOnly": False,
            "completed": is_completed(rec),
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
            "shiftSchedule": True,
        }
        row["displayLabel"] = first["label"]
        out.append(row)
        d += timedelta(days=1)

    if cursors_out is not None:
        cursors_out.update(cursors)
    return out


def consumed_index(
    store: dict[str, Any], track_id: str, *, as_of: date | None = None
) -> int:
    """模拟到 ``as_of``（默认今天），返回**当前这一遍**被吃到第几格。

    「只能改未来」要可执行就得有个精确边界，而 ``cursor`` **不是**那个边界：它是
    模拟的起点。真实库里轨道 A 的 cursor 是 0，模拟却已经吃掉 21 格。

    返回值是 ``open_round()["queue"]`` 上的下标：小于它的位置已经发出去过，只读。
    模拟还没走到当前这一遍时返回这一遍的起点（整遍都还能改），走过头了就是整遍长度。
    """
    as_of = as_of or date.today()
    cursors: dict[str, int] = {}
    build_forward_schedule(store, until=as_of, cursors_out=cursors)
    eaten = int(cursors.get(track_id, 0))

    track = (store.get("tracks") or {}).get(track_id) or {}
    current = open_round(track)
    if current is None:
        return 0
    before = 0
    for rnd in track_rounds(track):
        if rnd is current:
            break
        queue = rnd.get("queue") or []
        before += len(queue) - max(0, min(int(rnd.get("cursor") or 0), len(queue)))
    queue = current.get("queue") or []
    start = max(0, min(int(current.get("cursor") or 0), len(queue)))
    return min(len(queue), start + max(0, eaten - before))


def build_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = 400,
    until: date | None = None,
) -> list[dict[str, Any]]:
    """History (pre-startDate) + forward dual-track simulation."""
    history = build_history_rows(store)
    forward = build_forward_schedule(store, horizon_days=horizon_days, until=until)
    # Drop history rows that collide with forward dates (forward wins)
    forward_dates = {r["date"] for r in forward}
    history = [r for r in history if r["date"] not in forward_dates]
    return history + forward


def locate_in_rounds(rounds: list[dict[str, Any]], done: int) -> tuple[int, int]:
    """把「一共完成了几节」摊到各遍上：返回 ``(第几遍, 这一遍里完成了几节)``。

    这就是 spec §5.3 那句「``completedCount`` 改成按遍算」。用户报的
    「FORGE 完成 24 · 剩 22」是拿一套 46 节课的口径去报 23 集练两遍；摊到
    ``[22, 19]`` 上，24 就是「第 2 遍 · 2/19」——数字没变，口径对了。
    """
    left = done
    for i, rnd in enumerate(rounds):
        size = len(rnd.get("queue") or [])
        if left < size or i == len(rounds) - 1:
            return i + 1, max(0, min(left, size))
        left -= size
    return 1, 0


def track_progress(store: dict[str, Any], schedule: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """
    Track progress = history completed + forward prescribed completions.
    Freestyle / custom days never count. remaining = unfinished queue items only.

    总量那几个数按**整条流水线**算（各遍相加），口径与 v3 逐字相同；``round*``
    那几个按**遍**算，页面显示的是后者。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    order = store.get("settings", {}).get("trackOrder", ["B", "A"])
    tracks = store.get("tracks", {})
    result = {}
    for tid in tracks:
        rounds = track_rounds(tracks[tid])
        q = track_queue(tracks[tid])
        name = tracks[tid].get("name", tid)
        hist = tracks[tid].get("history") or []
        history_done = sum(1 for h in hist if h.get("completed", True))
        # forward: courses that consumed a queue slot. A 并课 day holds several, so
        # count courses rather than rows.
        forward_done = sum(
            1
            for row in schedule
            if row.get("completed")
            and row.get("consumesTrack", True)
            and not row.get("fromHistory")
            for entry in row_mains(row)
            if entry.get("trackId") == tid
        )
        done = history_done + forward_done
        placed = sum(
            1
            for row in schedule
            if not row.get("fromHistory")
            for entry in row_mains(row)
            if entry.get("trackId") == tid
        )
        next_row = next(
            (
                row
                for row in schedule
                if row.get("trackId") == tid
                and not row.get("completed")
                and not row.get("fromHistory")
            ),
            None,
        )
        total = history_done + len(q)
        remaining = max(0, len(q) - forward_done)
        round_no, round_done = locate_in_rounds(rounds, done)
        round_len = len(rounds[round_no - 1].get("queue") or []) if rounds else 0
        result[tid] = {
            "id": tid,
            "name": name,
            "queueLen": len(q),
            "historyCount": history_done,
            "forwardCompletedCount": forward_done,
            "completedCount": done,
            "placedCount": placed,
            "remaining": remaining,
            "totalCount": total,
            "next": next_row,
            "percent": round(100 * done / total, 1) if total else 0,
            "roundCount": len(rounds),
            "roundNumber": round_no,
            "roundQueueLen": round_len,
            "roundCompletedCount": round_done,
            "roundRemaining": max(0, round_len - round_done),
            "roundPercent": round(100 * round_done / round_len, 1) if round_len else 0,
        }
    # preserve order
    ordered = {tid: result[tid] for tid in order if tid in result}
    for tid in result:
        if tid not in ordered:
            ordered[tid] = result[tid]
    return ordered


def row_mains(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Main sessions on a day — several when 并课 merged courses into one date."""
    mains = row.get("mains")
    if mains is not None:
        return mains
    main = row.get("main")
    return [{"video": main}] if main else []


def row_duration_sec(row: dict[str, Any]) -> int:
    secs = 0
    for entry in row_mains(row):
        video = entry.get("video") or {}
        if video.get("durationSec"):
            secs += int(video["durationSec"])
    for ex in row.get("extras") or []:
        if ex.get("durationSec"):
            secs += int(ex["durationSec"])
    return secs


def completed_duration_by_day(
    schedule: list[dict[str, Any]],
) -> dict[str, dict[str, int]]:
    by_day: dict[str, dict[str, int]] = {}
    for row in schedule:
        if not row.get("completed"):
            continue
        # A rest day with 加练 has no main session; a 并课 day has several.
        main_count = len(row_mains(row))
        extras = row.get("extras") or []
        sessions = main_count + len(extras)
        if not sessions:
            continue
        by_day[row["date"]] = {
            "sessions": sessions,
            "mainSessions": main_count,
            "durationSec": row_duration_sec(row),
        }
    return by_day


def _sum_by_day(
    by_day: dict[str, dict[str, int]], start: date, end: date
) -> dict[str, int]:
    sessions = 0
    main_sessions = 0
    duration = 0
    d = start
    while d <= end:
        rec = by_day.get(d.isoformat())
        if rec:
            sessions += rec["sessions"]
            main_sessions += rec["mainSessions"]
            duration += rec["durationSec"]
        d += timedelta(days=1)
    return {
        "sessions": sessions,
        "mainSessions": main_sessions,
        "durationSec": duration,
    }


def duration_in_range(
    store: dict[str, Any],
    start: date,
    end: date,
    schedule: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Inclusive completed-session duration between start and end."""
    if end < start:
        start, end = end, start
    schedule = schedule if schedule is not None else build_schedule(store)
    totals = _sum_by_day(completed_duration_by_day(schedule), start, end)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        **totals,
    }


def review_weeks(
    store: dict[str, Any],
    n: int = 12,
    schedule: list[dict[str, Any]] | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Aggregate completed sessions and duration for last n ISO weeks (Mon-start)."""
    schedule = schedule if schedule is not None else build_schedule(store)
    today = today or date.today()
    by_day = completed_duration_by_day(schedule)
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for i in range(n - 1, -1, -1):
        start = monday - timedelta(days=7 * i)
        end = start + timedelta(days=6)
        totals = _sum_by_day(by_day, start, end)
        weeks.append(
            {
                "weekStart": start.isoformat(),
                "weekEnd": end.isoformat(),
                "label": f"W{n - i}" if i else "今",
                **totals,
            }
        )
    for i, w in enumerate(weeks):
        w["label"] = "今" if i == len(weeks) - 1 else f"W{i + 1}"
    return weeks


def review_months(
    store: dict[str, Any],
    n: int = 12,
    schedule: list[dict[str, Any]] | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Aggregate completed duration for the last n calendar months."""
    schedule = schedule if schedule is not None else build_schedule(store)
    today = today or date.today()
    by_day = completed_duration_by_day(schedule)
    months: list[dict[str, Any]] = []
    y, m = today.year, today.month
    for _ in range(n):
        start = date(y, m, 1)
        if m == 12:
            end = date(y, 12, 31)
        else:
            end = date(y, m + 1, 1) - timedelta(days=1)
        totals = _sum_by_day(by_day, start, end)
        months.append(
            {
                "year": y,
                "month": m,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "label": f"{y}年{m}月",
                **totals,
            }
        )
        if m == 1:
            y, m = y - 1, 12
        else:
            m -= 1
    months.reverse()
    return months


def find_day(schedule: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    return next((r for r in schedule if r["date"] == date_str), None)
