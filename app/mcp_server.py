"""Pure-Python MCP Streamable HTTP (JSON-RPC 2.0) server for DailyFit.

Exposes DailyFit workout schedules, progress analytics, library management,
starter playlists, and body metrics as standard MCP tools with OAuth 2.1 scope
enforcement (`dailyfit:read` / `dailyfit:write`).
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app import agent_service
from app.api import days, library, metrics, plan, starters
from app.api.schemas import (
    BiliImportIn,
    CompleteIn,
    DayPatch,
    EnrichIn,
    InsertIn,
    ParseIn,
    PlaylistPatch,
    SettingsPatch,
    SwapIn,
    SyncIn,
    parse_iso_date,
)
from app.days_ops import DuplicateExtra
from app.demo import load_starter_playlists
from app.mcp_oauth import SCOPE_WRITE
from app.metrics import MAX_LIST_DAYS, MIN_LIST_DAYS
from app.models import load_store, store_lock
from app.payloads import schedule_payload
from app.plan import plan_of
from app.providers import ParseError
from app.schedule import find_day, playlist_courses, playlist_sequence, row_mains
from app.settle import SettledDayError

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

SERVER_INFO = {
    "name": "DailyFit",
    "version": "1.0.0",
}

SERVER_INSTRUCTIONS = (
    "You are connected to the user's DailyFit home-workout planner via MCP. "
    "Use read tools to answer questions. Before calling a write tool, briefly confirm the "
    "planned change unless the user explicitly asked you to apply it. "
    "Preview library links and playlist sync before confirming the write. If a write times out, "
    "read back the affected data before retrying. Do not replay writes over REST. "
    "Historical settled dates are protected. Report conflicts rather than retrying. "
    "Dates use YYYY-MM-DD format."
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
                "days": {"type": "integer", "minimum": 7, "maximum": MAX_LIST_DAYS, "description": "查询最近天数（默认 30）"},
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
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "_write": True,
    },
    {
        "name": "update_day_plan",
        "description": "修改排课、主课、加练、休息、备注、RPE 或打卡。extras 整体替换，[] 清空。addExtra 追加，removeExtra 移除一条。",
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
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False},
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
        "description": "保存指定日期的体测记录。至少填写体重或体脂率，未传的值沿用 REST PUT 语义清空。",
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

class _ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlaylistReference(_ToolInput):
    playlistId: str = Field(min_length=1)


class PreviewLibraryLink(_ToolInput):
    url: str = Field(min_length=1, max_length=4096)
    enrichDurations: bool = True


class LibraryConfirmation(_ToolInput):
    previewToken: str = Field(min_length=1, max_length=128)
    videoIds: list[str] | None = None


class SyncConfirmation(PlaylistReference):
    allowBulkRemovals: bool = False


class MetricDate(_ToolInput):
    date: str
    days: int = Field(default=30, ge=MIN_LIST_DAYS, le=MAX_LIST_DAYS)


def _tool(name: str, description: str, inputs: type[BaseModel], *,
          write: bool = False, destructive: bool = False, idempotent: bool = True) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": inputs.model_json_schema(),
        "annotations": {
            "readOnlyHint": not write,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
        },
        "_write": write,
    }


TOOLS.extend([
    _tool("get_playlist_videos", "按片库顺序列出片单课程、视频 ID 和排除状态。", PlaylistReference),
    _tool("preview_library_link",
          "预览视频或片单链接。返回用于确认导入的短期 previewToken。", PreviewLibraryLink),
    _tool("import_library_preview",
          "确认导入常规视频或片单预览。可传 videoIds 仅导入选中的视频。", LibraryConfirmation,
          write=True, idempotent=False),
    _tool("import_bili_preview",
          "确认导入 B 站单集、合集或子集，也支持手动添加。previewToken 是预览凭证。",
          BiliImportIn, write=True, idempotent=False),
    _tool("preview_playlist_sync", "试算片单同步的增删改内容，不保存同步记录。", PlaylistReference),
    _tool("sync_playlist", "确认同步片单，可能移除来源已删除的课程。请先调用 preview_playlist_sync。",
          SyncConfirmation, write=True, destructive=True, idempotent=False),
    _tool("enrich_library_durations", "补全指定视频的时长。省略 videoIds 时处理全片库。",
          EnrichIn, write=True),
    _tool("delete_body_metric", "删除指定日期的整条体测记录。", MetricDate,
          write=True, destructive=True),
])

_TOOL_BY_NAME = {t["name"]: t for t in TOOLS}

_day_schema = DayPatch.model_json_schema()
_day_tool_schema = _TOOL_BY_NAME["update_day_plan"]["inputSchema"]
_day_tool_schema["$defs"] = _day_schema["$defs"]
_day_tool_schema["properties"].update({
    name: _day_schema["properties"][name] for name in (
        "extras", "addExtra", "removeExtra", "mainOverrideVideoId", "overrideVideo", "trainWithPreviousDay",
    )
})
_day_tool_schema["properties"]["extras"]["description"] = "整体替换，[] 或 null 清空"
_day_tool_schema["properties"]["removeExtra"]["description"] = "传入从日行 extras 读取的完整条目"
_metric_schema = metrics.BodyMetricIn.model_json_schema()["properties"]
_TOOL_BY_NAME["log_body_metric"]["inputSchema"]["properties"].update(_metric_schema)
_TOOL_BY_NAME["log_body_metric"]["inputSchema"]["properties"]["days"] = (
    MetricDate.model_json_schema()["properties"]["days"]
)
_TOOL_BY_NAME["log_body_metric"]["annotations"]["idempotentHint"] = False



def _public_tool_schema(tool: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in tool.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# Tool Execution Implementations
# ---------------------------------------------------------------------------


def _compact_schedule_row(row: dict[str, Any], record: dict[str, Any] | None = None) -> dict[str, Any]:
    record = record or {}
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
        "settled": bool(row.get("settled") or (plan_of(record) or {}).get("settled")),
        "completedAt": record.get("completedAt", row.get("completedAt")),
        "extrasOnly": bool(row.get("extrasOnly")),
        "overridden": bool(row.get("overridden")),
        "status": row.get("status"),
        "turns": row.get("turns"),
        "dateLabel": row.get("dateLabel"),
        "restReason": row.get("restReason"),
        "note": row.get("note"),
        "rpe": record.get("rpe", row.get("rpe")),
        "muscles": row.get("muscles") or [],
        "courses": courses,
        "extras": row.get("extras") or [],
    }


def _day_view(store: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    return _compact_schedule_row(row, (store.get("days") or {}).get(row["date"]))


def _playlist_view(pid: str, playlist: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": pid,
        "title": playlist.get("title") or pid,
        "displayName": playlist.get("displayName") or "",
        "following": bool(playlist.get("following")),
    }


def _list_playlists(store: dict[str, Any]) -> dict[str, Any]:
    settings = store.get("settings") or {}
    items = []
    for pid, playlist in store["library"]["playlists"].items():
        courses = playlist_courses(playlist)
        excluded = playlist.get("excluded") or []
        items.append({
            **_playlist_view(pid, playlist),
            "courseCount": len(courses),
            "activeCourseCount": len(playlist_sequence(store, pid)),
            "excluded": excluded,
        })
    return {
        "scheduleMode": settings.get("scheduleMode") or "rotate",
        "startDate": settings.get("startDate"),
        "playlistOrder": settings.get("playlistOrder") or [],
        "playlists": items,
    }


def _playlist_videos(store: dict[str, Any], pid: str) -> dict[str, Any]:
    playlists = store["library"]["playlists"]
    if pid not in playlists:
        raise agent_service.TrainingError(404, "not found")
    playlist = playlists[pid]
    videos = store["library"]["videos"]
    excluded = set(playlist.get("excluded") or [])
    return {
        "playlist": _playlist_view(pid, playlist),
        "videos": [{
            "videoId": vid,
            "title": (videos.get(vid) or {}).get("title"),
            "url": (videos.get(vid) or {}).get("url"),
            "durationSec": (videos.get(vid) or {}).get("durationSec"),
            "excluded": vid in excluded,
        } for vid in playlist_sequence(store, pid, include_excluded=True)],
    }


def _execute_tool(name: str, args: dict[str, Any], auth_ctx: dict[str, Any]) -> dict[str, Any]:
    user_id = str(auth_ctx["userId"])
    today = date.today()
    today_iso = today.isoformat()

    if name in ("get_today_workout", "get_schedule", "get_workout_summary", "preview_rest_day",
                "list_playlists", "get_playlist_videos"):
        with store_lock():
            store = load_store(user_id)
        if name == "get_today_workout":
            result = agent_service.today_workout(store, today)
            if result["todayRow"] is not None:
                result["todayRow"] = _day_view(store, result["todayRow"])
            return result
        if name == "get_schedule":
            start = parse_iso_date(args.get("startDate") or today_iso)
            count = max(1, min(60, int(args.get("days") or 14)))
            last_ordinal = min(date.max.toordinal(), date.fromisoformat(start).toordinal() + count - 1)
            end = date.fromordinal(last_ordinal).isoformat()
            rows = [_day_view(store, row) for row in schedule_payload(store) if start <= row["date"] <= end]
            return {"today": today_iso, "startDate": start, "endDate": end, "days": rows}
        if name == "get_workout_summary":
            return agent_service.workout_summary(store, user_id, today)
        if name == "preview_rest_day":
            return agent_service.preview_rest_day(store, parse_iso_date(args["date"]))
        if name == "list_playlists":
            return _list_playlists(store)
        return _playlist_videos(store, PlaylistReference.model_validate(args).playlistId)

    if name == "list_starter_playlists":
        return {"starters": load_starter_playlists()}

    if name == "get_body_metrics":
        count = max(MIN_LIST_DAYS, min(MAX_LIST_DAYS, int(args.get("days") or 30)))
        with store_lock():
            return metrics.read_metrics(user_id, count)

    if name in ("complete_workout", "update_day_plan"):
        patch = dict(args)
        if name == "complete_workout":
            target = CompleteIn(date=patch.pop("date", None) or today_iso).date
            if patch:
                raise ValueError("打卡只接受 date")
            with store_lock():
                store = days.apply_complete(user_id, target)
        else:
            target = parse_iso_date(patch.pop("date"))
            data = DayPatch.model_validate(patch).model_dump(exclude_unset=True)
            with store_lock():
                store = days.apply_day_patch(user_id, target, data)
        row = find_day(schedule_payload(store), target)
        result = {"ok": True, "date": target, "day": _day_view(store, row) if row else None}
        if name == "complete_workout":
            result["completed"] = True
        return result

    if name == "swap_days":
        body = SwapIn.model_validate(args)
        targets = [body.dateA, body.dateB]
        with store_lock():
            store = days.apply_swap(user_id, *targets)
        rows = [_day_view(store, row) for row in schedule_payload(store) if row["date"] in targets]
        return {"ok": True, "swapped": targets, "days": rows}

    if name == "insert_day":
        body = InsertIn.model_validate({
            ("from" if key == "fromDate" else "to" if key == "toDate" else key): value
            for key, value in args.items()
        })
        with store_lock():
            store = days.apply_insert(user_id, body.from_, body.to)
        lo, hi = sorted((body.from_, body.to))
        rows = [_day_view(store, row) for row in schedule_payload(store) if lo <= row["date"] <= hi]
        return {"ok": True, "fromDate": body.from_, "toDate": body.to, "affectedDays": rows}

    if name == "update_playlist":
        patch = dict(args)
        pid = str(patch.pop("playlistId"))
        data = PlaylistPatch.model_validate(patch).model_dump(exclude_unset=True)
        with store_lock():
            store = plan.apply_playlist_patch(user_id, pid, data)
        return {
            "ok": True,
            "playlist": _playlist_view(pid, store["library"]["playlists"][pid]),
            "playlistOrder": store["settings"].get("playlistOrder") or [],
        }

    if name == "update_schedule_settings":
        data = SettingsPatch.model_validate(args).model_dump(exclude_unset=True)
        with store_lock():
            store = plan.apply_settings_patch(user_id, data)
        settings = store["settings"]
        return {"ok": True, "settings": {
            "startDate": settings.get("startDate"),
            "scheduleMode": settings.get("scheduleMode"),
            "playlistOrder": settings.get("playlistOrder") or [],
        }}

    if name == "import_starter_playlist":
        with store_lock():
            _, summary = starters.apply_starter_import(user_id, str(args["starterId"]))
        return {"ok": True, "imported": summary}

    if name == "log_body_metric":
        values = dict(args)
        target = parse_iso_date(values.pop("date", None) or today_iso)
        window = MetricDate(date=target, days=values.pop("days", 30))
        body = metrics.BodyMetricIn.model_validate(values)
        with store_lock():
            return {"ok": True, "date": target, **metrics.write_metric(user_id, target, body, window.days)}

    if name == "delete_body_metric":
        body = MetricDate.model_validate(args)
        target = parse_iso_date(body.date)
        with store_lock():
            return {"ok": True, "date": target, **metrics.apply_metric_deletion(user_id, target, body.days)}

    if name == "preview_library_link":
        body = PreviewLibraryLink.model_validate(args)
        return library.preview_library_link(ParseIn(**body.model_dump(), intent="library"), user_id)

    if name == "import_library_preview":
        body = LibraryConfirmation.model_validate(args)
        _, stats = library.import_library_preview(user_id, body.previewToken, body.videoIds)
        return {"ok": True, "importStats": stats}

    if name == "import_bili_preview":
        _, stats = library.import_bili_library(BiliImportIn.model_validate(args), user_id)
        return {"ok": True, "importStats": stats}

    if name in ("preview_playlist_sync", "sync_playlist"):
        dry_run = name == "preview_playlist_sync"
        inputs = PlaylistReference if dry_run else SyncConfirmation
        body = SyncIn(**inputs.model_validate(args).model_dump(), dryRun=dry_run)
        _, sync_plan = library.sync_library(body, user_id)
        return {"dryRun": dry_run, "syncPlan": sync_plan}

    if name == "enrich_library_durations":
        _, stats = library.enrich_library(EnrichIn.model_validate(args), user_id)
        return {"ok": True, "enrichStats": stats}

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


def _tool_error(req_id: Any, status: int, message: str) -> dict[str, Any]:
    return _jsonrpc_result(req_id, {
        "content": [{"type": "text", "text": json.dumps({"error": message, "status": status}, ensure_ascii=False)}],
        "isError": True,
    })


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
            return _tool_error(req_id, 403, "当前授权为只读权限，无法修改训练数据。请在重新授权时勾选读写权限。")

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
        except agent_service.TrainingError as exc:
            return _tool_error(req_id, exc.status, str(exc))
        except (SettledDayError, DuplicateExtra) as exc:
            return _tool_error(req_id, 409, str(exc))
        except (ValueError, KeyError, ParseError) as exc:
            return _tool_error(req_id, 400, str(exc))

    if is_notification:
        return None
    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")
