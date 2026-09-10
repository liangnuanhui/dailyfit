#!/usr/bin/env bash
#
# 从一份 .db 备份恢复 ForgeBoard。灾难那天在 VPS 上手动跑：
#
#   systemctl stop ...  /  cd /opt/forgeboard && docker compose down
#   /opt/forgeboard/scripts/restore_backup.sh forgeboard.db.daily-20260901-041700
#   docker compose up -d
#
# 参数是备份文件：绝对路径，或者 `$FORGEBOARD_BACKUP_DIR`（默认
# /opt/forgeboard-backups）里的一个文件名。`--yes` 跳过确认（供脚本化调用）。
#
# ---------------------------------------------------------------------------
# 为什么需要这个脚本：`cp 备份 data/forgeboard.db` 这一行有两个坑，各自都会让恢复
# 静默失败，而且是在**恢复已经"成功"了**的假象之下
#
# 【坑 1】恢复完 app 拒绝启动，而屏幕上的指引会销毁刚恢复的库。
#
#   库里记着"我最后写出的 store.json 长什么样"（`mirror_sha`，见
#   `app/models.py:check_mirror_freshness`）。备份是旧的，磁盘上那份 store.json
#   却一直被现役进程刷到今天 —— 指纹对不上，启动自检判"陈旧数据库"，拒绝启动。
#   这时候屏幕上会给两条路，而"JSON 才是最新的"那条是**反的**：那份 JSON 只镜
#   owner 一个人（P3-A 的 `_is_owner`），照它做等于把刚恢复的库改名换走、拿一份
#   陈旧的单人 JSON 重建新库 —— 第二个用户连同他的全部记录一起消失，新库还会生成
#   一个新的 owner id，连 owner 自己的会话都对不上（`UnknownUserError`）。
#
#   正确处置是**把 store.json 挪开**：库是唯一事实源，镜像下一次写库时自己会重刷。
#   下面 `store.json` 那一步就是干这个的，挪开不是删除。
#
# 【坑 2】不清 `-wal` / `-shm`，陈旧的 WAL 会把恢复静默撤销，integrity_check 还报 ok。
#
#   库跑在 WAL 模式（`app/db.py` 的 `PRAGMA journal_mode=WAL`），所以线上 `data/`
#   里永远躺着 `forgeboard.db-wal`。而每日备份是 `sqlite3 .backup` 出来的**裸
#   .db**，不带附属文件。直接把它拷到主库文件上，旁边那个属于**旧库**的 WAL 就会
#   在下一次打开时被重放到恢复出来的库上：
#
#     cp backup.db src.db          # -wal/-shm 原地不动
#     sqlite3 src.db 'PRAGMA integrity_check;'  → ok      ← 唯一的信号，而且是绿的
#     sqlite3 src.db 'select * from t;'         → 备份里那张表不见了
#
#   实测在真实的 ForgeBoard 库上一模一样：恢复一份只含 2026-09-01 的备份，app 读
#   回来的是备份之后的全部 25 天。运维得不到任何"恢复失败了"的信号。
#
# ---------------------------------------------------------------------------
# 三个设计决定，和它们的理由
#
# 1. **绝不自己停容器，检测到还活着就拒绝。**
#    这台机器上 app 怎么跑是站点的事（docker compose / systemd / 裸 uvicorn），
#    脚本猜错的代价不是"少停了一个服务"，而是**在一个活着的写者底下换库文件** ——
#    正在写的那笔事务会落到半新半旧的页上，比不恢复还糟。而"停"这个动作必须由知道
#    自己怎么部署的人来做。所以这里只做一件事：**能证明它还活着的时候拒绝动手**
#    （下面 `app_looks_alive`），证明不了就在确认提示里明说"你确认停了吗"。
#
# 2. **恢复完也不自动起回来。**
#    恢复出来的库对不对，只有人能判断 —— 所以最后一步是把每个用户各有多少行打给
#    人看，让他自己决定是 `docker compose up -d` 还是拿 prerestore 存档退回去。
#    自动起回来等于在他看清楚之前就让 app 开始往这个库里写（刷镜像、认领指纹），
#    把一个还可逆的误操作变成不可逆的。停机再多几分钟，比这个便宜得多。
#
# 3. **动手之前先把现役的 data/forgeboard.db 连同 -wal / -shm 原样留一份。**
#    恢复本身也可能是误操作（拿错了备份、日期看串了）。留下的是 `cp` 出来的三个
#    文件而不是 `sqlite3 .backup` 的快照：要的正是"原样"，退回去时按原样放回来就行。
#
# 沿用 `scripts/backup_store.sh` 的体例：`set -euo pipefail`、`ts()` 时间戳日志、
# `FORGEBOARD_DIR` / `FORGEBOARD_BACKUP_DIR` 两个环境变量（测试靠它们把整套 IO
# 挪进临时目录，见 `tests/test_restore_script.py`）。

