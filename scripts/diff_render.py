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
from app.schedule import (
    build_schedule,
    playlist_progress,
    review_months,
    review_weeks,
)


def render_lines(store: dict, build=build_schedule) -> list[str]:
    sched = build(store)
    lines: list[str] = []
    for row in sched:
        main = row.get("main") or {}
        mains = "; ".join(
            "/".join(str(x) for x in (
                m.get("playlistId"), (m.get("video") or {}).get("id"),
                (m.get("video") or {}).get("title"), m.get("label"),
            ))
            for m in row.get("mains") or []
        )
        extras = "; ".join(
            "/".join(str(x) for x in (e.get("id"), e.get("title"), e.get("durationSec")))
            for e in row.get("extras") or []
        )
        # P6：`trackId` / `trackName` / `scheduledVideoId` / `consumesTrack` /
        # `coursesConsumed` / `shiftSchedule` 随轨道删了，换成 `playlistId` / `playlistName`
        # / `turns`（这一天在轮转里占几个位置，决定之后轮到哪个片单）。课本身由
        # `main` 的 id 和 `mains` 那一列看着，一节都没少印。
        lines.append("|".join(str(x) for x in (
            row.get("date"), row.get("dateLabel"), row.get("kind"), row.get("status"),
            row.get("restReason"), row.get("playlistId"), row.get("playlistName"),
            row.get("overridden"), row.get("turns"),
            main.get("id"), main.get("title"), main.get("url"),
            main.get("durationSec"), mains, extras,
            row.get("extrasOnly"), row.get("completed"), row.get("completedAt"),
            row.get("note"), row.get("displayLabel"),
        )))
    # P5-A3 起这里还有每条轨道一行 `progress|…`（计划页的课表状态），P6 随轨道删了。
    # 「练到哪了」一直在下面的 `playlist|…` 行上；P6 给它加了 `following` 一列。
    for card in playlist_progress(store, sched):
        lines.append("|".join(str(x) for x in (
            "playlist", card.get("id"), card.get("name"), card.get("following"),
            card.get("round"),
            card.get("done"), card.get("total"), card.get("percent"),
            card.get("completedRounds"),
            ",".join(m.get("id") or "" for m in card.get("missing") or []),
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
