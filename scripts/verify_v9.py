"""P9-A 上线前：在线上库的**副本**上验 v9 迁移不改日历（P9 spec §5.1）。

    .venv/bin/python scripts/verify_v9.py /path/to/copy-of-the.db

逐个用户：旧代码读出来时看到的（旧规则固定过去 + 旧引擎），和新代码读出来时看到的
（跑完迁移、固定好过去 + 新引擎）逐行比。
**只读**：不写库、不写镜像。有一行不同就打印出来、退出码 1——不许上线。
"""
from __future__ import annotations

import argparse
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.legacy_schedule import build_forward_schedule as legacy_build
from app.legacy_schedule import settle_past as legacy_settle_past
from app.migrations import run_migrations
from app.schedule import build_schedule
from app.settle import settle_past
from scripts.diff_render import render_lines


def verify(path: Path) -> list[str]:
    """返回差异描述；空列表 = 每个用户都一致。"""
    conn = db.connect(path)
    try:
        users = [row[0] for row in conn.execute("SELECT id FROM users ORDER BY id")]
        dumps = {uid: db.load_dump(conn, uid) for uid in users}
    finally:
        conn.close()
    problems = []
    for uid, raw in dumps.items():
        if raw is None:
            continue
        old_store = deepcopy(raw)
        legacy_settle_past(old_store)
        old = render_lines(old_store, build=legacy_build)
        store = deepcopy(raw)
        run_migrations(store)
        settle_past(store)
        new = render_lines(store)
        for i, (a, b) in enumerate(zip(old, new), start=1):
            if a != b:
                problems.append(f"{uid} 第 {i} 行\n  旧: {a}\n  新: {b}")
                break
        else:
            if len(old) != len(new):
                problems.append(f"{uid} 行数不同：旧 {len(old)}，新 {len(new)}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("db_copy")
    args = ap.parse_args(argv)
    problems = verify(Path(args.db_copy))
    if problems:
        print("\n".join(problems))
        return 1
    print("OK 每个用户的日历迁移前后逐行一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
