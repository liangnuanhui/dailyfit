#!/usr/bin/env python3
"""一次性把遗留 ``store.json`` 导入 SQLite。

线上部署**不需要**跑它——``load_store`` 首次加载（空库）会自动导入种子 JSON。
这个脚本给两种场景用：本地做验收对比（见 ``diff_render.py``），以及从备份恢复
到一个新库。

    python3 scripts/import_store_to_sqlite.py store.json [--db data/forgeboard.db] [--force]

目标 DB 非空且未给 ``--force`` 时拒绝执行，防止手滑覆盖既有数据。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.migrations import run_migrations
from app.models import merge_defaults, DB_PATH


def import_json(json_path: Path, db_path: Path, force: bool = False) -> dict:
    """导入 ``json_path`` 到 ``db_path``，返回各表计数与最终版本号。

    管道与 ``models.load_store`` 一致：读 JSON → ``merge_defaults`` →
    ``run_migrations`` → 落库。目标库非空且未给 ``force`` 时抛 ``SystemExit``。
    """
    with Path(json_path).open("r", encoding="utf-8") as f:
        raw = json.load(f)
    store = merge_defaults(raw)
    run_migrations(store)

    conn = db.connect(db_path)
    try:
        if not force and db.load_dump(conn) is not None:
            raise SystemExit(
                f"{db_path} 已有数据，未指定 --force 拒绝覆盖"
            )
        with conn:
            db.dump_store(conn, store)
    finally:
        conn.close()

    return {
        "videos": len(store["library"]["videos"]),
        "playlists": len(store["library"]["playlists"]),
        "tracks": len(store["tracks"]),
        "days": len(store["days"]),
        "version": store["version"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("store_json", nargs="?", default="data/store.json")
    ap.add_argument("--db", default=str(DB_PATH), help="目标 SQLite 数据库路径")
    ap.add_argument("--force", action="store_true", help="允许覆盖非空的目标库")
    args = ap.parse_args(argv)

    stats = import_json(Path(args.store_json), Path(args.db), force=args.force)
    print(
        f"导入完成：videos={stats['videos']} playlists={stats['playlists']} "
        f"tracks={stats['tracks']} days={stats['days']} version={stats['version']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
