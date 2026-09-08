# P2b-0.5 · 慢调用移出全局锁 — 设计

> 状态：**已交付** · 设计记录：2026-09-04 · 验收：2026-09-07，分支 `p2b-05-hoist-locks`
> 上游：`docs/plans/2026-09-03-handoff.md` §6「P2b-0.5」、§8 债务「全局写锁仍串行所有写」
> 前置：P2a ✅（SQLite）、P2b-0 ✅（数据层加固）。P2b-0.3 **不是**前置——两者正交，谁先落地都行。
> 后续：P2b-1（FastAPI）、P2b-2（按表增量写，全局锁真正退役）
> 本期**不动**数据层、不动前端。
>
> **2026-09-07：这份文档已从「计划」改写成「已交付的记录」。**
> 全文的行号、常量名与常量值都按合并后的 `p2b-05-hoist-locks` 逐条 grep 复核过。
> 被证伪的判断**保留更正痕迹**（§2.2①、§8.2、§13），
> 不改写成「一开始就想对了」的样子——那是这份文档唯一的价值所在。

---

## 1. 目标

开工前 `app/server.py` 的 `_store_guard` 在**整个请求期间**持有全局 `_STORE_LOCK`
（`app/models.py:31`，本期未动）。于是任何一个慢的网络/子进程调用都会把**整站**冻住：
别人连改一条备注都得排队等它。

**P2b-0.5 只解决「锁被慢调用占着」这一个问题。**
「锁本身存在导致所有写串行」是另一件事，要等 P2b-2 把整体 dump 拆成按表增量写，
本期一个字都不碰。这两件事在交接文档 §8 里被明确记成了**两笔债**，别合并理解。

## 2. 背景与问题

### 2.1 锁罩到哪里

**本节写的是开工前的形状；交付后的形状见 §6。** 开工前的 `_store_guard`：

```python
if not path.startswith("/api/") or path in UNLOCKED_API:
    return nullcontext()
return store_lock()
```

`do_GET` / `do_POST` / `do_PATCH`（交付后 `app/server.py:211-243`）把它套在
**整个 handler 调用**外面。所以除 `UNLOCKED_API`（`/api/parse`、`/api/auth/*`，
交付后 `app/server.py:86-88`）之外的每一个 `/api/*` 请求，
从进入 handler 到写完响应，全程持锁。

`_handle_post`（交付后 `app/server.py:289`）无条件先 `store = load_store()`，
再进入互斥的 `if path == ...: return ...` 链——各分支都以 `return` 结尾，天然互斥，
条件判断本身不触碰 store。这是所有分支共享的入口形状，下面五条裁决都建立在它之上。

### 2.2 P2b-0.3 之后**仍然存在**的慢路径

**立项理由是这三条，按重要性排序。** 它们都是 P2b-0.3 落地之后还活着的。

**① Data API 自己的两个循环 —— 最重要，而且是 P2b-0.3 新引入的。**

> **2026-09-07 更正。** 本条原本写的是「oEmbed 批量回退，最坏 1350 秒」。
> P2b-0.3 上线后逐条 grep 确认：**那个循环不存在，也不会存在。**
> P2b-0.3 §12 的原话是「API 报错时**可以**回退 oEmbed」——是许可不是要求，
> 实现选择了不建它（API 报错直接抛出）。`oembed_lookup` 在全仓库只有两个调用点，
> **都是单条**：`app/providers/__init__.py:156`（单 URL）和 `app/schedule.py:139`（单个 extra）。
> `app/schedule.py:176` 那个 `[fetch_and_fill_extra(...) for ex in extras]` 确实是循环，
> 但它在 `repair_store_extras` 里，而该函数**没有任何路由到达**，只被 `tests/test_extras.py` 引用。
> 原文的 1350 秒是对一条被许可但未采纳的设计的推演，不是代码事实。
>
> **但立项理由没有变弱，只是换了位置——而且量级一样。** 真正无界的循环是下面这两个，
> 它们同样是 P2b-0.3 新引入的、同样在锁内、同样二十分钟量级。

P2b-0.3 给 YouTube 换了官方入口，同时引入了两个**页数封顶、时间不封顶**的循环：

| 循环 | 位置 | 每轮 | 轮数上限 | 最坏总耗时 |
| --- | --- | --- | --- | --- |
| `_api_pages` 翻页 | `app/providers/youtube.py:167` | `_api_get`，`_API_TIMEOUT = 15`（`:52`） | `_MAX_PAGES = 40`（`:56`） | **600 秒** |
| `_videos_details` 分批 | `app/providers/youtube.py:211` | 同上 | `ceil(N/50)`，N 来自上一行，最大 2000 → 40 批 | **600 秒** |

> 「最坏总耗时」这一列是**开工前**的值。交付后两者各自被 180 秒预算封住，见 §8.2。

一次大播放列表的导入会**先后**走完这两个循环，所以单次请求的最坏耗时是
**1200 秒（20 分钟），全程握着全局锁**。

> 注意这两个循环各自都有 `_MAX_PAGES` / `ceil(N/50)` 的**轮数**上限——
> 这正是本期要讲的那个区别：**轮数封顶不等于时间封顶。**
> 40 轮正常响应约 12 秒，40 轮全部超时是 600 秒，两者差 50 倍，而代码对此一无所知。
> 这是本期时间上限最主要的目标。

**② GitHub sync。** `app/sync_github.py:43-63` 的 `_request` 单次 `timeout=60`（`:56`）。
`push_store` 里两次（`:92`、`:110`），`pull_store` 里一次（`:73`）。
每次调用**本身有界**，所以它不需要额外的循环预算——它需要的是**挪出锁**（§5.3）。

**③ yt-dlp 回退路径。** P2b-0.3 之后，配了 key 的生产环境不再走 yt-dlp；
但**没配 key 时它仍然是活的**（本机开发、key 配错、key 还没建）。
`enrich_durations`（`app/providers/youtube.py:486`）的分批
（`:527`，`max(90, 30 * len(urls))`）+ 整批失败后逐条重试（`:540-555`，`timeout=60` 在 `:549`）
这个结构本身**无界**，P2b-0.3 §2② 实测 50 个视频 ~200 秒。

### 2.3 已确认不用动的路径

调研已逐个 grep 确认，以下三条锁内**没有**任何网络或子进程调用，本期一个字节都不改：

- `POST /api/export/md`（`app/server.py:364-368`）——`export_markdown` 全程纯计算 + 一次本地文件写
- `POST /api/store/import`（`app/server.py:391-397`）——数据来自请求体，校验后直接 `save_store`
- `GET /api/state`（`app/server.py:274-277` → `state_payload`，`app/server.py:144`）——
  `hydrate_store_extras`（`app/schedule.py:155`）不发网络请求

## 3. 明确不做

