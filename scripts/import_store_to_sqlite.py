#!/usr/bin/env python3
"""一次性把遗留 ``store.json`` 导入 SQLite。

线上部署**不需要**跑它——``load_store`` 首次加载（空库）会自动导入种子 JSON。
这个脚本给两种场景用：本地做验收对比（见 ``diff_render.py``），以及从备份恢复
到一个新库。

    python3 scripts/import_store_to_sqlite.py store.json [--db data/forgeboard.db] [--force]

目标 DB 非空且未给 ``--force`` 时拒绝执行，防止手滑覆盖既有数据。导入成功后
会把 store 镜像写到 DB 同目录的 ``store.json``，免得恢复完镜像还停在恢复前。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.migrations import run_migrations
from app.models import merge_defaults, DB_PATH, _disk_mirror_sha, _mirror_bytes


def _write_mirror(data: bytes, path: Path) -> None:
    """把镜像字节原子地写到 ``path``（写临时文件再 os.replace，绝不留半个文件）。

    和 ``models._write_mirror`` 是同一套写法，但目标路径由调用方给：那个函数绑死
    了 ``models.STORE_PATH`` 全局，导到 scratch 库时会去改真实 ``data/``。字节本
    身则复用 ``models._mirror_bytes``——指纹算的是这串字节，两边必须一模一样，
    否则导入出来的库一启动就被判成陈旧。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def import_json(json_path: Path, db_path: Path, force: bool = False) -> dict:
    """导入 ``json_path`` 到 ``db_path``，返回各表计数与最终版本号。

    管道与 ``models.load_store`` 一致：读 JSON → ``merge_defaults`` →
    ``run_migrations`` → 落库。目标库非空且未给 ``force`` 时抛 ``SystemExit``。

    落库成功后还会把 store 刷到 ``db_path`` 同目录的 ``store.json``：镜像永远
    躺在 DB 旁边。少了这一步，``--force`` 恢复完真实库之后 ``data/store.json``
    还留着恢复前的内容，而 ``load_store`` 不会刷它（镜像只在迁移或空库时重写），
    ``backup_store.sh`` 又按内容去重，于是陈旧镜像会被当成「没变化」静默备份。

    镜像的 sha256 同时记进库里（``mirror_sha``），所以 ``--force`` 恢复出来的库
    一启动就是自洽的：``models.check_mirror_freshness`` 会走「指纹相等」这条正
    路，而不是靠「老库没有指纹」的兼容豁免蒙混过关。
    """
    db_path = Path(db_path)
    with Path(json_path).open("r", encoding="utf-8") as f:
        raw = json.load(f)
    store = merge_defaults(raw)
    run_migrations(store)

    mirror_path = db_path.parent / "store.json"
    data = _mirror_bytes(store)
    sha = hashlib.sha256(data).hexdigest()
    # prev 记的是「落库这一刻磁盘上的镜像」，与 models.save_store 同一套语义。
    on_disk = _disk_mirror_sha(mirror_path)

    conn = db.connect(db_path)
    try:
        if not force and db.load_dump(conn) is not None:
            raise SystemExit(
                f"{db_path} 已有数据，未指定 --force 拒绝覆盖"
            )
        with conn:
            db.dump_store(conn, store)
            db.write_mirror_sha(conn, sha, on_disk)
    finally:
        conn.close()

    _write_mirror(data, mirror_path)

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
