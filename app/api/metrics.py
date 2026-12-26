"""FastAPI router for body metrics (Schema v5)."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import db, models
from app.api.deps import require_auth, store_guard
from app.metrics import (
    MAX_BODY_FAT,
    MAX_LIST_DAYS,
    MAX_NOTE_LENGTH,
    MAX_WEIGHT_KG,
    MIN_BODY_FAT,
    MIN_LIST_DAYS,
    MIN_WEIGHT_KG,
    delete_body_metric,
    list_body_metrics,
    upsert_body_metric,
)

router = APIRouter(
    prefix="/api/metrics",
    tags=["metrics"],
    dependencies=[Depends(require_auth)],
)


class BodyMetricIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weightKg: float | None = Field(default=None, ge=MIN_WEIGHT_KG, le=MAX_WEIGHT_KG)
    bodyFat: float | None = Field(default=None, ge=MIN_BODY_FAT, le=MAX_BODY_FAT)
    note: str | None = Field(default=None, max_length=MAX_NOTE_LENGTH)

    @model_validator(mode="after")
    def _validate_at_least_one_metric(self) -> BodyMetricIn:
        if self.weightKg is None and self.bodyFat is None:
            raise ValueError("体重和体脂率不能同时为空")
        return self


@router.get("")
@store_guard
def get_metrics(
    days: int = Query(default=90, ge=MIN_LIST_DAYS, le=MAX_LIST_DAYS),
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    return read_metrics(user_id, days)


def read_metrics(user_id: str, days: int) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        return list_body_metrics(conn, user_id, days=days)


@router.put("/{date_str}")
@store_guard
def put_metric(
    date_str: str,
    body: BodyMetricIn,
    days: int = Query(default=90, ge=MIN_LIST_DAYS, le=MAX_LIST_DAYS),
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    return write_metric(user_id, date_str, body, days)


def write_metric(user_id: str, date_str: str, body: BodyMetricIn, days: int) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        upsert_body_metric(
            conn,
            user_id,
            date_str,
            weight_kg=body.weightKg,
            body_fat=body.bodyFat,
            note=body.note,
        )
        return list_body_metrics(conn, user_id, days=days)


@router.delete("/{date_str}")
@store_guard
def remove_metric(
    date_str: str,
    days: int = Query(default=90, ge=MIN_LIST_DAYS, le=MAX_LIST_DAYS),
    user_id: str = Depends(require_auth),
) -> dict[str, Any]:
    return apply_metric_deletion(user_id, date_str, days)


def apply_metric_deletion(user_id: str, date_str: str, days: int) -> dict[str, Any]:
    with contextlib.closing(db.connect(Path(models.DB_PATH))) as conn:
        delete_body_metric(conn, user_id, date_str)
        return list_body_metrics(conn, user_id, days=days)