- **不动 `/api/sync/pull` 的锁结构。** 挪它会开一个静默丢数据的窗口，记为债务，见 §14.1。
- **不动 `addExtra` 的锁结构。** 只让它享受时间上限，见 §5.5。
- **不做 P2b-2 的按表增量写，不让全局锁退役。** 锁还在，只是不再被慢调用占着。
- **不改任何单次调用的超时值。** 本期加的是**一轮循环的总预算**，不是改单次超时。
- **不改前端。** `app/static/app.js` 零改动。
- **不拆 `_store_guard`。** 见 §6：改成 opt-in 名单，不是让每个 handler 各管各的。
- **不引入任何 pip 依赖。** 本项目零依赖、纯标准库，测试仍是 `python3 -m tests.run`。
- **不重新讨论 B 站的部署可用性。** P2b-0.3 已裁定线上暂不支持 B 站，本期沿用那个裁决。
- 不动 `app/models.py` 的锁定义、不动 `app/db.py`、不动数据层。

## 4. 已定的决策

| # | 决策 | 理由 |
| --- | --- | --- |
| D1 | 三条路径挪锁：`library/import`、`library/enrich-durations`、`sync/push` | 三条都已确认「慢调用与 store 写入可切开」，见 §5 |
| D2 | `sync/pull` **不挪**，记债；`addExtra` **不挪**，只让它享受时间上限 | 前者会开丢数据窗口，后者收益/风险不划算，见 §5.4、§5.5 |
| D3 | 锁的形状改成 **opt-in 名单** `SELF_LOCKED_API`，名单外行为逐字节不变 | 拆掉 `_store_guard` 等于把今天所有路由都置于风险中 |
| D4 | 先修 `enrich_library_videos` 的 `**v` 覆盖 bug，**这是挪 ② 的前置条件，不是可选项** | 不修它，挪出锁只会把覆盖窗口从毫秒放大到几十秒，见 §7.1 |
| D5 | **锁内的每一个外部调用都必须有总时间上限**，用绝对截止时刻 + 每轮检查 | 把最坏情况从「无界」变成「有界」，见 §8 |
| D6 | 时间上限的**首要目标是 `youtube._api_pages` 和 `youtube._videos_details`**（§2.2 ①），其次是没配 key 时仍然活着的 yt-dlp `enrich_durations` | 这三条是 P2b-0.3 之后仍然「轮数封顶、时间不封顶」的循环。**原文写的是「oEmbed 批量回退」，那个循环不存在**，见 §2.2① 的更正 |
| D7 | 超预算的行为**按语义分两种**：拿元数据的（`_videos_details` / `enrich_durations`）返回已拿到的部分；拿集合的（YouTube 翻页 / B 站分页）抛 `ParseError` | 缺标题/时长是正常状态，落 `duration_from_title` 兜底；截断的集合和完整的长得一模一样，会静默导入一个错的列表 |
| D8 | 预算取值：`_PAGES_BUDGET_SEC` / `_DETAILS_BUDGET_SEC` / `_YTDLP_BUDGET_SEC` 各 **180 秒**（前两者**各自独立计时**），B 站 `_PAGING_BUDGET_SEC` **120 秒** | 依据见 §8.2。交付后的实际取值就是这四个常量 |
| D9 | `_MAX_PAGES = 60` 那条 B 站参数 bug **顺带修**（套同一个 helper），**不作为立项理由** | 线上第 1 页就 412 快速失败，走不进分页循环，见 §7.2 |
| D10 | 慢调用返回后**必须重新 `load_store()`**，按 id 做字段级合并 | TOCTOU 硬规矩，见 §9 |
| D11 | 验收用 `scripts/diff_render.py` 做改前改后**逐行全等**比对 | 单用户场景下行为不应有任何变化，这是本项目一贯的验收方式 |

## 5. 五条路径的裁决

### 5.1 `POST /api/library/import` —— 做（最干净的一条）

调用链：`app/server.py:340-341` → `Handler._import`（`app/server.py:506` 起）。
慢调用在 `app/server.py:519-520`：

```python
if data.get("enrichDurations", True):
    videos = enrich_durations(videos, limit=None)
```

**为什么能整段挪走：**

- 输入不依赖 store。`videos = data.get("videos") or []`（`app/server.py:514`）
  直接来自请求体（客户端之前 `/api/parse` 的结果原样带回）。
- 输出是一个**全新的 list**。`enrich_durations`（`app/providers/__init__.py:170-191`）
  第一行 `out = [dict(v) for v in videos]`（`:174`），provider 内部版本同款
  （`youtube.py:501`、`bilibili.py:571`），返回新列表，不改传进去的 `videos`。
- `load_store()` 到慢调用之间只有几个局部变量赋值，不碰 store。

**交付形状：** `_import`（`:506-523`）先在**无锁**状态跑完 `enrich_durations`，
再 `with store_lock():` 调 `_import_write`（`:525` 起），
写入这一半在锁内**自己**跑 `load_store()`（`:537`）——
拿到的是网络回来那一刻的 store，不是发起时刻的。
**不需要**任何「先读一次 store 判断要不要 fetch」的预备阶段。

### 5.2 `POST /api/library/enrich-durations` —— 做，但必须先修合并 bug

改前（`app/server.py:303-310`）：

```python
ids = data.get("videoIds")
stats = enrich_library_videos(store["library"]["videos"], ids)
save_store(store)
```

慢调用在 `enrich_library_videos` 里。
**这条的输入依赖 store**：拿锁之前必须先有一份快照才能算出要 fetch 谁。

**做法（两段式）：**

1. **进锁** → `load_store()` → 取出 `batch` 快照（`[dict(v) for v in ...]`，
   要 copy，不能把真实 store 里的 dict 引用带出锁）→ **放锁**
2. **锁外** → `enrich_durations(batch, limit=None)`
3. **重新进锁** → **重新 `load_store()`** → 按 id 只回写 `durationSec` → `save_store`

第 3 步的合并规则是 §7.1 Bug A 修好之后的那一套，**不是**改前那行 `**v`。
**先修 bug 再挪锁**，顺序不能反（D4）。

**交付形状**（`app/server.py:343-363`）：三步分别落在
`select_library_batch`（`app/providers/__init__.py:194-205`）、
锁外的 `enrich_durations`、
以及 `with store_lock():` 里重新 `load_store()`（`:353`）之后的
`merge_enriched_durations`（`app/providers/__init__.py:207-241`）。

> **这条也是 §8 时间上限最容易兑现的地方**——一次点「补全时长」就是一整批视频。
> 配了 key 走 `youtube._videos_details`（`_DETAILS_BUDGET_SEC`），
> 没配 key 走 yt-dlp 那条（`_YTDLP_BUDGET_SEC`）。
> **原文这里写的是「那 600 秒 oEmbed 回退」，那条回退不存在**，见 §2.2① 的更正。

### 5.3 `POST /api/sync/push` —— 做（形状最简单）

`app/server.py:400-408`：`result = push_store(store, message=data.get("message"))`。

`push_store`（`app/sync_github.py:86`）**只读快照、从不回写**：
它把整个 `store` 序列化上传，返回 `{"ok", "commit", "path", "repo"}`，
**这条路径全程没有 `save_store`**。

