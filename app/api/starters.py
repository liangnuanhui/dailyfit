"""FastAPI routers for interactive Demo state and curated starter playlists (Phase 3)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app import auth, i18n
from app.api.deps import require_auth, store_guard, token_from, unlocked
from app.demo import (
    build_demo_state,
    import_starter_into_store,
    load_starter_playlists,
)
from app.models import load_store, save_store
from app.payloads import state_payload

public_router = APIRouter(tags=["demo-starters"])
authed_router = APIRouter(tags=["demo-starters"], dependencies=[Depends(require_auth)])


@public_router.get("/api/demo/state")
@unlocked
def get_demo_state(request: Request, lang: str | None = None) -> dict[str, Any]:
    """免登录只读交互式演示数据（纯内存生成，绝不写盘/查库）。"""
    active = i18n.normalize_locale(lang) or i18n.extract_headers_locale(
        request.headers, request.cookies
    )
    return build_demo_state(lang=active)


@public_router.get("/api/library/starters")
@unlocked
def get_starters() -> dict[str, Any]:
    """公开的精选居家入门片单目录。"""
    return {"starters": load_starter_playlists()}


@authed_router.post("/api/library/starters/{starter_id}/import")
@store_guard
def import_starter(
    starter_id: str,
    user_id: str = Depends(require_auth),
    token: str | None = Depends(token_from),
) -> dict[str, Any]:
    """一键将精选入门片单导入当前登录用户的片库并开启跟练。"""
    store = load_store(user_id)
    try:
        summary = import_starter_into_store(store, starter_id, follow=True)
    except KeyError:
        raise HTTPException(404, {"error": "未找到该入门片单"}) from None
    save_store(store, user_id)
    payload = state_payload(store, user_id)
    payload["auth"] = auth.auth_status(token)
    payload["importedStarterId"] = summary["starterId"]
    return payload
