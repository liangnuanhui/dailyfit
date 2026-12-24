"""Phase 5 Home Exercises catalog & warmup/cooldown recommender."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.muscles import MUSCLE_IDS

_DATA_PATH = Path(__file__).resolve().parent / "data" / "home_exercises.json"
_VALID_MUSCLES = frozenset(MUSCLE_IDS)
_FALLBACK_EQUIPMENT = frozenset({"bodyweight", "mat"})
_GENERAL_WARMUP_TARGETS = ("core", "back", "shoulders", "glutes", "quads", "cardio")
_GENERAL_COOLDOWN_TARGETS = ("back", "core", "hamstrings", "glutes", "shoulders", "cardio")
_CARDIO_WARMUP_TARGETS = ("cardio", "calves", "quads", "core", "shoulders")
_CARDIO_COOLDOWN_TARGETS = ("cardio", "calves", "hamstrings", "quads", "core")


def _copy_exercise(item: dict[str, Any]) -> dict[str, Any]:
    copied = dict(item)
    copied["muscles"] = list(item.get("muscles", ()))
    copied["cues"] = list(item.get("cues", ()))
    if "cuesEn" in item:
        copied["cuesEn"] = list(item.get("cuesEn", ()))
    return copied


@lru_cache(maxsize=1)
def _load_exercises_cached() -> tuple[dict[str, Any], ...]:
    with _DATA_PATH.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, list):
        raise ValueError("home_exercises.json must contain a JSON array")
    return tuple(raw)


def load_exercises() -> list[dict[str, Any]]:
    """Load curated home exercises as fresh copies from cached JSON data."""
    return [_copy_exercise(item) for item in _load_exercises_cached()]


def filter_exercises(
    muscle: str | None = None,
    equipment: str | None = None,
    category: str | None = None,
    q: str | None = None,
) -> list[dict[str, Any]]:
    """Filter home exercises by muscle ID, equipment, category, and free-text query."""
    muscle_norm = muscle.strip().lower() if isinstance(muscle, str) and muscle.strip() else None
    equip_norm = equipment.strip().lower() if isinstance(equipment, str) and equipment.strip() else None
    cat_norm = category.strip().lower() if isinstance(category, str) and category.strip() else None
    query_norm = q.strip().lower() if isinstance(q, str) and q.strip() else None

    results: list[dict[str, Any]] = []
    for item in _load_exercises_cached():
        if muscle_norm and muscle_norm not in item.get("muscles", ()):
            continue
        if equip_norm and str(item.get("equipment", "")).lower() != equip_norm:
            continue
        if cat_norm and str(item.get("category", "")).lower() != cat_norm:
            continue
        if query_norm:
            haystack_parts = [
                str(item.get("id", "")),
                str(item.get("nameZh", "")),
                str(item.get("nameEn", "")),
                str(item.get("category", "")),
                str(item.get("equipment", "")),
                str(item.get("difficulty", "")),
                str(item.get("breathing", "")),
                " ".join(item.get("muscles", ())),
                " ".join(item.get("cues", ())),
            ]
            if query_norm not in " ".join(haystack_parts).lower():
                continue
        results.append(_copy_exercise(item))
    return results


def _normalize_muscles(
    muscles: list[str] | dict[str, float] | None,
) -> tuple[list[str], dict[str, float]]:
    if not muscles:
        return [], {}
    muscle_order = {m: idx for idx, m in enumerate(MUSCLE_IDS)}

    if isinstance(muscles, dict):
        weighted: list[tuple[str, float]] = []
        for raw_key, raw_val in muscles.items():
            if not isinstance(raw_key, str):
                continue
            key = raw_key.strip().lower()
            if key not in _VALID_MUSCLES:
                continue
            try:
                val = float(raw_val)
            except (TypeError, ValueError):
                continue
            if val <= 0:
                continue
            weighted.append((key, val))
        weighted.sort(key=lambda pair: (-pair[1], muscle_order[pair[0]]))
        ordered = [m for m, _ in weighted]
        max_w = weighted[0][1] if weighted else 1.0
        weights = {m: w / max_w for m, w in weighted}
        return ordered, weights

    ordered = []
    seen: set[str] = set()
    for raw_item in muscles:
        if not isinstance(raw_item, str):
            continue
        key = raw_item.strip().lower()
        if key in _VALID_MUSCLES and key not in seen:
            seen.add(key)
            ordered.append(key)

    weights = {m: 1.0 / (1.0 + 0.15 * idx) for idx, m in enumerate(ordered)}
    return ordered, weights


def _select_ranked(
    candidates: list[dict[str, Any]],
    target_weights: dict[str, float],
    count: int,
    preferred_equipment: str | None,
    primary_category: str,
) -> list[dict[str, Any]]:
    if count <= 0 or not candidates:
        return []

    if preferred_equipment:
        exact_pool = [c for c in candidates if c.get("equipment") == preferred_equipment]
        if len(exact_pool) >= count:
            pool = exact_pool
        else:
            fallback_pool = [
                c
                for c in candidates
                if c.get("equipment") != preferred_equipment
                and c.get("equipment") in _FALLBACK_EQUIPMENT
            ]
            pool = exact_pool + fallback_pool
            if len(pool) < count:
                existing_ids = {c["id"] for c in pool}
                pool.extend(c for c in candidates if c["id"] not in existing_ids)
    else:
        pool = list(candidates)

    scored: list[tuple[float, int, str, dict[str, Any]]] = []
    for item in pool:
        ex_muscles = item.get("muscles", ())
        overlap = sum(target_weights.get(m, 0.0) for m in ex_muscles)
        cat_bonus = 0.35 if item.get("category") == primary_category else 0.0
        equip_bonus = 0.25 if preferred_equipment and item.get("equipment") == preferred_equipment else 0.0
        beginner_bonus = 0.05 if item.get("difficulty") == "beginner" else 0.0
        score = overlap + cat_bonus + equip_bonus + beginner_bonus
        scored.append((score, len(ex_muscles), str(item.get("id", "")), item))

    scored.sort(key=lambda tup: (-tup[0], -tup[1], tup[2]))
    return [_copy_exercise(tup[3]) for tup in scored[:count]]


def recommend_for_muscles(
    muscles: list[str] | dict[str, float] | None,
    equipment: str | None = None,
    warmup_count: int = 3,
    cooldown_count: int = 3,
) -> dict[str, Any]:
    """Recommend targeted warmup & cooldown exercises for the day's muscles."""
    ordered, weights = _normalize_muscles(muscles)
    equip_norm = equipment.strip().lower() if isinstance(equipment, str) and equipment.strip() else None

    if not ordered:
        warmup_weights = {m: 1.0 for m in _GENERAL_WARMUP_TARGETS}
        cooldown_weights = {m: 1.0 for m in _GENERAL_COOLDOWN_TARGETS}
    elif ordered == ["cardio"]:
        warmup_weights = {m: 1.0 / (1.0 + 0.1 * i) for i, m in enumerate(_CARDIO_WARMUP_TARGETS)}
        cooldown_weights = {m: 1.0 / (1.0 + 0.1 * i) for i, m in enumerate(_CARDIO_COOLDOWN_TARGETS)}
    else:
        warmup_weights = weights
        cooldown_weights = weights

    all_ex = _load_exercises_cached()
    warmup_candidates = [e for e in all_ex if e.get("category") in {"warmup", "mobility"}]
    cooldown_candidates = [e for e in all_ex if e.get("category") == "cooldown"]

    warmup = _select_ranked(
        warmup_candidates,
        warmup_weights,
        count=max(1, min(8, int(warmup_count))),
        preferred_equipment=equip_norm,
        primary_category="warmup",
    )
    cooldown = _select_ranked(
        cooldown_candidates,
        cooldown_weights,
        count=max(1, min(8, int(cooldown_count))),
        preferred_equipment=equip_norm,
        primary_category="cooldown",
    )
    return {
        "muscles": ordered,
        "warmup": warmup,
        "cooldown": cooldown,
    }