**做法：** 进锁 → `load_store()` 拿快照 → **立刻放锁** → 两次 GitHub 调用全程锁外 →
**事后不再进锁**，直接把结果 json 化返回。

唯一要接受的是：push 上去的是**发起时刻**的快照，可能不是网络调用结束那一刻最新的 store。
这是新鲜度问题，**不是正确性问题**——因为 push 从不做「读-改-写」。

### 5.4 `POST /api/sync/pull` —— 不做，记为债务

`app/server.py:410-417`（**未改，交付后仍在锁内**）：

```python
remote = pull_store()
save_store(remote)
```

`save_store(remote)` 是**整库覆盖**，不是合并。挪出锁会开一个**静默丢数据的窗口**：
下载那 60 秒里，任何一个别的写请求（比如一次 `PATCH /api/days/<date>`）都能完整跑完
`load_store → 改 → save_store`；等 pull 转回来执行 `save_store(remote)`，
会把这次合法的本地写入**整份覆盖冲掉**，而且没有任何报错——`save_store`
不检查「我进锁的时候 store 是不是还是我离锁前那一份」。

**今天之所以没这个问题，是因为锁把整个 pull 请求钉成了排他执行**，
「拉取期间本地又改了」在当前实现里不可能发生——不是被合并掉的，是被锁挡在门外的。

正确解法需要**冲突检测**：跨锁边界比对 store 指纹，不一致就报冲突而不是静默覆盖。
那是一道独立的设计题，超出「只挪慢调用」的范围。

> **记为债务，`P3 多用户之前必须解决。`** 见 §14.1 与交接文档 §8。

### 5.5 `PATCH /api/days/<date>` 的 `addExtra` —— 不挪锁，只让它享受时间上限

`_handle_patch`（`app/server.py:420-504`）在**同一个** `store` 对象上，
把十个字段的写入全部排在 `addExtra` 分支（`app/server.py:492-496`）**之前**：
`status`（`:434`）、`restReason`（`:438`）、`shiftSchedule`（`:440`）、
`mainOverrideVideoId`（`:442`）、`consumeTrack`（`:444`）、`courseCount`（`:447`）、
`note`（`:459`）、`extras`（`:461`）、`completed`（`:463`）、`overrideVideo`（`:474`）。

慢调用藏在 `add_day_extra`（`app/days_ops.py:28-58`）→
`fetch_and_fill_extra`（`app/schedule.py:129-152`）里，而且**是函数内部原地改传进来的
`store`，还改了两次**：`apply_fetched_video`（`app/schedule.py:107-126`）在 `:125`
调 `_remember_library_video`（`:95-104`）写一次，`add_day_extra` 自己在
`app/days_ops.py:41-57` 又显式合并写一次。

挪它要：两阶段加锁 + 一个影子 store 隔离网络期间的原地写 + 去重检查
（`app/days_ops.py:36-39`）必须用重新进锁后的新鲜 `day.extras` 重做。
**风险收益不划算**，何况 P2b-0.3 之后 YouTube 那半边已经很快了。

**本期它什么都没改**——`fetch_and_fill_extra` 在 `app/schedule.py:139` 走的
`quick_lookup` 是**单次** oEmbed 调用（12 秒有界），`:146` 的 `parse_url` 也是单视频。
它顺带受益于 §8 给循环加的预算（B 站合集/系列/收藏夹分页那四条），仅此而已。

## 6. 锁的形状怎么改

**不要**把 `_store_guard` 拆掉、让每个 handler 各管各的——那是把今天**所有**路由
都置于风险中，换来的只是三条路径的改进。

改成 **opt-in 名单**：新增一个集合 `SELF_LOCKED_API`（交付在 `app/server.py:90-92`），
语义是「这些路由自己管锁」。`_store_guard`（`:195-209`）对名单里的路由返回 `nullcontext()`
（`:207-208`），handler 内部自己 `with store_lock():` 包住读-改-写那一段。

**名单外的路由行为和改前逐字节相同。**

`UNLOCKED_API`（交付后 `app/server.py:86-88`）已经存在，语义是「**完全不要锁**」。
两者都是「不走那把总锁」，但含义完全不同：

| 集合 | 语义 | 谁在里面 |
| --- | --- | --- |
| `UNLOCKED_API` | **压根不碰 store**，所以整个请求都不需要锁 | `/api/parse`、`/api/auth/*` |
| `SELF_LOCKED_API` | **要碰 store**，但自己决定什么时候持锁、持多久 | `/api/library/import`、`/api/library/enrich-durations`、`/api/sync/push` |

一句权威表述，代码里 `app/server.py:71-84` 的注释块也是这么写的：

> **`UNLOCKED_API` = 完全不碰 store；`SELF_LOCKED_API` = 写 store，但自己管锁。
> 把一条会写 store 的路由放进 `UNLOCKED_API` 是静默丢更新——不会报错，
> 没有任何东西会告诉你。**

**名字和注释必须把这个区别写清楚**，否则下一个人一定会把「不要锁」和「自己管锁」搞混。

### 6.1 `_handle_post` 的 `load_store()` 为什么仍然是无条件的

`app/server.py:329-330` 交付后长这样：

```python
with nullcontext() if path in UNLOCKED_API else store_lock():
    store = load_store()
```

**`load_store()` 本身一个字没动，仍然对每一条 POST 无条件执行。**
只有它外面那圈锁变了。两条理由，缺一条这里就会写错：

1. **`load_store()` 不是纯读。** 空库时它导入 legacy JSON、跑迁移、补写缺失的镜像，
   还可能抛 `StaleDatabaseError`。给某些分支跳过它，会改变那些请求实际做的事情，
   而不只是快一点。
2. **`/api/parse` 今天是完全无锁读 store 的**（它在 `UNLOCKED_API` 里）。
   在这里无条件加锁会让它开始堵在写者后面——最长堵 `sync/pull` 那 60 秒，
   正是它当初被豁免的那个卡顿。所以这一圈必须保留 `UNLOCKED_API` 的豁免。

其余路由走到这里时，`do_POST` 的 `_store_guard` 已经在**同一个线程**上持着锁，
而 `_STORE_LOCK` 是 `threading.RLock`，所以这一圈对它们只是一次计数器 +1，别无其他。

## 7. 两个前置 bug

这两个和锁无关，但要在本期一起修。

### 7.1 Bug A —— `**v` 覆盖 ✅ 已修

**这是 §5.2 的前置条件，不是可选项。**

改前的 `enrich_library_videos`：

```python
for v in enrich_durations(batch, limit=None):
    vid = v.get("id")
    if not vid:
        continue
    library_videos[vid] = {**library_videos.get(vid, {}), **v, "id": vid}
```

`v` 带着的是**整份陈旧快照的全部字段**（title / url / keywords / …），不只是 `durationSec`；
而 `library_videos` 就是 `store["library"]["videos"]` 本身（由路由直接传进去），
所以这一行**就是在改 store**。

