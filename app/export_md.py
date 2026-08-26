"""Export schedule to workout.md."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.models import ROOT
from app.schedule import build_schedule, main_display_label, row_mains, track_progress


def export_markdown(store: dict[str, Any], path: Path | None = None) -> str:
    path = path or (ROOT / "workout.md")
    schedule = build_schedule(store)
    progress = track_progress(store, schedule)
    settings = store.get("settings", {})
    start = settings.get("startDate", "")
    workouts = [r for r in schedule if r["kind"] == "workout"]
    # 休息天数 excludes rest days that carry 加练 — those count as training.
    rests = [r for r in schedule if r["kind"] == "rest" and not r.get("extrasOnly")]
    end_label = schedule[-1]["dateLabel"] if schedule else "—"

    lines = [
        "# 健身记录",
        "",
        f"> 由 ForgeBoard 导出 · 起始 {start}  ",
        f"> 训练 **{len(workouts)}** 节 + 休息 **{len(rests)}** 天"
        + (f" · 至 **{end_label}**" if schedule else ""),
        "",
        "## 进度",
        "",
        "| Track | 名称 | 已完成 | 剩余 |",
        "| --- | --- | --- | --- |",
    ]
    for tid, p in progress.items():
        lines.append(
            f"| {tid} | {p['name']} | {p['completedCount']} | {p['remaining']} |"
        )

    lines += [
        "",
        "## 排期表",
        "",
        "| 日期 | 视频链接 | 概述 |",
        "| --- | --- | --- |",
    ]

    for row in schedule:
        if row["kind"] == "rest":
            if row.get("extrasOnly"):
                overview = "加练日 · 主课顺延" if row.get("shiftSchedule") else "加练日 · 跳过主课"
                overview += f" · +加练×{len(row.get('extras') or [])}"
            else:
                overview = f"休息 · {row.get('restReason') or '休息'}"
            lines.append(f"| {row['dateLabel']} | — | {overview} |")
            continue
        mains = row_mains(row)
        main = row.get("main") or {}
        # 并课 days hold several courses; list every link and label.
        url = " ".join((m.get("video") or {}).get("url") or "—" for m in mains) or "—"
        labels = [m.get("label") or "" for m in mains if m.get("label")]
        label = " + ".join(labels) or row.get("displayLabel") or main_display_label(row)
        kws = " ".join(main.get("keywords") or [])
        if kws and len(mains) <= 1:
            overview = f"{label} · {kws}" if label else kws
        else:
            overview = label or (main.get("title") or "")[:80]
        if row.get("completed"):
            overview = f"✓ {overview}"
        extras = row.get("extras") or []
        if extras:
            overview += f" · +加练×{len(extras)}"
        lines.append(f"| {row['dateLabel']} | {url} | {overview} |")

    lines += [
        "",
        "---",
        "",
        "## 备注",
        "",
        "- 本文件由应用导出；请以应用内数据为准。",
        "",
    ]
    text = "\n".join(lines)
    path.write_text(text, encoding="utf-8")
    return text
