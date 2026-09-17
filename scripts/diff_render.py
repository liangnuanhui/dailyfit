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
            main.get("id"), main.get("title"), main.get("url"),
            main.get("durationSec"), mains, row.get("coursesConsumed"), extras,
            row.get("extrasOnly"), row.get("completed"), row.get("completedAt"),
            row.get("note"), row.get("shiftSchedule"), row.get("displayLabel"),
        )))
    for tid, prog in track_progress(store, sched).items():
        nxt = prog.get("next") or {}
        # P4-F 把整条流水线那套旧口径（historyCount / completedCount / remaining /
        # totalCount）从 payload 里删了，指纹跟着换成按遍那套。P4-F 刻意留下的
        # `percent` 列在 store v6 删了：它当时是这张指纹里唯一看得见
        # `tracks[*].history` 的一列（有一部分历史被前向排期盖掉、不出现在日历行里）。
        # v6 把 history 并成了日记录，那几天的视频、完成状态、备注都在上面的日历行里，
        # 一条都不会被盖掉——这把尺子没有变短，那一列看的东西换到了日历行上。
        # 进度卡页面实际显示的是 `roundPercent`（它一直在这一行里算得出来）。
        lines.append("|".join(str(x) for x in (
            "progress", tid, prog.get("name"), prog.get("queueLen"),
            prog.get("roundCount"), prog.get("roundNumber"),
            prog.get("roundCompletedCount"), prog.get("roundQueueLen"),
            prog.get("roundPercent"), nxt.get("date"),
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

    from app import db, models

    db_path = Path(args.db)
    conn = db.connect(db_path)
    # 渲染的是 owner 的 store：这个脚本比对的就是「线上那个人看到的日历」。
    owner = db.ensure_owner(conn)
    dump = db.load_dump(conn, owner)
    conn.close()
    if dump is None:
        print(f"ERROR {db_path} 是空库（无数据），请先用导入脚本建库", file=sys.stderr)
        sys.exit(1)

    new_lines = render_lines(models.load_store(owner, db_path))
    if len(old_lines) == len(new_lines) and old_lines == new_lines:
        print(f"OK 完全一致（{len(old_lines)} 行）")
        return 0
    for i, (old, new) in enumerate(zip(old_lines, new_lines), start=1):
        if old != new:
            print(f"DIFF 第 {i} 行不一致：\n  JSON:   {old}\n  SQLite: {new}")
            return 1
    print(f"DIFF 行数不一致：JSON {len(old_lines)} 行，SQLite {len(new_lines)} 行")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