今天没出事，纯粹是因为锁把整个请求钉成单线程执行——从取 snapshot 到合并之间
过的是 0 个其他请求。**挪出锁之后，网络等待期间任何人对同一视频做的 title / keywords
编辑都会被这次合并用旧快照悄悄盖掉。**

> **不修它，挪出锁只会把覆盖窗口从毫秒放大到几十秒。**

**修法：只回写 `durationSec` 这一个字段。**

还要写清楚一条，容易漏：

> **如果某个 video 在网络等待期间已经从 library 里被删掉了，跳过它，不要复活。**

天真的 `lib[vid] = {...}` 会把用户刚删掉的视频重新写回去。合并前先判断 `vid in lib`。

**交付形状。** 这一段拆成了两个**可以被测试直接调用的纯函数**
（`app/providers/__init__.py`，两者都不做 I/O、不读全局）：

| 函数 | 位置 | 做什么 |
| --- | --- | --- |
| `select_library_batch` | `:194-205` | 按 id 取快照，返回 `dict(...)` **拷贝**——不让 live 引用越过锁边界被锁外改写 |
| `merge_enriched_durations` | `:207-241` | **只写 `durationSec`**；`durationSec is None` 不写（那是「还不知道」，不能盖掉别人刚填的值）；`vid` 已不在 library 就跳过，**不复活** |

`enrich_library_videos`（`:243-257`）保留为「单次调用形态」，
内部改成依次调这两个函数——需要把 enrich 挪出锁的调用方（§5.2）
则自己驱动这三步，好在中间放锁。

### 7.2 Bug B —— `_MAX_PAGES = 60`（`app/providers/bilibili.py:46`）：顺带修

`_season_archives`（`app/providers/bilibili.py:218-243`）和
`_series_archives`（`:245-274`）都循环最多 `_MAX_PAGES` 次，
每页一次 `_TIMEOUT = 15`（`:37`）的 HTTP 调用——这个乘积在理论上是个很大的数。

**但它在生产上不可达。** P2b-0.3 已裁定 **B 站在 VPS 上暂不支持**：
线上 API 在第 1 页就返回 412 快速失败（`app/providers/bilibili.py:96-105` 的 `_api_get`
会把它变成中文 `ParseError`），**根本走不进分页循环**。

所以这是一个**潜在**参数 bug，不是线上风险。
**本期按「顺带修」处理**——§8 的时间上限 helper 是通用的，套到这两个函数上不额外花钱。
它**不构成** P2b-0.5 的立项理由；立项理由是 §2.2 那三条。

## 8. 时间上限：本期最值钱的一条通则

> **锁内的每一个外部调用都必须有总时间上限。**

开工前只有**单次调用超时**（oEmbed 12s、yt-dlp 90s、YouTube API 每次 15s、
B 站每页 15s、GitHub 60s），缺的是**一轮循环的总预算**。
把最坏情况从「无界」变成「有界」，比任何单条 hoist 都便宜、都值钱。

真正咬人的是 §2.2 ① 那两条：**`_api_pages` 和 `_videos_details` 每轮一次 15 秒的 API 请求，
轮数封顶 40，时间不封顶**——正常 40 轮约 12 秒，40 轮全超时是 600 秒，
而这两个循环在一次大播放列表导入里**先后**各跑一遍。

> **更正（2026-09-07）。** 原文这里写的是「oEmbed 一条 URL 一次请求，批量回退时是 N 次串行」。
> 那条批量回退**不存在**，见 §2.2① 的更正块。量级没变，位置换了。

### 8.1 做法

一个小 helper：在多次调用的操作**开始时**算出**绝对截止时刻**
（`time.monotonic() + budget`），循环每轮开始前检查一次。
用 `monotonic` 不用 `time.time()`，避免系统时钟被调整时算出负预算。

**交付形状：** `TimeBudget`（`app/providers/base.py:28-62`），零依赖、纯标准库。
`__init__(seconds, clock=None)` 一次性算出 `self.deadline`，`expired()` 每轮读一次。
时钟走的是**模块级 `monotonic`**（`base.py:13` import 进来），
所以测试 `patch.object(base, "monotonic", fake_clock)` 就能整体接管，
不必给每个调用点传 clock——`tests/test_time_budget.py` 的 `fake_clock` 就是这么做的。

### 8.2 预算取值（已交付，值就是代码里的常量）

**七个循环**加了预算，两种超预算行为。下表的常量名与常量值都可以直接 grep 到：

| 循环 | 常量 | 值 | 超预算行为 |
| --- | --- | --- | --- |
| `youtube._api_pages`（`youtube.py:167`） | `_PAGES_BUDGET_SEC`（`:64`） | **180s** | **抛** `ParseError(ERR_PAGES_TIMEOUT)`（`:73`、`:180`） |
| `youtube._videos_details`（`:211`） | `_DETAILS_BUDGET_SEC`（`:65`） | **180s** | **返回已拿到的部分**（`:234-235` `break`） |
| `youtube.enrich_durations` 的 yt-dlp 半边（`:486`） | `_YTDLP_BUDGET_SEC`（`:285`） | **180s** | **返回已拿到的部分**；**分批段（`:519-520`）和逐条重试段（`:543-544`）两处都查** |
| `bilibili._season_archives`（`bilibili.py:218`） | `_PAGING_BUDGET_SEC`（`:53`） | **120s** | **抛** `ParseError(_PAGING_TIMEOUT_MSG)`（`:54`、`:229`） |
| `bilibili._series_archives`（`:245`） | 同上 | **120s** | **抛** `_PAGING_TIMEOUT_MSG`（`:254`） |
| `bilibili._parse_fav`（`:375`） | 同上 | **120s** | **抛** `_FAV_TIMEOUT_MSG`（`:55`、`:383`） |
| `bilibili._list_kind`（`:331`） | 同上 | **120s** | **抛** `_LIST_KIND_TIMEOUT_MSG`（`:56`、`:346`） |

依据（沿用开工前定下的推算，实测数据来自 P2b-0.3 §2）：

- **180 秒（YouTube）**：单次 15 秒超时，180 秒容得下 12 次超时请求，
  或几百次正常请求（实测单次 API 响应 ~0.3 秒，29 条列表整轮 1.3 秒），同时把 600 秒封死。
- **180 秒（yt-dlp）**：50 个视频按批约 80 秒（P2b-0.3 §2④ 实测），
  180 秒留足正常余量，同时封死「整批失败后逐条重试」那 ~200 秒的失败风暴。
- **120 秒（B 站）**：实测单页响应 ~0.4 秒，60 页正常约 20 秒；
  120 秒容得下约 8 次超时页或约 300 次正常页。**不作为立项理由**，见 §7.2。

**单次调用的超时值保持不变，本期一个都没动。**

#### 8.2.1 两个 YouTube 预算各自独立计时，不共用一份

`_PAGES_BUDGET_SEC` 和 `_DETAILS_BUDGET_SEC` 是两个常量、两个 `TimeBudget` 实例。
`youtube.py:65` 的行内注释就写着 `timed separately from _PAGES_BUDGET_SEC, never shared`。

