#!/usr/bin/env bash
#
# 每日备份 data/forgeboard.db。跑在 VPS 上，由 cron 调用：
#
#   crontab -e
#   17 4 * * * /opt/forgeboard/scripts/backup_store.sh >> /var/log/forgeboard-backup.log 2>&1
#
# 为什么独立于 CD：备份本来挂在部署脚本里，2026-08-26 CD 卡住之后备份跟着停了
# 8 天。备份不能依赖另一条会坏的链路。
#
# 内容没变就不再存一份，所以「几天没练」不会堆出一串一模一样的文件。
#
# ---------------------------------------------------------------------------
# 为什么备的是 .db 而不再是 store.json（P3-A / P3-B 之后）
#
# 事实源是 SQLite，`data/store.json` 只是每次写库后刷新的镜像，而且 P3-A 裁定
# 它**只镜 owner 一个人**（`app/models.py` 的 `_is_owner`）。P3-B/P3-C 上线
# Google / GitHub 登录之后，真实的第二个用户能登进来了 —— 他的训练记录只活在
# 库里，那份 JSON 里一个字都没有。继续备 JSON 等于「每天准点备份一个人的数据，
# 另一个人的从来没备过」，而日志一片安静。
#
# 文件名保持 backup_store.sh 不变：VPS 上的 crontab 写死了这个路径，改名就多一
# 步容易忘的运维动作；「store」在本项目里指的是数据本身，库现在就是数据。
#
# 为什么不用 cp：库跑在 WAL 模式（`app/db.py` 的 `PRAGMA journal_mode=WAL`），
# cron 跑备份的时候服务是活着的 —— 刚提交的几天记录往往还只在 `-wal` 里，`cp`
# 只搬主库文件，那几天就静静消失。`sqlite3 .backup` 走正常读事务，看得见已提交
# 的 WAL 内容。`.github/workflows/deploy.yml` 的预部署快照同理。
#
# 为什么先检查 sqlite3 在不在：一个「跑完了、日志好看、备份目录是空的」脚本，
# 正是上面那笔债的形状。宁可当天在 cron 日志里响，也不要等到需要恢复数据的那天
# 才发现三个月没有备份。

set -euo pipefail

APP_DIR="${FORGEBOARD_DIR:-/opt/forgeboard}"
DB="${APP_DIR}/data/forgeboard.db"
DEST="${FORGEBOARD_BACKUP_DIR:-/opt/forgeboard-backups}"
KEEP_DAYS="${FORGEBOARD_BACKUP_KEEP_DAYS:-30}"

ts() { date '+%Y-%m-%d %H:%M:%S'; }

# 最新的一份日常备份（没有就是空串）。去重拿它当基准，清理拿它当「不许删的那
# 一份」，两处必须看到同一个文件，所以只有这一个定义。
#
# 排除 `-wal` / `-shm`：`.backup` 自己不留附属文件，但只要有人拿 sqlite3 CLI 看
# 过备份，备份从源库继承来的 WAL 模式就会在旁边长出 0 字节的
# `forgeboard.db.daily-<ts>-wal`，而且 mtime 比备份本身新 —— 正好被 `ls -1t` 挑
# 成「最新一份」。拿一个 0 字节文件当去重基准只是白存一份（方向安全），当成
# 「不许删的那一份」就要命了。
newest_daily() {
  find "$DEST" -maxdepth 1 -name 'forgeboard.db.daily-*' \
    ! -name '*-wal' ! -name '*-shm' -print0 \
    | xargs -0 -r ls -1t 2>/dev/null | head -n1 || true
}

# 绝不静默降级：没有 sqlite3 就没有一致性快照，这时候「跳过」比报错危险得多。
if ! command -v sqlite3 >/dev/null 2>&1; then
  echo "$(ts) ERROR: 找不到 sqlite3 命令，无法拍一致性快照（apt-get install -y sqlite3）"
  exit 1
fi

if [ ! -f "$DB" ]; then
  echo "$(ts) ERROR: $DB 不存在"
  exit 1
fi

mkdir -p "$DEST"

# 先落到临时文件，验过了才改名进备份目录。半份快照绝不能长得像一份备份。
tmp=""
cleanup() { [ -n "$tmp" ] && rm -f "$tmp" "$tmp-wal" "$tmp-shm"; return 0; }
trap cleanup EXIT
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM
tmp="$(mktemp "${DEST}/.forgeboard.db.tmp.XXXXXX")"

if ! sqlite3 "$DB" ".backup '$tmp'"; then
  echo "$(ts) ERROR: sqlite3 .backup 失败（库被锁？磁盘满？），已有备份原样保留"
  exit 1
fi

# 验的是**快照**不是源库：要回答的问题是「这份文件将来能不能用来恢复」。
# 没通过就整份丢掉、非零退出，**一份已有备份都不许删、不许盖** —— 库坏掉的那
# 天，昨天那份好备份是唯一的救命稻草（老脚本「坏 JSON 别盖掉好备份」同一意图）。
# `|| true`：库坏掉时 sqlite3 自己 exit 11，而它那一行诊断（"database disk image
# is malformed"…）正是运维要看的东西。让 pipefail 把它换成一句通用文案，等于把
# 「坏在哪」这个信息扔了。
check="$(sqlite3 "$tmp" 'PRAGMA integrity_check;' 2>&1 | head -n1 || true)"
[ -n "$check" ] || check="sqlite3 一个字都没输出"
if [ "$check" != "ok" ]; then
  echo "$(ts) ERROR: 快照没通过 integrity_check（${check}），丢弃，不动任何已有备份"
  exit 1
