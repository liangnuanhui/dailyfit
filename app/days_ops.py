"""Day-level operations: extras, swapping two days, changing a day's course."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.api.schemas import MAX_COURSE_COUNT
from app.models import ensure_day
from app.keywords import refine_keywords
from app.settle import SettledDayError, is_settled
from app.schedule import (
    build_schedule,
    extra_video_id,
    fetch_and_fill_extra,
    find_day,
    hydrate_extra,
    ensure_extra_duration,
    parse_date,
)


class DuplicateExtra(ValueError):
    pass


class PinnedDayConflict(ValueError):
    """请求本身合法，只是和数据现状冲突 → 409（和 `SettledDayError` 一个道理，
    但这里冲突的不是「已经过去」，是「前一天被钉死了」，P8-B spec §4.3）。

    不是普通的 400：界面本来就不会渲染出这个按钮，走到这里的是绕过界面的调用，
    `tests/test_merged_courses.test_a_queue_day_whose_previous_day_is_pinned_refuses`
    钉住这一点。
    """


def replace_day_extras(store: dict[str, Any], extras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Replace extras with library/title hydration only — never hit YouTube."""
    return [ensure_extra_duration(hydrate_extra(store, ex)) for ex in extras or []]


def add_day_extra(store: dict[str, Any], date_str: str, extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fetch metadata, reject the same video twice on one day, then append."""
    day = ensure_day(store, date_str)
    filled = fetch_and_fill_extra(store, extra)
    title = (filled.get("title") or "").strip()
    if title and not _looks_like_url_title(title) and not filled.get("keywords"):
        filled["keywords"] = refine_keywords(title)
    vid = extra_video_id(filled)
    if vid:
        for existing in day.get("extras") or []:
            if extra_video_id(existing) == vid:
                raise DuplicateExtra("该视频已加练")
    day.setdefault("extras", []).append(filled)
    if vid and filled.get("title") and not _looks_like_url_title(filled.get("title")):
        lib = store.setdefault("library", {}).setdefault("videos", {})
        prev = lib.get(vid, {})
        lib[vid] = {
            **prev,
            "id": vid,
            "title": filled.get("title") or prev.get("title"),
            "url": filled.get("url") or prev.get("url"),
            "durationSec": filled.get("durationSec")
            if filled.get("durationSec") is not None
            else prev.get("durationSec"),
            "keywords": filled.get("keywords") or prev.get("keywords") or [],
            "dayLabel": filled.get("dayLabel")
            if filled.get("dayLabel") is not None
            else prev.get("dayLabel"),
            "sourceName": filled.get("sourceName") or prev.get("sourceName") or "加练",
        }
    return filled


def _looks_like_url_title(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    t = value.strip().lower()
    from app.providers import looks_like_url

    return looks_like_url(value)


# 交换时跟着「课」一起走的日记录字段：它们说的是「这一天练什么、练没练」。
# 加练和备注属于日期，不动。
_SWAP_KEYS = ("status", "restReason", "mainOverrideVideoId", "takesTurn",
              "courseCount", "completed", "completedAt")


def _content(row: dict[str, Any] | None, rec: dict[str, Any]) -> dict[str, Any]:
    """这一天此刻显示的是什么，写成一份可以原样搬到另一天的日记录字段。

    * 休息：休息本身（和它的理由）；
    * 有主课（排出来的、改过主课视频的）：**把那节课写成改主课视频**；
    * 什么都没有（日历在这之前就收工了）：一个普通的日子。
    """
    moved = {"completed": bool(rec.get("completed")), "completedAt": rec.get("completedAt")}
    if row and row.get("kind") == "rest":
        return {**moved, "status": "rest", "restReason": rec.get("restReason") or "休息"}
    video = (row or {}).get("main") or {}
    if video.get("id"):
        return {**moved, "status": "completed" if moved["completed"] else "planned",
                "mainOverrideVideoId": video["id"]}
    return {**moved, "status": "completed" if moved["completed"] else "planned"}


def _put(store: dict[str, Any], date_str: str, content: dict[str, Any],
         takes_turn: bool) -> None:
    day = ensure_day(store, date_str)
    for key in _SWAP_KEYS:
        day.pop(key, None)
    day.setdefault("restReason", "")
    day.setdefault("mainOverrideVideoId", None)
    day.update(content)
    if takes_turn and (content.get("status") == "rest" or content.get("mainOverrideVideoId")):
        day["takesTurn"] = True


def swap_days(store: dict[str, Any], date_a: str, date_b: str) -> dict[str, Any]:
    """两天的课互换（P6 spec §4.5：「等于给两天各『改主课视频』一次」）。

    每一天此刻显示的东西（一节课，或者休息）原样写到另一天去：课写成那一天的改主课视频，
    所以它在别的日子上不会再被排到；休息就是休息。

    **和「改主课视频」按钮有一处不同：每一天在轮转里占不占位置，交换前后不变**
    （``takesTurn``）。spec 那句「等于给两天各改主课视频一次」照字面做，两天都不占位置：
    实测 ``[A, B]`` 里交换 A 隔一天的两节课，中间那天的 B 会变成 A，之后每一天都错开两位。
    位置留在日子上，两天之间、之后的每一天都一节不变（``tests/test_follow_playlists.py``）。
    一个排了课的日子换来休息，就是一个「占着轮转位置的休息」——课没有丢（下一节只看练过的
    记录），丢的只是这一天的轮次，和交换之前一样。

    并了课的日子不许换（「两节换一节」没有唯一的意思，先拆开）；已固定的日子不许换（P5 §6）。

    **交换借用「改主课视频」来表示，是债不是设计**：它让两天从「算出来的」变成
    「钉死的」，任何「整体前移 / 后移」的功能都得为它多写一份实现。
    见 `docs/plans/2026-09-25-debt-dates-and-videos.md`。
    """
    if date_a == date_b:
        raise ValueError("不能与自己交换")
    settled = [d for d in sorted((date_a, date_b)) if is_settled(store, d)]
    if settled:
        raise SettledDayError(f"{'、'.join(settled)} 已经过去了，不能再和别的日子交换")

    schedule = build_schedule(store)
    rows = {d: find_day(schedule, d) for d in (date_a, date_b)}
    for d, row in rows.items():
        if len((row or {}).get("mains") or []) > 1:
            raise ValueError(f"{d} 并了课，先拆开再交换")
    days = store.get("days") or {}
    content_a = _content(rows[date_a], days.get(date_a) or {})
    content_b = _content(rows[date_b], days.get(date_b) or {})
    _put(store, date_a, content_b, bool((rows[date_a] or {}).get("turns")))
    _put(store, date_b, content_a, bool((rows[date_b] or {}).get("turns")))
    return store


def override_day_course(store: dict[str, Any], date_str: str, video_id: str) -> None:
    """还没固定的日子改主课视频：这天练 ``video_id``，**不占轮转**（P6 spec §4.5）。

    原来排在这天的那节课没练，下一天推算时还是它（「原来这节课挪到明天」）。这个视频如果
    属于跟练中的片单，在这一天过去之前，其他日子不会再排它（引擎在进入推算时就把它记成
    练过一次）。这天过去了还没打卡，固定记录里它没练过，它会重新被排到。

    并课在这里失效：这天只练指定的这一个视频，``courseCount`` 一起清掉，免得它藏在记录里、
    哪天改回普通日子时又冒出来。交换留下的 ``takesTurn`` 也清掉：改主课视频就是不占位置。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，改它的课请改那一天的记录")
    day = ensure_day(store, date_str)
    day["mainOverrideVideoId"] = video_id
    day.pop("takesTurn", None)
    day.pop("courseCount", None)


def train_with_previous_day(store: dict[str, Any], date_str: str) -> str:
    """把这一天的课挪到上一个训练日一起练，后面的课提前一天。

    P8-B spec §3。两条路：这天是队列排出来的 → 目标日 `courseCount + 1`；
    这天钉死了一个视频（改主课视频、或者交换留下的）→ 视频变成目标日的加练，
    钉死块整体前移一天。

    目标日是已打卡、已固定的今天、这天是队列课时，这里摘掉今天的 `settled` 再改
    `courseCount`——**调用方必须接着重固定今天、贴回原有几节**（`api/days.patch_day`
    尾部，和 `PATCH 今天 {"courseCount": n+1}` 同一套 recount，P8 spec §4.2–§4.4）。

    返回目标日的日期，给界面拼提示用。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，不能再挪")
    rows = build_schedule(store)
    row = find_day(rows, date_str)
    if not row or not (row.get("mains") or []):
        raise ValueError("这天没有课可以挪")
    if row.get("kind") not in ("workout", "custom"):
        raise ValueError("这天没有课可以挪")

    target = _previous_training_day(rows, date_str)
    if target is None:
        raise ValueError("前一天不是训练日，挪不过去")
    tdate = target["date"]
    if is_settled(store, tdate) and tdate != date.today().isoformat():
        raise SettledDayError(f"{tdate} 已经过去了，不能再往上加")

    if row["kind"] == "workout":
        if target["kind"] != "workout":
            # spec §4.3：队列课塞不进钉死的日子。界面不渲染按钮，这里是第二道。
            raise PinnedDayConflict("前一天是交换过的日子，先把它挪开")
        n = len(target.get("mains") or [])
        if n >= MAX_COURSE_COUNT:
            raise ValueError("前一天已经排满了")
        tday = ensure_day(store, tdate)
        # 前一天是已打卡的今天（P8 spec §1.2、§2 第 4 条）：引擎读的是它的 `settled`，
        # 只写 `courseCount` 什么都不会变。和 `PATCH 今天 {"courseCount": n+1}` 走同一条
        # recount：这里摘掉固定记录，由 `api/days.patch_day` 尾部重推、贴回原有几节。
        tday.pop("settled", None)
        tday["courseCount"] = n + 1
        return tdate

    vid = (store.get("days") or {}).get(date_str, {}).get("mainOverrideVideoId")
    if not vid:
        raise ValueError("这天没有课可以挪")
    _add_library_extra(store, tdate, vid)
    _shift_pinned_block(store, date_str)
    return tdate


def _previous_training_day(rows: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    """往前找，只跨过休息日，第一个有课的日子（P8 spec §3.1，P8-B §4.2 放宽了 kind）。"""
    i = next((n for n, r in enumerate(rows) if r["date"] == date_str), -1)
    for j in range(i - 1, -1, -1):
        r = rows[j]
        if r.get("kind") == "rest":
            continue
        if r.get("kind") in ("workout", "custom") and (r.get("mains") or []):
            return r
        return None
    return None


def _add_library_extra(store: dict[str, Any], date_str: str, vid: str) -> None:
    """把片库里的一个视频记成这一天的加练。**只查片库，不联网。**"""
    day = ensure_day(store, date_str)
    for existing in day.get("extras") or []:
        if extra_video_id(existing) == vid:
            raise DuplicateExtra("那一天已经加练过这个视频了")
    day.setdefault("extras", []).append(
        ensure_extra_duration(hydrate_extra(store, {"videoId": vid, "id": vid})))


def _shift_pinned_block(store: dict[str, Any], date_str: str) -> None:
    """从这天起，连续钉死的日子每一天接过后一天钉着的视频；块尾回到自动排课。

    `takesTurn` 跟着视频走，所以块内每天占的轮转位不变；块尾从「钉死占 N 位」变成
    「自动排课占 1 位」。交换留下的块（`takesTurn` 为真）前后账平，块之后一天不动；
    改主课视频留下的块（占 0 位）块尾多吃一位，后面的课正好提前一天。
    """
    days = store.setdefault("days", {})
    block: list[str] = []
    d = parse_date(date_str)
    while True:
        ds = d.isoformat()
        rec = days.get(ds) or {}
        if is_settled(store, ds) or not rec.get("mainOverrideVideoId"):
            break
        block.append(ds)
        d += timedelta(days=1)
    if not block:
        return
    for here, nxt in zip(block, block[1:]):
        days[here]["mainOverrideVideoId"] = days[nxt]["mainOverrideVideoId"]
        if days[nxt].get("takesTurn"):
            days[here]["takesTurn"] = True
        else:
            days[here].pop("takesTurn", None)
    tail = days[block[-1]]
    tail["mainOverrideVideoId"] = None
    tail.pop("takesTurn", None)
    tail.pop("courseCount", None)