理由：`_api_playlist` 先走 `_api_pages` 再走 `_videos_details`。
共用一份预算会让第二个循环的可用时间取决于第一个循环有多慢——
一个慢的翻页会连带吃光所有时长查询的时间。那是把两条独立故障耦合起来。
`tests/test_time_budget.py::test_the_two_api_loops_do_not_share_one_budget` 钉这一条。

#### 8.2.2 `_MAX_PAGES` 一个都没删

`youtube._MAX_PAGES = 40`（`youtube.py:56`）和 `bilibili._MAX_PAGES = 60`
（`bilibili.py:46`）**都还在**，并且在代码注释里写清了分工
（`youtube.py:58-63`、`bilibili.py:48-53`）：

> **轮数上限管「跑飞的循环」，时间上限管「慢的循环」。**
> 40 轮每轮 0.3 秒是 12 秒，40 轮每轮全超时是 600 秒——
> **轮数上限分不出这两者**，时间上限分不出「一轮跑一万次」。

两者是**分工，不是替代**。删掉任何一边都会漏掉另一边防的那种故障。

### 8.3 超预算之后的行为——按语义分两种

这个区分必须在实现里写明白，两条不能互抄：

| 位置 | 超预算之后 | 为什么 |
| --- | --- | --- |
| `_api_pages` 翻页 | **抛 `ParseError`** | 它拿的是**播放列表这个集合**。截断的列表长得和完整的一模一样——用户会导入一个少了一半的播放列表而毫不知情。和 B 站分页同理，必须出声 |
| `_videos_details` 分批 | **停下，返回已拿到的部分** | 它拿的是**时长和标题这类可选元数据**。缺的那些 `durationSec` 会是 `None`，落到 `duration_from_title` 兜底，这是本来就有的正常状态 |
| yt-dlp `enrich_durations` | **停下，返回已拿到的部分** | `durationSec is None` 会落到 `duration_from_title` 兜底（`app/providers/youtube.py:557-559`），缺一些是本来就有的正常状态 |
| B 站分页 `_season_archives` / `_series_archives` | **抛 `ParseError`** | **截断的播放列表长得和完整的一模一样**，会静默导入一个错的集合——这种必须出声 |
| B 站 `_parse_fav` | **抛 `ParseError`** | 同上：收藏夹也是一个**集合**，截断的和完整的长得一样 |
| B 站 `_list_kind` | **抛 `ParseError`** | 它是**判别器**，见 §8.3.1 |

通则是：**拿「可选元数据」的循环超时就返回部分；拿「一个集合」的循环超时必须抛错。**

`ParseError` 的消息要说清是超时截断，走现有的 `ParseError` 通道
（`app/server.py` 已把它映射成 400 `{"error": str(e)}`，前端读的就是 `data.error`），
**不新增异常类型**。四条消息分别是 `ERR_PAGES_TIMEOUT`（`youtube.py:73`）、
`_PAGING_TIMEOUT_MSG` / `_FAV_TIMEOUT_MSG` / `_LIST_KIND_TIMEOUT_MSG`（`bilibili.py:54-56`）。

### 8.3.1 后两条是开工后追加的——追加的判据比清单本身重要

`_parse_fav` 和 `_list_kind` **不在开工时的清单里**（原 §10.4 只点名了两个 `_archives`）。
把它们补上，靠的不是「再数一遍函数」，而是换了一条判据：

> **不是「函数在不在清单里」，而是
> 「这个循环超时之后，会不会静默产出一个错的结果」。**

按这条判据逐个过：

- **`_parse_fav`** 累积的是**收藏夹这个集合**，截断后和完整的长得一模一样 → **抛**。
- **`_list_kind`** 是**判别器**，不是集合，但它的失败更阴：
  超时若返回 `""`，`_parse_list`（`bilibili.py:369-372`）会把它读成
  「不是 series」，于是**静默落到 `_parse_season`**，一个系列被当成合集解析。
  这里必须写明**两种 `""` 的区别**：

  | `""` 的来历 | 是不是合法结论 | 怎么退出 |
  | --- | --- | --- |
  | **查完了，确实不是 series** | 是 | 仍然 `return ""` |
  | **没查完（预算耗尽）** | **不是** | **抛 `_LIST_KIND_TIMEOUT_MSG`** |

  「两者不能共用一个出口」——`bilibili.py:335-342` 的 docstring 就是这么写的。
  `tests/test_time_budget.py` 为此专门留了一个**对照组**：
  `test_list_kind_still_answers_empty_when_it_did_finish_and_found_nothing`。

**结果：仓库里已经没有「轮数封顶但时间不封顶」的锁内循环了。**

## 9. TOCTOU：重新进锁之后的硬规矩

> **挪出锁的慢调用返回后，必须重新 `load_store()`，在新快照上按 id 做字段级合并，
> 绝不能把锁外那份陈旧快照整个写回去。**

这条对本期的每一条改动都成立，没有例外。理由就是 §7.1：
锁外那份快照的「陈旧」窗口从毫秒变成了几十秒，
任何「整段写回」都是在用几十秒前的数据覆盖现在的数据。

`sync/push`（§5.3）是唯一不受这条约束的——因为它**根本不写回**。
正因如此它才是三条里最简单的一条。

交付后这条规矩在三处兑现：`_import_write`（`app/server.py:537`）、
`/api/library/enrich-durations`（`:353`）各自在重新进锁后**自己** `load_store()`；
`sync/push`（`:400-408`）事后不再进锁。

## 10. 改动清单（已交付，行号是合并后的）

### 10.1 `app/server.py`

- [x] 新增 `SELF_LOCKED_API` 集合（`:90-92`），注释写清它与 `UNLOCKED_API` 的区别
      （`:70-84`，§6 那张表）
- [x] `_store_guard`（`:195-209`）对 `SELF_LOCKED_API` 里的路由返回 `nullcontext()`（`:207-208`）
- [x] `_handle_post`（`:289` 起）：**`load_store()` 仍然是无条件的**（`:330`），
      改的只是外面那圈锁——`with nullcontext() if path in UNLOCKED_API else store_lock():`
      （`:329`）。**取舍与理由见 §6.1**，其余分支的行为一个字节没变
- [x] `/api/library/import`（`:340-341`）+ `_import`（`:506` 起）：
      `enrich_durations`（`:519-520`）在无锁状态先跑完，
      写入拆到 `_import_write`（`:525` 起）留在锁内，锁内自己 `load_store()`（`:537`）
- [x] `/api/library/enrich-durations`（`:343-363`）：改成 §5.2 的两段式
- [x] `/api/sync/push`（`:400-408`）：锁内取快照 → 放锁 → 上传 → 事后不进锁

### 10.2 `app/providers/__init__.py`

- [x] 修 Bug A：合并改成**只回写 `durationSec`**；`durationSec is None` 也不写，
      免得盖掉别人在等待期间刚填上的值
