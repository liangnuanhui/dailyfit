"""渲染快照：把 store 渲染成稳定的行列表，用于新旧数据层的逐行 diff 验收。

用法：
    python3 scripts/diff_render.py data/store.json            # 打印渲染行
    python3 scripts/diff_render.py store.json --db fb.db      # JSON 渲染 vs SQLite 渲染逐行对比
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.migrations import run_migrations
from app.schedule import build_schedule, review_months, review_weeks, track_progress


def render_lines(store: dict) -> list[str]:
    sched = build_schedule(store)
    lines: list[str] = []
    for row in sched:
        main = row.get("main") or {}
        mains = "; ".join(
            "/".join(str(x) for x in (
                m.get("trackId"), m.get("scheduledVideoId"),
                (m.get("video") or {}).get("title"), m.get("label"),
            ))
            for m in row.get("mains") or []
        )
        extras = "; ".join(
            "/".join(str(x) for x in (e.get("id"), e.get("title"), e.get("durationSec")))
            for e in row.get("extras") or []
        )
        lines.append("|".join(str(x) for x in (
            row.get("date"), row.get("dateLabel"), row.get("kind"), row.get("status"),
            row.get("restReason"), row.get("trackId"), row.get("trackName"),
            row.get("scheduledVideoId"), row.get("overridden"), row.get("consumesTrack"),
            row.get("fromHistory"), main.get("id"), main.get("title"), main.get("url"),
            main.get("durationSec"), mains, row.get("coursesConsumed"), extras,
            row.get("extrasOnly"), row.get("completed"), row.get("completedAt"),
            row.get("note"), row.get("shiftSchedule"), row.get("displayLabel"),
        )))
    for tid, prog in track_progress(store, sched).items():
        nxt = prog.get("next") or {}
        lines.append("|".join(str(x) for x in (
            "progress", tid, prog.get("name"), prog.get("queueLen"), prog.get("historyCount"),
            prog.get("completedCount"), prog.get("remaining"), prog.get("totalCount"),
            prog.get("percent"), nxt.get("date"),
        )))
    for wk in review_weeks(store, 12, sched):
        lines.append("|".join(str(x) for x in (
            "week", wk.get("weekStart"), wk.get("weekEnd"), wk.get("label"),
            wk.get("sessions"), wk.get("mainSessions"), wk.get("durationSec"),
        )))
    for mo in review_months(store, 12, sched):
        lines.append("|".join(str(x) for x in (
            "month", mo.get("start"), mo.get("end"), mo.get("label"),
            mo.get("sessions"), mo.get("mainSessions"), mo.get("durationSec"),
        )))
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("store_json")
    ap.add_argument("--db", help="同时渲染 SQLite 并与 JSON 渲染逐行对比")
    args = ap.parse_args(argv)

    data = json.loads(Path(args.store_json).read_text(encoding="utf-8"))
    run_migrations(data)
    old_lines = render_lines(data)

    if not args.db:
        print("\n".join(old_lines))
        return 0
    raise NotImplementedError("--db 对比在 SQLite 数据层落地后接上（见计划 Task 4）")


if __name__ == "__main__":
    raise SystemExit(main())
