# DailyFit 开源借鉴与渐进式演进实施计划

2026-12-16 · 面向 `dailyfit.cc`（ForgeBoard）的分阶段开发蓝图。

## 0. 核心原则与工程底线

DailyFit 的核心定位是 **「B 站 / YouTube 居家跟练视频排课与打卡工具」**（P9 日期-课程映射引擎 + 多轨轮转/并课/顺延/跨遍追踪），与传统健身房器械记录 App 有本质区别。本计划在吸收 [openGym](https://github.com/DuarteSantos8/openGym)、[workout-cool](https://github.com/Snouzy/workout-cool)、[exercises-dataset](https://github.com/hasaneyldrm/exercises-dataset)、[logpress-public](https://github.com/hasaneyldrm/logpress-public) 与 [wger](https://github.com/wger-project/wger) 的优秀设计时，严守以下四条底线：

1. **开源协议红线**：`openGym` 与 `wger` 采用 **AGPL-3.0**，仅借鉴其产品交互、数据建模与架构思想，**所有实现均在本仓库独立重写**；`exercises-dataset` 的 JSON 文本数据为 MIT，但其 `images/` 与 `videos/` 素材标注 `© Gym visual`，**不直接托管其 GIF/缩略图**，只提取结构化中文动作文本与部位标签。
2. **单一统计口径**：所有回顾指标、肌群分布、热力图均由服务端（`app/schedule.py` / `app/muscles.py`）计算并通过 `app/payloads.py` 随 `/api/state` 下发，不在前端另写一套统计逻辑。
3. **不破坏 P9 不变量与现有存储**：
   - `days[D].plan` 的字典精确往返不变量保持不变；
   - `SettingsPatch` / `DayPatch` 维持 `extra="forbid"`，handler 始终使用 `model_dump(exclude_unset=True)`；
   - 新增独立实体（体征、Webhook、Agent 令牌）走 SQLite 增量表（`SCHEMA_VERSION = 5`），不把大块非排课数据塞进 `store.json` 镜像。
4. **全套测试离线可跑**：每个阶段均附带 `tests/test_*.py` 离线单测，`python3 -m tests.run` 全绿方可合并上 `main` 触发 CD。

---

## 阶段总览与推荐顺序

| 阶段 | 主题 | 主要借鉴来源 | 改动面 | 预期价值 |
| --- | --- | --- | --- | --- |
| **Phase 1** | 肌群分布可视化（迷你图 + 三态热力图）+ 365 天打卡热力图 | openGym | 后端纯函数 + 前端 SVG | 复盘直观度暴涨，直接盘活现有 `keywords.py` |
| **Phase 2** | 训练完成「社交分享图」（Social Share Card） | workout-cool / openGym | 纯前端 Canvas 2D | 零运维成本，强化小红书/朋友圈打卡传播 |
| **Phase 3** | 零空白冷启动（免登录 Live Demo + 精选入门片单） | openGym / logpress-public | 静态数据 + 前端沙盒 + 只读路由 | 解决新用户首次进入空白页流失问题 |
| **Phase 4** | 模块化开关（Modules）+ 轻量 RPE / 体重 / 居家计时器 | openGym / wger | `settings.modules` + 可选表 + 前端组件 | 保持默认界面极简，按需解锁进阶能力 |
| **Phase 5** | 居家热身/拉伸动作子集 + 前端 `app.js` ES Modules 拆分 | exercises-dataset / workout-cool | 离线构建脚本 + 前端 FSD 重构 | 补齐练前热身/练后拉伸，治理 185KB 单文件 |
| **Phase 6** | AI 周报点评与排课草案 + Webhook 提醒 + MCP 入口 | openGym / logpress-public / wger | ModelScope + Webhook + MCP 路由 | 正式衔接 `2026-11-20` 个人 Agent 路线图 |

---

## Phase 1：肌群分布可视化 + 年度打卡热力图

**目标**：让用户一眼看懂「今天练哪、最近练偏了哪、今年坚持了多少天」，零额外输入成本。

### 1.1 后端实现
- **新建 `app/muscles.py`**（纯函数模块，不依赖数据库）：
  - 定义 10 个核心居家大肌群枚举：`chest`（胸）、`back`（背）、`shoulders`（肩）、`arms`（手臂/二头/三头）、`core`（核心/腹肌）、`glutes`（臀）、`quads`（股四头/大腿前侧）、`hamstrings`（腘绳肌/大腿后侧）、`calves`（小腿）、`cardio`（有氧心肺）。
  - 编写 `keywords_to_muscles(keywords: list[str]) -> dict[str, float]`：把 `app/keywords.py` 提取的中文/英文标签（如「下肢」「上肢」「全身」「臀」「深层核心」「hiit」）映射为肌群权重（单部位 `1.0`，复合大类如「下肢」按 `glutes/quads/hamstrings` 各 `0.6` 分配，「全身」均匀分配 `0.4`）。
  - 编写 `review_muscles(store, schedule, today: date) -> dict`：
    - `volume7d` / `volume30d`：近 7 天、近 30 天各肌群累计刺激分值（按已完成主课 + 加练计算）；
    - `recovery`：近 48 小时内练过的肌群（标记「恢复中」与距上次训练小时数）；
    - `untrained`：超过 10 天未练到的肌群清单（用于提示补短板）。
  - 编写 `review_heatmap(store, schedule, today: date, days: int = 365) -> list[dict]`：
    - 返回近 365 天（按周列对齐）每天的 `{date, minutes, sessions, rest, level}`，`level` 为 `0..4`（0=未练/休息，1=≤15m，2=16–30m，3=31–50m，4=>50m）。
- **更新 `app/payloads.py`**：
  - 在 `state_payload()` 中挂载 `reviewMuscles` 和 `reviewHeatmap`（复用已构建的 `schedule`，不做二次模拟）。
  - 在 `todayRow` 及单日详情中附带当天课程解析出的 `muscles: list[str]`（用于迷你肌群图）。

### 1.2 前端实现
- **内置极简 SVG 人体正/背面图**：
  - 每个大肌群对应独立 `<path data-muscle="...">`，颜色严格走现有 CSS 变量（`--accent-rgb` 透明度阶梯），自动适配浅色/深色主题。
  - **「今日」页**：主课卡片右侧挂迷你肌群缩略图（点亮当天目标肌群）。
  - **「回顾」页**：
    1. 顶部新增 **365 天 GitHub 风格打卡热力图**（支持横向滚动 + 悬浮/点击查看当日课程与时长）；
    2. 新增 **肌群分布卡**，支持三态切换：`近 7/30 天训练量` / `恢复中（48h）` / `待唤醒（>10天未练）`。

### 1.3 验收与测试
- 新建 `tests/test_muscles.py`：覆盖中英文关键词映射、并课双视频合并权重、休息日不计入训练量、跨年 365 天热力图边界、空 store 零报错。
- 验收标准：现有所有回顾数字不变；移动端与桌面端 SVG 对齐清晰、深浅主题对比度正常。

---

## Phase 2：训练完成「社交分享图」（Social Share Card）

**目标**：降低用户打卡晒图门槛，强化个人成就感并为 `dailyfit.cc` 带来自然传播。

### 2.1 产品交互
- 触发入口：
  1. 「今日」页点击「标记完成」后，Toast 或完成横幅旁出现「生成打卡图」按钮；
  2. 「记录」页每条已完成历史记录支持点击「分享图」。
- 预览弹窗提供轻量选项：
  - 画幅切换：**3:4 竖版**（适配小红书/手机壁纸，1080×1440） / **1:1 方版**（适配朋友圈，1080×1080）；
  - 风格切换：跟随当前深色/浅色主题；
  - 隐私开关：是否显示昵称与累计连续天数。

### 2.2 技术实现（纯前端 Canvas 2D）
- 新建前端绘制逻辑（Canvas 2x/3x 高清离屏渲染）：
  - 卡片内容：日期 + 星期、今日主课（及并课/加练）标题、片单进度徽章（如 `第 2 遍 · 12/20`）、当日总时长、连续打卡天数、Phase 1 的迷你肌群高亮图、底部极简 `DailyFit · dailyfit.cc` 品牌标识。
  - 导出能力：
    - 「保存图片」（`canvas.toBlob` → `<a download="dailyfit-YYYY-MM-DD.png">`）；
    - 「复制图片」（`navigator.clipboard.write([new ClipboardItem(...)])`，不支持时自动降级提示下载）；
    - 移动端支持调用 `navigator.share({ files })` 唤起系统原生分享面板。
- 字体兜底：优先复用已加载的 `Barlow Condensed` / `IBM Plex Sans`，未加载完成时回退系统无衬线字体，避免空白文字。

### 2.3 验收标准
- 离线环境下可完整生成并下载 PNG；
- 中文长标题自动换行截断不溢出；
- 3:4 与 1:1 两种比例在深浅主题下排版均无重叠。

---

## Phase 3：零空白冷启动（免登录 Live Demo + 精选入门片单）

**目标**：让未注册访客 5 秒体验排课与打卡，让新注册用户 10 秒拥有第一套可跟练课表。

### 3.1 免登录浏览器沙盒 Demo
- **准备示例数据**：新建 `app/static/demo-store.json`（脱敏示例数据：包含 2 套跟练片单、过去 10 天已完成/休息记录、未来 14 天双轨交替排课，以及 1 个并课示例），通过脚本动态把日期偏移到“相对于今天”，确保访客任何时候打开都能看到「今日有课 + 历史有回顾」。
- **前端沙盒拦截层**：
  - 在 `index.html` 登录门页 `#login-gate` 增加次按钮「免登录体验示例看板」；
  - URL 支持 `?demo=1` 直达；
  - 进入 Demo 模式后，所有 `GET /api/state` 走本地示例计算或专用只读接口 `GET /api/demo/state`（由服务端用 `state_payload` 实时渲染，保证前端零重复逻辑），写操作仅在内存态生效并弹出轻量提示；
  - 顶部横幅醒目展示「体验模式（修改不会保存）· 立即登录创建你的课表」。

### 3.2 精选入门片单（Starter Plans）
- **新增静态目录 `app/data/starter_playlists.json`**：
  - 精选 4–5 套公开高口碑居家跟练（例如：徒手全身燃脂、居家哑铃塑形、低冲击无跳跃有氧、睡前/练后拉伸），标注来源（B 站 / YouTube）、集数、单集均时长、所需器械与适合人群。
- **新增后端接口**：
  - `GET /api/library/starters`：返回精选列表（公开只读）；
  - `POST /api/library/starters/{starter_id}/import`：把预置元数据直接写入当前用户片库（**不触发实时爬虫**，秒级完成，可选 `follow: true` 一键开启跟练）。
- **前端空状态引导**：
  - 当新用户片库为空时，「今日」页与「片库」页优先展示精选入门片单卡片，支持一键导入，下方保留原有粘贴 B 站 / YouTube 链接输入框。

### 3.3 验收与测试
- 新建 `tests/test_starters_and_demo.py`：验证 `GET /api/demo/state` 匿名可读且不写库；验证精选片单导入后幂等、不重复建视频、正确进入跟练排期。

---

## Phase 4：模块化开关（Modules）+ 轻量 RPE / 体重 / 居家计时器

**目标**：在不污染默认极简体验的前提下，为进阶用户提供按需开启的可选模块。

### 4.1 模块化开关（Settings → Modules）
- **后端契约**：
  - `app/api/schemas.py` 的 `SettingsPatch` 新增 `modules: dict[str, bool] | None = None`，白名单限定：
    - `muscleMap`（默认 `true`）
    - `heatmap`（默认 `true`）
    - `rpe`（默认 `false`，打卡体感强度）
    - `bodyWeight`（默认 `false`，体重记录与趋势）
    - `timer`（默认 `false`，内置居家计时器）
    - `warmupPack`（默认 `false`，热身/拉伸动作推荐）
    - `aiReview`（默认 `false`，AI 周报与建议）
    - `webhooks`（默认 `false`，Webhook 提醒）
  - 存在 `settings["modules"]`（复用现有 `settings` 表，无需改表结构）。
- **前端「账号」页**：新增「功能模块」卡片，开关即时保存并重新渲染视图；关闭模块只隐藏入口，不删除已存数据。

### 4.2 轻量体感 RPE（可选）
- `DayPatch` 新增 `rpe: Literal[1, 2, 3, 4] | None = None`（1=轻松恢复、2=恰到好处、3=很有挑战、4=力竭），存入 `days[D]["rpe"]`。
- 开启 `rpe` 模块后，打卡抽屉与今日完成卡显示 4 个色块胶囊按钮；「回顾」页展示近 4 周体感强度分布。

### 4.3 体重记录与目标线（可选）
- **数据库增量迁移（`SCHEMA_VERSION = 5`）**：
  - 在 `app/db.py` 新增 `migrate_schema_v5(conn)`，按结构判据增量建表：
    ```sql
    CREATE TABLE IF NOT EXISTS body_metrics (
        user_id   TEXT NOT NULL,
        date      TEXT NOT NULL,
        weight_kg REAL,
        note      TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, date)
    );
    ```
  - 同时支持在 `settings` 中保存 `weightGoalKg` 与单位偏好（`kg` / `jin`）。
- **新增路由 `app/api/metrics.py`**：`GET /api/metrics/weight`、`PUT /api/metrics/weight/{date}`、`DELETE /api/metrics/weight/{date}`。
- **前端**：开启 `bodyWeight` 模块后，在「今日」页提供快捷记体重入口，「回顾」页展示体重趋势折线 + 目标虚线 + 7 日移动均值。

### 4.4 居家快捷计时器（纯前端）
- 开启 `timer` 模块后，侧边栏或今日页右上角出现「计时器」入口（浮窗/全屏切换）：
  - 支持 **倒计时**（如 60s 休息）、**Tabata / HIIT 循环**（练 X 秒 / 休 Y 秒 × N 轮）、**正计时**；
  - 接入 Screen Wake Lock API（训练时屏幕常亮）与 Web Audio API 合成 3-2-1 提示音（零音频文件依赖）。

### 4.5 验收与测试
- 新建 `tests/test_modules_and_metrics.py`：测试 `modules` 白名单校验、`rpe` 边界值、SQLite v4→v5 事务迁移幂等性、多用户 `body_metrics` 严格隔离。

---

## Phase 5：居家动作子集（`exercises-dataset` 裁剪）+ 前端 ES Modules 拆分

**目标**：在不引入前端构建链的前提下解决 `app.js` 膨胀问题，并用结构化中文动作数据补齐“练前热身 / 练后拉伸”。

### 5.1 前端 `app.js` 渐进式模块化拆分（FSD 思路）
当前 `app/static/app.js` 约 185 KB（4,600+ 行），继续叠加 Phase 1–6 功能会显著降低可维护性。保持「零 npm、零 bundler、浏览器原生直出」优势，采用原生 ES Modules（`<script type="module" src="/static/js/main.js">`）按 FSD 思想拆分：

```text
app/static/js/
├── shared/
│   ├── api.js          # fetch 封装、Toast、Demo 拦截层
│   ├── date.js         # 日期格式化与本地日期工具
│   ├── svg-body.js     # 人体正/背面 SVG 肌群组件（Phase 1）
│   └── share-card.js   # Canvas 分享图渲染器（Phase 2）
├── entities/
│   └── store.js        # 前端状态容器与派生 selectors
├── features/
│   ├── day-drawer.js   # 日期详情抽屉（打卡/休息/并课/改主课/RPE）
│   ├── drag-swap.js    # 日历拖拽与交换/插入交互
│   ├── timer.js        # 居家 HIIT/Tabata 计时器（Phase 4）
│   └── warmup-pack.js  # 热身/拉伸动作抽屉（Phase 5）
├── views/
│   ├── today.js
│   ├── plan.js
│   ├── log.js
│   ├── review.js
│   ├── library.js
│   └── account.js
└── main.js             # 路由切换、登录门与初始化
```
- **迁移策略**：逐视图拆出（先抽 `shared/` 和 `views/review.js`），每拆一块跑一次全套测试与浏览器手测，不一次性推倒重来。

### 5.2 居家动作库离线裁剪与融合
- **编写 `scripts/build_home_exercises.py`**：
  - 输入：`exercises-dataset` 的 `data/exercises.json`（MIT）；
  - 过滤规则：仅保留 `equipment` 属于 `body weight` / `dumbbell` / `band` 的动作，按常见居家训练与拉伸场景精选 150–250 个；
  - 字段清洗：仅保留 `id`, `name`, `category`, `target`, `secondary_muscles`, `equipment`, `instructions.zh`, `instruction_steps.zh`，映射为 DailyFit 的 10 大肌群 ID，**彻底剥离 `image` / `gif_url`（避免 © Gym visual 版权风险）**；
  - 输出：`app/data/home_exercises.json`（体积预计 < 250 KB）。
- **产品融合**：
  - 开启 `warmupPack` 模块后，在「今日」页主课下方折叠展示「按今日部位推荐：练前动态热身 / 练后静态拉伸（3–4 动作，点击展开中文分步要点）」，并可一键带入 Phase 4 计时器按每动作 45 秒跟练。

---

## Phase 6：AI 周报点评与排课草案 + Webhook 提醒 + MCP 入口

**目标**：正式落地 `docs/plans/2026-11-20-personal-agent-and-health-roadmap.md` 的阶段 1–2，同时赋予现有 ModelScope 通道更高价值。

### 6.1 AI 周报点评 & 排课建议草案（复用 `MODELSCOPE_TOKEN`）
- **新建 `app/ai_coach.py`**：
  - `POST /api/review/ai-summary`：将本周/上周结构化统计（完成天数、时长、肌群分布、断档情况、可选 RPE）发给 ModelScope 模型，返回结构化 JSON（本周亮点、肌群均衡提示、下周节奏建议），按周缓存避免重复刷额度。
  - 严格遵循「**建议归建议，改动必须先预览再确认**」原则：若 AI 建议把某天设为休息或插入拉伸，只返回提案按钮，点击后走现有 `PATCH /api/days/{date}` 或预览确认流。

### 6.2 Webhook 提醒与自动化出口
- 在 `migrate_schema_v5` 增量建表 `user_webhooks(id, user_id, name, url, secret, events_json, enabled, created_at)`。
- 支持事件：`workout.completed`（打卡完成时异步推送）、`daily.reminder`（配合 VPS cron 按用户设定时间推送今日课表）。
- 安全护栏：禁用内网/回环地址（防 SSRF，参考 `openGym` 的 `ALLOWED_PRIVATE_IPS` 思路）、请求超时 5 秒、附带 `X-DailyFit-Signature` HMAC-SHA256 签名；账号页提供「发送测试消息」按钮。

### 6.3 个人 Agent API & 远程 MCP（衔接 11-20 路线图）
- **令牌与权限管理**：`migrate_schema_v5` 新增 `api_tokens(token_hash, user_id, name, scopes_json, last_used_at, created_at, revoked_at)`，在「账号」页提供创建/撤销个人访问令牌（作用域：`read:schedule`、`read:review`、`write:checkin`）。
- **受限外部接口 + Streamable HTTP MCP**：
  - 首批暴露 4 个幂等工具：`get_schedule(start_date, end_date)`、`get_today()`、`get_weekly_review()`、`checkin_day(date, completed=true)`；
  - 复用现有 FastAPI 业务函数与 P9 引擎，写入打卡保持首次完成时间幂等，不重复记次。

---

## 建议的推进节奏

每完成一个 Phase 即提交、跑通 `python3 -m tests.run` 并推送 `main` 自动发布到 `dailyfit.cc` 验证线上效果：
1. **第一批（立即可见收益）**：Phase 1（肌群图 + 年度热力图） → Phase 2（打卡分享图）；
2. **第二批（公开站增长与留存）**：Phase 3（免登录 Demo + 精选片单） → Phase 4（Modules 开关 + RPE/体重/计时器）；
3. **第三批（长期演进底座）**：Phase 5（前端 ES Modules 拆分 + 居家热身动作子集） → Phase 6（AI 周报 + Webhook + MCP）。
