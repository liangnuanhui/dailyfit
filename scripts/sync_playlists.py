#!/usr/bin/env python3
"""每月检查一次：片库里的片单和 YouTube 上现在的样子对不对得上（P7 spec §3.5 ①）。

跑在 VPS 的 cron 上，和每日备份（`scripts/backup_store.sh`，`17 4 * * *`）**同一套
路子**：一个独立的脚本 + 一行 crontab。**不在应用进程里加定时器**——备份那条链路
2026-08-26 教过一次，一个会坏的链路不该驮着另一件必须发生的事。

---------------------------------------------------------------------------
## 装进 cron（**上线是 CD 和用户的事，这个脚本自己不装任何东西**）

先只跑 dry-run，看清楚它打算改什么：

    /opt/forgeboard/scripts/sync_playlists.py

看过了、认可了，再加这一行（每月 1 号 4:47，和 4:17 的备份错开半小时）：

    crontab -e
    47 4 1 * * /opt/forgeboard/scripts/sync_playlists.py --apply \
      >> /var/log/forgeboard-sync.log 2>&1

**默认行为是安全的**：不带 `--apply` 就一个字节都不写。这是刻意的——本脚本是整个
仓库里唯一会从 `videoIds` 里删东西的自动任务（spec §6.1），默认值必须是「只报告」。

需要在容器里跑（`YOUTUBE_API_KEY` 在容器的环境里）时：

    docker compose -f /opt/forgeboard/docker-compose.yml exec -T app \
      python3 scripts/sync_playlists.py --apply

---------------------------------------------------------------------------
## 两条工程硬约束，这个脚本的形状就是它们

**① 慢调用不能在锁里。** 所以是**两段式**，和 `app/api/library.py` 的
`_import` / `_import_write` 逐字同一个形状：

    第一段（锁外）：把**所有**用户、**所有**片单的新内容联网拿全，攒在内存里
    第二段（锁内）：每个用户 `load_store()` → 写一次 → `save_store()`

交接文档 §8 记着一次「50 个视频握着锁 200 秒、整站冻结三分半」。这个脚本在 VPS 上
和 web 进程**共用同一个 `data/forgeboard.db`**，但不共用 `models.store_lock()`
（那是进程内的 `threading.RLock`）——所以第二段越短越好：SQLite 自己的写锁是这里
唯一的互斥，一次长事务会把线上的每一次 PATCH 堵在门外。

**② 失败要能看见。** 每个片单的失败都写进 `playlists[pid].lastSync`（`ok: false`
+ 一句原因）、打进 stdout、并让整个脚本以非零退出。cron 只认退出码——安静地
exit 0 就等于静默跳过一个月，这一期明确要避免的就是这件事。

---------------------------------------------------------------------------
## 为什么不通过 HTTP 打 `/api/library/sync`

那条路由要鉴权，而会话只活在 web 进程的内存里（交接文档 §8「`_SESSIONS` 不持久
化」）。cron 拿不到会话，只能配一个长期口令或者开一个后门。直接开库是更小的面：
这个脚本和 `scripts/backup_store.sh` 一样，是**运维工具**，不是第二个客户端。
同步的逻辑一份（`app/sync_playlists.py`），两个调用方共用。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, models  # noqa: E402
from app.boot import guard_store_freshness  # noqa: E402
from app.providers import ParseError, parse_url, playlist_url  # noqa: E402
from app.sync_playlists import (  # noqa: E402
    SyncError,
    bili_auto_enabled,
    bulk_removal_limit,
    fetch_bili_source,
    plan_sync,
    record_failure,
    sync_playlist,
)


def all_user_ids(db_path: Path) -> list[str]:
    """库里每一个用户，owner 排第一。

    **不只 owner**：P3-B/C 之后真的会有第二个人登进来，而他的片单只活在库里。
    「每天准点备份一个人的数据，另一个人的从来没备过」那笔债（交接文档 §8）
    正是从这种「只管 owner」的循环里长出来的。
    """
    conn = db.connect(db_path)
    try:
        owner = db.ensure_owner(conn)
        rows = conn.execute("SELECT DISTINCT user_id FROM playlists").fetchall()
    finally:
        conn.close()
    ids = [str(r[0]) for r in rows]
    return [owner, *[u for u in ids if u != owner]]


def fetch_all(
    db_path: Path, users: list[str]
) -> tuple[dict[tuple[str, str], dict], list[tuple[str, str, str]]]:
    """**第一段：锁外把所有片单的新内容联网拿全。**

    返回 `({(user_id, pid): parsed}, [(user_id, pid, 失败原因)])`。
    这里一次 `save_store` 都不做，所以它慢多久都不影响线上。

    （`load_store` 本身不是纯读——空库会导入 legacy JSON、有待跑的迁移会落库、
    镜像文件不存在会补刷一份。健康的线上库上这三条都不成立，所以 dry-run 在它上面
    确实一个字节都不写；这和 web 进程每次 `GET /api/state` 做的是同一件事。）
    """
    got: dict[tuple[str, str], dict] = {}
    failures: list[tuple[str, str, str]] = []
    owner_id = models.owner_user_id(db_path)
    for user_id in users:
        store = models.load_store(user_id, db_path)
        playlists = ((store.get("library") or {}).get("playlists") or {})
        for pid, playlist in playlists.items():
            if pid.startswith("custom:"):
                continue
            bili_source = pid.startswith("bili:")
            if bili_source and not bili_auto_enabled(user_id, owner_id):
                continue
            url = playlist.get("url") or playlist_url(pid)
            if not url:
                failures.append((user_id, pid, "这个片单没有可以再打开的链接"))
                continue
            try:
                got[(user_id, pid)] = fetch_bili_source(pid, url) if bili_source else parse_url(url)
            except ParseError as e:
                failures.append((user_id, pid, str(e) or "解析失败"))
    return got, failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true",
                    help="真的写库。不给就是 dry-run（只报告，一个字节都不写）")
    ap.add_argument("--allow-bulk-removals", action="store_true",
                    help="放行「一次移除超过上限」的片单。默认拒绝写这种计划")
    ap.add_argument("--db", default=None, help="库的路径，默认 app/models.DB_PATH")
    args = ap.parse_args(argv)

    db_path = Path(args.db) if args.db else models.DB_PATH
    if not db_path.exists():
        print(f"ERROR: {db_path} 不存在", file=sys.stderr)
        return 1

    mode = "写库" if args.apply else "dry-run（只报告，不写）"
    print(f"== 片单同步检查 · {mode} · {db_path}")

    # 陈旧库防呆必须早于任何 load_store（交接文档 §4）。这个脚本和 app 共用同一份
    # `data/`，跳过它就等于绕开那道闸。
    if args.db is None:
        guard_store_freshness()

    users = all_user_ids(db_path)
    print(f"用户 {len(users)} 个")

    # ---- 第一段：锁外联网 ----
    fetched, failures = fetch_all(db_path, users)

    exit_code = 0
    changes = 0

    # ---- 第二段：进锁写一次 ----
    for user_id in users:
        mine = {pid: parsed for (u, pid), parsed in fetched.items() if u == user_id}
        my_failures = [(p, why) for u, p, why in failures if u == user_id]
        if not mine and not my_failures:
            continue
        with models.store_lock():
            store = models.load_store(user_id, db_path)
            dirty = False
            for pid, parsed in sorted(mine.items()):
                try:
                    plan = plan_sync(store, pid, parsed)
                except SyncError as e:
                    print(f"  FAIL {pid}: {e}")
                    exit_code = 1
                    if args.apply and record_failure(store, pid, str(e)) is not None:
                        dirty = True
                    continue
                report(plan)
                # 官方序号也算一次要写的东西（`plan["changed"]` 只说内容变没变）：
                # 线上 81 条里 0 条有值，第一次同步就是来补它的。
                if not (plan["changed"] or plan["reindexed"]):
                    continue
                if plan["changed"]:
                    changes += 1
                limit = bulk_removal_limit(
                    len(store["library"]["playlists"][pid].get("videoIds") or []))
                if plan["bulkRemoval"] and not args.allow_bulk_removals:
                    print(f"    ！这次要移除 {len(plan['removed'])} 节，超过一次 {limit} 节"
                          "的上限，**不写**。确认没问题再加 --allow-bulk-removals")
                    exit_code = 1
                    continue
                if args.apply:
                    sync_playlist(store, pid, parsed)
                    dirty = True
            for pid, why in my_failures:
                print(f"  FAIL {pid}: {why}")
                exit_code = 1
                if args.apply and record_failure(store, pid, why) is not None:
                    dirty = True
            if dirty:
                models.save_store(store, user_id, db_path)

    if not args.apply:
        print(f"\n== dry-run 结束：{changes} 个片单有差异，**一个字节都没写**")
        print("   看过了、认可了，再加 --apply")
    else:
        print(f"\n== 写完：{changes} 个片单有差异")
    if exit_code:
        print("== 有片单检查失败，见上面的 FAIL 行（片库里那行「上次检查」也记了）")
    return exit_code


def report(plan: dict) -> None:
    pid = plan["playlistId"]
    head = f"  {plan['name']} ({pid}) · 现在 {plan['total']} 节"
    if not plan["changed"]:
        print(f"{head} · 内容和 YouTube 一致"
              + (f"（官方序号要补 {plan['reindexed']} 条）" if plan["reindexed"] else ""))
        return
    print(head)
    if plan["titleChanged"]:
        print(f"    片单改名: {plan['titleFrom']!r} -> {plan['title']!r}")
    for row in plan["added"]:
        print(f"    + 新增 {row['id']} {row['title'][:60]!r}")
    for row in plan["removed"]:
        print(f"    - 移除 {row['id']} {row['title'][:60]!r}  （YouTube 上已经没有了）")
    for row in plan["recorded"]:
        print(f"    ? 补记录 {row['id']} {row['title'][:60]!r}"
              "  （在片单里、片库里以前没有记录）")
    for row in plan["updated"]:
        if "titleTo" in row:
            print(f"    ~ 标题 {row['id']}: {row['titleFrom'][:40]!r}"
                  f" -> {row['titleTo'][:40]!r} (Day {row.get('dayLabelTo')})")
        if "durationTo" in row:
            print(f"    ~ 时长 {row['id']}: {row['durationFrom']} -> {row['durationTo']}")
    if plan["reindexed"]:
        print(f"    · 官方序号 playlistIndex 写 {plan['reindexed']} 条（**不用来排课**）")


if __name__ == "__main__":
    raise SystemExit(main())