fi

# `.backup` 本身不留附属文件，但上面那次校验开了一个连接，而快照从源库继承了
# WAL 模式，于是长出 `-wal`（0 字节）和 `-shm`。两个都不含数据，收拾掉 ——
# 否则每天跑一次就在备份目录里留两坨垃圾，一年 730 个。
rm -f "$tmp-wal" "$tmp-shm"

latest="$(newest_daily)"

# 源库没被改动过时，重复 .backup 的输出是字节稳定的，所以 cmp 认得出「这几天
# 没练」；改一行数据它就变。
if [ -n "$latest" ] && cmp -s "$tmp" "$latest"; then
  rm -f "$tmp"; tmp=""
  echo "$(ts) unchanged since $(basename "$latest") — skipped"
else
  base="${DEST}/forgeboard.db.daily-$(date +%Y%m%d-%H%M%S)"
  # 文件名只到秒。手动跑一次紧接着 cron 又跑，就会撞名并悄悄覆盖上一份。
  target="$base"; n=1
  while [ -e "$target" ]; do target="${base}-${n}"; n=$((n + 1)); done
  mv "$tmp" "$target"; tmp=""
  # 第二道：mktemp 建出来就是 0600、mv 保留权限，所以今天这行是冗余的——冗余的
  # 是它，不是那个性质。备份是整个库（所有用户的训练记录），同机器上的别人一个
  # 字节都不该读到。哪天有人把 mktemp+mv 简化成「直接写 target」，这行就是唯一
  # 挡住 0644 / 0666 的东西。
  chmod 600 "$target"
  echo "$(ts) saved $(basename "$target") ($(wc -c < "$target" | tr -d ' ') bytes)"
fi

# 收走上一次运行被 SIGKILL / OOM killer / 断电打断时留下的临时文件。trap 抓不到
# SIGKILL —— 那是内核的事，不是这里能补的；能补的是「后来没人收拾」：每个孤儿都
# 是一份完整的库拷贝，4:17 反复被 OOM 打断就会静静把磁盘塞满，而它开头那个点让
# 它同时从下面 `total:` 的统计里消失，日志上一片正常。
#
# 阈值是「至少一整天没动过」，不是 KEEP_DAYS：
#   * 不能更短。同时跑的另一个进程（手动跑一次撞上 cron）正在写它自己的临时文
#     件，`sqlite3 .backup` 边写边更新 mtime；删掉它 = 直接把别人的备份打断。
#     cron 一天只跑一次，一份还在写的临时文件不可能已经一整天没动过。
#   * 不能更长。孤儿最多在磁盘上多躺一天就够了，这不是要保留的东西。
swept="$(find "$DEST" -maxdepth 1 -name '.forgeboard.db.tmp.*' \
  -mtime +0 -print -delete | wc -l | tr -d ' ')"
if [ "$swept" -gt 0 ]; then
  echo "$(ts) swept ${swept} orphaned temp file(s) from an interrupted run"
fi

# 保留窗口只作用于日常备份，部署前快照（predeploy-*）另算。
# 上一代的 store.json.daily-* 走同一个窗口，让它自然清空 —— 留着既占地方，又会
# 让人误以为「JSON 那条线还活着」。
#
# **最新的那一份 forgeboard.db.daily-* 永远不删，多老都不删。**
# 去重在「库没变」时跳过保存，而清理原本是无条件跑的：受伤、出差、连着
# KEEP_DAYS 天没写库（对一个健身记录应用完全现实），唯一那份备份就会因为超龄被
# 删掉，而同一次运行还在打印「unchanged since 它」。之后库一坏，integrity_check
# 会正确地拒绝覆盖「已有备份」—— 而已有备份是零，数据再也恢复不出来。
# 备份可以旧，不能没有：一份 40 天前的库远远好过没有库。
# 保护只给 forgeboard.db.daily-*，上一代的 store.json.daily-* 照旧清到空。
keep="$(newest_daily)"
deleted=0
while IFS= read -r -d '' f; do
  if [ -n "$keep" ] && [ "$f" = "$keep" ]; then continue; fi
  rm -f "$f"
  deleted=$((deleted + 1))
done < <(find "$DEST" -maxdepth 1 \
  \( -name 'forgeboard.db.daily-*' -o -name 'store.json.daily-*' \) \
  -mtime "+${KEEP_DAYS}" -print0)
if [ "$deleted" -gt 0 ]; then
  echo "$(ts) pruned ${deleted} backup(s) older than ${KEEP_DAYS}d"
fi

# 统计的是「能拿来恢复的文件」，所以 -wal / -shm 不算数：它们不含数据，混进来只
# 会让 total 看着比实际多。
total="$(find "$DEST" -maxdepth 1 -name 'forgeboard.db.*' \
  ! -name '*-wal' ! -name '*-shm' | wc -l | tr -d ' ')"
echo "$(ts) total: ${total} file(s)"

# 跑完一份备份都没有 = 这个脚本存在的意义当场归零。上面那条「最新一份不删」的
# 不变量应该让它永远不发生，但别人的清理脚本、rsync --delete、磁盘满之后的手动
# rm 都可能在我们跑的时候把目录清空。这种时候唯一不能做的事就是安静地 exit 0：
# cron 只认退出码，非零才会有人看见。
if [ "$total" -eq 0 ]; then
  echo "$(ts) ERROR: ${DEST} 里一份 forgeboard.db 备份都没有 —— 现在没有任何可恢复的数据"
  exit 1
fi
