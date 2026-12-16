"""FastAPI router for Phase 6 AI Coach, Webhooks, API Tokens, and Agent/MCP read-only API."""

from __future__ import annotations

import contextlib
import copy
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app import db, models
from app.api.deps import require_auth, store_guard, unlocked
from app.coach import generate_weekly_review
from app.exercises import recommend_for_muscles
from app.metrics import list_body_metrics, normalize_modules
from app.muscles import attach_schedule_muscles, review_muscles
from app.schedule import build_schedule, review_stats
from app.webhooks import (
    create_api_token,
    create_webhook,
    delete_webhook,
    list_api_tokens,
    list_webhooks,
    resolve_api_token,
    revoke_api_token,
)

router = APIRouter(tags=["integrations"])


class WebhookCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=8, max_length=2048)
    events: list[str] = Field(..., min_length=1)
    secret: str | None = Field(default=None, min_length=8, max_length=256)


class ApiTokenCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=64)
    scope: str = Field(default="read")


class PreviewRestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")


def _require_bearer_token(request: Request) -> dict[str, Any]:
    auth_header = request.headers.get("authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer Token")
    raw = auth_header[7:].strip()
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
    today = date.today()
    sched = build_schedule(store)
    attach_schedule_muscles(sched, (store.get("library") or {}).get("videos"))
    bm_summary = None
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        bm = list_body_metrics(conn, user_id, days=30)
        bm_summary = bm.get("summary")
    review = generate_weekly_review(
        store,
        sched,
        today=today,
        body_metrics_summary=bm_summary,
        allow_llm=allowLlm,
    )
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


@router.get("/api/agent/today")
@unlocked
def agent_today(request: Request) -> dict[str, Any]:
    tok = _require_bearer_token(request)
    user_id = tok["userId"]
    today = date.today()
    store = models.load_store(user_id=user_id)
    sched = build_schedule(store)
    attach_schedule_muscles(sched, (store.get("library") or {}).get("videos"))
    today_iso = today.isoformat()
    today_row = next((r for r in sched if r.get("date") == today_iso), None)
    muscles = (today_row or {}).get("muscles") or []
    recs = recommend_for_muscles(muscles)
    return {
        "today": today_iso,
        "todayRow": today_row,
        "muscles": muscles,
        "warmup": recs["warmup"],
        "cooldown": recs["cooldown"],
    }


@router.get("/api/agent/summary")
@unlocked
def agent_summary(request: Request) -> dict[str, Any]:
    tok = _require_bearer_token(request)
    user_id = tok["userId"]
    today = date.today()
    store = models.load_store(user_id=user_id)
    sched = build_schedule(store)
    attach_schedule_muscles(sched, (store.get("library") or {}).get("videos"))
    return {
        "today": today.isoformat(),
        "reviewStats": review_stats(store, sched, today=today),
        "reviewMuscles": review_muscles(store, sched, today=today),
        "weeklyCoach": generate_weekly_review(store, sched, today=today, allow_llm=False),
    }


@router.post("/api/agent/preview/rest")
@unlocked
def agent_preview_rest(body: PreviewRestIn, request: Request) -> dict[str, Any]:
    tok = _require_bearer_token(request)
    user_id = tok["userId"]
    today = date.today()
    store = models.load_store(user_id=user_id)
    sim = copy.deepcopy(store)
    days = sim.setdefault("days", {})
    rec = dict(days.get(body.date) or {})
    rec["plan"] = {"kind": "rest", "manual": True, "settled": False, "restReason": "休息"}
    rec["completed"] = False
    days[body.date] = rec
    sched = build_schedule(sim)
    upcoming = [r for r in sched if r.get("date", "") >= body.date][:7]
    return {
        "dryRun": True,
        "date": body.date,
        "affectedDays": [
            {
                "date": r.get("date"),
                "kind": r.get("kind"),
                "displayLabel": r.get("displayLabel"),
            }
            for r in upcoming
        ],
    }
