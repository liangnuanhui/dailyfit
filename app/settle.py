"""P5-A：把过去固定下来（spec `docs/plans/2026-09-17-p5-settle-the-past.md`）。

日历每次请求都从 `startDate` 往后重新模拟，日记录里只存**输入**（休息、并课、
打卡……），不存那一天最后排到了哪节课。所以任何让模拟「从某个位置起走得不一样」
的改动，都会顺着重算改到过去。P4 补了五道闸，拦的全是「改计划」；「回头改某一个
过去的日子」没有闸（spec §1.3：只改 08-01 一天，其他 63 个过去日子里 41 个被改写）。

这里把「过去」从推导变成记录：

* ``settle_past``   —— 已经过去的日子，排到了什么就写进那天的 ``settled``（§3、§4）；
* ``restore_missed`` —— 错过的课一键补回（§6.1），替代「回头改成休息·顺延」那个绕路；
* ``SettledDayError`` —— 已固定的日子上做计划类操作 → 409（§6）。

## 为什么在 `load_store` 里固定，而不是 `save_store`

固定必须基于**改动之前**的状态。所有写路由都是「load → 改 → save」；save 时拿到
的是 handler 已经改过的 store，按它算出来的正是被改写之后的过去。在 load 那一刻补齐，
handler 拿到手的就已经是固定好的 store。

## 一天什么时候算固定（§3）

日期早于今天；或者就是今天并且已经打卡。今天取消打卡撤销今天的固定。未来的日子
即使提前打了卡也不固定——固定的日子必须从开练日起连续（引擎靠这一点）。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.schedule import (
    build_forward_schedule,
    is_completed,
    materialize_rounds,
    parse_date,
    settled_of,
    upcoming_slots,
)


class SettledDayError(Exception):
    """在一个已固定的日子上做计划类操作（休息 / 跳过 / 并课 / 交换）。→ 409。

    不是 ``ValueError``：请求本身合法，只是和数据的现状冲突。界面上这些按钮对已固定的
    日子根本不渲染（spec §6），走到这里的是绕过界面的调用。
    """


# 固定之后不许再改的日记录字段（spec §6 的 ❌ 那几行）。
PLAN_KEYS = ("status", "restReason", "shiftSchedule", "courseCount",
             "mainOverrideVideoId", "consumeTrack")

# 一条只为了固定才新建的日记录，除了这两个键什么都没有（spec §4.1）。
_STUB_KEYS = {"date", "settled"}


def is_settled(store: dict[str, Any], date_str: str) -> bool:
    return settled_of((store.get("days") or {}).get(date_str)) is not None


def _today(today: date | None) -> date:
    return today or date.today()


def _row_slots(row: dict[str, Any] | None) -> list[tuple[str, str]]:
    """这一行消耗掉的格子 ``(trackId, videoId)``，按取出顺序。"""
    if not row:
        return []
    if row.get("kind") == "workout":
        return [(m.get("trackId"), m.get("scheduledVideoId"))
                for m in row.get("mains") or [] if m.get("trackId")]
    if row.get("kind") == "rest":
        return [(s.get("trackId"), s.get("videoId"))
                for s in row.get("consumedSlots") or [] if s.get("trackId")]
    return []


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

    span = (last - start).days + 1
    rows = build_forward_schedule(store, until=last, horizon_days=max(400, span))
    tracks = store.get("tracks") or {}
    counters: dict[str, int] = {}
    by_date: dict[str, dict[str, Any]] = {}
    for row in rows:
        slots = []
        for tid, vid in _row_slots(row):
            idx = counters.get(tid, 0)
            counters[tid] = idx + 1
            slots.append({"trackId": tid,
                          "trackName": (tracks.get(tid) or {}).get("name", tid),
                          "videoId": vid, "index": idx})
        by_date[row["date"]] = {"kind": row.get("kind"), "slots": slots}

    for ds in pending:
        entry = by_date.get(ds) or {"kind": "empty", "slots": []}
        rec = days.setdefault(ds, {"date": ds})
        rec["settled"] = {"kind": entry["kind"], "slots": entry["slots"], "restored": False}
    return pending


def unsettle_all(store: dict[str, Any]) -> None:
    """挪开练日时用：只有在**没有任何一格课被固定**时才允许（见 `app/api/plan.py`）。"""
    days = store.get("days") or {}
    for ds in list(days):
        rec = days[ds]
        if rec.pop("settled", None) is not None and set(rec) <= {"date"}:
            del days[ds]


# 一个已固定的空日子上，只要有这几样之一，它就会出现在日历上。
_CONTENT_KEYS = ("completed", "note", "extras", "mainOverrideVideoId")


def settled_days_in_use(store: dict[str, Any]) -> list[str]:
    """已固定、并且日历上看得见点什么的日子：排出过课、休息、自定义主课，或者空日子上
    打了卡 / 写了备注 / 加了练。挪开练日会把它们打乱（`app/api/plan.py`）。

    只剩空壳的已固定日子（新账号什么都还没排出来）不算：挪开练日时清掉就是了。

    P5-A 的判据是「排出过课」（`slots` 非空）。v6 之后这不够：补录的那些日子是
    自定义主课，一格课都不占，一个过去只有它们的账号挪开练日，它们就被挪到开练日
    之前、从日历上消失。
    """
    out = []
    for ds, rec in (store.get("days") or {}).items():
        settled = settled_of(rec)
        if settled is None:
            continue
        if settled.get("kind") != "empty" or any(rec.get(k) for k in _CONTENT_KEYS):
            out.append(ds)
    return sorted(out)


def settled_counts(store: dict[str, Any]) -> dict[str, int]:
    """每条轨道在已固定区里消耗了几格 —— 也就是「还没发出去」从第几格开始。"""
    out: dict[str, int] = {}
    for ds in sorted((store.get("days") or {})):
        for slot in (settled_of(store["days"][ds]) or {}).get("slots") or []:
            out[slot["trackId"]] = out.get(slot["trackId"], 0) + 1
    return out


# ---------------------------------------------------------------------------
# §6.1 补回错过的课
# ---------------------------------------------------------------------------


def missed_days(store: dict[str, Any]) -> list[str]:
    """错过 = 已固定的训练日、没打卡、还没补回过。"""
    out = []
    for ds in sorted(store.get("days") or {}):
        rec = store["days"][ds]
        s = settled_of(rec)
        if s and s.get("kind") == "workout" and not is_completed(rec) and not s.get("restored"):
            out.append(ds)
    return out


def restore_missed(store: dict[str, Any], dates: list[str]) -> dict[str, Any]:
    """把勾选的错过日子的课，按日期顺序，插回各自轨道**还没发出去那段的最前面**。

    「还没发出去」= 第一个没固定的日子起（§3：今天没打卡，今天也算）。所以插入点是
    流水线上的第 ``k`` 格，``k`` = 这条轨道已固定了几格。插在 ``k`` 而不是留空位：
    已消耗部分始终是 ``0..k-1`` 连续的，引擎的游标 = 已固定格数照旧成立（§5.2）。

    插入点可能落在已封存的遍里（P4-C §7.2：封存保护的是已经发出去的那截），允许。

    **去重只看同一遍**（与 spec §6.1 字面不同，见交付报告）：勾选的课如果已经在
    **它原来那一遍**还没发出去的格子里，就不再插第二份；本批里重复的也只插一份。
    spec 写的是「对应片单还没发出去的那段」，而那段是跨遍的——真实库的 FORGE 第 2 遍
    就是第 1 遍的重练，按字面去重，15 节错过的 FORGE 课里有 11 节点了「补回」却什么都
    不会发生。

    过去的日子一格不动：只在它们的 ``settled`` 上标 ``restored = True``。
    """
    days = store.get("days") or {}
    tracks = store.get("tracks") or {}
    order = (store.get("settings") or {}).get("trackOrder") or []
    missed = set(missed_days(store))
    chosen = sorted(set(dates))
    if not chosen:
        raise ValueError("没有勾选要补回的日子")
    bad = [ds for ds in chosen if ds not in missed]
    if bad:
        raise SettledDayError(f"这些日子不是错过的课（或已经补回过）：{'、'.join(bad)}")
    for ds in chosen:
        for slot in settled_of(days[ds])["slots"]:
            tid = slot["trackId"]
            if tid not in tracks or tid not in order:
                raise SettledDayError(
                    f"{ds} 的课来自「{slot.get('trackName') or tid}」，它已经不在排课里了，"
                    "补回去也排不出来")

    counts = settled_counts(store)
    plan: dict[str, list[dict[str, Any]]] = {}
    for ds in chosen:
        for slot in settled_of(days[ds])["slots"]:
            plan.setdefault(slot["trackId"], []).append(slot)

    inserted = 0
    skipped: list[dict[str, Any]] = []
    for tid, slots in plan.items():
        track = tracks[tid]
        materialize_rounds(track)
        k = counts.get(tid, 0)
        stream = upcoming_slots(track, 0)          # 整条流水线上每一格 (那一遍, 下标)
        ahead = stream[k:]
        fresh: list[str] = []
        for slot in slots:
            vid = slot["videoId"]
            idx = slot["index"]
            origin = stream[idx][0] if 0 <= idx < len(stream) else None
            same_round_ahead = {rnd["queue"][i] for rnd, i in ahead if rnd is origin}
            if vid in fresh or vid in same_round_ahead:
                skipped.append({"trackId": tid, "videoId": vid})
                continue
            fresh.append(vid)
        if not fresh:
            continue
        if ahead:
            rnd, pos = ahead[0]
        else:
            rounds = track.get("rounds") or []
            if not rounds:
                raise SettledDayError(f"轨道 {tid} 没有可以放课的课表")
            rnd, pos = rounds[-1], len(rounds[-1].setdefault("queue", []))
        rnd["queue"][pos:pos] = fresh
        inserted += len(fresh)

    for ds in chosen:
        settled_of(days[ds])["restored"] = True
    return {"restored": chosen, "inserted": inserted, "skipped": skipped}
