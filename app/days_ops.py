"""Day-level operations: extras, swapping / inserting days, changing a day's course."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Any

from app.api.schemas import MAX_COURSE_COUNT
from app.keywords import refine_keywords
from app.models import ensure_day
from app.plan import plan_from_row, plan_of, plan_slots, plan_turns
from app.schedule import (
    build_schedule,
    ensure_extra_duration,
    extra_video_id,
    fetch_and_fill_extra,
    find_day,
    hydrate_extra,
    parse_date,
)
from app.settle import SettledDayError, is_settled


class DuplicateExtra(ValueError):
    pass


def _refuse_the_days_own_main(store: dict[str, Any], date_str: str, vid: str | None,
                              row: dict[str, Any] | None = None) -> None:
    """加练不许是这一天自己的主课（任意一节）。

    没写定的日子上的加练，从这一天起就算「后面占住的」（P9 spec §2.2 第 4 条、§3.7），生成器
    排这一天时会让开它，于是这一天的主课被换成下一节：用户想「这节再练一遍」，结果主课
    悄悄变了。``row`` 不给就现算一遍日历。
    """
    if not vid:
        return
    if row is None:
        row = find_day(build_schedule(store), date_str)
    mains = {(m.get("video") or {}).get("id") for m in (row or {}).get("mains") or []}
    if vid in mains:
        raise DuplicateExtra("这节课就是这天的主课")


def replace_day_extras(store: dict[str, Any], extras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Replace extras with library/title hydration only — never hit YouTube.

    v9 之前的 `takesTurn` 一律摘掉：开着旧页面的客户端会把它原样发回来，留着它，下次
    读取就会触发 v9 迁移重跑（`app/migrations.has_legacy_day_fields`）。
    """
    out = []
    for ex in extras or []:
        filled = ensure_extra_duration(hydrate_extra(store, ex))
        filled.pop("takesTurn", None)
        out.append(filled)
    return out


def remove_day_extra(store: dict[str, Any], day: dict[str, Any], extra: dict[str, Any]) -> None:
    """Remove one matching entry using the value displayed by the schedule."""
    entries = day.get("extras") or []
    for index, entry in enumerate(entries):
        if ensure_extra_duration(hydrate_extra(store, entry)) == extra:
            del entries[index]
            return
    raise ValueError("没有找到这条加练，请刷新当日安排后重试")