- [x] 合并前判断 `vid in library_videos`，**等待期间被删的视频不复活**
- [x] 抽成两个可以被测试直接调用的**纯函数**：
      `select_library_batch`（`:194-205`，返回 `dict(...)` 拷贝）与
      `merge_enriched_durations`（`:207-241`）
- [x] `enrich_library_videos`（`:243-257`）保留为「单次调用形态」，内部改为调这两个函数

### 10.3 `app/providers/youtube.py`

- [x] **`_api_pages`（`:167-192`）加 180 秒总预算**（`_PAGES_BUDGET_SEC`，`:64`）——最重要的一条。
      超预算**抛 `ParseError(ERR_PAGES_TIMEOUT)`**（`:73`、`:180`），
      消息说清是「翻页超时，列表可能不完整」——截断的播放列表必须出声，不能静默返回半份
- [x] **`_videos_details`（`:211-249`）加 180 秒总预算**（`_DETAILS_BUDGET_SEC`，`:65`），
      **与上一条各自独立计时**（`:65` 行内注释：`never shared`）。
      超预算**停下、返回已拿到的部分**（`:234-235`），没拿到的 id 不出现在返回字典里，
      调用方原有的「id 缺失就保留条目、交给标题兜底」逻辑照旧生效
- [x] `_MAX_PAGES = 40`（`:56`）**保留**，注释（`:58-63`）写清**轮数上限和时间上限的分工**：
      前者防跑飞的循环，后者防慢的循环，缺一不可
- [x] `enrich_durations`（`:486-560`）的 yt-dlp 半边加 180 秒总预算
      （`_YTDLP_BUDGET_SEC`，`:285`），超预算**停下返回已拿到的部分**，
      收尾的 `duration_from_title` 兜底（`:557-559`）照跑
- [x] 单条重试那段（`:540-555`）**也在预算内**（`:543-544` 有一次独立的 `expired()` 检查），
      没有绕过——它正是 ~200 秒失败风暴的来源

> **2026-09-07：P2b-0.3 已上线**（`453b7ea`），上面几条针对的都是**已经存在的代码**。
> 原先这里有一条「如果 P2b-0.3 尚未落地就别写空壳」的提醒，已不适用——
> 但它提醒的那件事仍然成立，只是换了对象：
> **不要给 oEmbed 回退循环加预算，那个循环不存在**（见 §2.2① 的更正）。交付时也确实没加。

### 10.4 `app/providers/bilibili.py`

原计划只是「顺带修」§7.2 那两个 `_archives`（见 §7.2，**不作为立项理由**）。
交付时按 §8.3.1 的判据多补了两条：

- [x] `_season_archives`（`:218-243`）、`_series_archives`（`:245-274`）
      加 120 秒总预算（`_PAGING_BUDGET_SEC`，`:53`），超预算**抛** `_PAGING_TIMEOUT_MSG`（`:54`）
- [x] **追加：** `_parse_fav`（`:375-416`）同一份预算，超预算**抛** `_FAV_TIMEOUT_MSG`（`:55`）
- [x] **追加：** `_list_kind`（`:331-367`）同一份预算，超预算**抛** `_LIST_KIND_TIMEOUT_MSG`（`:56`）。
      **不能返回 `""`**——理由见 §8.3.1 那张「两种 `""`」的表
- [x] `_MAX_PAGES = 60`（`:46`）**保留**（轮数上限仍有意义），
      但真正封顶的是时间预算，注释（`:48-53`）写清了两者的分工

### 10.5 时间预算 helper

- [x] `TimeBudget` 放在两边都能 import 的 `app/providers/base.py`（`:28-62`），
      **零 pip 依赖**，用 `time.monotonic()`（`base.py:13`）
- [x] 时钟可注入：`TimeBudget(seconds, clock=None)`，且默认读的是**模块级** `monotonic`，
      所以测试 `patch.object(base, "monotonic", 假时钟)` 能整体接管，
      测「预算生效」不用真的等（`tests/test_time_budget.py` 全程零 sleep）

### 10.6 预期不用改的文件（改完自查）

`app/models.py`、`app/db.py`、`app/schedule.py`、`app/days_ops.py`、
`app/keywords.py`、`app/static/app.js`。

> **交付后自查结果：这六个文件一个字节都没动。**
> 本期实际改动只有五个文件：`app/server.py`、`app/providers/__init__.py`、
> `app/providers/base.py`、`app/providers/youtube.py`、`app/providers/bilibili.py`，
> 外加两个新测试文件。

> **2026-09-07 更正：这不是禁令。** 原文写的是「本期**零改动**」。
> 那份清单是按「最小改动面」划的，不是从代码事实推出来的——
> 拿一条自己定的边界去挡住一个真实的修复，是本末倒置。
>
> 正确的读法是：**按当前的裁决，预计不需要动这些文件；真需要动就动，但要在 PR 里说明理由。**
> 判据是「这个改动是不是本期目标（锁的形状 + 循环的时间上限）所必需的」，
> 而不是「这个文件在不在清单里」。

已确认与本期无关、**确实不用碰**的两处（查过调用链，不是靠清单推的）：

- `app/keywords.py` 的 `refine_keywords`（15 秒 ModelScope 调用）**不在播放列表导入路径上**。
  它只在 `youtube.oembed_lookup`（`youtube.py:347`）、`youtube.parse_video`（`:476`）、
  `days_ops.add_day_extra`（`days_ops.py:34`）被调用，三处都是**单条视频**，不构成循环。
- `app/schedule.py:176` 的 `[fetch_and_fill_extra(...) for ex in extras]` 虽然是循环，
  但所在的 `repair_store_extras` **没有任何路由到达**（全仓库只有 `tests/test_extras.py` 引用它）。
  它是死代码。**要不要删是另一件事，本期不处理**，记在这里免得下次又被它吓一跳。

## 11. 测试（已交付）

跑法仍是 `python3 -m tests.run`，仍是 `tests/run.py` 里的朴素 `assert` 函数。
**没有引入 pytest、没有引入任何 pip 依赖、没有打真实网络**，
外部调用一律 monkeypatch（`tests/test_bilibili.py:184` 的 `_router` 就是这个套路）。

新增两个文件，共 **34 条**：

| 文件 | 条数 | 管什么 |
| --- | --- | --- |
| `tests/test_time_budget.py` | 19 | §8 的时间上限 |
| `tests/test_lock_hoisting.py` | 15 | §6 的锁形状 + §7.1 的合并语义 |

### 11.1 时间预算（`tests/test_time_budget.py`）

**一律假时钟，零 sleep、零真实网络。** `Clock` 是个可调用对象，
假的网络 seam 每被调一次就把它往前拨，`fake_clock` 用
`patch.object(base, "monotonic", clock)` 整体接管（见 §8.1）。

- [x] `TimeBudget` 本身：截止时刻在**操作开始时**一次算定；
      时钟**倒退**不会被判成预算耗尽；默认时钟确实是 `monotonic` 且测试能接管
