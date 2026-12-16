"""Phase 4 data layer: body metrics (Schema v5) and module switches."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math
import re
import sqlite3
from typing import Any

# Standard module switch whitelist & defaults (reused by schemas.py and plan.py)
DEFAULT_MODULES: dict[str, bool] = {
    "muscles": True,
    "heatmap": True,
    "shareCard": True,
    "timer": True,
    "bodyWeight": True,
    "rpe": True,
    "warmup": True,
    "aiCoach": False,
}
MODULE_KEYS: frozenset[str] = frozenset(DEFAULT_MODULES.keys())

MIN_WEIGHT_KG = 20.0
MAX_WEIGHT_KG = 300.0
MIN_BODY_FAT = 2.0
MAX_BODY_FAT = 70.0
MAX_NOTE_LENGTH = 200
MIN_LIST_DAYS = 7
MAX_LIST_DAYS = 3650

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_CREATE_BODY_METRICS_SQL = """
CREATE TABLE IF NOT EXISTS body_metrics (
    user_id    TEXT NOT NULL,
    date       TEXT NOT NULL,
    weight_kg  REAL,
    body_fat   REAL,
    note       TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, date)
)
"""


def validate_modules_patch(patch: Any) -> dict[str, bool]:
    """Strictly validate a modules patch dict (whitelist keys, bool values)."""
    if not isinstance(patch, dict):
        raise ValueError("modules 必须是 JSON 对象")
    cleaned: dict[str, bool] = {}
    for key, value in patch.items():
        if key not in MODULE_KEYS:
            raise ValueError(f"不认识的模块开关：{key!r}")
        if not isinstance(value, bool):
            raise ValueError(f"模块开关 {key!r} 必须是布尔值")
        cleaned[key] = value
    return cleaned


def normalize_modules(
    current: dict[str, Any] | None = None,
    patch: dict[str, Any] | None = None,
    *,
    strict: bool = False,
) -> dict[str, bool]:
    """Return a normalized modules map with whitelist filtering and incremental merge.

    - Starts from DEFAULT_MODULES.
    - Applies valid whitelisted boolean entries from `current`.
    - Incrementally merges `patch` on top (preserving unpatched keys).
      When `strict=True`, invalid keys or non-bool values in `patch` raise ValueError;
      otherwise they are silently filtered out.
    """
    result = dict(DEFAULT_MODULES)

    if isinstance(current, dict):
        for key, value in current.items():
            if key in MODULE_KEYS and isinstance(value, bool):
                result[key] = value

    if patch is not None:
        if strict:
            validated = validate_modules_patch(patch)
            result.update(validated)
        elif isinstance(patch, dict):
            for key, value in patch.items():
                if key in MODULE_KEYS and isinstance(value, bool):
                    result[key] = value

    return result


def ensure_metrics_table(conn: sqlite3.Connection) -> None:
    """Idempotently create the body_metrics table using conn.execute (safe inside transactions)."""
    conn.execute(_CREATE_BODY_METRICS_SQL)


def _validate_user_id(user_id: str) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("user_id must be a non-empty string")
    return user_id.strip()


def _validate_iso_date(date_str: str) -> date:
    if not isinstance(date_str, str) or not _ISO_DATE_RE.match(date_str):
        raise ValueError(f"日期格式不对（需要 YYYY-MM-DD）：{date_str!r}")
    try:
        return date.fromisoformat(date_str)
    except ValueError as exc:
        raise ValueError(f"无效日期：{date_str!r}") from exc


def _validate_float_range(
    value: Any,
    *,
    field_name: str,
    min_val: float,
    max_val: float,
) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} 必须是数字")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{field_name} 必须是有效数字")
    if num < min_val or num > max_val:
        raise ValueError(f"{field_name} 必须在 {min_val} 到 {max_val} 之间")
    return round(num, 2)


def _validate_note(note: Any) -> str | None:
    if note is None:
        return None
    if not isinstance(note, str):
        raise ValueError("note 必须是字符串")
    if len(note) > MAX_NOTE_LENGTH:
        raise ValueError(f"note 最多 {MAX_NOTE_LENGTH} 个字")
    stripped = note.strip()
    return stripped if stripped else None


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def upsert_body_metric(
    conn: sqlite3.Connection,
    user_id: str,
    date_str: str,
    weight_kg: float | None = None,
    body_fat: float | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Validate and upsert a daily body metric record for a user."""
    uid = _validate_user_id(user_id)
    _validate_iso_date(date_str)

    if weight_kg is None and body_fat is None:
        raise ValueError("体重和体脂率不能同时为空")

    weight_val = _validate_float_range(
        weight_kg,
        field_name="weight_kg",
        min_val=MIN_WEIGHT_KG,
        max_val=MAX_WEIGHT_KG,
    )
    fat_val = _validate_float_range(
        body_fat,
        field_name="body_fat",
        min_val=MIN_BODY_FAT,
        max_val=MAX_BODY_FAT,
    )
    note_val = _validate_note(note)
    updated_at = _utc_now_iso()

    in_tx = conn.in_transaction
    conn.execute(
        """
        INSERT INTO body_metrics (user_id, date, weight_kg, body_fat, note, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, date) DO UPDATE SET
            weight_kg  = excluded.weight_kg,
            body_fat   = excluded.body_fat,
            note       = excluded.note,
            updated_at = excluded.updated_at
        """,
        (uid, date_str, weight_val, fat_val, note_val, updated_at),
    )
    if not in_tx:
        conn.commit()

    return {
        "date": date_str,
        "weightKg": weight_val,
        "bodyFat": fat_val,
        "note": note_val,
        "updatedAt": updated_at,
    }


