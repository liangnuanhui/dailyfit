#!/usr/bin/env bash
#
# 每日备份 data/store.json。跑在 VPS 上，由 cron 调用：
#
#   crontab -e
#   17 4 * * * /opt/forgeboard/scripts/backup_store.sh >> /var/log/forgeboard-backup.log 2>&1
#
# 为什么独立于 CD：备份本来挂在部署脚本里，2026-08-26 CD 卡住之后备份跟着停了
# 8 天。备份不能依赖另一条会坏的链路。
#
# 内容没变就不再存一份，所以「几天没练」不会堆出一串一模一样的文件。

set -euo pipefail

APP_DIR="${FORGEBOARD_DIR:-/opt/forgeboard}"
STORE="${APP_DIR}/data/store.json"
DEST="${FORGEBOARD_BACKUP_DIR:-/opt/forgeboard-backups}"
KEEP_DAYS="${FORGEBOARD_BACKUP_KEEP_DAYS:-30}"

ts() { date '+%Y-%m-%d %H:%M:%S'; }

if [ ! -f "$STORE" ]; then
  echo "$(ts) ERROR: $STORE 不存在"
  exit 1
fi

# 坏 JSON 备份下来没有意义，先验一下
if ! python3 -c "import json,sys; json.load(open(sys.argv[1]))" "$STORE" 2>/dev/null; then
  echo "$(ts) ERROR: $STORE 不是合法 JSON，跳过备份"
  exit 1
fi

mkdir -p "$DEST"

latest="$(find "$DEST" -maxdepth 1 -name 'store.json.daily-*' -print0 \
  | xargs -0 -r ls -1t 2>/dev/null | head -n1 || true)"

if [ -n "$latest" ] && cmp -s "$STORE" "$latest"; then
  echo "$(ts) unchanged since $(basename "$latest") — skipped"
else
  base="${DEST}/store.json.daily-$(date +%Y%m%d-%H%M%S)"
  # 文件名只到秒。手动跑一次紧接着 cron 又跑，就会撞名并悄悄覆盖上一份。
  target="$base"; n=1
  while [ -e "$target" ]; do target="${base}-${n}"; n=$((n + 1)); done
  cp -a "$STORE" "$target"
  chmod 600 "$target"
  echo "$(ts) saved $(basename "$target") ($(wc -c < "$target" | tr -d ' ') bytes)"
fi

# 保留窗口只作用于日常备份，部署前快照（predeploy-*）另算
deleted="$(find "$DEST" -maxdepth 1 -name 'store.json.daily-*' -mtime "+${KEEP_DAYS}" -print -delete | wc -l)"
if [ "$deleted" -gt 0 ]; then
  echo "$(ts) pruned ${deleted} backup(s) older than ${KEEP_DAYS}d"
fi

echo "$(ts) total: $(find "$DEST" -maxdepth 1 -name 'store.json.*' | wc -l) file(s)"
