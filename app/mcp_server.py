"""Pure-Python MCP Streamable HTTP (JSON-RPC 2.0) server for DailyFit.

Exposes DailyFit workout schedules, progress analytics, library management,
starter playlists, and body metrics as standard MCP tools with OAuth 2.1 scope
enforcement (`dailyfit:read` / `dailyfit:write`).
"""

from __future__ import annotations

import contextlib
import copy
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app import db, models
from app.coach import generate_weekly_review
from app.days_ops import (
    DuplicateExtra,
    clear_rest,
    insert_day,
    restore_auto,
    set_course_count,
    set_rest,
    set_rest_reason,
    swap_days,
)
from app.demo import import_starter_into_store, load_starter_playlists
from app.exercises import recommend_for_muscles
from app.mcp_oauth import SCOPE_WRITE
from app.metrics import list_body_metrics, upsert_body_metric
from app.models import ensure_day, load_store, save_store, store_lock
from app.muscles import attach_schedule_muscles, review_muscles
from app.plan import plan_of
from app.schedule import build_schedule, playlist_courses, review_stats, row_mains, set_following
from app.settle import PLAN_KEYS, SettledDayError, settle_past, settled_days_in_use, unsettle_all

MAX_DISPLAY_NAME = 40


def parse_iso_date(value: str) -> str:
    text = (value or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(f"日期格式不对：{value}（应为 YYYY-MM-DD）") from exc


def _refuse_planning_a_settled_day(date_str: str, settled: dict[str, Any], data: dict[str, Any]) -> None:
    touched = [k for k in PLAN_KEYS if k in data]
    if settled.get("kind") == "workout" and date_str == date.today().isoformat():
        touched = [k for k in touched if k != "courseCount"]
    if touched:
        raise SettledDayError(f"{date_str} 已经过去了，不能再改成休息或并课")


def start_date_lock(store: dict[str, Any]) -> str | None:
    if settled_days_in_use(store):
        return "已经过去的日子不会再变了，挪开练日会把它们打乱，所以现在改不了。"
    return None

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

SERVER_INFO = {
    "name": "DailyFit",
    "version": "1.0.0",
}

SERVER_INSTRUCTIONS = (
    "You are connected to the user's DailyFit home-workout planner via MCP. "
    "Use read tools (get_today_workout, get_schedule, get_workout_summary, list_playlists, "
    "list_starter_playlists, get_body_metrics, preview_rest_day) freely to answer questions. "
    "Before calling write tools (complete_workout, update_day_plan, swap_days, insert_day, "
    "update_playlist, update_schedule_settings, import_starter_playlist, log_body_metric), "
    "briefly confirm the planned change with the user unless they explicitly asked you to apply it. "
    "Historical settled dates are protected from schedule mutations; if a tool reports a settled-day "
    "conflict, explain it to the user instead of retrying. Dates always use YYYY-MM-DD format."
)

# ---------------------------------------------------------------------------
# Tool Catalog
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_today_workout",
        "description": "获取今日训练安排、目标肌群、热身与拉伸建议，以及是否已打卡。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "get_schedule",
        "description": "获取指定日期范围的排课表与打卡记录（默认从今天起未来 14 天，最多 60 天）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "startDate": {"type": "string", "description": "起始日期 YYYY-MM-DD（默认今天）"},
                "days": {"type": "integer", "minimum": 1, "maximum": 60, "description": "返回天数（默认 14）"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "get_workout_summary",
        "description": "获取近期训练统计、肌群训练分布以及每周训练复盘点评。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "list_playlists",
        "description": "列出片库中的所有片单、跟练开关状态、排课模式（rotate/sequential）及轮转顺序。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "list_starter_playlists",
        "description": "浏览 DailyFit 内置的精选居家入门片单目录，可用于一键导入。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "get_body_metrics",
        "description": "获取近期体重、体脂率记录及变化趋势摘要。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 7, "maximum": 365, "description": "查询最近天数（默认 30）"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "preview_rest_day",
        "description": "试算把某天设为休息日对未来 7 天排课的影响（只读模拟，不会修改数据）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "要试算休息的日期 YYYY-MM-DD"},
            },
            "required": ["date"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "_write": False,
    },
    {
        "name": "complete_workout",
        "description": "为指定日期完成训练打卡（默认为今天）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "打卡日期 YYYY-MM-DD（默认今天）"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "_write": True,
    },
    {
        "name": "update_day_plan",
        "description": "修改某天的排课、休息状态、并课节数、备注、疲劳度（RPE 1-5）或打卡状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "日期 YYYY-MM-DD"},
                "status": {"type": "string", "enum": ["rest", "planned"], "description": "设为休息或恢复训练"},
                "restReason": {"type": "string", "description": "休息原因说明"},
                "courseCount": {"type": "integer", "minimum": 1, "maximum": 10, "description": "当天练几节（并课/拆课）"},
                "note": {"type": "string", "description": "训练备注"},
                "rpe": {"type": ["integer", "null"], "minimum": 1, "maximum": 5, "description": "主观疲劳度 1-5，传 null 清除"},
                "completed": {"type": "boolean", "description": "设置打卡状态（true 打卡，false 取消打卡）"},
                "restoreAuto": {"type": "boolean", "description": "是否恢复该日自动排课"},
            },
            "required": ["date"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "_write": True,
    },
    {
        "name": "swap_days",
        "description": "交换两天的训练安排。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dateA": {"type": "string", "description": "第一个日期 YYYY-MM-DD"},
                "dateB": {"type": "string", "description": "第二个日期 YYYY-MM-DD"},
            },
            "required": ["dateA", "dateB"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "_write": True,
    },
    {
        "name": "insert_day",
        "description": "将某天的课程插入到目标日期，中间日期依次顺延一格。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fromDate": {"type": "string", "description": "原日期 YYYY-MM-DD"},
                "toDate": {"type": "string", "description": "目标日期 YYYY-MM-DD"},
            },
            "required": ["fromDate", "toDate"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "_write": True,
    },
    {
        "name": "update_playlist",
        "description": "修改片单的跟练开关、短名称、取消勾选的课程列表或自定义顺序。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "playlistId": {"type": "string", "description": "片单 ID（如 yt:...）"},
                "following": {"type": "boolean", "description": "是否开启跟练"},
                "displayName": {"type": "string", "description": "片单短名称（最多 40 字，空串恢复默认）"},
                "excluded": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "取消勾选的视频 ID 列表",
                },
                "order": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "手动课程视频 ID 顺序（空数组恢复默认排序）",
                },
            },
            "required": ["playlistId"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "_write": True,
    },
    {
        "name": "update_schedule_settings",
        "description": "调整排课模式（rotate 轮流练 / sequential 练完一套再下一套）、片单轮转顺序或开练日。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scheduleMode": {"type": "string", "enum": ["rotate", "sequential"], "description": "排课模式"},
                "playlistOrder": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "跟练片单的轮转顺序（允许重复以实现 2:1 比例）",
                },
                "startDate": {"type": "string", "description": "开练日 YYYY-MM-DD（仅当历史尚无固定训练记录时可改）"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "_write": True,
    },
    {
        "name": "import_starter_playlist",
        "description": "将精选入门片单一键导入到用户片库并自动开启跟练。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "starterId": {"type": "string", "description": "精选片单 ID（可先通过 list_starter_playlists 获取）"},
            },
            "required": ["starterId"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "_write": True,
    },
    {
        "name": "log_body_metric",
        "description": "记录或更新指定日期的体重（kg）、体脂率（%）与备注。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "日期 YYYY-MM-DD（默认今天）"},
                "weightKg": {"type": "number", "description": "体重（kg）"},
                "bodyFat": {"type": "number", "description": "体脂率（%）"},
                "note": {"type": "string", "description": "备注"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "_write": True,
    },
]