def delete_body_metric(
    conn: sqlite3.Connection,
    user_id: str,
    date_str: str,
) -> bool:
    """Delete a user's body metric record for the given ISO date. Returns True if deleted."""
    uid = _validate_user_id(user_id)
    _validate_iso_date(date_str)

    in_tx = conn.in_transaction
    cur = conn.execute(
        "DELETE FROM body_metrics WHERE user_id = ? AND date = ?",
        (uid, date_str),
    )
    if not in_tx:
        conn.commit()
    return cur.rowcount > 0


def _find_reference_weight(
    weight_points: list[tuple[date, float]],
    latest_date: date,
    offset_days: int,
    tolerance_days: int = 2,
) -> float | None:
    """Find the weight closest to `latest_date - offset_days` within +/- tolerance_days."""
    target = latest_date - timedelta(days=offset_days)
    best_weight: float | None = None
    best_key: tuple[int, int] | None = None

    for d, w in weight_points:
        if d >= latest_date:
            continue
        diff = abs((d - target).days)
        if diff > tolerance_days:
            continue
        tie_breaker = 0 if d <= target else 1
        key = (diff, tie_breaker)
        if best_key is None or key < best_key:
            best_key = key
            best_weight = w

    return best_weight


def list_body_metrics(
    conn: sqlite3.Connection,
    user_id: str,
    days: int = 90,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """List body metrics in ascending date order with 7-day rolling trend and deltas."""
    uid = _validate_user_id(user_id)
    if isinstance(days, bool) or not isinstance(days, int):
        raise ValueError("days 必须是整数")
    if days < MIN_LIST_DAYS or days > MAX_LIST_DAYS:
        raise ValueError(f"days 必须在 {MIN_LIST_DAYS} 到 {MAX_LIST_DAYS} 之间")

    anchor = today if today is not None else date.today()
    start_date = anchor - timedelta(days=days - 1)
    fetch_start = min(start_date - timedelta(days=6), anchor - timedelta(days=32))

    rows = conn.execute(
        """
        SELECT date, weight_kg, body_fat, note, updated_at
        FROM body_metrics
        WHERE user_id = ? AND date >= ?
        ORDER BY date ASC
        """,
        (uid, fetch_start.isoformat()),
    ).fetchall()

    items: list[dict[str, Any]] = []
    all_weight_points: list[tuple[date, float]] = []
    window_weight_dates: list[date] = []

    for row in rows:
        d_str, w_kg, b_fat, note_val, updated_at = row[0], row[1], row[2], row[3], row[4]
        d_obj = date.fromisoformat(d_str)
        if w_kg is not None:
            all_weight_points.append((d_obj, float(w_kg)))
        if d_obj >= start_date:
            items.append(
                {
                    "date": d_str,
                    "weightKg": float(w_kg) if w_kg is not None else None,
                    "bodyFat": float(b_fat) if b_fat is not None else None,
                    "note": note_val,
                    "updatedAt": updated_at,
                }
            )
            if w_kg is not None:
                window_weight_dates.append(d_obj)

    trend7d: list[dict[str, Any]] = []
    left = 0
    right = 0
    running_sum = 0.0
    n_pts = len(all_weight_points)

    for d_obj in window_weight_dates:
        win_start = d_obj - timedelta(days=6)
        while right < n_pts and all_weight_points[right][0] <= d_obj:
            running_sum += all_weight_points[right][1]
            right += 1
        while left < right and all_weight_points[left][0] < win_start:
            running_sum -= all_weight_points[left][1]
            left += 1
        win_count = right - left
        if win_count > 0:
            trend7d.append(
                {
                    "date": d_obj.isoformat(),
                    "avgWeightKg": round(running_sum / win_count, 2),
                }
            )

    latest_weight_kg: float | None = None
    delta_7d_kg: float | None = None
    delta_30d_kg: float | None = None

    if window_weight_dates:
        latest_date = window_weight_dates[-1]
        for d_obj, w_val in reversed(all_weight_points):
            if d_obj == latest_date:
                latest_weight_kg = round(w_val, 2)
                break

        if latest_weight_kg is not None:
            ref_7d = _find_reference_weight(all_weight_points, latest_date, 7)
            if ref_7d is not None:
                delta_7d_kg = round(latest_weight_kg - ref_7d, 2)

            ref_30d = _find_reference_weight(all_weight_points, latest_date, 30)
            if ref_30d is not None:
                delta_30d_kg = round(latest_weight_kg - ref_30d, 2)

    return {
        "items": items,
        "summary": {
            "latestWeightKg": latest_weight_kg,
            "delta7dKg": delta_7d_kg,
            "delta30dKg": delta_30d_kg,
            "trend7d": trend7d,
            "count": len(items),
        },
    }
