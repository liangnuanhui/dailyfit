from __future__ import annotations

from datetime import date, timedelta

from app.muscles import (
    MUSCLE_IDS,
    MUSCLE_LABELS,
    attach_schedule_muscles,
    day_muscles,
    keywords_to_muscles,
    review_heatmap,
    review_muscles,
)


def _video(
    vid: str,
    title: str = "",
    duration_sec: int | None = 1800,
    keywords: list[str] | None = None,
) -> dict:
    return {
        "id": vid,
        "title": title,
        "durationSec": duration_sec,
        "keywords": list(keywords or []),
    }


def _row(
    d: date,
    *,
    kind: str = "workout",
    completed: bool = True,
    mains: list[dict] | None = None,
    extras: list[dict] | None = None,
) -> dict:
    return {
        "date": d.isoformat(),
        "kind": kind,
        "completed": completed,
        "mains": [
            {"playlistId": "pl1", "playlistName": "主课", "video": v}
            for v in (mains or [])
        ],
        "extras": list(extras or []),
    }


def test_muscle_constants_integrity() -> None:
    assert len(MUSCLE_IDS) == 10
    assert set(MUSCLE_LABELS.keys()) == set(MUSCLE_IDS)
    assert all(isinstance(v, str) and v for v in MUSCLE_LABELS.values())


def test_keywords_single_and_llm_terms() -> None:
    assert keywords_to_muscles(["胸部"]) == {"chest": 1.0}
    assert keywords_to_muscles(["深层核心", "腹肌", "核心"]) == {"core": 1.0}
    assert keywords_to_muscles(["hiit", "燃脂", "有氧"]) == {"cardio": 1.0}
    assert keywords_to_muscles(["三头", "斜方肌", "glute"]) == {
        "back": 1.0,
        "arms": 1.0,
        "glutes": 1.0,
    }
    assert keywords_to_muscles(["无跳跃", "低冲击", "拉伸", "弹力带", "徒手"]) == {}


def test_keywords_compound_and_full_body_weights() -> None:
    lower = keywords_to_muscles(["下肢"])
    assert lower == {"glutes": 0.5, "quads": 0.6, "hamstrings": 0.5, "calves": 0.3}

    lower_glute = keywords_to_muscles(["下肢", "臀"])
    assert lower_glute["glutes"] == 1.0
    assert lower_glute["quads"] == 0.6

    upper = keywords_to_muscles(["上肢"])
    assert upper == {"chest": 0.5, "back": 0.5, "shoulders": 0.5, "arms": 0.5}

    push = keywords_to_muscles(["推类"])
    assert push == {"chest": 0.6, "shoulders": 0.5, "arms": 0.4}

    full = keywords_to_muscles(["全身"])
    assert len(full) == 9
    assert "cardio" not in full
    assert all(w == 0.4 for w in full.values())


def test_keywords_title_fallback_and_word_boundaries() -> None:
    res = keywords_to_muscles(["无重复", "徒手"], title="20分钟臀腿塑形+核心燃脂")
    assert res["glutes"] == 0.7
    assert res["core"] == 1.0
    assert res["cardio"] == 1.0

    assert keywords_to_muscles([], title="10min Warm-Up Stretch") == {}
    assert keywords_to_muscles([], title="15min Tabata Conditioning") == {"cardio": 1.0}
    assert keywords_to_muscles(["胸部"], title="30分钟练腿") == {"chest": 1.0}


def test_day_muscles_dual_main_and_extras_merge() -> None:
    row = _row(
        date(2026, 12, 16),
        mains=[
            _video("v1", keywords=["下肢", "臀"]),
            _video("v2", keywords=["臀", "核心"]),
        ],
        extras=[
            _video("v3", keywords=["有氧"]),
        ],
    )
    muscles = day_muscles(row, {})
    assert muscles[0] == "glutes"
    assert set(muscles) == {"glutes", "core", "cardio", "quads", "hamstrings", "calves"}
    assert muscles.index("core") < muscles.index("quads")
    assert muscles.index("cardio") < muscles.index("quads")

    row_no_kw = _row(date(2026, 12, 16), mains=[_video("v9", keywords=[])])
    assert day_muscles(row_no_kw, {"v9": {"keywords": ["背", "二头"]}}) == ["back", "arms"]

    schedule = [row]
    attach_schedule_muscles(schedule, {})
    assert schedule[0]["muscles"] == muscles


def test_review_muscles_rest_exclusion_and_future_ignored() -> None:
    today = date(2026, 12, 16)
    schedule = [
        _row(today - timedelta(days=1), kind="rest", completed=False),
        _row(today - timedelta(days=2), kind="workout", completed=False, mains=[_video("v1", keywords=["胸部"])]),
        _row(today - timedelta(days=1), kind="rest", completed=True, extras=[_video("v2", keywords=["核心"])]),
        _row(today + timedelta(days=1), kind="workout", completed=True, mains=[_video("v3", keywords=["背"])]),
    ]
    stats = review_muscles({}, schedule, today)
    assert stats["7d"]["core"] == 1.0
    assert stats["7d"]["chest"] == 0.0
    assert stats["7d"]["back"] == 0.0
    assert stats["volume7d"] == stats["7d"]
    assert stats["volume30d"] == stats["30d"]
    assert stats["labels"] == MUSCLE_LABELS


