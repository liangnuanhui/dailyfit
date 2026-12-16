"""FastAPI router for Phase 5 home exercises & warmup/cooldown recommendations."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import unlocked
from app.exercises import filter_exercises, recommend_for_muscles

router = APIRouter(tags=["exercises"])


@router.get("/api/exercises")
@unlocked
def get_exercises(
    muscle: str | None = Query(default=None),
    equipment: str | None = Query(default=None),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    items = filter_exercises(muscle=muscle, equipment=equipment, category=category, q=q)
    return {"exercises": items, "total": len(items)}


@router.get("/api/exercises/recommend")
@unlocked
def get_exercise_recommendations(
    muscles: str = Query(default=""),
    equipment: str | None = Query(default=None),
    warmupCount: int = Query(default=3, ge=1, le=8),
    cooldownCount: int = Query(default=3, ge=1, le=8),
) -> dict[str, Any]:
    muscle_list = [m.strip() for m in muscles.split(",") if m.strip()]
    return recommend_for_muscles(
        muscle_list,
        equipment=equipment,
        warmup_count=warmupCount,
        cooldown_count=cooldownCount,
    )
