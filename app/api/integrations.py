"""FastAPI router for Phase 6 AI Coach, Webhooks, API Tokens, and Agent/MCP read-only API."""

from __future__ import annotations

import contextlib
import os
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from app import db, mcp_oauth, models
from app.agent_service import preview_rest_day, today_workout, weekly_review, workout_summary
from app.api.deps import bearer_token_from, require_auth, store_guard, unlocked
from app.metrics import normalize_modules
from app.payloads import schedule_payload
from app.webhooks import (
    create_api_token,
    create_webhook,
    delete_webhook,
    list_api_tokens,
    list_webhooks,
    rename_api_token,
    resolve_api_token,
    revoke_api_token,
)

router = APIRouter(tags=["integrations"])

PUBLIC_URL_ENV = "FORGEBOARD_PUBLIC_URL"


class WebhookCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=8, max_length=2048)
    events: list[str] = Field(..., min_length=1)
    secret: str | None = Field(default=None, min_length=8, max_length=256)


class ApiTokenCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=64)
    scope: str = Field(default="read")


class ConnectionNameIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=64)


class PreviewRestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")


def _require_bearer_token(request: Request) -> dict[str, Any]:
    raw = bearer_token_from(request)
    if not raw:
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        resolved = resolve_api_token(conn, raw)
    if resolved is None:
        raise HTTPException(status_code=401, detail="无效或已吊销的 API Token")
    return resolved