def test_review_muscles_recovery_48h_and_untrained_over_10d() -> None:
    today = date(2026, 12, 16)
    schedule = [
        _row(today, mains=[_video("v0", keywords=["胸部"])]),
        _row(today - timedelta(days=2), mains=[_video("v2", keywords=["背"])]),
        _row(today - timedelta(days=3), mains=[_video("v3", keywords=["肩膀"])]),
        _row(today - timedelta(days=10), mains=[_video("v10", keywords=["手臂"])]),
        _row(today - timedelta(days=11), mains=[_video("v11", keywords=["臀"])]),
        _row(today - timedelta(days=35), mains=[_video("v35", keywords=["股四头"])]),
    ]
    stats = review_muscles({}, schedule, today)

    assert set(stats["recovery"].keys()) == {"chest", "back"}
    assert stats["recovery"]["chest"]["daysAgo"] == 0
    assert stats["recovery"]["chest"]["hoursAgo"] == 0
    assert stats["recovery"]["back"]["daysAgo"] == 2
    assert stats["recovery"]["back"]["hoursAgo"] == 48

    assert stats["7d"]["chest"] == 1.0
    assert stats["7d"]["shoulders"] == 1.0
    assert stats["7d"]["arms"] == 0.0
    assert stats["30d"]["arms"] == 1.0
    assert stats["30d"]["glutes"] == 1.0
    assert stats["30d"]["quads"] == 0.0

    untrained_by_id = {u["muscle"]: u for u in stats["untrained"]}
    assert "chest" not in untrained_by_id
    assert "back" not in untrained_by_id
    assert "shoulders" not in untrained_by_id
    assert "arms" not in untrained_by_id
    assert untrained_by_id["glutes"]["daysSince"] == 11
    assert untrained_by_id["quads"]["daysSince"] == 35
    assert untrained_by_id["calves"]["daysSince"] is None
    assert untrained_by_id["cardio"]["daysSince"] is None


def test_review_heatmap_cross_year_365_and_levels() -> None:
    today = date(2026, 2, 10)
    start = today - timedelta(days=364)
    schedule = [
        _row(start - timedelta(days=1), mains=[_video("old", duration_sec=3600)]),
        _row(today + timedelta(days=1), mains=[_video("fut", duration_sec=3600)]),
        _row(date(2025, 12, 31), kind="rest", completed=False),
        _row(date(2026, 1, 1), mains=[_video("nodur", duration_sec=None)]),
        _row(date(2026, 1, 2), mains=[_video("m15", duration_sec=900)]),
        _row(date(2026, 1, 3), mains=[_video("m16", duration_sec=960)]),
        _row(date(2026, 1, 4), mains=[_video("m30", duration_sec=1800)]),
        _row(
            date(2026, 1, 5),
            mains=[
                _video("m30a", duration_sec=1800),
                _video("m20b", duration_sec=1200),
            ],
        ),
        _row(
            date(2026, 1, 6),
            mains=[_video("m40", duration_sec=2400)],
            extras=[_video("e15", duration_sec=900)],
        ),
    ]
    cells = review_heatmap({}, schedule, today)
    assert len(cells) == 365
    assert cells[0]["date"] == start.isoformat()
    assert cells[-1]["date"] == today.isoformat()
    by_d = {c["date"]: c for c in cells}
    assert by_d["2025-12-31"]["rest"] is True and by_d["2025-12-31"]["level"] == 0
    assert by_d["2026-01-01"]["completed"] is True and by_d["2026-01-01"]["level"] == 1
    assert by_d["2026-01-02"]["minutes"] == 15 and by_d["2026-01-02"]["level"] == 1
    assert by_d["2026-01-03"]["minutes"] == 16 and by_d["2026-01-03"]["level"] == 2
    assert by_d["2026-01-04"]["minutes"] == 30 and by_d["2026-01-04"]["level"] == 2
    assert by_d["2026-01-05"]["sessions"] == 2 and by_d["2026-01-05"]["level"] == 3
    assert by_d["2026-01-06"]["minutes"] == 55 and by_d["2026-01-06"]["level"] == 4


def test_empty_store_zero_errors() -> None:
    today = date(2026, 12, 16)
    m = review_muscles({}, [], today)
    assert all(v == 0.0 for v in m["7d"].values())
    assert len(m["untrained"]) == 10
    hm = review_heatmap({}, [], today)
    assert len(hm) == 365
    assert all(c["level"] == 0 and c["completed"] is False for c in hm)
