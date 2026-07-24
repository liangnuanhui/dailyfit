"""Export schedule to workout.md."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.models import ROOT
from app.schedule import build_schedule, track_progress


def export_markdown(store: dict[str, Any], path: Path | None = None) -> str:
    path = path or (ROOT / "workout.md")
    schedule = build_schedule(store)
    progress = track_progress(store, schedule)
    settings = store.get("settings", {})
    start = settings.get("startDate", "")
    workouts = [r for r in schedule if r["kind"] == "workout"]
    rests = [r for r in schedule if r["kind"] == "rest"]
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
            lines.append(
                f"| {row['dateLabel']} | — | 休息 · {row.get('restReason') or '休息'} |"
            )
            continue
        main = row.get("main") or {}
        url = main.get("url") or "—"
        kws = " ".join(main.get("keywords") or [])
        label_bits = []
        if row.get("trackName"):
            day = main.get("dayLabel")
            if day is not None:
                label_bits.append(f"{row['trackName']} Day{day}")
            else:
                label_bits.append(row["trackName"])
        title_bit = main.get("title") or ""
        overview = " · ".join([b for b in label_bits if b])
        if kws:
            overview = f"{overview} · {kws}" if overview else kws
        if not overview:
            overview = title_bit[:80]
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
