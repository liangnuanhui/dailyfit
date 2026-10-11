"""P5-A：把过去固定下来（spec `docs/plans/2026-09-17-p5-settle-the-past.md`）。

日历每次请求都从 `startDate` 往后推，日记录里只存**输入**（休息、并课、打卡……），
不存那一天最后排到了哪节课。所以任何让推算「从某个位置起走得不一样」的改动，都会
顺着重算改到过去。这里把「过去」从推导变成记录。P9 起写下来的是 `plan.settled`，和
未来的日子同一种形状；「已固定」只剩一个标记（P9 spec §2.5）：

* ``settle_past``   —— 已经过去的日子，排到了什么就写进那天的 ``plan``（§3、§4）；
* ``SettledDayError`` —— 已固定的日子上做计划类操作 → 409（§6）。

P5-A 这里还有「补回错过的课」（§6.1）。P6 删了轨道：下一节只看练过的记录，没打卡的课
第二天自己会再排回来，「错过」和「补回」都没有对象了（P6 spec §4.2），一起删了。

## 为什么在 `load_store` 里固定，而不是 `save_store`

固定必须基于**改动之前**的状态。所有写路由都是「load → 改 → save」；save 时拿到
的是 handler 已经改过的 store，按它算出来的正是被改写之后的过去。在 load 那一刻补齐，
handler 拿到手的就已经是固定好的 store。

## 一天什么时候算固定（§3）

日期早于今天；或者就是今天并且已经打卡。今天取消打卡撤销今天的固定。未来的日子
即使提前打了卡也不固定——固定的日子必须从开练日起连续（引擎靠这一点）。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Any

from app.plan import is_manual, is_recorded, plan_from_row, plan_slots
from app.schedule import FUTURE_DAYS, build_forward_schedule, is_completed, parse_date


class SettledDayError(Exception):
    """在一个已固定的日子上做计划类操作（休息 / 并课 / 交换）。→ 409。

    不是 ``ValueError``：请求本身合法，只是和数据的现状冲突。界面上这些按钮对已固定的
    日子根本不渲染（spec §6），走到这里的是绕过界面的调用。
    """


# 固定之后不许再改的计划类 PATCH 字段（spec §6 的 ❌ 那几行）。这是**请求体字段名**，沿用
# v9 之前的旧名，不是日记录上的字段：handler 把它们翻译成 `plan`（`app/api/days.py`）。
PLAN_KEYS = ("status", "restReason", "courseCount", "mainOverrideVideoId")

def is_settled(store: dict[str, Any], date_str: str) -> bool:
    return is_recorded((store.get("days") or {}).get(date_str))


def _today(today: date | None) -> date:
    return today or date.today()


def unsettle_today_and_after(store: dict[str, Any], *, today: date | None = None) -> list[str]:
    """撤销不该固定的：今天没打卡的，以及今天以后的（时钟回拨才会出现）。

    手动行只摘掉 `settled`，回到手动行；生成器填的行整份删掉，回到自动。
    """
    t = _today(today).isoformat()
    days = store.get("days") or {}
    dropped = []
    for ds in sorted(days):
        rec = days[ds]
        if ds < t or not is_recorded(rec):
            continue
        if ds == t and is_completed(rec):
            continue
        plan = rec["plan"]
        plan.pop("settled", None)
        if not plan.get("manual"):
            rec.pop("plan", None)
        dropped.append(ds)
        if set(rec) <= {"date"}:
            del days[ds]
    return dropped


def settle_past(store: dict[str, Any], *, today: date | None = None) -> list[str]:
    """把开练日到「最后一个该固定的日子」之间还没固定的日子写定。纯函数式：
    同一个 store、同一个今天，写出来的记录完全相同；已经写定的一格不碰。

    手动行原样写定（加上 `settled`、保留 `manual`），自动行写下生成器此刻给它的内容。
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
        if not is_recorded(days.get(d.isoformat())):
            pending.append(d.isoformat())
        d += timedelta(days=1)
    if not pending:
        return []

    # 用和显示时同一个窗口推算，只取到 `last` 为止的那几行：`until=last` 会把推算窗口
    # 一起截在 `last`，`last` 之后日子上的自选视频 / 加练就不算「后面占住的」（P9 spec
    # §2.2 第 4、6 条），固定下来的课就和打卡那一刻看到的不一样。窗口至少盖住 `last`
    # （很久没打开过时，没固定的日子可能比显示的窗口还长）。
    first = parse_date(pending[0])
    rows = build_forward_schedule(
        store, horizon_days=max(FUTURE_DAYS, (last - first).days))
    by_date = {row["date"]: row for row in rows if row["date"] <= last.isoformat()}
    for ds in pending:
        rec = days.setdefault(ds, {"date": ds})
        row = by_date.get(ds)
        if is_manual(rec) and row is not None and rec["plan"].get("kind") != "empty":
            # 手动行照它存着的 `plan` 出行：原样写定，不从那一行反推（反推只拿得回行上
            # 显示出来的，比如没有视频的那一格就丢了）。
            plan = deepcopy(rec["plan"])
        else:
            plan = plan_from_row(row)
            if is_manual(rec):
                plan["manual"] = True
        plan["settled"] = True
        rec["plan"] = plan
    return pending


def unsettle_all(store: dict[str, Any]) -> None:
    """挪开练日时用：只有在**没有任何一格课被固定**时才允许（见 `app/api/plan.py`）。"""
    days = store.get("days") or {}
    for ds in list(days):
        rec = days[ds]
        if not is_recorded(rec):
            continue
        plan = rec["plan"]
        plan.pop("settled", None)
        if not plan.get("manual"):
            rec.pop("plan", None)
        if set(rec) <= {"date"}:
            del days[ds]


# 一个已固定的空日子上，只要有这几样之一，它就会出现在日历上。
_CONTENT_KEYS = ("completed", "note", "extras")


def settled_days_in_use(store: dict[str, Any]) -> list[str]:
    """已固定、并且日历上看得见点什么的日子：排出过课、休息、自定义主课，或者空日子上
    打了卡 / 写了备注 / 加了练。挪开练日会把它们打乱（`app/api/plan.py`）。

    只剩空壳的已固定日子（新账号什么都还没排出来）不算：挪开练日时清掉就是了。

    P5-A 的判据是「排出过课」（`slots` 非空）。v6 之后这不够：补录的那些日子是
    自定义主课（`plan.slots` 里一格 `playlistId` 为空的），一格课都不占，一个过去只有
    它们的账号挪开练日，它们就被挪到开练日之前、从日历上消失。
    """
    out = []
    for ds, rec in (store.get("days") or {}).items():
        if not is_recorded(rec):
            continue
        plan = rec["plan"]
        if (plan.get("kind") != "empty" or plan_slots(plan)
                or any(rec.get(k) for k in _CONTENT_KEYS)):
            out.append(ds)
    return sorted(out)