def add_day_extra(store: dict[str, Any], date_str: str, extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fetch metadata, reject the same video twice on one day, then append."""
    day = ensure_day(store, date_str)
    filled = fetch_and_fill_extra(store, extra)
    title = (filled.get("title") or "").strip()
    if title and not _looks_like_url_title(title) and not filled.get("keywords"):
        filled["keywords"] = refine_keywords(title)
    # v9 之前的字段，写回去会让迁移重跑（`replace_day_extras` 同一个理由）。
    filled.pop("takesTurn", None)
    vid = extra_video_id(filled)
    if vid:
        for existing in day.get("extras") or []:
            if extra_video_id(existing) == vid:
                raise DuplicateExtra("该视频已加练")
        # 只管没固定的日子：已固定的日子主课照记录出，加练换不掉它；在过去的记录上补一条
        # 「这节又练了一遍」是 P5 §6 允许的。
        if not is_settled(store, date_str):
            _refuse_the_days_own_main(store, date_str, vid)
    day.setdefault("extras", []).append(filled)
    if vid and filled.get("title") and not _looks_like_url_title(filled.get("title")):
        lib = store.setdefault("library", {}).setdefault("videos", {})
        known = vid in lib
        prev = lib.get(vid, {})
        lib[vid] = {
            **prev,
            "id": vid,
            "title": filled.get("title") or prev.get("title"),
            # 片库里已有的视频：来源和链接是导入时定下的，加练不许改写（N4）。`sourceName`
            # 决定每一行的标签（`schedule.main_display_label`），盖成「加练」的话，这个视频
            # 排过的过去每一天都会从「A Day1」变成「加练 Day1」——P5「过去不许改写」。
            # `playlistId` 不在下面列出，`**prev` 原样带着。只有片库里原本没有这个视频，
            # 才用加练带来的值、用「加练」兜底。
            "url": prev.get("url") if known and prev.get("url") else (
                filled.get("url") or prev.get("url")),
            "durationSec": filled.get("durationSec")
            if filled.get("durationSec") is not None
            else prev.get("durationSec"),
            "keywords": filled.get("keywords") or prev.get("keywords") or [],
            "dayLabel": filled.get("dayLabel")
            if filled.get("dayLabel") is not None
            else prev.get("dayLabel"),
            "sourceName": (prev.get("sourceName") or "") if known else (
                filled.get("sourceName") or "加练"),
        }
    return filled


def _looks_like_url_title(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    t = value.strip().lower()
    from app.providers import looks_like_url

    return looks_like_url(value)


# 交换时跟着「课」一起走的：这一天练什么。练没练（`completed` / `completedAt`）也跟着走，
# 单独搬。`turns` 留在日期上（spec §2.3），加练和备注属于日期，都不动。
_MOVES_WITH_THE_COURSE = ("kind", "slots", "restReason")


def materialize(store: dict[str, Any], date_str: str,
                rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """这一天此刻的 `plan`（副本）。没有就按日历上那一行现写一份——**不落库**。"""
    plan = plan_of((store.get("days") or {}).get(date_str))
    if plan is not None:
        return deepcopy(plan)
    rows = rows if rows is not None else build_schedule(store)
    return plan_from_row(find_day(rows, date_str))


def _write(store: dict[str, Any], date_str: str, plan: dict[str, Any]) -> None:
    """手动行落库。`empty` 不是一种能「手动排」的内容：删掉 plan，回到自动。"""
    day = ensure_day(store, date_str)
    if plan.get("kind") == "empty" and not plan.get("settled"):
        day.pop("plan", None)
        return
    plan["manual"] = True
    day["plan"] = plan


def _back_to_auto(store: dict[str, Any], date_str: str) -> None:
    day = (store.get("days") or {}).get(date_str)
    if day is not None and not (plan_of(day) or {}).get("settled"):
        day.pop("plan", None)


def _dates_between(lo: str, hi: str) -> list[str]:
    d, end, out = parse_date(lo), parse_date(hi), []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def swap_days(store: dict[str, Any], date_a: str, date_b: str) -> dict[str, Any]:
    """两天的课互换（P9 spec §3.1）。

    **先冻结整段**：两天之间（含两端）的每一天，照此刻显示的内容写成手动行；然后只交换
    两端的课（`kind` / `slots` / `restReason`）和练没练（`completed` / `completedAt`）。
    **`turns` 留在日期上**。这样两天之外的每一天一格不变是构造出来的，不靠引擎的规则：
    之前的日子不看这一段（从片单排出来的课不算「后面占住的」，spec §2.2），之后的日子
    走到时练过几次、轮到第几位都和交换前一样（spec §2.3）。代价：这一段不再跟着片单
    自动重排，「恢复自动排课」可以逐天恢复（spec §6 第 3 条）。

    并了课的日子整天搬过去（P9-B，spec §3.1 末段）：两节课跟着 `slots` 走，`turns` 照旧
    留在日期上。加练和备注属于日期，不动。已固定的日子不许换（P5 §6）。
    """
    if date_a == date_b:
        raise ValueError("不能与自己交换")
    settled = [d for d in sorted((date_a, date_b)) if is_settled(store, d)]
    if settled:
        raise SettledDayError(f"{'、'.join(settled)} 已经过去了，不能再和别的日子交换")

    rows = build_schedule(store)
    # 两端都得在日历上（开练日之后、推算窗口之内）：「照此刻显示的内容」才有东西可换。
    # 窗口外的日子显示不出来，换过去只会把中间一整段冻结成手动行（P9 spec §3.1）。
    off = [d for d in sorted((date_a, date_b)) if find_day(rows, d) is None]
    if off:
        raise ValueError(f"{'、'.join(off)} 不在日历上，不能交换")
    span = _dates_between(*sorted((date_a, date_b)))
    _move_courses(store, rows, span, {date_a: date_b, date_b: date_a})
    return store


def insert_day(store: dict[str, Any], from_date: str, to_date: str) -> dict[str, Any]:
    """把 `from_date` 的课插到 `to_date`，中间那一段依次让一格（P9 spec §3.2）。

    * from 晚于 to（13 → 3）：13 号的课到 3 号，3–12 号的课依次到 4–13 号；
    * from 早于 to（3 → 13）：3 号的课到 13 号，4–13 号的课依次到 3–12 号。

    和交换是同一套搬法（`_move_courses`）：这一段每一天照此刻显示的内容冻结成手动行，
    然后只搬 `kind` / `slots` / `restReason` 和练没练，**`turns` 留在日期上**（spec §2.3）。
    休息日、手动行、并了课的日子都当普通的一行跟着移（裁定第 2、3 条）；加练和备注留在
    原来的日期。区间之外一格不变是构造出来的：段里 `turns` 的总和、课的多重集合都没变
    （spec §2.3），段里的自选视频仍然都在区间之前那些日子的后面。

    这一段里任何一天已经过去 → `SettledDayError`（409）；两端不在日历上 → `ValueError`
    （400），什么都不改。相邻两天插入和交换结果相同。
    """
    if from_date == to_date:
        raise ValueError("不能插到自己这一天")
    lo, hi = sorted((from_date, to_date))
    rows = build_schedule(store)
    off = [d for d in (lo, hi) if find_day(rows, d) is None]
    if off:
        raise ValueError(f"{'、'.join(off)} 不在日历上，不能插入")
    span = _dates_between(lo, hi)
    settled = [d for d in span if is_settled(store, d)]
    if settled:
        raise SettledDayError(f"{'、'.join(settled)} 已经过去了，不能再插入")
    # 目标日 ← 来源日。往前插：to 接 from，其余每天接前一天；往后插反过来。
    sources = [from_date] + span[:-1] if from_date > to_date else span[1:] + [from_date]
    _move_courses(store, rows, span, dict(zip(span, sources)))
    return store


def _move_courses(store: dict[str, Any], rows: list[dict[str, Any]], span: list[str],
                  source_of: dict[str, str]) -> None:
    """交换和插入共用的搬法：`span` 里每一天先照此刻显示的冻结成手动行，然后
    `source_of` 里的每一天接过来源日的课（`kind` / `slots` / `restReason`）和练没练
    （`completed` / `completedAt`），`turns` 留在原地。没出现在 `source_of` 里的日子只冻结。
    """
    plans = {d: materialize(store, d, rows) for d in span}
    days = store.get("days") or {}
    done = {d: {"completed": bool((days.get(d) or {}).get("completed")),
                "completedAt": (days.get(d) or {}).get("completedAt")} for d in span}
    for here in span:
        there = source_of.get(here, here)
        if there == here:
            _write(store, here, plans[here])
            continue
        moved = {k: plans[there][k] for k in _MOVES_WITH_THE_COURSE if k in plans[there]}
        _write(store, here, {**moved, "turns": plan_turns(plans[here])})
        ensure_day(store, here).update(done[there])


def override_day_course(store: dict[str, Any], date_str: str, video_id: str) -> None:
    """还没固定的日子改主课视频（P9 spec §3.3）。

    这一天的 `turns` 不变：意思是「这一天的位置换了一节课」，后面不顺延。原来那节课
    没练，生成器走到它所在片单的下一个训练日时排它（spec §6 第 4 条）。指定的视频是
    自选视频（`playlistId` 为空），它在这一天之前的日子里算「后面占住的」（spec §2.2）。
    并课在这里失效：这天只练指定的这一个视频。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，改它的课请改那一天的记录")
    plan = materialize(store, date_str)
    _write(store, date_str, {"kind": "custom", "turns": plan_turns(plan),
                             "slots": [{"playlistId": None, "videoId": video_id}]})


def clear_override(store: dict[str, Any], date_str: str) -> None:
    """单独清掉改主课视频：这天回到自动排课。"""
    if (plan_of((store.get("days") or {}).get(date_str)) or {}).get("kind") == "custom":
        _back_to_auto(store, date_str)


def restore_auto(store: dict[str, Any], date_str: str) -> None:
    """「恢复自动排课」（P9 spec §6 第 3 条，P9-C）：删掉这一天的 `plan`，回到自动行。

    手动行（交换 / 插入冻结的、改主课视频、并课、休息……）点了之后，这一天下次读取时由
    生成器按当前片单重新填。加练、备注、练没练属于日期，不动。本来就是自动行的日子什么
    都不做（开着旧页面的客户端可能晚一步发过来）。已经过去的日子 409（spec §2.5）。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，不能再恢复自动排课")
    _back_to_auto(store, date_str)


def set_rest(store: dict[str, Any], date_str: str, reason: str | None) -> None:
    """休息：这天不占位置，后面的自动行整体顺延一天（spec §3.4）。"""
    _write(store, date_str, {"kind": "rest", "slots": [], "turns": 0,
                             "restReason": reason or "休息"})
    ensure_day(store, date_str)["completed"] = False


def clear_rest(store: dict[str, Any], date_str: str) -> None:
    if (plan_of((store.get("days") or {}).get(date_str)) or {}).get("kind") == "rest":
        _back_to_auto(store, date_str)


def set_rest_reason(store: dict[str, Any], date_str: str, reason: str) -> None:
    plan = plan_of((store.get("days") or {}).get(date_str))
    if plan is not None and plan.get("kind") == "rest":
        plan["restReason"] = reason or "休息"


def set_course_count(store: dict[str, Any], date_str: str, n: int) -> None:
    """这一天练几节（spec §3.5 的「拆开」「并课」，以及 P8 已打卡的今天加减节数）。

    少了：末尾那几节拿掉，`turns` 跟着减，它们回到队列，后面的课顺延。
    多了：后面第一个有课的日子的第一节并过来，一次一节（`_pull_first_course`）。只有
    训练日会多——自选视频日、休息日、空日子上的节数和 P9 之前一样不起作用（那时
    `courseCount` 存着，可休息 / 改主课视频压着它）。一次 PATCH 同时发
    `{status: rest, courseCount: 1}` 照旧 200，什么都不多做。
    """
    rows = build_schedule(store)
    plan = materialize(store, date_str, rows)
    slots = plan_slots(plan)
    if plan.get("kind") not in ("workout", "custom") or n == len(slots):
        return
    if n < len(slots):
        dropped = len(slots) - n
        plan["slots"] = slots[:n]
        plan["turns"] = max(0, plan_turns(plan) - dropped)
        _write(store, date_str, plan)
        return
    if plan.get("kind") != "workout":
        return
    for _ in range(n - len(slots)):
        nxt = _next_training_day(rows, date_str)
        if nxt is None:
            raise SettledDayError("后面没有课可以挪过来了")
        _pull_first_course(store, rows, date_str, nxt["date"])
        rows = build_schedule(store)


def _pull_first_course(store: dict[str, Any], rows: list[dict[str, Any]],
                       date_str: str, nxt_date: str) -> None:
    """并入下一节：后面第一个有课的那天的**第一节**接到这一天末尾，带走它的一个位置。

    那天只有这一节 → 和「放在前一天训练」一样，整份 `slots` / `turns` 接过来，那天回到
    自动；那天并了几节 → 只拿第一节、一个位置，剩下的留在那天（P8：「并入下一节」一次
    就一节）。
    """
    here = materialize(store, date_str, rows)
    there = materialize(store, nxt_date, rows)
    first, left = plan_slots(there)[:1], plan_slots(there)[1:]
    took = min(1, plan_turns(there)) if left else plan_turns(there)
    here["slots"] = plan_slots(here) + first
    here["turns"] = plan_turns(here) + took
    _write(store, date_str, here)
    if left:
        there["slots"] = left
        there["turns"] = plan_turns(there) - took
        _write(store, nxt_date, there)
    else:
        _back_to_auto(store, nxt_date)


def train_with_previous_day(store: dict[str, Any], date_str: str) -> str:
    """把这一天的课挪到上一个训练日一起练（P9 spec §3.5）。

    目标日多出这几节、多占这几个位置；这一天回到自动，生成器把下一节填进来，
    后面的自动行整体提前一天，手动行留在原地（spec §6 第 2 条）。目标日是已打卡的
    今天时直接改它写定的那份 `plan`（`settled` 留着），上午改过的第一节原样在。

    返回目标日的日期，给界面拼提示用。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，不能再挪")
    rows = build_schedule(store)
    row = find_day(rows, date_str)
    if not row or not (row.get("mains") or []) or row.get("kind") not in ("workout", "custom"):
        raise ValueError("这天没有课可以挪")

    target = _previous_training_day(rows, date_str)
    if target is None:
        raise ValueError("前一天不是训练日，挪不过去")
    tdate = target["date"]
    if is_settled(store, tdate) and tdate != date.today().isoformat():
        raise SettledDayError(f"{tdate} 已经过去了，不能再往上加")

    here = materialize(store, date_str, rows)
    there = materialize(store, tdate, rows)
    if len(plan_slots(there)) + len(plan_slots(here)) > MAX_COURSE_COUNT:
        raise ValueError("前一天已经排满了")
    there["slots"] = plan_slots(there) + plan_slots(here)
    there["turns"] = plan_turns(there) + plan_turns(here)
    _write(store, tdate, there)
    _back_to_auto(store, date_str)
    return tdate


def _previous_training_day(rows: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    """往前找，只跨过休息日，第一个有课的日子（P8 spec §3.1）。

    占着轮转位的休息日（交换换出来的，`turns` > 0）也跨：目标日接过的是这一天的
    `slots` 和 `turns`，休息日那一位原地不动，挪过去的就是这节课（P9 spec §3.5）。
    前端 `mergeTargetOf` 是同一条判据（P9-C 起）。
    """
    i = next((n for n, r in enumerate(rows) if r["date"] == date_str), -1)
    for j in range(i - 1, -1, -1):
        r = rows[j]
        if r.get("kind") == "rest":
            continue
        if r.get("kind") in ("workout", "custom") and (r.get("mains") or []):
            return r
        return None
    return None


def _next_training_day(rows: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    """往后找，只跨过休息日，第一个有课的日子。"""
    i = next((n for n, r in enumerate(rows) if r["date"] == date_str), len(rows))
    for r in rows[i + 1:]:
        if r.get("kind") == "rest":
            continue
        if r.get("kind") in ("workout", "custom") and (r.get("mains") or []):
            return r
        return None
    return None
