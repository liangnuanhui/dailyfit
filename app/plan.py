"""一天练什么：日记录上的 `plan`（P9 spec §2.1）。

过去和未来是同一种形状::

    {"kind": "workout" | "custom" | "rest" | "empty",
     "slots": [{"playlistId": str | None, "videoId": str}],
     "turns": int,             # 这一天占轮转里几个位置——属于日期，不属于课（spec §2.3）
     "manual": True,           # 用户手动动过；只有生成器读它（spec §2.4）
     "settled": True,          # 这一天已经过去、写定了（spec §2.5）
     "restReason": str}        # 只有休息日有

没有 `plan` 的日子 = 未来、没被手动动过：生成器每次读取时现填，不落库（spec §2.2）。
"""

from __future__ import annotations

from typing import Any

# v9 之前描述「这天练什么」的那几个日记录字段。v9 之后**一个都不许再出现**：
# 迁移的形状判据就是它们在不在（`app/migrations.has_legacy_day_fields`）。读它们的只许是迁移和
# 冻结的旧引擎（`tests/test_no_legacy_reads.py` 守着）；PATCH 请求体里的同名键是另一回事。
LEGACY_DAY_KEYS = ("status", "restReason", "courseCount", "mainOverrideVideoId",
                   "takesTurn", "settled")


def plan_of(rec: dict[str, Any] | None) -> dict[str, Any] | None:
    plan = (rec or {}).get("plan")
    return plan if isinstance(plan, dict) else None


def is_recorded(rec: dict[str, Any] | None) -> bool:
    """已经过去、写定了的一天。"""
    plan = plan_of(rec)
    return bool(plan and plan.get("settled"))


def is_manual(rec: dict[str, Any] | None) -> bool:
    """还没过去、用户手动排过的一天。过去的手动行算 `is_recorded`，不算这个。"""
    plan = plan_of(rec)
    return bool(plan and plan.get("manual") and not plan.get("settled"))


def plan_slots(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in (plan.get("slots") or []) if isinstance(s, dict)]


def plan_turns(plan: dict[str, Any]) -> int:
    turns = plan.get("turns")
    if isinstance(turns, int) and not isinstance(turns, bool) and turns >= 0:
        return turns
    return len(plan_slots(plan))


def plan_from_row(row: dict[str, Any] | None) -> dict[str, Any]:
    """日历上的一行 → 这一天的 `plan`。日历上没有这一行（排课在这之前收工了）是 `empty`。"""
    if not row:
        return {"kind": "empty", "slots": [], "turns": 0}
    kind = row.get("kind")
    slots = []
    if kind in ("workout", "custom"):
        slots = [{"playlistId": m.get("playlistId"), "videoId": (m.get("video") or {}).get("id")}
                 for m in row.get("mains") or []]
    plan = {"kind": kind, "slots": slots, "turns": int(row.get("turns") or 0)}
    if kind == "rest":
        plan["restReason"] = row.get("restReason") or "休息"
    return plan
