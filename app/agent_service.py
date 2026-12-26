"""Training views shared by the REST agent and MCP adapters."""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any

from app import db, models
from app.coach import generate_weekly_review
from app.exercises import recommend_for_muscles
from app.metrics import list_body_metrics
from app.muscles import review_muscles
from app.payloads import schedule_payload
from app.plan import plan_of
from app.schedule import build_schedule, find_day, review_stats


class TrainingError(Exception):
    """A business failure with a status that both adapters can expose."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def today_workout(store: dict[str, Any], today: date) -> dict[str, Any]:
    target = today.isoformat()
    row = find_day(schedule_payload(store), target)
    muscles = (row or {}).get("muscles") or []
    exercises = recommend_for_muscles(muscles)
    return {
        "today": target,
        "todayRow": row,
        "muscles": muscles,
        "warmup": exercises["warmup"],
        "cooldown": exercises["cooldown"],
    }


def weekly_review(store: dict[str, Any], schedule: list[dict[str, Any]], user_id: str,
                  today: date, *, allow_llm: bool) -> dict[str, Any]:
    with closing(db.connect(Path(models.DB_PATH))) as conn:
        metrics = list_body_metrics(conn, user_id, days=30, today=today)
    return generate_weekly_review(
        store, schedule, today=today, body_metrics_summary=metrics["summary"], allow_llm=allow_llm,
    )


def workout_summary(store: dict[str, Any], user_id: str, today: date) -> dict[str, Any]:
    schedule = schedule_payload(store)
    return {
        "today": today.isoformat(),
        "reviewStats": review_stats(store, schedule, today=today),
        "reviewMuscles": review_muscles(store, schedule, today=today),
        "weeklyCoach": weekly_review(store, schedule, user_id, today, allow_llm=False),
    }


def preview_rest_day(store: dict[str, Any], target: str) -> dict[str, Any]:
    simulation = deepcopy(store)
    record = models.ensure_day(simulation, target)
    record["plan"] = {
        "kind": "rest",
        "manual": True,
        "settled": bool((plan_of(record) or {}).get("settled")),
        "restReason": "休息",
    }
    record["completed"] = False
    upcoming = [row for row in build_schedule(simulation) if row["date"] >= target][:7]
    return {
        "dryRun": True,
        "date": target,
        "affectedDays": [
            {key: row.get(key) for key in ("date", "kind", "displayLabel")}
            for row in upcoming
        ],
    }
