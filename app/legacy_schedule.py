"""冻结的旧排课引擎和旧的「固定过去」（P9 之前的 `app/schedule.py` / `app/settle.py`，原样）。

**只给三处用**：v9 迁移（`app/migrations.migrate_days_to_plan`）先按旧规则固定过去、再算出
旧字段下日历显示的是什么；`app/legacy_tracks.py` 借用旧的 `course_count` / `is_rest` /
`settled_of`；`scripts/verify_v9.py` 在线上库副本上比对迁移前后。**业务代码不许 import 它**
——它读的 `status` / `courseCount` / `mainOverrideVideoId` / `takesTurn` / `settled` 在 v9
之后已经不存在了（`tests/test_migration_v9.py` 钉着）。

冻结的是 main 298376d 的代码，含热修两轮：未固定日子上的加练先占位、加练上的 `takesTurn`
占轮转位、`settle_past` 用和显示同一个推算窗口。和 `app/legacy_tracks.py` 同一个道理：
迁移要验「日历不动」，就得留一份旧的读法。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.schedule import (
    SettledHistoryError,
    count_practised_row,
    day_record,
    extra_video_id,
    extras_view,
    fmt_date_cn,
    is_completed,
    main_display_label,
    main_entry,
    next_course,
    parse_date,
    playlist_order,
    playlist_sequence,
    round_of,
    schedule_mode,
    video_view,
)


def course_count(rec: dict[str, Any]) -> int:
    """How many courses this date takes. 1 unless 并课 raised it."""
    try:
        return max(1, int(rec.get("courseCount") or 1))
    except (TypeError, ValueError):
        return 1


def is_rest(rec: dict[str, Any]) -> bool:
    return rec.get("status") == "rest"


def settled_of(rec: dict[str, Any] | None) -> dict[str, Any] | None:
    """这一天固定下来的那份记录；没固定就是 None。

    P6 之后新固定的记录是 ``{"kind", "slots": [{playlistId, videoId}], "turns"}``。
    P6 之前固定的记录 ``slots`` 里是 ``{trackId, trackName, videoId, index}``、没有
    ``turns``：原样保留，``trackName`` 只用来显示那天的名字（P6 spec §4.4）。
    """
    settled = (rec or {}).get("settled")
    return settled if isinstance(settled, dict) else None


def settled_turns(settled: dict[str, Any]) -> int:
    """这一天占了轮转里的几个位置。旧记录没有 ``turns``：每一格占一个（和旧引擎一样）。"""
    turns = settled.get("turns")
    if isinstance(turns, int) and turns >= 0:
        return turns
    return len(settled.get("slots") or [])


def extra_turns(rec: dict[str, Any] | None) -> int:
    """这一天的加练里，有几条带走了别的日子的轮转位（``takesTurn``）。

    只有「放在前一天训练」会写上它：队列课挪到钉死的前一天当加练时，那节课原来那天的
    轮转位跟着走，后面的课才会整体提前一天（``days_ops.train_with_previous_day``）。
    """
    return sum(1 for e in (rec or {}).get("extras") or []
               if isinstance(e, dict) and e.get("takesTurn"))


# 没给 `until` 时，从第一个没固定的日子起往后排多少天。
FUTURE_DAYS = 120


def build_forward_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = FUTURE_DAYS,
    until: date | None = None,
) -> list[dict[str, Any]]:
    """整张日历：从开练日起逐日往后走。

    ## 过去：读固定记录，不重算（P5）

    带 ``settled`` 的日子**照记录出行**：课、片单名、``kind`` 取自记录，打卡 / 备注 /
    加练取日记录上的字段。它在轮转里占几个位置（``turns``）也照记录走。已固定的日子
    必须从开练日起连续，否则 ``SettledHistoryError``。

    ## 未来：从第一个没固定的日子开始推（P6 spec §4）

    进入推算那一刻，「每个视频练过几次」= 已固定的那些日子里打了卡的主课和加练
    （和进度卡同一套，``practiced_counts``）。然后逐日：

    * **休息**：这天不排课，什么都不动——这节课没练，下一天还是它；
    * **改主课视频**（``mainOverrideVideoId``）：这天练指定的视频，**不占轮转**。这个视频
      在进入推算时就先记一次「练过」，所以在这一天之前、之后，其他日子都不会再排它；
      这天过去了还没打卡，它的固定记录里没有「练过」，第二天重新推算时它会再被排到。
      没固定的日子上的**加练**一样先记一次「练过」（``start_simulating``）；
    * 交换出来的日子（休息或改主课视频）可能带着 ``takesTurn``：它**占着**交换之前那天
      的轮转位置，别的日子轮到谁不变（``days_ops.swap_days``）；
    * 加练也可能带着 ``takesTurn``（「放在前一天训练」把队列课挪到钉死的前一天）：
      每一条占一个位置，记进这一行的 ``turns``——不管这一天是哪种日子；
    * **普通日子**（``courseCount`` 节，默认 1）：每一节先按轮转决定片单，再取
      ``next_course``，然后把它在模拟里记一次「练过」。

    ### 轮到哪个片单

    轮转序号 ``turn`` = 这之前占过的位置数（已固定的日子按记录，推算的日子每排一节 +1，
    每条占位的加练再 +1）。

    * ``"rotate"``：``order[turn % len(order)]``；
    * ``"sequential"``（一个练完再练下一个）：当前这一遍最小的那个片单；一样小的，先练
      这一遍已经开了头的；再一样，按排列里的先后。

    没有跟练中的片单时，排到第一个普通日子就收工（日记录上有改主课 / 加练 / 备注的照样出行）。
    """
    settings = store.get("settings", {})
    start = parse_date(settings.get("startDate") or date.today().isoformat())
    order = playlist_order(store)
    mode = schedule_mode(store)
    playlists = (store.get("library") or {}).get("playlists") or {}
    sequences = {pid: playlist_sequence(store, pid) for pid in dict.fromkeys(order)}

    counts: dict[str, int] = {}
    turn = 0
    out: list[dict[str, Any]] = []
    d = start
    end_limit = until
    simulating = False

    def title_of(pid: str | None) -> str | None:
        if not pid:
            return None
        return (playlists.get(pid) or {}).get("title") or pid

    def candidates() -> str | None:
        if not order:
            return None
        if mode == "sequential":
            first_at = {pid: i for i, pid in reversed(list(enumerate(order)))}

            def key(pid: str) -> tuple[int, int, int]:
                current, done = round_of(sequences[pid], counts)
                return (current, 0 if done else 1, first_at[pid])

            return min(dict.fromkeys(order), key=key)
        return order[turn % len(order)]

    def take() -> tuple[str, str] | None:
        nonlocal turn
        pid = candidates()
        if pid is None:
            return None
        vid = next_course(sequences[pid], counts)
        counts[vid] = counts.get(vid, 0) + 1
        turn += 1
        return pid, vid

    def base(date_str: str, d: date, _rec: dict[str, Any]) -> dict[str, Any]:
        return {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
        }

    def tail(rec: dict[str, Any], extras: list[dict[str, Any]], completed: bool) -> dict[str, Any]:
        return {
            "extras": extras,
            "completed": completed,
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
        }

    def custom_row(date_str: str, d: date, rec: dict[str, Any], turns: int) -> dict[str, Any]:
        vid = rec.get("mainOverrideVideoId")
        main = video_view(store, vid)
        row = {
            **base(date_str, d, rec),
            "kind": "custom",
            "status": "completed" if is_completed(rec) else (rec.get("status") or "planned"),
            "restReason": "",
            "playlistId": None,
            "playlistName": None,
            "overridden": True,
            "main": main,
            "mains": [main_entry(store, vid)] if main else [],
            "extrasOnly": False,
            "turns": turns,
            **tail(rec, extras_view(store, rec.get("extras") or []), is_completed(rec)),
        }
        row["displayLabel"] = main_display_label(row, store)
        return row

    # 训练日 / 休息日的行形状各只有一份：推算出来的和照固定记录出的必须逐键相同。
    def workout_row(date_str: str, d: date, rec: dict[str, Any],
                    mains: list[dict[str, Any]], turns: int) -> dict[str, Any]:
        first = mains[0]
        row = {
            **base(date_str, d, rec),
            "kind": "workout",
            "status": "completed" if is_completed(rec) else (rec.get("status") or "planned"),
            "restReason": "",
            "playlistId": first["playlistId"],
            "playlistName": first["playlistName"],
            "overridden": False,
            "main": first["video"],
            "mains": mains,
            "extrasOnly": False,
            "turns": turns,
            **tail(rec, extras_view(store, rec.get("extras") or []), is_completed(rec)),
        }
        row["displayLabel"] = first["label"]
        return row

    def rest_row(date_str: str, d: date, rec: dict[str, Any], turns: int) -> dict[str, Any]:
        # 加了就算：休息日有加练，不用点「标记完成」也算练过（P4 起的口径）。
        extras = extras_view(store, rec.get("extras") or [])
        return {
            **base(date_str, d, rec),
            "kind": "rest",
            "status": "rest",
            "restReason": rec.get("restReason") or "休息",
            "playlistId": None,
            "playlistName": None,
            "main": None,
            "mains": [],
            "extrasOnly": bool(extras),
            "turns": turns,
            **tail(rec, extras, is_completed(rec) or bool(extras)),
        }

    def has_content(rec: dict[str, Any]) -> bool:
        return bool(rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"))

    def start_simulating(d0: date) -> None:
        """第一个没固定的日子：定下推算到哪天，把钉在未来日子上的视频先记成「练过」。

        钉在日子上的有两种：改主课视频（休息日上的不算，那天不练主课），和加练。
        加练也要占住：「放在前一天训练」把钉死的视频挪成前一天的加练（P8-B §3.2），
        只占主课的话，它在自然该出现的位置会被再排一次——同一节课一前一后练两遍。
        直接给未来某天加一条跟练片单里的视频也是同一个道理（按钮说明「练过的课之后
        不再重复排」）。

        不会重复计数：已固定日子的加练由 ``count_practised_row`` 按打卡算，这里跳过它们；
        推算分支本身不计加练。
        """
        nonlocal end_limit
        if end_limit is None:
            end_limit = d0 + timedelta(days=horizon_days)
        for ds, rec in (store.get("days") or {}).items():
            if not (d0.isoformat() <= ds <= end_limit.isoformat()):
                continue
            if settled_of(rec) is not None:
                continue
            pinned = [] if is_rest(rec) else [rec.get("mainOverrideVideoId")]
            pinned += [extra_video_id(e) for e in rec.get("extras") or []]
            for vid in pinned:
                if vid:
                    counts[vid] = counts.get(vid, 0) + 1

    while end_limit is None or d <= end_limit:
        if until is not None and d > until:
            break
        rec = day_record(store, d)
        date_str = d.isoformat()
        settled = settled_of(rec)

        if settled is not None:
            if simulating:
                raise SettledHistoryError(
                    f"{date_str} 已固定，但它前面有没固定的日子——已固定的日子必须"
                    "从开练日起连续")
            kind = settled.get("kind")
            slots = [s for s in (settled.get("slots") or []) if isinstance(s, dict)]
            turns = settled_turns(settled)
            if kind == "workout":
                if not slots:
                    raise SettledHistoryError(f"{date_str} 固定成训练日，却一节课都没记")
                mains = []
                for slot in slots:
                    pid = slot.get("playlistId")
                    name = title_of(pid) if pid else (slot.get("trackName") or None)
                    mains.append(main_entry(store, slot.get("videoId"),
                                            playlist_id=pid, playlist_name=name))
                row = workout_row(date_str, d, rec, mains, turns)
            elif kind == "rest":
                row = rest_row(date_str, d, rec, turns)
            elif kind == "custom":
                row = custom_row(date_str, d, rec, turns)
            elif kind == "empty":
                # 这一天当初什么都没排出来。后来有了课，**也不许**补进这些已经过去的
                # 空日子里；现在也没课的话，和当初一样在这里收工。
                if not order:
                    break
                if has_content(rec):
                    row = custom_row(date_str, d, rec, turns)
                else:
                    turn += turns
                    d += timedelta(days=1)
                    continue
            else:
                raise SettledHistoryError(f"{date_str} 固定记录的 kind 认不出来: {kind!r}")
            turn += turns
            row["settled"] = True
            count_practised_row(counts, row)
            out.append(row)
            d += timedelta(days=1)
            continue

        if not simulating:
            simulating = True
            start_simulating(d)
            if d > end_limit:
                break

        # 占位的加练属于这一天，排在这天自己的课之前（它是从后一天挪过来的那一节，
        # 后一天轮到谁要从它之后数）。这一天固定时，``settled.turns`` 跟着这一行记下来。
        moved_in = extra_turns(rec)
        turn += moved_in
        if is_rest(rec):
            turns = 1 if rec.get("takesTurn") else 0
            turn += turns
            out.append(rest_row(date_str, d, rec, turns + moved_in))
        elif rec.get("mainOverrideVideoId"):
            turns = 1 if rec.get("takesTurn") else 0
            turn += turns
            out.append(custom_row(date_str, d, rec, turns + moved_in))
        elif not order:
            if not has_content(rec):
                break
            out.append(custom_row(date_str, d, rec, moved_in))
        else:
            mains = []
            while len(mains) < course_count(rec):
                picked = take()
                if picked is None:
                    break
                pid, vid = picked
                mains.append(main_entry(store, vid, playlist_id=pid,
                                        playlist_name=title_of(pid)))
            out.append(workout_row(date_str, d, rec, mains, len(mains) + moved_in))
        d += timedelta(days=1)

    return out


# ---------------------------------------------------------------------------
# 旧的「固定过去」（P9 之前的 `app/settle.py`，原样）：v9 迁移先用它把过去固定好
# ---------------------------------------------------------------------------


def _today(today: date | None) -> date:
    return today or date.today()


def settled_record(row: dict[str, Any] | None) -> dict[str, Any]:
    """一行日历 → 这一天的固定记录（P6 的形状）。

    ``slots``：训练日排到的每一节 ``{playlistId, videoId}``；其他日子是空的。
    ``turns``：这一天在轮转里占了几个位置——训练日每节一个，交换出来的自选视频日子
    （``takesTurn``）一个，休息和普通的改主课视频零个；另外每条占位的加练（「放在前一天
    训练」挪进钉死日子的那节课）再一个。引擎靠它在已固定区之后接着轮转。
    日历上没有这一行（排课在这之前收工了）就是 ``empty``。
    """
    if not row:
        return {"kind": "empty", "slots": [], "turns": 0}
    slots = []
    if row.get("kind") == "workout":
        slots = [{"playlistId": m.get("playlistId"), "videoId": (m.get("video") or {}).get("id")}
                 for m in row.get("mains") or []]
    return {"kind": row.get("kind"), "slots": slots, "turns": int(row.get("turns") or 0)}


def unsettle_today_and_after(store: dict[str, Any], *, today: date | None = None) -> list[str]:
    """撤销不该固定的：今天没打卡的，以及今天以后的（时钟回拨才会出现）。"""
    t = _today(today).isoformat()
    days = store.get("days") or {}
    dropped = []
    for ds in sorted(days):
        rec = days[ds]
        if ds < t or settled_of(rec) is None:
            continue
        if ds == t and is_completed(rec):
            continue
        rec.pop("settled", None)
        dropped.append(ds)
        if set(rec) <= {"date"}:
            del days[ds]
    return dropped


def settle_past(store: dict[str, Any], *, today: date | None = None) -> list[str]:
    """把开练日到「最后一个该固定的日子」之间还没固定的日子固定下来。纯函数式：
    同一个 store、同一个今天，补出来的记录完全相同；已经固定的一格不碰。

    返回这次新固定的日期。
    """
    today = _today(today)
    unsettle_today_and_after(store, today=today)
    days = store.setdefault("days", {})
    try:
        start = parse_date((store.get("settings") or {}).get("startDate") or "")
    except ValueError:
        return []
    last = today if is_completed(days.get(today.isoformat()) or {}) else today - timedelta(days=1)
    if last < start:
        return []

    pending = []
    d = start
    while d <= last:
        if settled_of(days.get(d.isoformat())) is None:
            pending.append(d.isoformat())
        d += timedelta(days=1)
    if not pending:
        return []

    # 用和显示时同一个窗口推算，只取到 `last` 为止的那几行：`until=last` 会把
    # `start_simulating` 的占位窗口一起截在 `last`，`last` 之后日子上的改主课视频 / 加练
    # 没被提前占住，固定下来的课就和打卡那一刻看到的不一样。窗口至少盖住 `last`
    # （很久没打开过时，没固定的日子可能比显示的窗口还长）。
    first = parse_date(pending[0])
    rows = build_forward_schedule(
        store, horizon_days=max(FUTURE_DAYS, (last - first).days))
    by_date = {row["date"]: row for row in rows if row["date"] <= last.isoformat()}
    for ds in pending:
        rec = days.setdefault(ds, {"date": ds})
        rec["settled"] = settled_record(by_date.get(ds))
    return pending

