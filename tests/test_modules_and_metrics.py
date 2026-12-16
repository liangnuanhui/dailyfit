"""Pure stdlib tests for Phase 4 body metrics and module switches."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app import db
from app.metrics import (
    DEFAULT_MODULES,
    delete_body_metric,
    ensure_metrics_table,
    list_body_metrics,
    normalize_modules,
    upsert_body_metric,
    validate_modules_patch,
)


def test_idempotent_table_creation_and_schema() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        ensure_metrics_table(conn)
        upsert_body_metric(conn, "u1", "2026-12-01", weight_kg=72.5, body_fat=16.2, note="morning")
        ensure_metrics_table(conn)
        ensure_metrics_table(conn)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(body_metrics)").fetchall()}
        assert cols == {"user_id", "date", "weight_kg", "body_fat", "note", "updated_at"}
        assert conn.execute("SELECT COUNT(*) FROM body_metrics").fetchone()[0] == 1
    finally:
        conn.close()


def test_safe_inside_begin_immediate_transaction() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("BEGIN IMMEDIATE")
        ensure_metrics_table(conn)
        conn.commit()
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='body_metrics'"
        ).fetchone()
        assert exists is not None
    finally:
        conn.close()


def test_db_connect_runs_schema_v5_migration() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "test.db"
        conn = db.connect(p)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            assert version >= 5
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='body_metrics'"
            ).fetchone()
            assert exists is not None
        finally:
            conn.close()


def test_upsert_update_and_delete() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        ensure_metrics_table(conn)
        rec1 = upsert_body_metric(
            conn, "u1", "2026-12-10", weight_kg=75.234, body_fat=18.5, note="  fasted  "
        )
        assert rec1["date"] == "2026-12-10"
        assert rec1["weightKg"] == 75.23
        assert rec1["bodyFat"] == 18.5
        assert rec1["note"] == "fasted"
        assert rec1["updatedAt"].endswith("Z")

        rec2 = upsert_body_metric(
            conn, "u1", "2026-12-10", weight_kg=74.8, body_fat=None, note="   "
        )
        assert rec2["weightKg"] == 74.8
        assert rec2["bodyFat"] is None
        assert rec2["note"] is None

        rec3 = upsert_body_metric(conn, "u1", "2026-12-11", body_fat=18.1)
        assert rec3["weightKg"] is None
        assert rec3["bodyFat"] == 18.1

        assert delete_body_metric(conn, "u1", "2026-12-10") is True
        assert delete_body_metric(conn, "u1", "2026-12-10") is False
    finally:
        conn.close()


def test_multi_user_isolation() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        ensure_metrics_table(conn)
        anchor = date(2026, 12, 15)
        upsert_body_metric(conn, "alice", "2026-12-14", weight_kg=60.0)
        upsert_body_metric(conn, "bob", "2026-12-14", weight_kg=85.0)

        alice_data = list_body_metrics(conn, "alice", days=30, today=anchor)
        bob_data = list_body_metrics(conn, "bob", days=30, today=anchor)
        assert alice_data["summary"]["count"] == 1
        assert alice_data["summary"]["latestWeightKg"] == 60.0
        assert bob_data["summary"]["count"] == 1
        assert bob_data["summary"]["latestWeightKg"] == 85.0

        assert delete_body_metric(conn, "alice", "2026-12-14") is True
        assert list_body_metrics(conn, "alice", days=30, today=anchor)["summary"]["count"] == 0
        assert list_body_metrics(conn, "bob", days=30, today=anchor)["summary"]["count"] == 1
    finally:
        conn.close()


def test_rolling_7d_average_and_deltas() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        ensure_metrics_table(conn)
        anchor = date(2026, 12, 15)
        upsert_body_metric(conn, "u1", (anchor - timedelta(days=30)).isoformat(), weight_kg=82.0)
        upsert_body_metric(conn, "u1", (anchor - timedelta(days=7)).isoformat(), weight_kg=80.0)
        for idx, w in enumerate([79.0, 78.0, 77.0, 76.0, 75.0, 74.0, 73.0]):
            d = (anchor - timedelta(days=6 - idx)).isoformat()
            upsert_body_metric(conn, "u1", d, weight_kg=w)

        res = list_body_metrics(conn, "u1", days=90, today=anchor)
        dates = [it["date"] for it in res["items"]]
        assert dates == sorted(dates)
        assert res["summary"]["count"] == 9
        assert res["summary"]["latestWeightKg"] == 73.0
        assert res["summary"]["delta7dKg"] == -7.0
        assert res["summary"]["delta30dKg"] == -9.0

        trend_map = {pt["date"]: pt["avgWeightKg"] for pt in res["summary"]["trend7d"]}
        assert trend_map[anchor.isoformat()] == 76.0
        assert trend_map[(anchor - timedelta(days=6)).isoformat()] == 79.5

        short_res = list_body_metrics(conn, "u1", days=7, today=anchor)
        assert short_res["summary"]["count"] == 7
        assert short_res["summary"]["delta7dKg"] == -7.0
        assert short_res["summary"]["delta30dKg"] == -9.0
    finally:
        conn.close()


def test_empty_and_fat_only_summary() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        ensure_metrics_table(conn)
        anchor = date(2026, 12, 15)
        empty = list_body_metrics(conn, "u1", days=30, today=anchor)
        assert empty["items"] == []
        assert empty["summary"] == {
            "latestWeightKg": None,
            "delta7dKg": None,
            "delta30dKg": None,
            "trend7d": [],
            "count": 0,
        }
        upsert_body_metric(conn, "u1", "2026-12-15", body_fat=15.0)
        fat_only = list_body_metrics(conn, "u1", days=30, today=anchor)
        assert fat_only["summary"]["count"] == 1
        assert fat_only["summary"]["latestWeightKg"] is None
        assert fat_only["summary"]["trend7d"] == []
    finally:
        conn.close()


def test_validation_boundaries() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        ensure_metrics_table(conn)
        for fn in (
            lambda: upsert_body_metric(conn, "u1", "2026-12-15"),
            lambda: upsert_body_metric(conn, "u1", "20261215", weight_kg=70.0),
            lambda: upsert_body_metric(conn, "u1", "2026-02-30", weight_kg=70.0),
            lambda: upsert_body_metric(conn, "u1", "2026-12-03", weight_kg=19.99),
            lambda: upsert_body_metric(conn, "u1", "2026-12-03", weight_kg=300.01),
            lambda: upsert_body_metric(conn, "u1", "2026-12-06", body_fat=1.99),
            lambda: upsert_body_metric(conn, "u1", "2026-12-06", body_fat=70.01),
            lambda: upsert_body_metric(conn, "u1", "2026-12-08", weight_kg=70.0, note="a" * 201),
            lambda: list_body_metrics(conn, "u1", days=6),
            lambda: list_body_metrics(conn, "u1", days=3651),
        ):
            try:
                fn()
            except ValueError:
                pass
            else:
                raise AssertionError("expected ValueError")
    finally:
        conn.close()


def test_defaults_and_whitelist_filtering() -> None:
    assert normalize_modules() == DEFAULT_MODULES
    assert normalize_modules(None) == DEFAULT_MODULES
    dirty = {"muscles": False, "aiCoach": True, "unknownFlag": True, "timer": "yes", "rpe": 0}
    normalized = normalize_modules(dirty)
    assert normalized["muscles"] is False
    assert normalized["aiCoach"] is True
    assert normalized["timer"] is True
    assert normalized["rpe"] is True
    assert "unknownFlag" not in normalized


def test_incremental_merge_preserves_unpatched_keys() -> None:
    current = {"muscles": False, "heatmap": False, "aiCoach": True}
    merged = normalize_modules(current, {"heatmap": True, "bodyWeight": False})
    assert merged["muscles"] is False
    assert merged["aiCoach"] is True
    assert merged["heatmap"] is True
    assert merged["bodyWeight"] is False
    assert merged["timer"] is True


def test_strict_validation_rejects_unknown_or_non_bool() -> None:
    assert validate_modules_patch({"timer": False}) == {"timer": False}
    for bad in ({"unknown": True}, {"timer": 1}):
        try:
            validate_modules_patch(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")


if __name__ == "__main__":
    unittest.main()
