"""Pure stdlib tests for Phase 5 home exercises catalog & recommendations."""

from __future__ import annotations

from pathlib import Path

from app.exercises import filter_exercises, load_exercises, recommend_for_muscles
from app.muscles import MUSCLE_IDS


def test_catalog_size_categories_and_schema() -> None:
    items = load_exercises()
    assert len(items) >= 36
    seen_ids: set[str] = set()
    cats: dict[str, int] = {}
    covered_muscles: set[str] = set()

    for ex in items:
        assert ex["id"] not in seen_ids
        seen_ids.add(ex["id"])
        assert ex["nameZh"] and ex["nameEn"]
        assert ex["category"] in {"warmup", "cooldown", "strength", "mobility"}
        assert ex["equipment"] in {"bodyweight", "mat", "dumbbell", "band"}
        assert ex["difficulty"] in {"beginner", "intermediate"}
        assert int(ex["durationSec"]) > 0
        assert isinstance(ex["cues"], list) and len(ex["cues"]) >= 2
        assert ex["muscles"]
        for m in ex["muscles"]:
            assert m in MUSCLE_IDS
            covered_muscles.add(m)
        cats[ex["category"]] = cats.get(ex["category"], 0) + 1

    assert cats.get("warmup", 0) >= 12
    assert cats.get("cooldown", 0) >= 12
    assert cats.get("strength", 0) >= 10
    assert cats.get("mobility", 0) >= 6
    assert covered_muscles == set(MUSCLE_IDS)


def test_zero_forbidden_license_or_media_strings() -> None:
    raw = (Path(__file__).resolve().parent.parent / "app" / "data" / "home_exercises.json").read_text(
        encoding="utf-8"
    ).lower()
    assert "gymvisual" not in raw
    assert "gym visual" not in raw
    assert "agpl" not in raw
    assert "http://" not in raw and "https://" not in raw


def test_filter_exercises_by_muscle_equipment_category_and_query() -> None:
    db_strength = filter_exercises(equipment="dumbbell", category="strength")
    assert len(db_strength) >= 4
    assert all(e["equipment"] == "dumbbell" and e["category"] == "strength" for e in db_strength)

    glutes = filter_exercises(muscle="glutes")
    assert glutes and all("glutes" in e["muscles"] for e in glutes)

    q_res = filter_exercises(q="猫牛")
    assert any(e["id"] == "ex-cat-cow" for e in q_res)


def test_recommend_for_upper_body_muscles() -> None:
    rec = recommend_for_muscles(["chest", "shoulders"], warmup_count=3, cooldown_count=3)
    assert rec["muscles"] == ["chest", "shoulders"]
    assert len(rec["warmup"]) == 3
    assert len(rec["cooldown"]) == 3
    assert any(set(e["muscles"]) & {"chest", "shoulders"} for e in rec["warmup"])
    assert any(set(e["muscles"]) & {"chest", "shoulders"} for e in rec["cooldown"])


def test_recommend_for_lower_body_dict_weights() -> None:
    rec = recommend_for_muscles({"glutes": 1.0, "quads": 0.6, "hamstrings": 0.5})
    assert rec["muscles"][0] == "glutes"
    assert len(rec["warmup"]) == 3
    assert len(rec["cooldown"]) == 3
    assert any("glutes" in e["muscles"] for e in rec["warmup"])
    assert any("glutes" in e["muscles"] or "hamstrings" in e["muscles"] for e in rec["cooldown"])


def test_recommend_empty_and_cardio_fallback() -> None:
    empty_rec = recommend_for_muscles([])
    assert empty_rec["muscles"] == []
    assert len(empty_rec["warmup"]) == 3
    assert len(empty_rec["cooldown"]) == 3

    cardio_rec = recommend_for_muscles(["cardio"])
    assert cardio_rec["muscles"] == ["cardio"]
    assert len(cardio_rec["warmup"]) == 3
    assert len(cardio_rec["cooldown"]) == 3