set -euo pipefail

APP_DIR="${FORGEBOARD_DIR:-/opt/forgeboard}"
DATA_DIR="${APP_DIR}/data"
DB="${DATA_DIR}/forgeboard.db"
STORE="${DATA_DIR}/store.json"
DEST="${FORGEBOARD_BACKUP_DIR:-/opt/forgeboard-backups}"

ts() { date '+%Y-%m-%d %H:%M:%S'; }
die() { echo "$(ts) ERROR: $*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------

ASSUME_YES=0
BACKUP=""
for arg in "$@"; do
  case "$arg" in
    --yes|-y) ASSUME_YES=1 ;;
    -h|--help)
      echo "用法: $(basename "$0") <备份文件> [--yes]"
      echo "  备份文件：绝对路径，或 ${DEST} 里的文件名"
      echo "  --yes   ：跳过确认（非交互调用）"
      exit 0
      ;;
    -*) die "不认识的参数：${arg}（用法：$(basename "$0") <备份文件> [--yes]）" ;;
    *)
      [ -z "$BACKUP" ] || die "只能给一份备份文件（已经有 ${BACKUP}，又来了 ${arg}）"
      BACKUP="$arg"
      ;;
  esac
done

[ -n "$BACKUP" ] || die "没给备份文件。用法：$(basename "$0") <备份文件> [--yes]"