_TOOL_BY_NAME = {t["name"]: t for t in TOOLS}


def _public_tool_schema(tool: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in tool.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# Tool Execution Implementations
# ---------------------------------------------------------------------------


def _compact_schedule_row(row: dict[str, Any]) -> dict[str, Any]:
    courses = []
    for entry in row_mains(row):
        video = entry.get("video")
        if not video:
            continue
        courses.append({
            "videoId": video.get("id"),
            "title": video.get("title"),
            "url": video.get("url"),
            "playlistId": entry.get("playlistId", row.get("playlistId")),
            "playlistTitle": entry.get("playlistName", row.get("playlistName")),
            "durationSec": video.get("durationSec"),
        })
    return {
        "date": row.get("date"),
        "kind": row.get("kind"),
        "displayLabel": row.get("displayLabel"),
        "completed": bool(row.get("completed")),
        "settled": bool(row.get("settled")),
        "restReason": row.get("restReason"),
        "note": row.get("note"),
        "rpe": row.get("rpe"),
        "muscles": row.get("muscles") or [],
        "courses": courses,
    }


def _execute_tool(name: str, args: dict[str, Any], auth_ctx: dict[str, Any]) -> dict[str, Any]:
    user_id = str(auth_ctx["userId"])
    today = date.today()
    today_iso = today.isoformat()

    if name == "get_today_workout":
        with store_lock():
            store = load_store(user_id=user_id)
        sched = build_schedule(store)
        attach_schedule_muscles(sched, (store.get("library") or {}).get("videos"))
        today_row = next((r for r in sched if r.get("date") == today_iso), None)
        muscles = (today_row or {}).get("muscles") or []
        recs = recommend_for_muscles(muscles)
        return {
            "today": today_iso,
            "todayRow": _compact_schedule_row(today_row) if today_row else None,
            "muscles": muscles,
            "warmup": recs["warmup"],
            "cooldown": recs["cooldown"],
        }

    if name == "get_schedule":
        start_raw = args.get("startDate") or today_iso
        start_iso = parse_iso_date(str(start_raw))
        count = int(args.get("days") or 14)
        count = max(1, min(60, count))
        end_iso = (date.fromisoformat(start_iso) + timedelta(days=count - 1)).isoformat()
        with store_lock():
            store = load_store(user_id=user_id)
        sched = build_schedule(store)
        attach_schedule_muscles(sched, (store.get("library") or {}).get("videos"))
        rows = [_compact_schedule_row(r) for r in sched if start_iso <= (r.get("date") or "") <= end_iso]
        return {
            "today": today_iso,
            "startDate": start_iso,
            "endDate": end_iso,
            "days": rows,
        }

    if name == "get_workout_summary":
        with store_lock():
            store = load_store(user_id=user_id)
        sched = build_schedule(store)
        attach_schedule_muscles(sched, (store.get("library") or {}).get("videos"))
        with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
            bm = list_body_metrics(conn, user_id, days=30)
        return {
            "today": today_iso,
            "reviewStats": review_stats(store, sched, today=today),
            "reviewMuscles": review_muscles(store, sched, today=today),
            "weeklyCoach": generate_weekly_review(
                store,
                sched,
                today=today,
                body_metrics_summary=bm.get("summary"),
                allow_llm=False,
            ),
        }

    if name == "list_playlists":
        with store_lock():
            store = load_store(user_id=user_id)
        settings = store.get("settings") or {}
        playlists = (store.get("library") or {}).get("playlists") or {}
        items = []
        for pid, pl in playlists.items():
            courses = playlist_courses(pl)
            excluded = pl.get("excluded") or []
            items.append({
                "id": pid,
                "title": pl.get("title") or pid,
                "displayName": pl.get("displayName") or "",
                "following": bool(pl.get("following")),
                "courseCount": len(courses),
                "activeCourseCount": max(0, len(courses) - len(excluded)),
                "excluded": excluded,
            })
        return {
            "scheduleMode": settings.get("scheduleMode") or "rotate",
            "startDate": settings.get("startDate"),
            "playlistOrder": settings.get("playlistOrder") or [],
            "playlists": items,
        }

    if name == "list_starter_playlists":
        return {"starters": load_starter_playlists()}

    if name == "get_body_metrics":
        days = int(args.get("days") or 30)
        days = max(7, min(365, days))
        with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
            return list_body_metrics(conn, user_id, days=days)

    if name == "preview_rest_day":
        target = parse_iso_date(str(args["date"]))
        with store_lock():
            store = load_store(user_id=user_id)
        sim = copy.deepcopy(store)
        days_map = sim.setdefault("days", {})
        rec = dict(days_map.get(target) or {})
        rec["plan"] = {"kind": "rest", "manual": True, "settled": False, "restReason": "休息"}
        rec["completed"] = False
        days_map[target] = rec
        sched = build_schedule(sim)
        upcoming = [r for r in sched if (r.get("date") or "") >= target][:7]
        return {
            "dryRun": True,
            "date": target,
            "affectedDays": [
                {
                    "date": r.get("date"),
                    "kind": r.get("kind"),
                    "displayLabel": r.get("displayLabel"),
                }
                for r in upcoming
            ],
        }

    if name == "complete_workout":
        target = parse_iso_date(str(args.get("date") or today_iso))
        with store_lock():
            store = load_store(user_id=user_id)
            day = ensure_day(store, target)
            day["completed"] = True
            day["completedAt"] = datetime.now().isoformat(timespec="seconds")
            settle_past(store)
            save_store(store, user_id)
            sched = build_schedule(store)
        row = next((r for r in sched if r.get("date") == target), None)
        return {
            "ok": True,
            "date": target,
            "completed": True,
            "day": _compact_schedule_row(row) if row else None,
        }

    if name == "update_day_plan":
        target = parse_iso_date(str(args["date"]))
        data = {k: v for k, v in args.items() if k != "date"}
        with store_lock():
            store = load_store(user_id=user_id)
            settled = plan_of((store.get("days") or {}).get(target))
            if settled is not None and not settled.get("settled"):
                settled = None
            if settled is not None:
                _refuse_planning_a_settled_day(target, settled, data)
            day = ensure_day(store, target)
            if data.get("restoreAuto"):
                restore_auto(store, target)
            if "status" in data:
                if data["status"] == "rest":
                    set_rest(store, target, data.get("restReason"))
                elif data["status"] == "planned":
                    clear_rest(store, target)
            if "restReason" in data and data.get("status") != "rest":
                set_rest_reason(store, target, data["restReason"] or "")
            if "courseCount" in data:
                count = int(data["courseCount"])
                if count < 1 or count > 10:
                    raise ValueError("courseCount 必须在 1 到 10 之间")
                set_course_count(store, target, count)
            if "note" in data:
                day["note"] = str(data["note"] or "")
            if "completed" in data:
                day["completed"] = bool(data["completed"])
                day["completedAt"] = (
                    datetime.now().isoformat(timespec="seconds") if day["completed"] else None
                )
            if "rpe" in data:
                if data["rpe"] is None:
                    day.pop("rpe", None)
                else:
                    rpe = int(data["rpe"])
                    if rpe < 1 or rpe > 5:
                        raise ValueError("rpe 必须在 1 到 5 之间")
                    day["rpe"] = rpe
            if target == today_iso:
                settle_past(store)
            save_store(store, user_id)
            sched = build_schedule(store)
        row = next((r for r in sched if r.get("date") == target), None)
        return {"ok": True, "date": target, "day": _compact_schedule_row(row) if row else None}

    if name == "swap_days":
        a = parse_iso_date(str(args["dateA"]))
        b = parse_iso_date(str(args["dateB"]))
        with store_lock():
            store = load_store(user_id=user_id)
            swap_days(store, a, b)
            save_store(store, user_id)
            sched = build_schedule(store)
        rows = [_compact_schedule_row(r) for r in sched if r.get("date") in (a, b)]
        return {"ok": True, "swapped": [a, b], "days": rows}

    if name == "insert_day":
        src = parse_iso_date(str(args["fromDate"]))
        dst = parse_iso_date(str(args["toDate"]))
        with store_lock():
            store = load_store(user_id=user_id)
            insert_day(store, src, dst)
            save_store(store, user_id)
            sched = build_schedule(store)
        lo, hi = (src, dst) if src <= dst else (dst, src)
        rows = [_compact_schedule_row(r) for r in sched if lo <= (r.get("date") or "") <= hi]
        return {"ok": True, "fromDate": src, "toDate": dst, "affectedDays": rows}

    if name == "update_playlist":
        pid = str(args["playlistId"])
        with store_lock():
            store = load_store(user_id=user_id)
            playlists = (store.get("library") or {}).get("playlists") or {}
            pl = playlists.get(pid)
            if pl is None:
                raise ValueError(f"未找到片单：{pid}")
            if "excluded" in args:
                courses = playlist_courses(pl)
                excluded = list(dict.fromkeys(args["excluded"] or []))
                unknown = [v for v in excluded if v not in courses]
                if unknown:
                    raise ValueError(f"这些课不在这个片单里：{'、'.join(unknown[:5])}")
                if courses and len(excluded) >= len(courses):
                    raise ValueError("至少要留一节课")
                pl["excluded"] = excluded
            if "displayName" in args:
                dn = str(args["displayName"] or "").strip()
                if len(dn) > MAX_DISPLAY_NAME:
                    raise ValueError(f"名字最多 {MAX_DISPLAY_NAME} 个字")
                pl["displayName"] = dn
            if "order" in args:
                courses = playlist_courses(pl)
                order = list(args["order"] or [])
                unknown = [v for v in order if v not in courses]
                if unknown:
                    raise ValueError(f"这些课不在这个片单里：{'、'.join(unknown[:5])}")
                if order:
                    pl["order"] = order
                else:
                    pl.pop("order", None)
            if "following" in args:
                set_following(store, pid, bool(args["following"]))
            save_store(store, user_id)
            settings = store.get("settings") or {}
            return {
                "ok": True,
                "playlist": {
                    "id": pid,
                    "title": pl.get("title") or pid,
                    "displayName": pl.get("displayName") or "",
                    "following": bool(pl.get("following")),
                },
                "playlistOrder": settings.get("playlistOrder") or [],
            }

    if name == "update_schedule_settings":
        with store_lock():
            store = load_store(user_id=user_id)
            settings = store.setdefault("settings", {})
            if "startDate" in args and args["startDate"]:
                sd = parse_iso_date(str(args["startDate"]))
                reason = start_date_lock(store)
                if reason:
                    raise SettledDayError(reason)
                unsettle_all(store)
                settings["startDate"] = sd
            if "playlistOrder" in args:
                order = list(args["playlistOrder"] or [])
                playlists = (store.get("library") or {}).get("playlists") or {}
                for pid in order:
                    if pid not in playlists:
                        raise ValueError(f"片库里没有这个片单: {pid}")
                    if not playlists[pid].get("following"):
                        raise ValueError(f"片单 {pid} 尚未开启跟练")
                missing = [
                    pid for pid, pl in playlists.items()
                    if pl.get("following") and pid not in order
                ]
                if missing:
                    raise ValueError(f"已开启跟练的片单 {missing[0]} 必须保留在排列中")
                settings["playlistOrder"] = order
            if "scheduleMode" in args and args["scheduleMode"]:
                mode = str(args["scheduleMode"])
                if mode not in ("rotate", "sequential"):
                    raise ValueError("scheduleMode 仅支持 rotate 或 sequential")
                settings["scheduleMode"] = mode
            save_store(store, user_id)
            return {
                "ok": True,
                "settings": {
                    "startDate": settings.get("startDate"),
                    "scheduleMode": settings.get("scheduleMode"),
                    "playlistOrder": settings.get("playlistOrder") or [],
                },
            }

    if name == "import_starter_playlist":
        starter_id = str(args["starterId"])
        with store_lock():
            store = load_store(user_id=user_id)
            try:
                summary = import_starter_into_store(store, starter_id, follow=True)
            except KeyError:
                raise ValueError(f"未找到精选入门片单：{starter_id}") from None
            save_store(store, user_id)
        return {"ok": True, "imported": summary}

    if name == "log_body_metric":
        target = parse_iso_date(str(args.get("date") or today_iso))
        weight = args.get("weightKg")
        body_fat = args.get("bodyFat")
        note = args.get("note")
        if weight is None and body_fat is None:
            raise ValueError("weightKg 和 bodyFat 不能同时为空")
        with store_lock():
            with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
                upsert_body_metric(
                    conn,
                    user_id,
                    target,
                    weight_kg=float(weight) if weight is not None else None,
                    body_fat=float(body_fat) if body_fat is not None else None,
                    note=str(note) if note is not None else None,
                )
                return {"ok": True, "date": target, **list_body_metrics(conn, user_id, days=30)}

    raise ValueError(f"未知工具：{name}")


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 Dispatcher
# ---------------------------------------------------------------------------


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def handle_jsonrpc_message(message: Any, auth_ctx: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 message. Returns None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid JSON-RPC 2.0 request")

    method = message.get("method")
    req_id = message.get("id")
    params = message.get("params") or {}
    is_notification = "id" not in message

    if not isinstance(method, str) or not method:
        return None if is_notification else _jsonrpc_error(req_id, -32600, "Missing method")

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return None if is_notification else _jsonrpc_result(req_id, {})

    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": version,
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": SERVER_INFO,
                "instructions": SERVER_INSTRUCTIONS,
            },
        )

    if method == "tools/list":
        can_write = bool(auth_ctx.get("canWrite"))
        tools_out = [
            _public_tool_schema(t)
            for t in TOOLS
            if can_write or not t.get("_write")
        ]
        return _jsonrpc_result(req_id, {"tools": tools_out})

    if method == "tools/call":
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "params must be an object")
        tool_name = params.get("name")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_name, str) or tool_name not in _TOOL_BY_NAME:
            return _jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")
        if not isinstance(tool_args, dict):
            return _jsonrpc_error(req_id, -32602, "arguments must be an object")

        tool_def = _TOOL_BY_NAME[tool_name]
        if tool_def.get("_write") and SCOPE_WRITE not in (auth_ctx.get("scopes") or []):
            return _jsonrpc_result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"error": "当前授权为只读权限，无法修改训练数据。请在重新授权时勾选读写权限。"},
                                ensure_ascii=False,
                            ),
                        }
                    ],
                    "isError": True,
                },
            )

        try:
            data = _execute_tool(tool_name, tool_args, auth_ctx)
            return _jsonrpc_result(
                req_id,
                {
                    "content": [
                        {"type": "text", "text": json.dumps(data, ensure_ascii=False)},
                    ],
                    "structuredContent": data,
                    "isError": False,
                },
            )
        except (ValueError, KeyError, SettledDayError, DuplicateExtra) as exc:
            return _jsonrpc_result(
                req_id,
                {
                    "content": [
                        {"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)},
                    ],
                    "isError": True,
                },
            )

    if is_notification:
        return None
    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")