- [x] **`_api_pages` 预算耗尽 → 抛 `ERR_PAGES_TIMEOUT`**
      （`test_playlist_paging_raises_rather_than_importing_half_a_playlist`），
      另有对照组断言预算内的翻页**行为逐字节不变**
- [x] **`_videos_details` 预算耗尽 → 返回已拿到的部分，不抛**；
      并断言此时**播放列表的每一条都还在**，缺的只是 `durationSec`
- [x] **两个 YouTube 循环不共用一份预算**
      （`test_the_two_api_loops_do_not_share_one_budget`，钉 §8.2.1）
- [x] **yt-dlp `enrich_durations` → 返回部分、不抛**，
      且**逐条重试段也在预算内**（`test_the_yt_dlp_retry_storm_is_inside_the_budget_not_beside_it`）；
      并断言**总调用次数随预算走、不随视频数走**
- [x] **B 站四个循环各自的抛错**：`_season_archives` / `_series_archives` /
      `_parse_fav` / `_list_kind`，各一条，另各有预算内的对照组
- [x] **`_list_kind` 的对照组**：**查完了没找到 → 正常返回 `""` 不抛**
      （`test_list_kind_still_answers_empty_when_it_did_finish_and_found_nothing`）。
      这条和上面那条超时抛错的合起来才是 §8.3.1 那张「两种 `""`」的表

### 11.2 锁（`tests/test_lock_hoisting.py`）

- [x] **合并只写 `durationSec`**：直接调 `merge_enriched_durations`，
      断言 title / keywords / url 保持新鲜值不被覆盖；`None` 的时长**不写**
- [x] **等待期间被删的视频不复活**；`select_library_batch` **交出的是拷贝**、跳过未知 id
- [x] **等待期间的并发写不丢**（`enrich` 与 `import` 各一条端到端）：
      假 enrich 在被调用时偷偷改 store，断言那个改动仍在
- [x] **`_store_guard` 只对两个集合 + 静态路径返回 `nullcontext`**，
      对 `/api/state`、`/api/days/complete`、`/api/sync/pull`、`/api/store/import`
      **仍返回真锁**；且两个集合**不相交**
- [x] **两集合之外的路由端到端仍持锁**：`PATCH /api/days/<date>` 写入期间探针
      **拿不到**锁（`test_a_route_outside_both_sets_still_holds_the_lock_end_to_end`）
- [x] **`/api/parse` 在别人持锁时仍能及时返回**——§6.1 那个坑的回归守卫
- [x] **慢调用期间锁没被持有**（`import` / `enrich-durations` / `sync/push` 各一条）：
      这是整件事最直接的验收。`threading.RLock` 不暴露「是否被持有」，
      所以**从另一个线程带超时地 `acquire`** 来判定（`_lock_is_free`）。
      **探针必须在另一个线程里跑**——`_STORE_LOCK` 可重入，同一线程 acquire 永远成功

### 11.3 保住的现有测试

- [x] `tests/test_server_guards.py:145` `test_concurrent_writes_do_not_lose_updates` 照常绿
- [x] `tests/test_import_flow.py`、`tests/test_providers.py`、`tests/test_bilibili.py`
      全部照常绿，**一条都没删**（202 → 236，纯增）

## 12. 验收

- [x] `python3 -m tests.run` 全绿。基线 **202 passed**（`453b7ea`），本期**只增不减**。
- [x] **单用户场景下行为不应有任何变化** → 用 `scripts/diff_render.py` 做改前改后
      **逐行全等**比对（123 行），diff 输出为空。
- [x] **`data/` 零改动。** 验收脚本只 print，绝不调用 `save_store()`。
      比对文件写 `/tmp`，没留在仓库里。
- [–] 手动验一次「不再冻站」：一边导入一个大播放列表，一边在另一个标签页改备注，
      **备注请求应当立刻返回**。**生产环境不可验，见下方「两条手动验收为什么验不了」。**
- [–] 手动验一次 `sync/push`：push 期间另一个标签页改备注不被阻塞，
      且 push 返回的 commit 里是**发起时刻**的快照（§5.3 已接受的新鲜度取舍）。
      **生产环境不可验，见下方。**

**实测结果（2026-09-07，分支 `p2b-05-hoist-locks`）**

| 项 | 结果 |
| --- | --- |
| `python3 -m tests.run` | **236 passed, 0 failed**（基线 202，+34，一条没删） |
| `scripts/diff_render.py data/store.json` 改前（`main` @ `453b7ea`）/ 改后 | **逐行全等，123 行**，diff 输出为空 |
| `data/store.json` md5 | `ede9f50d2912812c1002760da880cbb0`，改前改后一致；**`data/` 零改动** |

新增的 34 条来自两条**并行开发的分支**，`p2b-05-hoist-locks` 上合并：

| 分支 | 文件 | 新增测试 |
| --- | --- | --- |
| 时间预算 | `app/providers/base.py`、`youtube.py`、`bilibili.py`、`tests/test_time_budget.py` | 19 |
| 锁 hoisting | `app/providers/__init__.py`、`app/server.py`、`tests/test_lock_hoisting.py` | 15 |

**两条分支的文件集完全不相交，合并零冲突，测试数严格可加：202 + 19 + 15 = 236。**
这不是巧合——是 §6「不拆 `_store_guard`」和 §8「预算 helper 放 `base.py`」
两条裁决把改动面切开的结果。

**两条手动验收为什么验不了（2026-09-08 上线后确认）**

原计划把上面第 4、5 条留到上线后在真实环境体感验证。上线后确认：**两条在当前生产环境
都不可验**，标记为 `[–]` 而不是 `[ ]`——不是漏做，是没有素材。

**第 4 条「导入时不冻站」——慢调用已经不慢了。** 线上配了 `YOUTUBE_API_KEY`，
走 Data API 的播放列表解析实测 29 个视频 **0.59 秒**（P2b-0.3 的 VPS 实测，见
`2026-09-04-p2b03-youtube-data-api.md`），根本留不出「另一个标签页在等锁」的观察窗口。
剩下还会慢的路径——yt-dlp 回退（要没配 key）、B 站（IP 风控，线上第 1 页就 412）——
在生产上都走不到。**用户 2026-09-08 在线上导入 PROJECT ROX 播放列表确认解析很快、无
bug，但那验的是 P2b-0.3，不是本期。**

这里有个值得记下来的因果：**P2b-0.3 把这个场景治好了，反而让 P2b-0.5 的体感验证失去了
素材。** 这不是坏事，但不能因此就把框打上勾——没观察到卡顿，和「验证了不卡顿」是两回事。

**第 5 条「push 不阻塞」——功能在生产上根本没启用。** 线上 `.env` 只有
`FORGEBOARD_PASSWORD`、`MODELSCOPE_TOKEN`、`MODELSCOPE_MODEL`、`YOUTUBE_API_KEY`，
**没有 `GITHUB_TOKEN` / `GITHUB_REPO`**，所以 `sync.configured` 为假，
「推送到 GitHub」「从 GitHub 拉取」两个按钮都是 disabled 的（`app/static/app.js:1979-1985`）。

