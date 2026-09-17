"""HTTP-level guards: path traversal, date validation, concurrent writes.

Unlike the other suites these boot a real server, because every bug here lives
in the request shell rather than in the schedule logic.

P2b-1 第二段（下）：脚手架从 `ThreadingHTTPServer(..., server.Handler)` 换成
`tests/boot.py` 里那份共用的 uvicorn `Boot`（spec §13.1）。**断言一条没动**，
只有 `test_bad_date_rejected` 里带 `/` 的那个用例的状态码变了 —— 原因写在那条
测试里。
"""

from __future__ import annotations

import threading
from datetime import date, timedelta

from tests.boot import Boot, seed_one_video


def test_traversal_cannot_escape_static_dir():
    with Boot(seed=seed_one_video) as app:
        for path in (
            "/../../README.md",
            "/../../data/store.json",
            "/../../.env.example",
            "/static/../../README.md",
        ):
            status, body = app.bytes("GET", path)
            assert status in (403, 404), f"{path} leaked: {status} {body[:120]!r}"


def test_static_assets_still_served():
    with Boot(seed=seed_one_video) as app:
        status, body = app.bytes("GET", "/static/app.js")
        assert status == 200, status
        assert b"forgeboard" in body.lower() or len(body) > 1000

        status, _ = app.bytes("GET", "/")
        assert status == 200, status


def test_bad_date_rejected():
    with Boot(seed=seed_one_video) as app:
        for bad in ("not-a-date", "2026-13-01", "2026-02-30", "2026-08"):
            status, _ = app.bytes("PATCH", f"/api/days/{bad}", {"note": "x"})
            assert status == 400, f"{bad} accepted with {status}"

        # `x/../y` 是这一批里唯一带 `/` 的。老壳把整条路径尾巴当日期喂给
        # `parse_iso_date` → ValueError → 400（`app/server.py:427-429`）；新壳里
        # 它压根匹配不上 `/api/days/{date_str}`（路径参数不吃 `/`），落到裸路径
        # 兜底，而那条只注册了 GET → 405。
        # **这条断言守的东西没变**：请求被拒、而且没有凭空造出一个日历永远不读的
        # `days[]` 键。变的只是拒绝的编号，前端从不发这种路径。
        status, _ = app.bytes("PATCH", "/api/days/x/../y", {"note": "x"})
        assert status == 405, f"x/../y accepted with {status}"

        # P5-A：开练日到昨天的日子读出来就是固定好的（只有 `date` + `settled`
        # 两个键，P5 spec §4.1）。要守的是「没凭空造出一个日历不读的键」。
        days = app.store()["days"]
        invented = [d for d, rec in days.items() if set(rec) - {"date", "settled"}]
        assert invented == [], invented


def test_compact_date_is_normalized():
    """Python accepts basic ISO (20260101); it must land under the canonical key."""
    with Boot(seed=seed_one_video) as app:
        status, _ = app.bytes("PATCH", "/api/days/20260101", {"note": "compact"})
        assert status == 200, status
        days = app.store()["days"]
        written = [d for d, rec in days.items() if set(rec) - {"date", "settled"}]
        assert written == ["2026-01-01"], written


def test_good_date_accepted():
    with Boot(seed=seed_one_video) as app:
        status, _ = app.bytes("PATCH", "/api/days/2026-08-01", {"note": "hi"})
        assert status == 200, status
        assert app.store()["days"]["2026-08-01"]["note"] == "hi"


def test_course_count_is_clamped():
    # 并课在已固定的日子上是 409（P5-A），这里测的是夹值，用一个还没到的日子。
    day = (date.today() + timedelta(days=30)).isoformat()
    with Boot(seed=seed_one_video) as app:
        status, _ = app.bytes("PATCH", f"/api/days/{day}", {"courseCount": 99999})
        assert status == 400, f"absurd courseCount accepted: {status}"

        status, _ = app.bytes("PATCH", f"/api/days/{day}", {"courseCount": 3})
        assert status == 200, status
        assert app.store()["days"][day]["courseCount"] == 3


def test_complete_rejects_bad_date():
    with Boot(seed=seed_one_video) as app:
        status, _ = app.bytes("POST", "/api/days/complete", {"date": "nope"})
        assert status == 400, status


def test_concurrent_writes_do_not_lose_updates():
    """Ten dates patched at once must all survive — the read-modify-write race.

    **任何动锁的改动都必须先看这个测试**（spec 附录 A.1）。它守的是全局写锁存在
    的唯一理由：`load → 改 → save` 之间插进另一个人的 `save`，先写的那次就被
    静默抹掉了。换成 FastAPI 之后守的还是同一件事，只是锁由 `@store_guard`
    装饰器加（`app/api/deps.py:98`）。
    """
    with Boot(seed=seed_one_video) as app:
        dates = [f"2026-08-{d:02d}" for d in range(1, 11)]
        errors: list[str] = []

        def patch(date_str: str) -> None:
            status, body = app.bytes("PATCH", f"/api/days/{date_str}", {"note": date_str})
            if status != 200:
                errors.append(f"{date_str} -> {status} {body[:80]!r}")

        threads = [threading.Thread(target=patch, args=(d,)) for d in dates]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert not errors, errors
        days = app.store()["days"]
        missing = [d for d in dates if days.get(d, {}).get("note") != d]
        assert not missing, f"lost updates: {missing}"
