# DailyFit 开发与部署指南

综合 **训练记录 / 计划 / 回顾** 的本地 Web App。数据存 SQLite `data/forgeboard.db`
（`data/store.json` 降级为每次写后刷新的 JSON 镜像）。

[产品介绍](README.zh-CN.md) · [在线体验](https://dailyfit.cc/) · [English](README.md)

## 依赖

- Python 3.14（与 CI 和生产镜像一致）
- `pip install -r requirements.txt` —— **FastAPI、Uvicorn、Argon2、Pillow**，
  连传递依赖共 24 个包，**全部钉死版本**（没有 lockfile，这份清单就是锁）
- [yt-dlp](https://github.com/yt-dlp/yt-dlp)（没配 `YOUTUBE_API_KEY` 时用它解析 YouTube 标题 / 时长）

B 站走官方 web JSON 接口，只用 stdlib，不需要 yt-dlp。

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
brew install yt-dlp   # 若尚未安装
```

数据库不用装驱动（stdlib `sqlite3`），魔搭关键词可选、也不额外装 SDK。
~~整个项目零 pip 依赖~~ 这条从 **P2b-1（HTTP 层迁 FastAPI）** 起作废。

**`sqlite3` 命令行工具是 VPS 上的硬依赖**（和上面那个 Python stdlib 模块是两回事，
这里要装的是那个二进制）：`scripts/backup_store.sh` 每日 cron 靠它拍一致性快照
（`.backup`）、`scripts/restore_backup.sh` 靠它校验备份（`integrity_check`）。
没装，备份直接失败退出——这是刻意的，宁可当天在 cron 日志里响一声，也不要等
需要恢复数据的那天才发现没人在备份（见下方「备份」）。

```bash
apt-get install -y sqlite3
```

## 快速开始

```bash
cd /path/to/dailyfit

# 启动（默认开启热更新：改 app/**/*.py 或 static 后自动重启）
# 首次启动时 data/ 是空的，拿到的就是一个空 store：
# 在页面「片库」标签里粘贴 YouTube playlist 或 B 站合集链接 → 解析 → 导入到 Track，
# 计划就长出来了（不需要任何种子文件）
python3 -m app

# 浏览器打开 http://127.0.0.1:8765
```

`python3 -m app` 是**唯一**入口：陈旧数据库自检跑在绑定端口之前，直接调 `uvicorn` 命令行会绕过它。

热更新说明：

| 启动方式 | 行为 |
| --- | --- |
| `python3 -m app` | **默认热更新 ON**（uvicorn watchfiles，盯 `app/` 与 `scripts/` 下的 `.py` 与 static） |
| `FORGEBOARD_RELOAD=0 python3 -m app` | 关闭热更新 |
| `python3 -m app --no-reload` | 关闭热更新 |

改后端 `.py` 后终端会出现 uvicorn 的 `Reloading...` 并自动重启；前端 `static/` 保存后刷新浏览器即可（已 `Cache-Control: no-store`）。

## 功能

| 能力 | 说明 |
| --- | --- |
| 双轨排期 | Track A（FORGE）与 Track B（Level Up → HIIT Hard）隔天交替。2026-08-20 起：FORGE Day15 / HIIT Day2 / FORGE Day16… FORGE 播完从 Day1 再排 |
| 当天休息 | 这天不占轮转位，后面没被手动排过的日子整体顺延一天；取消休息就回到自动排课 |
| 改主课 / 加练 | 粘贴 YouTube 或 B 站单集链接。提交中按钮锁定，避免连点重复加练 |
| 并课 | 在**后一天**的卡片上点「放在前一天训练」，这节课挪到上一个训练日一起练，后面计划整体提前。并错了在那天点「拆开」退回来——**今天打了卡也能并、也能拆**。前一天是手动排过的日子（交换 / 插入 / 改主课视频）也一样，这节课进那天的课里；中间隔着休息日就跨过去。两天加起来最多 10 节 |
| 解析 | **YouTube**：标题走 oEmbed / yt-dlp，时长走 yt-dlp 或标题里的 `N min`。**B 站**：标题与时长都由官方接口直接返回，一次到位 |
| 关键词 | 默认用标题规则。配了 `MODELSCOPE_TOKEN` 后，单集解析把**标题**交给魔搭自由抽词，不限旧词表；失败退回规则。时长不走 AI |
| 片库导入 | Playlist / 单集解析；**默认批量 yt-dlp 补全全部 duration**（playlist 仍用规则关键词，避免刷爆额度） |
| 视频来源 | YouTube 与 **B 站**并存，可混排进同一条 Track。B 站支持单集、分 P、**合集**、**系列 / 列表**、**收藏夹**、`b23.tv` 短链 |
| 计划日历 | **多月翻页**；拖一天到另一天（或点「交换」再点两天），选**和这天交换**或**插到这天**（中间那段日子依次往后 / 往前挪一天）。手动排过的日子详情里有「恢复自动排课」 |
| 排课 | 计划页的「排课」卡：改**开始日期**（有打卡之后锁死并给出理由）、选**排课模式**（轮流来 / 偏重一个 / 只练一个 / 自己排，每种都带一个用真实片单名写的例子）、**改这一遍的课**（插课、删课、重排）、把练过的课**跳过去**、**再练一遍**。改动一律**只影响今天以后**，已经排过去的日子一天都不会变 |
| 轨道管理 | 片库页可新建、改名、归档轨道。练过的轨道只能归档（退出排期、记录留着），一节都没排出去过的才能真删 |
| 回顾 | 本周 / 本月 / 自选日期合计时长（默认分钟，可切小时）；近 5 周双轴折线（左次数、右时长）；近 12 周柱状图 |
| 账号 | 用户名密码、Google、GitHub、短信、微信及小红书，按配置开放 |
| 本地备份 | 下载完整 `store.json` |

网站六个页面对应：

| 页面 | 你能看到 / 做什么 |
| --- | --- |
| **今日** | 当天主课（系列 + Day、时长、关键词）、打开视频、标记完成；加练列表；Track 进度；接下来几天 |
| **计划** | 多月日历，点一天打开抽屉。休息 / 取消休息、改主课视频、加练、删加练、放在前一天训练 / 拆开、恢复自动排课。拖一天到另一天（手机上点「交换」再点两天）选交换或插入。下面是**排课**卡：① 从哪天开始 ② 怎么轮着来 ③ 每个片单练到哪了（含队列编辑器）|
| **记录** | 到今天为止的完成 / 休息 / 计划流水（新→旧） |
| **回顾** | 本周、本月、自选时段的训练时长（默认 min，可切 h）；近 5 周折线（左轴次数、右轴时长）；近 12 周次数+时长柱；关键词热度；节奏快照（休息 / 加练 / 改课） |
| **片库** | 粘贴 Playlist 或单集 URL，勾选后入库或接到某条轨道；可一键补全片库时长。下面是**轨道**卡：新建 / 改名 / 归档 / 删除 |
| **账号** | 修改头像、用户名和密码，管理登录方式，下载个人训练数据，退出登录 |

抽屉里同一条 YouTube 不能重复加练。解析中按钮会锁住，成功后页面自动刷新，不用手动 F5。

## 每一天存的是「这天练什么」

P9 起（`docs/plans/2026-10-08-p9-date-video-table.md`），日期和课之间只有一张映射：每条日记录
上一个 `plan` 字段，过去和未来同一种形状。

```json
"2026-10-13": { "plan": { "kind": "workout",
                          "slots": [ {"playlistId": "yt:PLxxx", "videoId": "yt:abc"} ],
                          "turns": 1, "manual": true },
                "completed": false, "note": "", "extras": [] }
```

| 字段 | 意思 |
| --- | --- |
| `kind` | `workout` / `custom`（自选视频）/ `rest` / `empty` |
| `slots` | 这天练哪几节。空 = 休息；两节以上 = 并课 |
| `turns` | 这天占轮转里几个位置。**属于日期，不跟着课走** |
| `manual` | 用户手动排过这一天。导入片单、调轮流顺序之后，只有没手动排过的未来日子跟着重排 |
| `settled` | 已经过去、写定了。只能打卡、改备注、加练、改「那天实际练的是哪节」 |

**没有 `plan` 的未来日子 = 自动行**：每次读取时由生成器（`app/schedule.py`）按跟练中的片单现填，
不落库。所以改片单之后未来立刻跟着变，手动排过的和已经过去的一格不动。

| 操作 | 改的是什么 |
| --- | --- |
| 交换 | 两天之间（含两端）先照当前显示写成手动行，再只换两端的课；`turns` 留在原地，两天之外一格不变 |
| 插入 | from 的课落到 to，中间那段依次挪一天；区间之外一格不变 |
| 休息 | 这天 `slots: []`、`turns: 0`，后面的自动行顺延 |
| 改主课视频 | 这天换成一个自选视频，`turns` 不变，后面不顺延 |
| 放在前一天训练 / 拆开 | 课挪进前一个训练日的 `slots`，后面提前一天；拆开反过来 |
| 恢复自动排课 | 删掉这天的 `plan`，下次读取时重新生成 |
| 加练 / 备注 | 属于日期，交换、插入都不搬它们；完成标记跟着课走 |

v8 之前的日记录用 `status` / `courseCount` / `mainOverrideVideoId` / `takesTurn` / `settled`
这几个字段描述同一件事。`app/migrations.py` 的 v9 迁移把它们换成 `plan`（迁完自校验：日历逐格
和旧引擎比），之后只有迁移和冻结的旧引擎（`app/legacy_schedule.py`、`app/legacy_tracks.py`）
还认识它们，`tests/test_no_legacy_reads.py` 守着。`PATCH /api/days/{date}` 的请求体沿用这些旧
名字（`status: "rest"`、`courseCount` …），服务端把它们翻译成 `plan`。

## 一条 Track 是一叠「遍」

> P6 起轨道换成了跟练的片单（`docs/plans/2026-09-17-p6-follow-playlists.md`），本节是 P6 之前的模型，
> 留着是为了看懂 v3→v6 那几次迁移。

同一个片单练第二遍，是这条 Track 的**新一遍**（`rounds`），不是把它再拼到同一条队列后面——后者会把「23 集练两遍」报成「一套 46 节的课，完成 24」。每一遍有自己的队列和游标，内容可以和上一遍不同（多几节、少几节都行）。模拟仍然把各遍**首尾相接**地走一遍，所以日历一格都不动；`done` 的意思是「这一遍封了，不许再往里加课」。进度按遍报：**第 2 遍 · 2/19**。

轨道 id 由服务端生成，来源记在 `track.playlistId`（可空、多对一、允许内容偏离）。**重新导入同一个片单 = 同一条轨道开新一遍**，按 `playlistId` 认，不靠前后端各算一次哈希。`app/migrations.py` 的 v3→v4 把老的扁平队列在「第一次出现重复 id」处断开，日历逐行不变。

## 可选环境变量

本地 `export`，或 VPS `/opt/forgeboard/.env`（`chmod 600`）。CD **不会覆盖** `.env`。

```bash
export FORGEBOARD_PASSWORD='your-secret'   # 启用登录
export FORGEBOARD_HOST=0.0.0.0
export FORGEBOARD_PORT=8765
export FORGEBOARD_RELOAD=1                 # 热更新（默认 1；0 关闭）
export MODELSCOPE_TOKEN=ms-xxxxxxxx        # 可选：标题抽关键词；不设则用规则
export MODELSCOPE_MODEL=deepseek-ai/DeepSeek-V4-Flash-0731
```

### 用户名、头像和登录方式

Docker Compose 默认开放注册并启用用户账号，站主口令入口保持关闭。直接运行单人版保留原有行为。要在本地启用多用户注册，可运行：

```bash
FORGEBOARD_PASSWORD_LOGIN_ENABLED=1 FORGEBOARD_REGISTRATION_MODE=open python3 -m app
```

- `FORGEBOARD_PASSWORD_LOGIN_ENABLED=1` 开启账号管理、密码登录和第三方首次建号确认，并要求有效会话。直接运行时，公开模式默认开启，非公开模式默认关闭。
- `FORGEBOARD_REGISTRATION_MODE=closed` 只关闭新用户注册。已有用户可继续登录、添加登录方式。公开模式直接运行时默认关闭注册，Compose 可在 `.env` 覆盖。
- 用户名就是昵称。汉字或英文字母开头，可含数字和下划线，含中文 2～24 位，否则 4～24 位。全站按 Unicode NFKC 规范化、去首尾空白、英文忽略大小写查重。改名后用新名登录，原名释放。北京时间每月 1 日恢复 3 次额度，仅大小写变化也计次。
- 旧账号第一次访问账号状态时获分配唯一运动昵称。第三方新用户确认建号时可以自选或留空。首次替换随机昵称不计次。6 款默认头像随机分配后固定。用户可以上传最多 5 MB 的静态 JPG、PNG、WebP（最多 1600 万像素、单边最多 8192 像素），服务端居中裁剪并保存为 256 × 256 JPEG。恢复默认后沿用原款。
- 密码长度 8～128 位，禁止纯数字或全空白，使用 Argon2id 存储。建议绑定备用登录方式。忘记密码时，先通过已绑定的手机号或第三方账号重新登录，再到「账号」重置。只有密码的账号无法自助找回。
- 改名、设置或修改密码、绑定和解绑均要求 10 分钟内登录过。修改密码和解绑会注销其他设备。解绑当前登录方式会同时退出当前设备。至少保留一种已启用的登录方式，已暂停的短信渠道不计入。解绑密码仍会保留昵称。
- 各渠道共用原来的 `user_id`。已有账号请先登录，再从「账号」绑定新方式。已属于其他账号的身份不可重复绑定，不自动合并两份训练记录。Google 和 GitHub 沿用已验证邮箱匹配，用户主动解绑其中任一渠道后，原账号只接受主动绑定新渠道。
- 数据库结构升级到 v4，用户资料、密码哈希及会话仅保存在服务器 SQLite 中。个人 JSON 导出只含训练数据。部署前备份 SQLite 并限制备份访问权限。线上使用 HTTPS，反代应覆盖来自客户端的转发头，确认反代可信后再配置 `FORGEBOARD_TRUST_PROXY=1` 以便按客户端 IP 限流。

### Google 登录（可选）

三个变量**都配上**才会出现「使用 Google 登录」按钮；只要缺一个，按钮不渲染、
两条路由一律 404 —— 和 `YOUTUBE_API_KEY` 决定走 Data API 还是 yt-dlp 是同一个套路。

```bash
export GOOGLE_OAUTH_CLIENT_ID='xxxxx.apps.googleusercontent.com'
export GOOGLE_OAUTH_CLIENT_SECRET='xxxxx'          # 只在服务端出现，绝不进前端
export GOOGLE_OAUTH_REDIRECT_URI='https://你的域名/api/auth/callback/google'
```

`GOOGLE_OAUTH_REDIRECT_URI` 必须和 Google 控制台里登记的那条**逐字符相同**。
它**没有缺省值**：配了 client id/secret 却漏了它，服务会**拒绝启动**并打出改法
（一个「本地对、线上静默错」的默认值比起不来危险得多，见 `app/oauth.py`）。
单独启用的站主口令与普通用户登录共用同一套会话。

### GitHub 登录（可选）

体例与 Google 完全一致：三个变量都配上才会出现「使用 GitHub 登录」按钮，
缺 client id/secret 则按钮不渲染、两条路由 404；缺回调地址则**拒绝启动**。

```bash
export GITHUB_OAUTH_CLIENT_ID='Iv1.xxxxxxxx'
export GITHUB_OAUTH_CLIENT_SECRET='xxxxx'          # 只在服务端出现，绝不进前端
export GITHUB_OAUTH_REDIRECT_URI='https://你的域名/api/auth/callback/github'
```

在 GitHub → Settings → Developer settings → OAuth Apps 建 App，
Authorization callback URL 填上面那条。申请的范围是 `read:user user:email`。

**GitHub 的邮箱单独取，而且只认已验证的那个**：`/user` 那个 `email` 字段没有
验证状态（用户随手填的一行字），所以它**永远不参与认亲**；真正用的是
`/user/emails` 里 `verified: true` 的地址（优先 `primary`）。一个已验证的都
没有，就当这个人没有邮箱，建独立新账号。见 `app/oauth_github.py` 的模块注释。

### 两个 provider 落到同一个账号

登录后按 **已验证的邮箱**认亲：邮箱对得上就落到已有账号，对不上（或邮箱没验证）
就是一个全新的空账号。**未验证的邮箱永远不合并**——那条路径是 OAuth 最经典的
账号接管方式，见 `app/oauth.py` 的模块注释。

所以同一个人用 Google 和 GitHub 登录（两边都是同一个**已验证**邮箱）会落到
**同一个账号**：`users` 一行、`identities` 两行。绑定键是 provider 那边的稳定
标识（Google 的 `sub` / GitHub 的**数字 `id`**，不是用户名），改名不丢账号。

```bash
export FORGEBOARD_OWNER_EMAIL='you@example.com'    # 一次性：认领 owner 账号
```

`FORGEBOARD_OWNER_EMAIL` 只在 owner 那行**还没有邮箱**时盖上去，已有邮箱绝不覆盖，
不设就什么都不做。它的用途只有一个：让升级前就存在的那个 owner 账号（挂着全部
训练记录、但没有邮箱）能被 Google 登录按邮箱认出来，而不是被当成陌生人新建一个
空账号。盖过一次之后这个变量可以删掉。

魔搭 Token 在 [ModelScope 令牌页](https://modelscope.cn/my/myaccesstoken) 创建，**不要提交进 Git**。VPS 改完 `.env` 后：

```bash
cd /opt/forgeboard && docker compose up -d
```

## 测试

`tests/` 只在仓库里跑，**CD 不会 rsync 到 VPS**（但 CD 会在部署前跑一遍，红了就不部署）。

```bash
python3 -m tests.run           # 全部
python3 -m tests.run swap      # 只跑名字里带 swap 的
```

新增文件自动被发现（`tests/test_*.py` 里所有 `test_` 开头的函数）。

两个测试文件会真起一个 HTTP server：`tests/test_server_guards.py` 覆盖请求外壳上的三件事
（路径穿越、日期参数校验、并发写不丢更新），`tests/test_import_flow.py` 走完整的
`/api/library/import`，验证两种来源能混排进同一条队列。

**全套测试离线可跑，不打网络。** `tests/test_bilibili.py` 用录好的接口响应替换
`bilibili._api_get`。有一条例外性质的断言：`test_user_agent_is_honest_not_a_browser`
守着 B 站的 User-Agent 不许含浏览器 token——那个问题只在 VPS 上复现，在家改回浏览器 UA
本地照样全绿，所以必须靠断言拦住。

## 部署到 VPS（推荐 Docker）

当前 Compose 面向多用户。若仅供个人使用，请创建并验证自己的账号后将注册模式设为 `closed`。

完整傻瓜步骤（复制粘贴）：**[docs/deploy-docker-beginner.md](docs/deploy-docker-beginner.md)**

摘要：

```bash
# 1. 项目拷到 VPS 的 /opt/forgeboard
# 2. 核对注册开关和可选的第三方凭据
cp .env.example .env && nano .env
# 3. 启动
docker compose up -d --build
# 4. Caddy 反代 127.0.0.1:8765 → https://dailyfit.cc
```

**持续部署**：推送到 GitHub `main` 后，Actions 的 `Deploy main`（`.github/workflows/main.yml`）调用 `.github/workflows/deploy.yml`。仅修改 `docs/**` 或 Markdown 的推送会留下检查记录并跳过生产部署。代码改动先跑测试，再 rsync 到 VPS，然后执行 `docker compose build` 和 `up -d`。**VPS 不需要 git clone**。

核验自动部署时，在 Actions 中按提交 SHA 查找事件类型为 `push` 的运行，确认测试和部署都成功，再对照 `https://dailyfit.cc/static/build-info.json` 的 `fullSha` 和 `runId`。纯文档更新后，线上版本保留上次实际部署的提交。需要手动重跑时，选择 `Deploy to VPS` 的 `Run workflow`，分支选 `main`。手动运行的事件类型是 `workflow_dispatch`。

每一步都有超时（job 25 分钟、rsync 10 分钟、ssh 12/5 分钟）。2026-08-26 有一次 run 因为 rsync 在弱网下没有超时，挂了 60 小时才被掐掉——而备份当时挂在部署脚本里，跟着停了 8 天。

rsync **排除**（不会被本次 push 覆盖）：

- `.env`（密码、魔搭 Token）
- `data/forgeboard.db*`（事实源，连 `-wal` / `-shm`）——少这一条，`--delete` 会把线上的库删掉
- `data/store.json`（JSON 镜像；排期改动若只在这份 JSON 里，要单独在 VPS 改）
- `tests/`、`docs/`、`.git/`

页面左下角版本徽章来自 `app/static/build-info.json`（CD 写入），形如 `main@` 加短 SHA。

### 备份

`scripts/backup_store.sh` 由 VPS 上的 cron 每天 4:17 跑一次，**独立于 CD**——部署链路坏掉时备份不能跟着停。

```bash
# VPS 上（已装好，重装才需要）
crontab -e
17 4 * * * /opt/forgeboard/scripts/backup_store.sh >> /var/log/forgeboard-backup.log 2>&1
```

备的是 `data/forgeboard.db`（事实源），**不再是 `data/store.json`**：那份 JSON 镜像
只镜 owner 一个人（`app/models.py` 的 `_is_owner`），P3-B/P3-C 上线 Google / GitHub
登录之后，第二个用户的数据只活在库里，继续备 JSON 等于「一个人天天被备份，另一个人
从来没被备过」，而且日志一片安静。

- `sqlite3 "$DB" ".backup"` 拍快照，不用 `cp`——库跑在 WAL 模式，`cp` 只搬主库文件，
  刚提交、还躺在 `-wal` 里的那几天记录会静静消失
- 对**快照**（不是源库）跑 `PRAGMA integrity_check`，没通过就整份丢弃、**不碰任何
  已有备份**，非零退出
- 存到 `/opt/forgeboard-backups/forgeboard.db.daily-<时间戳>`；`cmp` 去重，内容没变
  就不再存一份，几天没练不会堆出一串相同文件
- 保留窗口 30 天，但**最新的一份永远不删**——否则连着 30 天没写库（受伤、出差都很
  现实）会把唯一一份备份也清空
- 被 `SIGKILL` / OOM / 断电打断留下的孤儿临时文件，下一次跑会自动回收
- 备份目录跑完是空的 → **非零退出的显式错误**，不是一句日志——cron 只认退出码
- 遗留的 `store.json.daily-*` 走同一个保留窗口自然清空，不再单独生成新的
- **`sqlite3` 命令行工具是这条链路的硬依赖**，见上方「依赖」

CD 故障复盘（私钥 / IdentitiesOnly 两连坑）：**[docs/cd-ssh-postmortem.md](docs/cd-ssh-postmortem.md)**

### 恢复

灾难那天用 **`scripts/restore_backup.sh`**，**不要手动 `cp` 备份到 `data/forgeboard.db`**：

```bash
cd /opt/forgeboard && docker compose down
scripts/restore_backup.sh forgeboard.db.daily-<时间戳>   # 或 predeploy-<时间戳>
docker compose up -d
```

手动 `cp` 有两个坑，各自都藏在「恢复看起来成功了」的假象之下：

1. **陈旧的 `-wal` 会把恢复静默撤销，`integrity_check` 照样报 `ok`。** 库跑在 WAL
   模式，线上 `data/` 里永远躺着 `forgeboard.db-wal`；直接把备份拷到主库文件上，
   旁边那个**属于旧库**的 WAL 会在下一次打开时被重放进去——恢复出来的库读到的是
   备份之后的全部记录，运维得不到任何「恢复失败了」的信号。
2. **恢复完 app 会拒绝启动，而屏幕上排在前面的默认选项会把刚恢复的库再销毁一次。**
   库里记着 `mirror_sha`，备份是旧的，磁盘上那份一直被刷新的 `store.json` 却是新的，
   指纹对不上，启动自检判「陈旧数据库」拒绝起。这时候朝「JSON 才是最新的」那条走是
   **反的**：`store.json` 只镜 owner 一个人，照它做等于拿一份陈旧的单人 JSON 重建
   新库——第二个用户连同他的全部记录一起消失，还会生成一个新的 owner id。

`restore_backup.sh` 把这两个坑都堵上：校验备份 → 检测到 app 还活着就拒绝动手 →
把现役库连同 `-wal` / `-shm` 原样存一份 `forgeboard.db.prerestore-<时间戳>` →
清掉 `-wal` / `-shm` → 拷入备份 → 把 `store.json` 挪开（不是删除）→ 自检并
**把每个用户各有多少行打出来**。**先看这张表再启动**：行数不对就别
`docker compose up -d`，换一份备份重跑，或者照脚本打印的命令原样退回恢复前的状态。

脚本**不自动停容器、也不自动把服务起回来**：换库文件时底下不能有一个活着的写者，
而恢复得对不对只有人能判断，理由写在脚本头部注释里。

## 文档

- **接手先读这份**：`docs/plans/2026-09-03-handoff.md`（当前状态、不变量、P2→P5 计划）
- **VPS 部署（Docker 傻瓜版）**：`docs/deploy-docker-beginner.md`
- 部署方案讨论：`docs/deployment-options.md`
- 实现计划（P1，历史存档）：`docs/plans/2026-07-24-forgeboard-p1.md`
- UI 原型（静态）：`mockup/dashboard.html`
- **日期和课的映射表（P9，当前模型）**：`docs/plans/2026-10-08-p9-date-video-table.md`；它还掉的债：
  `docs/plans/2026-09-25-debt-dates-and-videos.md`；P9 之后还留着的问题记在 spec §9.3
- P2a（`store.json` → SQLite）实施计划：`docs/plans/2026-09-03-p2a-sqlite.md`
- **下一步**：P2a（SQLite）与 P2b-0（数据层加固）已落地，剩 **FastAPI + Uvicorn**（P2b-1/2）
  → `docs/future-fastapi-uvicorn.md`

## 数据

- `data/forgeboard.db` — **事实源**（SQLite，六张表：`meta` / `settings` / `videos` / `playlists` / `tracks` / `days`）。
  **不进 Git**：`.gitignore` 排除 `data/forgeboard.db*`（连 `-wal` / `-shm` 一起），CD 的 rsync 也排除它，
  所以线上那份库不会被本地开发库冲掉
- 数据目录默认是**代码所在仓库的** `data/`（相对 `app/models.py` 解析，和 cwd 无关）。
  `FORGEBOARD_DATA_DIR=/some/tmp/dir` 可以整体挪走它 —— 这是给**测试与本地验证**用的
  （起一个真实进程而不碰真实 `data/`），**不是部署配置**：Dockerfile / docker-compose.yml 都不设它
- `data/store.json` — **JSON 镜像**。每次写库后同步刷新一份，字节格式与旧版完全兼容；
  空库启动时若它在，会被自动导入建库。它是回滚保险与备份格式，**不再是真相源**。
  **不进 Git**（`.gitignore` 排除）：它是一份真人的训练记录，而且新部署不再需要它当种子
  —— CD 只保证 `--delete` 不会删掉线上那一份。全新部署拿到的是一个**空 store**
- **技术债（本期只记，不还）**：`data/store.json` 在此之前一直入库，那份真实训练记录
  **还在 git 历史里**，`git rm --cached` 删不掉，只能重写历史。仓库私有时不紧急；
  **触发条件是「仓库转公开」或「加第一个协作者」**，那时必须先重写历史
- **启动自检（陈旧数据库防呆）**：库里记着「最后写出的那份镜像」的 sha256。启动时磁盘上的
  `store.json` 与它对不上，说明有人**绕过本代码**改过镜像（多半是手动回滚到了 P2a 之前的旧代码，
  那些改动只进了 JSON），直接启动会用陈旧的库把它们覆盖掉。这种情况下进程**拒绝启动**，
  在 stderr 打印两个方向的处置命令（库新 → 把 `store.json` 改名；JSON 新 → 把 `data/forgeboard.db`
  连同 `-wal` / `-shm` 改名成 `.stale`），照着做再重启即可。改名不是删除，两边都还留着
- `version` 决定要不要跑 `app/migrations.py`（当前 `STORE_VERSION = 9`）；迁移在从库里读出 store 之后跑，
  跑过了才重新落库并刷新镜像
- 日历：过去和手动排过的日子照 `days[D].plan` 出，其余未来日子由 `app/schedule.py` 按跟练中的片单现填（见上面「每一天存的是『这天练什么』」）
- 视频 id 带来源前缀：`yt:dQw4w9WgXcQ`、`bili:BV1MB4y1r7fu`、`bili:BV1x?p=3`。v3 迁移会把老库里的裸 id 全部补上 `yt:`；
  光看长相分不出 11 位的 YouTube id 和 BV 号，来源必须写在键里
- 各来源的解析都收在 `app/providers/`：`base.py` 定下契约，`youtube.py` / `bilibili.py` 各自实现，`__init__.py` 是注册表。
  加一个新站点 = 新增一个模块并挂进注册表，`schedule.py` / `server.py` / `app.js` 都不用改

手工导入与校验。两个脚本都**只读** JSON，但 `--db` 指的那个库会被整体覆盖，
所以务必指一个临时路径，别指 `data/forgeboard.db`：

```bash
# JSON → SQLite（库非空时需要 --force 才覆盖）
python3 scripts/import_store_to_sqlite.py data/store.json --db /tmp/fb.db

# 逐行比对「JSON 渲染的日历」与「SQLite 渲染的日历」，不一致就非零退出
python3 scripts/diff_render.py data/store.json --db /tmp/fb.db
```

`diff_render.py` 是换存储时的验收工具：v2 / v3 迁移当年怎么验的，这次就怎么验。