# 只给了文件名就去备份目录里找 —— 灾难当天没人想敲全路径。
case "$BACKUP" in
  */*) : ;;
  *) [ -e "$BACKUP" ] || BACKUP="${DEST}/${BACKUP}" ;;
esac

# 绝不静默降级：没有 sqlite3 就验不了备份，而"没验过的恢复"正是这个脚本要消灭的东西。
command -v sqlite3 >/dev/null 2>&1 \
  || die "找不到 sqlite3 命令，无法校验备份（apt-get install -y sqlite3）"

# ---------------------------------------------------------------------------
# 第一步：验备份。**在碰任何现有数据之前**
#
# 备份自己就是坏的那一天，现役库（哪怕它也有问题）是唯一还活着的一份，一个字节都
# 不许动。所以这一步做在最前面，而且只读源文件：校验跑在一份临时拷贝上，绝不在备份
# 文件旁边留下 `-wal` / `-shm`（sqlite3 一开连接就会长出来，而备份目录里那份 0 字节
# 的 `-wal` 会被 backup_store.sh 的 `ls -1t` 挑成"最新一份"）。
# ---------------------------------------------------------------------------

[ -e "$BACKUP" ] || die "备份文件不存在：$BACKUP"
[ -f "$BACKUP" ] || die "不是一个普通文件：$BACKUP"
[ -r "$BACKUP" ] || die "读不了这个文件（权限？）：$BACKUP"
[ -s "$BACKUP" ] || die "备份文件是空的：$BACKUP"

mkdir -p "$DATA_DIR"

tmp=""
cleanup() { [ -n "$tmp" ] && rm -f "$tmp" "$tmp-wal" "$tmp-shm"; return 0; }
trap cleanup EXIT
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM
# 临时文件落在 data/ 里：最后一步要把它拷成 forgeboard.db，同一个文件系统才不会
# 在半路上因为 EXDEV 或磁盘满炸掉。
tmp="$(mktemp "${DATA_DIR}/.forgeboard.db.restore.XXXXXX")"
cp "$BACKUP" "$tmp" || die "拷不动这份备份：$BACKUP"

# `|| true`：库坏掉时 sqlite3 自己 exit 11，而它那一行诊断（"database disk image is
# malformed"、"file is not a database"…）正是运维要看的东西。让 pipefail 把它换成
# 一句通用文案，等于把"坏在哪"这个信息扔了。（同 backup_store.sh）
check="$(sqlite3 "$tmp" 'PRAGMA integrity_check;' 2>&1 | head -n1 || true)"
[ -n "$check" ] || check="sqlite3 一个字都没输出"
[ "$check" = "ok" ] || die "这份备份没通过 integrity_check（${check}），不恢复：$BACKUP"

# 能打开 ≠ 是 ForgeBoard 的库。拿错文件（别的项目的 .db、一份 sqlite 练习库）在这里
# 拦下来，比恢复完再让 app 报一堆 no such table 强。
have_days="$(sqlite3 "$tmp" \
  "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='days';" 2>&1 || true)"
[ "$have_days" = "1" ] \
  || die "这是个能打开的 SQLite 库，但里面没有 days 表 —— 不是 ForgeBoard 的库：$BACKUP"

echo "$(ts) 备份校验通过：$BACKUP ($(wc -c < "$BACKUP" | tr -d ' ') bytes, integrity_check=ok)"

# ---------------------------------------------------------------------------
# 第二步：确认 app 已经停了
#
# 证明得了"还活着"就拒绝；证明不了也不假装知道 —— 交给下面那句确认提示。
# 探测顺序有讲究：docker 那条便宜且准，SQL 写锁那条是兜底（systemd / 裸进程 /
# 另一个人正在手动跑迁移，都能被它逮到）。
# ---------------------------------------------------------------------------

app_looks_alive() {
  if [ -f "${APP_DIR}/docker-compose.yml" ] && command -v docker >/dev/null 2>&1; then
    running="$(docker compose -f "${APP_DIR}/docker-compose.yml" ps --status running -q 2>/dev/null || true)"
    if [ -n "$running" ]; then
      alive_reason="docker compose 里还有容器在跑"
      return 0
    fi
  fi
  if [ -e "$DB" ]; then
    # 只认"锁住了"，不认"打不开"：库损坏时 sqlite3 也会失败，而那是要恢复的理由，
    # 不是拒绝恢复的理由。
    probe="$(sqlite3 "$DB" 'BEGIN EXCLUSIVE; ROLLBACK;' 2>&1 || true)"
    case "$probe" in
      *locked*|*busy*|*BUSY*)
        alive_reason="有别的进程正拿着 ${DB} 的写锁（${probe}）"
        return 0
        ;;
    esac
  fi
  return 1
}

alive_reason=""
had_wal=0; [ -e "${DB}-wal" ] && had_wal=1
had_shm=0; [ -e "${DB}-shm" ] && had_shm=1

if app_looks_alive; then
  # 上面那次写锁探测可能顺手建出 -wal / -shm。既然这条路径上什么都不许动，
  # 自己建的自己收拾掉。
  [ "$had_wal" = "0" ] && rm -f "${DB}-wal"
  [ "$had_shm" = "0" ] && rm -f "${DB}-shm"
  echo "$(ts) ERROR: app 看起来还在跑（${alive_reason}）——不恢复" >&2
  cat >&2 <<EOF

在一个活着的写者底下换库文件，正在写的那笔事务会落到半新半旧的页上，
比不恢复还糟。先把服务停掉，再重跑这个脚本：

    cd ${APP_DIR} && docker compose down
    $0 $BACKUP

（这个脚本**不会**替你停服务，也不会替你起回来：怎么跑是这台机器的事，
猜错的代价太大。）
EOF
  exit 1
fi

# ---------------------------------------------------------------------------
# 第三步：确认
# ---------------------------------------------------------------------------

STAMP="$(date +%Y%m%d-%H%M%S)"
KEPT_DB="${DEST}/forgeboard.db.prerestore-${STAMP}"
KEPT_STORE="${DEST}/store.json.prerestore-${STAMP}"

if [ "$ASSUME_YES" != "1" ]; then
  cat <<EOF

即将用这份备份覆盖现役数据库：

    备份    $BACKUP
    目标    $DB
    先存档  ${KEPT_DB}（连同 -wal / -shm，可原样退回去）

请确认 ForgeBoard 已经停了（这个脚本只能证明"还活着"，证不了"已经停了"）。
输入 yes 继续，其他任何输入都会中止：
EOF
  answer=""
  # `|| true`：stdin 是 EOF（非交互地跑、又没给 --yes）时 read 返回非零，而
  # `set -e` 会把它变成一次没有任何解释的退出。读不到就是"没人确认"= 不动手。
  read -r answer || true
  if [ "$answer" != "yes" ]; then
    echo "$(ts) 已中止，什么都没动（收到的回答：'${answer}'）"
    exit 1
  fi
fi

# ---------------------------------------------------------------------------
# 第四步：把现役的那一份原样留下来
#
# `cp` 而不是 `sqlite3 .backup`：要的正是"原样"，三个文件一起，退回去时按原样放
# 回来就是恢复前的那一刻。（`.backup` 会把 WAL 合进主库，那是另一份文件，不是原样。）
# ---------------------------------------------------------------------------

mkdir -p "$DEST"

if [ -e "$DB" ]; then
  cp "$DB" "$KEPT_DB" || die "存不下恢复前的库（磁盘满？），不往下走：$KEPT_DB"
  chmod 600 "$KEPT_DB"
  for suffix in -wal -shm; do
    [ -e "${DB}${suffix}" ] || continue
    cp "${DB}${suffix}" "${KEPT_DB}${suffix}"
    chmod 600 "${KEPT_DB}${suffix}"
  done
  echo "$(ts) 恢复前的库已存档：$(basename "$KEPT_DB")"
else
  KEPT_DB=""
  echo "$(ts) $DB 不存在，没什么可存档的"
fi

# store.json 挪开（坑 1）。挪开不是删除：万一这份备份不对，它还是"另一个版本的
# 事实"，留着。库是唯一事实源，镜像下一次写库时自己会重刷出来。
if [ -e "$STORE" ]; then
  mv "$STORE" "$KEPT_STORE" || die "挪不动 ${STORE}，指纹自检会拦住启动，不往下走"
  chmod 600 "$KEPT_STORE"
  echo "$(ts) store.json 已挪开：$(basename "$KEPT_STORE")（不挪开，启动自检会判「陈旧数据库」）"
else
  KEPT_STORE=""
fi

# ---------------------------------------------------------------------------
# 第五步：清 -wal / -shm，然后落库（坑 2）
#
# 顺序不能反：先删附属文件，再写主库文件。反过来的话，两者之间有一瞬间是"新主库 +
# 旧 WAL"，这中间任何一次打开都会把旧 WAL 重放进去。
# ---------------------------------------------------------------------------

rm -f "${DB}-wal" "${DB}-shm"
rm -f "${tmp}-wal" "${tmp}-shm"          # 上面校验时长出来的，同样不能跟着进去

db_existed=0; [ -e "$DB" ] && db_existed=1
# 不用 `mv`：`cp` 写进已存在的文件里，保住它原来的属主和权限 —— 容器里的 app 多半
# 不是跑这个脚本的这个用户，`mv` 过去会让它打不开自己的库。
cp "$tmp" "$DB" || die "写不进 $DB —— 恢复前的库还在 $KEPT_DB"
[ "$db_existed" = "1" ] || chmod 600 "$DB"
rm -f "$tmp"; tmp=""

echo "$(ts) 已恢复：$(basename "$BACKUP") → $DB"

# ---------------------------------------------------------------------------
# 第六步：自己验一遍恢复出来的库
#
# "拷完了"不等于"恢复成功了"——坑 2 的整个恐怖之处就在于它拷完了、integrity_check
# 还说 ok。所以这里不止验 ok，还把**每个用户各有多少行**打出来：运维要的答案是
# "第二个人的数据回来了没有"，而那个答案只有按用户分行才看得见。
# ---------------------------------------------------------------------------

check="$(sqlite3 "$DB" 'PRAGMA integrity_check;' 2>&1 | head -n1 || true)"
[ -n "$check" ] || check="sqlite3 一个字都没输出"
if [ "$check" != "ok" ]; then
  echo "$(ts) ERROR: 恢复出来的库没通过 integrity_check（${check}）" >&2
  echo "  恢复前的那一份还在：${KEPT_DB:-（当时没有库）}" >&2
  exit 1
fi
# 上面这次校验又长出一对附属文件；留着它们等于把坑 2 重新埋回去。
rm -f "${DB}-wal" "${DB}-shm"

echo
echo "恢复出来的库里，每个用户各有多少行："
echo
printf '  %-34s %-6s %5s %7s %10s %7s %9s  %s\n' \
  user_id 角色 days videos playlists tracks settings display_name
printf '  %-34s %-6s %5s %7s %10s %7s %9s  %s\n' \
  "----------------------------------" "------" "-----" "-------" \
  "----------" "-------" "---------" "------------"

# 表结构照 `app/db.py` 的实物：`users(id, display_name, created_at)`，五张作用域表
# 一律 `(user_id, <主键>, pos, payload)`，owner 记在 `meta.owner_user_id` 里。
rows="$(sqlite3 -separator '|' "$DB" "
  SELECT u.id,
         CASE WHEN u.id = (SELECT value FROM meta WHERE key='owner_user_id')
              THEN 'owner' ELSE '-' END,
         (SELECT COUNT(*) FROM days      d WHERE d.user_id = u.id),
         (SELECT COUNT(*) FROM videos    v WHERE v.user_id = u.id),
         (SELECT COUNT(*) FROM playlists p WHERE p.user_id = u.id),
         (SELECT COUNT(*) FROM tracks    t WHERE t.user_id = u.id),
         (SELECT COUNT(*) FROM settings  s WHERE s.user_id = u.id),
         COALESCE(u.display_name, '-')
    FROM users u
   ORDER BY (u.id = (SELECT value FROM meta WHERE key='owner_user_id')) DESC, u.id;
" 2>&1 || true)"

users=0
if [ -n "$rows" ]; then
  while IFS='|' read -r uid role d v p t s name; do
    [ -n "$uid" ] || continue
    printf '  %-34s %-6s %5s %7s %10s %7s %9s  %s\n' \
      "$uid" "$role" "$d" "$v" "$p" "$t" "$s" "$name"
    users=$((users + 1))
  done <<EOF
$rows
EOF
fi

rm -f "${DB}-wal" "${DB}-shm"

echo
if [ "$users" -eq 0 ]; then
  echo "$(ts) 警告：恢复出来的库里一个用户都没有。这多半不是你想要的那份备份。" >&2
else
  echo "$(ts) 共 ${users} 个用户。"
fi

cat <<EOF

**先看上面那张表再起服务**：你知道线上有几个人，表里就该有几行。行数不对就别启动
——app 一起来就会往这个库里写（刷 store.json、认领指纹），那之后再退回去要麻烦得多。

  对了 →  cd ${APP_DIR} && docker compose up -d
  不对 →  换一份备份重跑这个脚本，或者原样退回恢复前的状态：
EOF
if [ -n "$KEPT_DB" ]; then
  echo "            rm -f ${DB}-wal ${DB}-shm"
  echo "            cp ${KEPT_DB} ${DB}"
  for suffix in -wal -shm; do
    [ -e "${KEPT_DB}${suffix}" ] && echo "            cp ${KEPT_DB}${suffix} ${DB}${suffix}"
  done
fi
[ -n "$KEPT_STORE" ] && echo "            mv ${KEPT_STORE} ${STORE}"
echo