@router.get("/api/coach/weekly")
@store_guard
def get_weekly_coach(
    allowLlm: bool = False,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    store = models.load_store(user_id=user_id)
    mods = normalize_modules((store.get("settings") or {}).get("modules"))
    if not mods.get("aiCoach"):
        return {"enabled": False, "review": None}
    review = weekly_review(store, schedule_payload(store), user_id, date.today(), allow_llm=allowLlm)
    return {"enabled": True, "review": review}


@router.get("/api/integrations/webhooks")
@store_guard
def get_webhooks(user_id: str = Depends(require_auth)) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        return {"webhooks": list_webhooks(conn, user_id)}


@router.post("/api/integrations/webhooks")
@store_guard
def post_webhook(
    body: WebhookCreateIn,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        created = create_webhook(
            conn,
            user_id,
            url=body.url,
            events=body.events,
            secret=body.secret,
        )
        return {"webhook": created, "webhooks": list_webhooks(conn, user_id)}


@router.delete("/api/integrations/webhooks/{webhook_id}")
@store_guard
def remove_webhook(
    webhook_id: str,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        deleted = delete_webhook(conn, user_id, webhook_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Webhook 不存在")
        return {"deleted": True, "webhooks": list_webhooks(conn, user_id)}


@router.get("/api/integrations/tokens")
@store_guard
def get_tokens(user_id: str = Depends(require_auth)) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        return {"tokens": list_api_tokens(conn, user_id)}


@router.post("/api/integrations/tokens")
@store_guard
def post_token(
    body: ApiTokenCreateIn,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        created = create_api_token(conn, user_id, name=body.name, scope=body.scope)
        return {"token": created, "tokens": list_api_tokens(conn, user_id)}


@router.patch("/api/integrations/tokens/{token_id}")
@store_guard
def patch_token(
    token_id: str,
    body: ConnectionNameIn,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        if not rename_api_token(conn, user_id, token_id, body.name):
            raise HTTPException(status_code=404, detail="API Token 不存在或已吊销")
        return {"tokens": list_api_tokens(conn, user_id)}


@router.patch("/api/integrations/mcp/grants/{grant_id}")
@store_guard
def patch_mcp_grant(
    grant_id: str,
    body: ConnectionNameIn,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        if not mcp_oauth.rename_user_grant(conn, user_id, grant_id, body.name):
            raise HTTPException(status_code=404, detail="MCP 授权不存在或已撤销")
        return {"grants": mcp_oauth.list_user_grants(conn, user_id)}


@router.delete("/api/integrations/tokens/{token_id}")
@store_guard
def remove_token(
    token_id: str,
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        revoked = revoke_api_token(conn, user_id, token_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="API Token 不存在或已吊销")
        return {"revoked": True, "tokens": list_api_tokens(conn, user_id)}


def _public_base_url(request: Request) -> str:
    configured = os.environ.get(PUBLIC_URL_ENV, "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


@router.get("/api/agent/skill.md")
@unlocked
def agent_skill_doc(request: Request) -> PlainTextResponse:
    """公开的 Agent Skill / MCP 接入说明文档（不含任何个人数据）。"""
    base = _public_base_url(request)
    doc = f"""# DailyFit MCP & Agent 接入说明

## 推荐方式：统一 MCP 协议（支持 Gemini、Claude、ChatGPT、Cursor 等全平台）

- **MCP Server URL**：`{base}/mcp`
- **认证协议**：标准 OAuth 2.1 + PKCE（S256）+ 动态客户端注册（RFC 7591）+ 受保护资源发现（RFC 9728）
- **接入方式**：在支持 MCP 的 AI 客户端中直接填写 `{base}/mcp`，按浏览器弹窗完成登录与授权确认即可，无需手动复制 Token 或规则文本。

### MCP 工具

- 读取训练：`get_today_workout`、`get_schedule`、`get_workout_summary`、`preview_rest_day`。日行含有序主课 `courses`、加练 `extras`、打卡时间 `completedAt`、RPE 和固定状态。
- 读取片库：`list_playlists`、`get_playlist_videos`、`list_starter_playlists`。用 `get_playlist_videos` 查看有序课程、视频 ID 和排除状态。
- 修改训练（读写授权）：`complete_workout`、`update_day_plan`、`swap_days`、`insert_day`、`update_playlist`、`update_schedule_settings`。换课用 `mainOverrideVideoId` 或 `overrideVideo`，清除未固定日期的换课用 `mainOverrideVideoId: null`。用 `trainWithPreviousDay` 并课。加练用 `addExtra` 追加，`removeExtra` 传日行中的完整条目以移除一项，`extras` 整体替换，`[]` 或 `null` 清空。
- 片库维护：先用 `preview_library_link` 获取预览，再确认调用 `import_library_preview` 或 `import_bili_preview`。预览的短期 `previewToken` 只用于确认导入。同步先用 `preview_playlist_sync`，确认后用 `sync_playlist`。另有 `import_starter_playlist` 和 `enrich_library_durations`。
- 体测：`get_body_metrics` 查询记录，`log_body_metric` 保存一日数据，`delete_body_metric` 删除一日记录。保存沿用 REST PUT 的整日记录语义。
- 只读 OAuth 授权可列出和调用读取、试算与预览工具。写入工具要求读写授权。

---

## 高级 / 开发者方式：REST API + Bearer Token

你是用户的 DailyFit 居家跟练助手。若通过传统 REST API 接入，所有需要身份验证的请求都在 HTTP Header 中携带：

```
Authorization: Bearer <用户的专属口令>
```

服务地址：`{base}`

## 常用读取接口

- `GET {base}/api/agent/today` — 获取今日排课、目标肌群、热身与拉伸建议
- `GET {base}/api/agent/summary` — 获取近期训练统计、肌群分布和周报点评
- `GET {base}/api/schedule` — 获取独立排课表
- `GET {base}/api/metrics?days=90` — 获取体测记录和趋势
- `GET {base}/api/state` — 获取完整课表、片库、跟练设置与复盘数据（含片单 ID、视频 ID、设置与每日安排）
- `GET {base}/api/library/starters` — 查看精选入门片单目录（公开）
- `POST {base}/api/agent/preview/rest` — 试算某天休息对未来 7 天排课的影响（`{{"date": "YYYY-MM-DD"}}`，不落盘）

## 写入接口（需具备读写权限的口令）

### 1. 导入片单
- 精选入门片单：`POST {base}/api/library/starters/{{starter_id}}/import`（自动导入并开启跟练）
- YouTube / 常规视频链接：先调用 `POST {base}/api/parse`，Body `{{"url": "<视频或片单链接>", "intent": "library"}}` 获取 `videos` 与 `playlist`，再调用 `POST {base}/api/library/import`，Body `{{"videos": videos, "playlist": playlist}}` 保存到片库。新片单默认不跟练，需要跟练时再调用 `PATCH {base}/api/playlists/{{pid}}`，Body `{{"following": true}}`。
- B 站合集/视频：同样先调用 `POST {base}/api/parse` 且 `intent` 为 `"library"` 获取预览与 `previewToken`，再调用 `POST {base}/api/library/bili-import`（如整份导入：`{{"scope": "full", "previewToken": "<预览返回的 previewToken>"}}`；单集：`{{"scope": "single", "previewToken": "<previewToken>"}}`）。

### 2. 调整排课与设置
- 调整片单的跟练开关、取消勾选、短名或手动顺序：`PATCH {base}/api/playlists/{{pid}}`，可传 `following`、`excluded`、`displayName`、`order`
- 调整片单轮转顺序或排课模式：`PATCH {base}/api/settings`，如 `{{"playlistOrder": ["yt:片单A", "yt:片单B"], "scheduleMode": "rotate"}}`（`rotate` 为轮流练，`sequential` 为练完一套再下一套）
- 交换两天课程：`POST {base}/api/days/swap`，Body `{{"dateA": "YYYY-MM-DD", "dateB": "YYYY-MM-DD"}}`
- 把某天课程插入到另一天：`POST {base}/api/days/insert`，Body `{{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}}`
- 设置某天休息/备注/并课/调整当天内容：`PATCH {base}/api/days/{{YYYY-MM-DD}}`，常用字段 `status`（`"rest"` 或 `"planned"`）、`restReason`、`courseCount`（1–10）、`note`、`rpe`（1–5）、`trainWithPreviousDay`、`mainOverrideVideoId`、`overrideVideo`、`extras`、`addExtra`、`removeExtra`、`restoreAuto`
- 完成打卡：`POST {base}/api/days/complete`，Body `{{"date": "YYYY-MM-DD"}}`
- 取消打卡或更新打卡状态：`PATCH {base}/api/days/{{YYYY-MM-DD}}`，Body `{{"completed": false}}`

### 3. 片单维护与体测
- `POST {base}/api/library/sync` — 默认 `dryRun: true`，确认后传 `dryRun: false`。大量移除还需显式传 `allowBulkRemovals: true`。
- `POST {base}/api/library/enrich-durations` — 可传 `videoIds` 指定要补全时长的视频。
- `PUT {base}/api/metrics/{{YYYY-MM-DD}}` — 保存一日体重、体脂率与备注，至少填写一项体测值。省略的字段会清空。
- `DELETE {base}/api/metrics/{{YYYY-MM-DD}}` — 删除一日体测记录。

## 安全与协作约定

1. 只操作属于当前授权用户的训练数据，不尝试修改账号安全或集成配置。
2. 历史已固定的日期受系统保护，计划类修改会返回 `409`；遇到冲突时向用户说明，不要反复重试覆盖。
3. 调整排课、加片单或打卡前先向用户说明将产生的影响，得到确认后再写入。
4. 不要在公开渠道展示或泄露用户的授权口令。
5. 写入超时后先读回相关记录核实结果，禁止自动改用另一协议重放。
"""
    return PlainTextResponse(doc, media_type="text/markdown; charset=utf-8")


@router.get("/api/agent/today")
@unlocked
def agent_today(request: Request) -> dict[str, Any]:
    user_id = _require_bearer_token(request)["userId"]
    return today_workout(models.load_store(user_id), date.today())


@router.get("/api/agent/summary")
@unlocked
def agent_summary(request: Request) -> dict[str, Any]:
    user_id = _require_bearer_token(request)["userId"]
    return workout_summary(models.load_store(user_id), user_id, date.today())


@router.post("/api/agent/preview/rest")
@unlocked
def agent_preview_rest(body: PreviewRestIn, request: Request) -> dict[str, Any]:
    user_id = _require_bearer_token(request)["userId"]
    return preview_rest_day(models.load_store(user_id), body.date)
