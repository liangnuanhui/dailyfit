"""load_dump 的六个 SELECT 必须落在同一个快照里。

传统隔离模式下 SELECT 走 autocommit：没有显式读事务时，写者只要在两个 SELECT
之间提交，load_dump 就会拼出一个「settings 来自旧快照、days 来自新快照」的撕裂
store。这里用 authorizer 在读 days 表之前精确插入一次写者提交来确定性复现，
authorizer 只挂在读连接上，被测代码一行都不改。
"""

import sqlite3
import tempfile
from pathlib import Path

from app import db


def _store(mark: str, day: str) -> dict:
    return {
        "version": 3,
        "settings": {"mark": mark, "startDate": "2026-07-24"},
        "library": {"videos": {}, "playlists": {}},
        "tracks": {"A": {"id": "A", "name": "FORGE", "queue": [], "cursor": 0}},
        "days": {day: {"date": day, "status": "planned", "note": mark}},
    }


def test_load_dump_reads_one_consistent_snapshot():
    before, after = _store("A", "2026-01-01"), _store("B", "2026-02-02")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fb.db"
        writer = db.connect(path)
        reader = db.connect(path)
        try:
            owner = db.ensure_owner(writer)
            with writer:
                db.dump_store(writer, before, owner)

            fired: list[bool] = []

            def commit_between_selects(action, arg1, arg2, dbname, trigger):
                # 读 days 表是 load_dump 的最后一个 SELECT，此时 settings 已读完
                if action == sqlite3.SQLITE_READ and arg1 == "days" and not fired:
                    fired.append(True)
                    with writer:
                        db.dump_store(writer, after, owner)
                return sqlite3.SQLITE_OK

            reader.set_authorizer(commit_between_selects)
            got = db.load_dump(reader, owner)
            reader.set_authorizer(None)

            assert fired, "authorizer 没被触发，这个测试没有真的交错写入"
            assert got["settings"]["mark"] == "A"
            # 撕裂时这里会是 after 的 days（新快照），与上面的 settings 对不上
            assert got == before, f"读到撕裂 store：{got['days']} / {got['settings']}"

            # 写者确实提交了：新连接看得到 after
            fresh = db.connect(path)
            try:
                assert db.load_dump(fresh, owner) == after
            finally:
                fresh.close()
        finally:
            reader.close()
            writer.close()