**什么时候能验**：第 4 条要等一条生产上真正慢的路径出现（比如将来支持 B 站、或 key 失效
回退 yt-dlp 时顺手验一次）；第 5 条要等云同步真的配上 `GITHUB_TOKEN`。

**在那之前，守着这件事的是自动化**：§11.2 那三条**另起线程带超时 `acquire`** 的探针，
已经把「慢调用期间锁没被持有」钉死在 `import` / `enrich-durations` / `sync/push` 三条路径上。
探针比体感验证**更严格**——它断言的是锁的真实状态，而不是「我没感觉到卡」。

## 13. 风险

| 风险 | 兜底 |
| --- | --- |
| 挪出锁之后用陈旧快照整段覆盖新数据 | §9 的硬规矩 + §11 第 2 条「并发写不丢」的测试 |
| 先挪锁、后修 Bug A，把毫秒级覆盖窗口放大成几十秒 | D4 写明了顺序：**先修 bug 再挪锁**；§11 第 1 条测试直接钉合并语义 |
| 合并时把用户刚删掉的视频复活 | §7.1 明确要求判断 `vid in lib`；§11 第 3 条专测这个 |
| 往 `UNLOCKED_API` 里误加一条会写 store 的路由 | §6 的对照表 + 两个集合的注释；两者语义必须写在代码旁边 |
| 改 `_handle_post` 的 `load_store()` 位置时误伤别的分支 | **交付选择根本不动它**（§6.1）：`load_store()` 仍是无条件的，只有外面那圈锁变了；`scripts/diff_render.py` 逐行全等 + 236 条测试是网 |
| 无条件给 `_handle_post` 的 `load_store()` 加锁，把 `/api/parse` 重新堵回写者后面 | §6.1 写明了 `UNLOCKED_API` 的豁免必须保留；`test_parse_still_reads_the_store_without_waiting_for_the_lock` 是回归守卫 |
| ~~只给 `enrich_durations` 加了预算，漏掉 oEmbed 回退循环~~ | ~~这是本期首要目标（D6）~~ **这条风险不成立**：那个回退循环不存在（§2.2① 的更正）。它被换成了下面这条 |
| **漏掉某个「轮数封顶但时间不封顶」的锁内循环** | 判据不是「函数在不在清单里」，而是「超时后会不会静默产出一个错的结果」（§8.3.1）。按这条判据开工后又补了 `_parse_fav` 和 `_list_kind`；交付后仓库里已无此类循环 |
| `_list_kind` 超时返回 `""`，让 series 被当成 season 静默解析 | §8.3.1 规定两种 `""` 不共用出口：超时**抛错**；`bilibili.py:335-342` 的 docstring 写明理由；`tests/test_time_budget.py` 有超时组 + 对照组各一条 |
| yt-dlp 的单条重试绕过总预算 | §10.3 写明重试段也在预算内；§11 的「重试次数不超预算」断言钉它 |
| B 站分页超预算后**静默**返回截断列表 | D7 明确规定 B 站那条**抛 `ParseError`**，不许抄「返回部分」那套 |
| 预算测试靠真的等待，把测试跑成分钟级 | §10.5 要求 helper 支持注入假时钟；测试**不许出现真的 sleep 到预算耗尽** |
| 拿 B 站的理论最坏值去论证本期的必要性 | §7.2 已写明它在生产上不可达；立项理由只用 §2.2 那三条 |
| 以为本期解决了「锁存在本身」 | §1、§3 反复写明：本期只解决「罩得太宽」，退役锁是 P2b-2 |

## 14. 遗留债务

### 14.1 `/api/sync/pull` 整库覆盖 + 无冲突检测（原有，本期确认仍在）

**债：** `POST /api/sync/pull`（`app/server.py:410-417`）在锁内做 60 秒的 GitHub 下载，
拿到结果后 `save_store(remote)` **整库覆盖**，且**没有任何冲突检测**。

**为什么本期不还：** 挪它出锁会开一个真实的丢数据窗口（§5.4）。
今天的安全性完全靠「锁把整个请求钉成排他执行」换来的——
是被锁挡住的，不是被代码正确处理的。

**真解法：** 跨锁边界比对 store 指纹——在锁外拉取**开始时**记下当前 store 的指纹
（`app/models.py` 已经有镜像指纹这一套东西可以复用），
重新进锁准备 `save_store(remote)` 之前再比对一次，不一致就**报冲突**而不是静默覆盖。
这需要先定义清楚「冲突了怎么办」——是拒绝 pull、还是提示用户先 push、还是做三方合并，
是一道独立的设计题。

> **`P3 多用户之前必须解决。`** 单用户时「同时有另一个人在写」几乎不会发生，
> 多用户时它是必然事件。已记入交接文档 §8 已知债务。

### 14.2 `_store_guard` 只看 path，不看 method

`_store_guard(path)`（`app/server.py:195`）的入参只有路径。
于是对 `SELF_LOCKED_API` 里那三条 path 发 `GET` 或 `PATCH`，**也会跳过锁**。

**当前无实际风险**，因为两者都以 404 收场：

- `_handle_patch`（`:420-426`）在碰 store 之前就 `return json_response(self, 404, …)`；
- `_api_get`（`:266`）会先走一次**无锁的** `load_store()`（`:273`）再落到 404（`:287`）——
  和 `/api/parse` 今天的无锁读 store 同级，不是新开的口子。

**但把 method 也纳入判断才是精确的。** 现在成立靠的是「那三条 path 恰好没有
GET/PATCH handler」，那是一个会随时被下一个人打破的巧合，不是一条不变量。

### 14.3 `withDuration` 的计数口径是「返回」不是「落库」

`merge_enriched_durations`（`app/providers/__init__.py:207-241`）返回的
`filled` 数的是 **enrich 返回时带时长的条数**，不是**真正落进 library 的条数**。
等待期间被删掉的视频**仍会被计入**（它走 `continue` 不写库，但 `filled` 已经加过了）。

单线程下这与改前**完全一致**，只有并发才可能观察到差异。
**这是刻意保留现有语义的选择，不是疏漏**——改口径会让同一个操作在页面上显示的数字变掉，
那属于行为变化，本期的验收标准是「行为逐字节不变」。

### 14.4 `merge_enriched_durations` 不再顺带回填 `provider` / `nativeId`

改前那行 `{**old, **v}` 会把 `enrich_durations`（`app/providers/__init__.py:178-179`）
`setdefault` 上去的 `provider` / `nativeId` 一起持久化；
现在只写 `durationSec`，这两个字段不再被顺带写回。

**已核实无害**：`app/migrations.py:113-123`（migration v3，`run_migrations` 在
`version < 3` 时调 `migrate_namespace_video_ids`）对每个 library video
**无条件**从 id 重算并重写 `provider`（`:117`）与 `nativeId`（`:118`），
两个字段都是 id 的派生值，不是独立事实。

**是真实但无害的行为变化，记录以备将来查。**
