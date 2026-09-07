# P2b-0.5 · 慢调用移出全局锁 — 设计

> 状态：设计已定，未开工 · 记录日期：2026-09-04
> 上游：`docs/plans/2026-09-03-handoff.md` §6「P2b-0.5」、§8 债务「全局写锁仍串行所有写」
> 前置：P2a ✅（SQLite）、P2b-0 ✅（数据层加固）。P2b-0.3 **不是**前置——两者正交，谁先落地都行。
> 后续：P2b-1（FastAPI）、P2b-2（按表增量写，全局锁真正退役）
> 本期**不动**数据层、不动前端。

---

## 1. 目标

`app/server.py:177` 的 `_store_guard` 在**整个请求期间**持有全局 `_STORE_LOCK`
（`app/models.py:31`）。于是任何一个慢的网络/子进程调用都会把**整站**冻住：
别人连改一条备注都得排队等它。

**P2b-0.5 只解决「锁被慢调用占着」这一个问题。**
「锁本身存在导致所有写串行」是另一件事，要等 P2b-2 把整体 dump 拆成按表增量写，
本期一个字都不碰。这两件事在交接文档 §8 里被明确记成了**两笔债**，别合并理解。

## 2. 背景与问题

### 2.1 锁罩到哪里

`_store_guard`（`app/server.py:177-185`）：

```python
if not path.startswith("/api/") or path in UNLOCKED_API:
    return nullcontext()
return store_lock()
```

`do_GET` / `do_POST` / `do_PATCH`（`app/server.py:187-217`）把它套在**整个 handler 调用**外面。
所以除 `UNLOCKED_API`（`/api/parse`、`/api/auth/*`，`app/server.py:72-74`）之外的
每一个 `/api/*` 请求，从进入 handler 到写完响应，全程持锁。

`_handle_post` 在 `app/server.py:290` 无条件先 `store = load_store()`，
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
| `_api_pages` 翻页 | `app/providers/youtube.py:157-166` | `_api_get`，`_API_TIMEOUT = 15`（`:52`） | `_MAX_PAGES = 40`（`:56`） | **600 秒** |
| `_videos_details` 分批 | `app/providers/youtube.py:191-214` | 同上 | `ceil(N/50)`，N 来自上一行，最大 2000 → 40 批 | **600 秒** |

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
`enrich_durations`（`app/providers/youtube.py:179-225`）的分批
（`:194`，`max(90, 30*len(urls))`）+ 整批失败后逐条重试（`:207-220`，`timeout=60`）
这个结构本身**无界**，P2b-0.3 §2② 实测 50 个视频 ~200 秒。

### 2.3 已确认不用动的路径

调研已逐个 grep 确认，以下三条锁内**没有**任何网络或子进程调用，本期一个字节都不改：

- `POST /api/export/md`（`app/server.py:312-316`）——`export_markdown` 全程纯计算 + 一次本地文件写
- `POST /api/store/import`（`app/server.py:339-346`）——数据来自请求体，校验后直接 `save_store`
- `GET /api/state`（`app/server.py:250-253` → `state_payload`, `app/server.py:126-143`）——
  `hydrate_store_extras`（`app/schedule.py:155-166`）不发网络请求

## 3. 明确不做

- **不动 `/api/sync/pull` 的锁结构。** 挪它会开一个静默丢数据的窗口，记为债务，见 §14。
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
| D6 | 时间上限的**首要目标是 oEmbed 批量回退**（§2.2 ①），其次是 yt-dlp 回退路径 | 这两条是 P2b-0.3 之后仍然无界的循环 |
| D7 | 超预算的行为**按语义分两种**：拿元数据的（oEmbed / `enrich_durations`）返回部分结果；拿列表的（B 站分页）抛 `ParseError` | 缺标题/时长是正常状态；截断的播放列表会静默导入一个错的集合 |
| D8 | 预算取值：oEmbed 批量回退 **180 秒**、yt-dlp `enrich_durations` **180 秒**、B 站分页 **120 秒** | 依据见 §8.2，**已定，不要重新论证** |
| D9 | `_MAX_PAGES = 60` 那条 B 站参数 bug **顺带修**（套同一个 helper），**不作为立项理由** | 线上第 1 页就 412 快速失败，走不进分页循环，见 §7.2 |
| D10 | 慢调用返回后**必须重新 `load_store()`**，按 id 做字段级合并 | TOCTOU 硬规矩，见 §9 |
| D11 | 验收用 `scripts/diff_render.py` 做改前改后**逐行全等**比对 | 单用户场景下行为不应有任何变化，这是本项目一贯的验收方式 |

## 5. 五条路径的裁决

### 5.1 `POST /api/library/import` —— 做（最干净的一条）

调用链：`app/server.py:300-301` → `Handler._import`（`app/server.py:448` 起）。
慢调用在 `app/server.py:454-455`：

```python
if data.get("enrichDurations", True):
    videos = enrich_durations(videos, limit=None)
```

**为什么能整段挪走：**

- 输入不依赖 store。`videos = data.get("videos") or []`（`app/server.py:449`）
  直接来自请求体（客户端之前 `/api/parse` 的结果原样带回）。
- 输出是一个**全新的 list**。`enrich_durations`（`app/providers/__init__.py:168-189`）
  第一行 `out = [dict(v) for v in videos]`，provider 内部版本同款
  （`youtube.py:183`、`bilibili.py:498`），返回新列表，不改传进去的 `videos`。
- `load_store()`（`app/server.py:290`）到慢调用之间只有几个局部变量赋值，不碰 store。

**做法：** 整段 `enrich_durations` 挪到 `load_store()`/拿锁**之前**执行，
拿到 enrich 完的 `videos` 再进锁、`load_store()`、跑 `_import` 剩下的写入循环
（`app/server.py:457` 起）。**不需要**任何「先读一次 store 判断要不要 fetch」的预备阶段。

### 5.2 `POST /api/library/enrich-durations` —— 做，但必须先修合并 bug

`app/server.py:303-310`：

```python
ids = data.get("videoIds")
stats = enrich_library_videos(store["library"]["videos"], ids)
save_store(store)
```

慢调用在 `enrich_library_videos`（`app/providers/__init__.py:192-206`）里。
**这条的输入依赖 store**：`batch = [library_videos[vid] for vid in ids if vid in library_videos]`
（`app/providers/__init__.py:197`），拿锁之前必须先有这份快照才能算出要 fetch 谁。

**做法（两段式）：**

1. **进锁** → `load_store()` → 取出 `batch` 快照（`[dict(v) for v in ...]`，
   要 copy，不能把真实 store 里的 dict 引用带出锁）→ **放锁**
2. **锁外** → `enrich_durations(batch, limit=None)`
3. **重新进锁** → **重新 `load_store()`** → 按 id 只回写 `durationSec` → `save_store`

第 3 步的合并规则是 §7.1 Bug A 修好之后的那一套，**不是**今天 `app/providers/__init__.py:203`
那行 `**v`。**先修 bug 再挪锁**，顺序不能反（D4）。

这条也是 §2.2 ① 那 600 秒 oEmbed 回退最容易发生的地方——一次点「补全时长」
就是一整批视频，API 一报错就是一整批回退。

### 5.3 `POST /api/sync/push` —— 做（形状最简单）

`app/server.py:348-350`：`result = push_store(store, message=data.get("message"))`。

`push_store`（`app/sync_github.py:86-116`）**只读快照、从不回写**：
它把整个 `store` 序列化上传（`app/sync_github.py:101`），返回
`{"ok", "commit", "path", "repo"}`（`:111-116`），**这条路径全程没有 `save_store`**。

**做法：** 进锁 → `load_store()` 拿快照 → **立刻放锁** → 两次 GitHub 调用全程锁外 →
**事后不再进锁**，直接把结果 json 化返回。

唯一要接受的是：push 上去的是**发起时刻**的快照，可能不是网络调用结束那一刻最新的 store。
这是新鲜度问题，**不是正确性问题**——因为 push 从不做「读-改-写」。

### 5.4 `POST /api/sync/pull` —— 不做，记为债务

`app/server.py:352-358`：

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

> **记为债务，`P3 多用户之前必须解决。`** 见 §14 与交接文档 §8。

### 5.5 `PATCH /api/days/<date>` 的 `addExtra` —— 不挪锁，只让它享受时间上限

`_handle_patch`（`app/server.py:362-446`）在**同一个** `store` 对象上，
把九个字段的写入全部排在 `addExtra` 分支（`app/server.py:434-438`）**之前**：
`status`（`:376-379`）、`restReason`（`:380-381`）、`shiftSchedule`（`:382-383`）、
`mainOverrideVideoId`（`:384-385`）、`consumeTrack`（`:386-388`）、
`courseCount`（`:389-400`）、`note`（`:401-402`）、`extras`（`:403-404`）、
`completed`（`:405-414`）、`overrideVideo`（`:416-432`）。

慢调用藏在 `add_day_extra`（`app/days_ops.py:28-58`）→
`fetch_and_fill_extra`（`app/schedule.py:129-152`）里，而且**是函数内部原地改传进来的
`store`，还改了两次**：`apply_fetched_video`（`app/schedule.py:107-126`）在 `:125`
调 `_remember_library_video`（`:95-104`）写一次，`add_day_extra` 自己在
`app/days_ops.py:41-57` 又显式合并写一次。

挪它要：两阶段加锁 + 一个影子 store 隔离网络期间的原地写 + 去重检查
（`app/days_ops.py:36-39`）必须用重新进锁后的新鲜 `day.extras` 重做。
**风险收益不划算**，何况 P2b-0.3 之后 YouTube 那半边已经很快了。

**本期它什么都不用改**——`fetch_and_fill_extra:139` 走的 `quick_lookup` 是**单次**
oEmbed 调用（12 秒有界），`:146` 的 `parse_url` 也是单视频。
它会顺带受益于 §8 给循环加的预算（比如 B 站合集分页那条），仅此而已。

## 6. 锁的形状怎么改

**不要**把 `_store_guard` 拆掉、让每个 handler 各管各的——那是把今天**所有**路由
都置于风险中，换来的只是三条路径的改进。

改成 **opt-in 名单**：新增一个集合（例如 `SELF_LOCKED_API`），
语义是「这些路由自己管锁」。`_store_guard` 对名单里的路由返回 `nullcontext()`，
handler 内部自己 `with store_lock():` 包住读-改-写那一段。

**名单外的路由行为和今天逐字节相同。**

`UNLOCKED_API`（`app/server.py:72-74`）已经存在，语义是「**完全不要锁**」。
两者都是「不走那把总锁」，但含义完全不同：

| 集合 | 语义 | 谁在里面 |
| --- | --- | --- |
| `UNLOCKED_API` | **压根不碰 store**，所以整个请求都不需要锁 | `/api/parse`、`/api/auth/*` |
| `SELF_LOCKED_API` | **要碰 store**，但自己决定什么时候持锁、持多久 | `/api/library/import`、`/api/library/enrich-durations`、`/api/sync/push` |

**名字和注释必须把这个区别写清楚**，否则下一个人一定会把「不要锁」和「自己管锁」搞混，
往 `UNLOCKED_API` 里塞一条会写 store 的路由，那就是直接的丢失更新。

## 7. 两个前置 bug

这两个和锁无关，但要在本期一起修。

### 7.1 Bug A —— `**v` 覆盖（`app/providers/__init__.py:199-205`）

**这是 §5.2 的前置条件，不是可选项。**

```python
for v in enrich_durations(batch, limit=None):
    vid = v.get("id")
    if not vid:
        continue
    library_videos[vid] = {**library_videos.get(vid, {}), **v, "id": vid}
```

`v` 带着的是**整份陈旧快照的全部字段**（title / url / keywords / …），不只是 `durationSec`；
而 `library_videos` 就是 `store["library"]["videos"]` 本身（`app/server.py:305` 传进去的），
所以这一行**就是在改 store**。

今天没出事，纯粹是因为锁把整个请求钉成单线程执行——从取 snapshot 到合并之间
过的是 0 个其他请求。**挪出锁之后，网络等待期间任何人对同一视频做的 title / keywords
编辑都会被这次合并用旧快照悄悄盖掉。**

> **不修它，挪出锁只会把覆盖窗口从毫秒放大到几十秒。**

**修法：只回写 `durationSec` 这一个字段。**

还要写清楚一条，容易漏：

> **如果某个 video 在网络等待期间已经从 library 里被删掉了，跳过它，不要复活。**

天真的 `lib[vid] = {...}` 会把用户刚删掉的视频重新写回去。合并前先判断 `vid in lib`。

### 7.2 Bug B —— `_MAX_PAGES = 60`（`app/providers/bilibili.py:45`）：顺带修

`_season_archives`（`app/providers/bilibili.py:175-191`）和
`_series_archives`（`:194-213`）都循环最多 `_MAX_PAGES + 1` 次，
每页一次 `_TIMEOUT = 15`（`:36`）的 HTTP 调用——这个乘积在理论上是个很大的数。

**但它在生产上不可达。** P2b-0.3 已裁定 **B 站在 VPS 上暂不支持**：
线上 API 在第 1 页就返回 412 快速失败（`app/providers/bilibili.py:60-66` 的 `_api_get`
会把它变成中文 `ParseError`），**根本走不进分页循环**。

所以这是一个**潜在**参数 bug，不是线上风险。
**本期按「顺带修」处理**——§8 的时间上限 helper 是通用的，套到这两个函数上不额外花钱。
它**不构成** P2b-0.5 的立项理由；立项理由是 §2.2 那三条。

## 8. 时间上限：本期最值钱的一条通则

> **锁内的每一个外部调用都必须有总时间上限。**

现在只有**单次调用超时**（oEmbed 12s、yt-dlp 90s、B 站每页 15s、GitHub 60s），
缺的是**一轮循环的总预算**。把最坏情况从「无界」变成「有界」，
比任何单条 hoist 都便宜、都值钱。

真正咬人的是 §2.2 ① 那条：**oEmbed 一条 URL 一次请求，批量回退时是 N 次串行**，
而 N 就是用户一次导入/补全的视频数——没有任何上限。

### 8.1 做法

一个小 helper：在多次调用的操作**开始时**算出**绝对截止时刻**
（`time.monotonic() + budget`），循环每轮开始前检查一次。
用 `monotonic` 不用 `time.time()`，避免系统时钟被调整时算出负预算。

### 8.2 预算取值（已定，直接写进实现）

| 位置 | 总预算 | 依据 |
| --- | --- | --- |
| **`_api_pages` 翻页**（`youtube.py:157`） | **180 秒** | 单次 15 秒超时，180 秒容得下 12 次超时请求，或几百次正常请求（实测单次 API 响应 ~0.3 秒，29 条列表整轮 1.3 秒），同时把 600 秒封死 |
| **`_videos_details` 分批**（`youtube.py:191`） | **180 秒**（与上一行**各自独立计时**，不共用一份预算） | 同上。两个循环先后执行，共用一份预算会让第二个循环的可用时间取决于第一个循环有多慢——那是把两条独立故障耦合起来 |
| **yt-dlp `enrich_durations`** | **180 秒** | 50 个视频按批约 80 秒（P2b-0.3 §2④ 实测），180 秒留足正常余量，同时封死「整批失败后逐条重试」那 ~200 秒的失败风暴 |
| B 站分页 `_season_archives` / `_series_archives` | **120 秒**（顺带套用） | 实测单页响应 ~0.4 秒，60 页正常情况约 20 秒；120 秒能容纳约 8 次超时页或约 300 次正常页。**不作为立项理由**，见 §7.2 |

**单次调用的超时值保持不变，本期不动。**

### 8.3 超预算之后的行为——按语义分两种

这个区分必须在实现里写明白，两条不能互抄：

| 位置 | 超预算之后 | 为什么 |
| --- | --- | --- |
| `_api_pages` 翻页 | **抛 `ParseError`** | 它拿的是**播放列表这个集合**。截断的列表长得和完整的一模一样——用户会导入一个少了一半的播放列表而毫不知情。和 B 站分页同理，必须出声 |
| `_videos_details` 分批 | **停下，返回已拿到的部分** | 它拿的是**时长和标题这类可选元数据**。缺的那些 `durationSec` 会是 `None`，落到 `duration_from_title` 兜底，这是本来就有的正常状态 |
| yt-dlp `enrich_durations` | **停下，返回已拿到的部分** | `durationSec is None` 会落到 `duration_from_title` 兜底（`app/providers/youtube.py:222-224`），缺一些是本来就有的正常状态 |
| B 站分页 `_season_archives` / `_series_archives` | **抛 `ParseError`** | **截断的播放列表长得和完整的一模一样**，会静默导入一个错的集合——这种必须出声 |

通则是：**拿「可选元数据」的循环超时就返回部分；拿「一个集合」的循环超时必须抛错。**

B 站那条的 `ParseError` 消息要说清是超时截断，走现有的 `ParseError` 通道
（`app/server.py` 已把它映射成 400 `{"error": str(e)}`，前端读的就是 `data.error`），
**不新增异常类型**。

## 9. TOCTOU：重新进锁之后的硬规矩

> **挪出锁的慢调用返回后，必须重新 `load_store()`，在新快照上按 id 做字段级合并，
> 绝不能把锁外那份陈旧快照整个写回去。**

这条对本期的每一条改动都成立，没有例外。理由就是 §7.1：
锁外那份快照的「陈旧」窗口从毫秒变成了几十秒，
任何「整段写回」都是在用几十秒前的数据覆盖现在的数据。

`sync/push`（§5.3）是唯一不受这条约束的——因为它**根本不写回**。
正因如此它才是三条里最简单的一条。

## 10. 改动清单

### 10.1 `app/server.py`

- [ ] 新增 `SELF_LOCKED_API` 集合，注释写清它与 `UNLOCKED_API` 的区别（§6 那张表）
- [ ] `_store_guard`（`:177-185`）对 `SELF_LOCKED_API` 里的路由返回 `nullcontext()`
- [ ] `_handle_post`（`:290` 起）：`load_store()` 不再无条件先跑，
      或者让三条自管锁的分支在进入前把 store 参数拿到手；
      **改完必须逐条确认其余分支的行为一个字节没变**
- [ ] `/api/library/import`（`:300-301`）+ `_import`（`:448` 起）：
      `enrich_durations`（`:454-455`）挪到拿锁之前，写入循环留在锁内
- [ ] `/api/library/enrich-durations`（`:303-310`）：改成 §5.2 的两段式
- [ ] `/api/sync/push`（`:348-350`）：锁内取快照 → 放锁 → 上传 → 事后不进锁

### 10.2 `app/providers/__init__.py`

- [ ] 修 Bug A：`enrich_library_videos`（`:192-206`）的合并改成**只回写 `durationSec`**
- [ ] 合并前判断 `vid in library_videos`，**等待期间被删的视频不复活**
- [ ] 把「只写 durationSec」的合并逻辑抽成一个可以被测试直接调用的纯函数，
      供 §5.2 第 3 步在新快照上复用

### 10.3 `app/providers/youtube.py`

- [ ] **`_api_pages`（`:157-166`）加 180 秒总预算**（最重要的一条）。
      超预算**抛 `ParseError`**，消息要说清是「翻页超时，列表可能不完整」——
      截断的播放列表必须出声，不能静默返回半份
- [ ] **`_videos_details`（`:191-214`）加 180 秒总预算**，**与上一条各自独立计时**。
      超预算**停下、返回已拿到的部分**，没拿到的 id 不出现在返回字典里，
      调用方原有的「id 缺失就保留条目、交给标题兜底」逻辑照旧生效
- [ ] `_MAX_PAGES = 40`（`:56`）保留，注释写清**轮数上限和时间上限的分工**：
      前者防死循环，后者防慢循环，缺一不可
- [ ] `enrich_durations`（`:179-225`）加 180 秒总预算，
      超预算**停下返回已拿到的部分**，收尾的 `duration_from_title` 兜底（`:222-224`）照跑
- [ ] 单条重试那段（`:207-220`）也要在预算内，**不能绕过检查**——
      它正是 ~200 秒失败风暴的来源

> **2026-09-07：P2b-0.3 已上线**（`453b7ea`），上面三条针对的都是**已经存在的代码**。
> 原先这里有一条「如果 P2b-0.3 尚未落地就别写空壳」的提醒，已不适用——
> 但它提醒的那件事仍然成立，只是换了对象：**不要给 oEmbed 回退循环加预算，那个循环不存在**（见 §2.2① 的更正）。

### 10.4 `app/providers/bilibili.py`（顺带修，见 §7.2）

- [ ] `_season_archives`（`:175-191`）、`_series_archives`（`:194-213`）
      加 120 秒总预算，超预算**抛 `ParseError`**
- [ ] `_MAX_PAGES = 60`（`:45`）保留（页数上限仍有意义），
      但真正封顶的是时间预算，注释要写清两者的分工

### 10.5 时间预算 helper

- [ ] 放在一个两边都能 import 的位置（`app/providers/base.py` 或一个新的小模块），
      **不引入任何 pip 依赖**，用 `time.monotonic()`
- [ ] 接口要能被测试直接注入一个假时钟，否则测「预算生效」只能靠真的等

### 10.6 预期不用改的文件（改完自查）

`app/models.py`、`app/db.py`、`app/schedule.py`、`app/days_ops.py`、
`app/keywords.py`、`app/static/app.js`。

> **2026-09-07 更正：这不是禁令。** 原文写的是「本期**零改动**」。
> 那份清单是按「最小改动面」划的，不是从代码事实推出来的——
> 拿一条自己定的边界去挡住一个真实的修复，是本末倒置。
>
> 正确的读法是：**按当前的裁决，预计不需要动这些文件；真需要动就动，但要在 PR 里说明理由。**
> 判据是「这个改动是不是本期目标（锁的形状 + 循环的时间上限）所必需的」，
> 而不是「这个文件在不在清单里」。

已确认与本期无关、**确实不用碰**的两处（查过调用链，不是靠清单推的）：

- `app/keywords.py` 的 `refine_keywords`（15 秒 ModelScope 调用）**不在播放列表导入路径上**。
  它只在 `youtube.oembed_lookup:114`、`youtube.parse_video:437`、`days_ops.add_day_extra:34`
  被调用，三处都是**单条视频**，不构成循环。
- `app/schedule.py:176` 的 `[fetch_and_fill_extra(...) for ex in extras]` 虽然是循环，
  但所在的 `repair_store_extras` **没有任何路由到达**（全仓库只有 `tests/test_extras.py` 引用它）。
  它是死代码。**要不要删是另一件事，本期不处理**，记在这里免得下次又被它吓一跳。

## 11. 测试

跑法仍是 `python3 -m tests.run`，仍是 `tests/run.py` 里的朴素 `assert` 函数。
**不引入 pytest、不引入任何 pip 依赖、不打真实网络**，
外部调用一律 monkeypatch（`tests/test_bilibili.py:190` 已经是这个套路）。

至少要覆盖这五组，每条一个 `test_*` 函数：

- [ ] **合并只写 `durationSec`**：直接调 §10.2 抽出来的合并函数，
      喂一个 title/keywords 都不同的「新鲜」库记录 + 一份带旧 title 的 enrich 结果，
      断言合并后 **title / keywords / url 保持新鲜值不被覆盖**，只有 `durationSec` 变了
- [ ] **等待期间的并发写不丢**：用一个假的 enrich 函数，在它被调用时偷偷改 store
      （模拟并发写改掉某个视频的 title），断言合并完成后**那个改动还在**
- [ ] **等待期间被删的视频不复活**：同上手法，在假 enrich 里删掉一个 vid，
      断言合并完成后它**没有**回到 `store["library"]["videos"]` 里
- [ ] **时间预算生效**（四条）：
      - 假的慢 oEmbed + 假时钟，断言批量回退在预算耗尽时**停下、返回已拿到的部分**，
        且**总请求次数有界**、不随输入规模无限增长
      - 假的慢 yt-dlp + 假时钟，断言 `enrich_durations` **返回已拿到的部分**、不抛，
        且**逐条重试段也在预算内**（重试次数不超预算）
      - 假的慢分页函数 + 假时钟，断言 `_season_archives` 在预算耗尽时**抛 `ParseError`**
      - 断言以上三者的总耗时/总调用次数**有界**
- [ ] **慢调用发生时锁没被持有**（`import` / `enrich-durations` / `sync/push` 各一条）：
      这是整件事最直接的验收。`threading.RLock` 不暴露「是否被持有」，
      但可以**从另一个线程带超时地去 `acquire`** 来判定——
      在假的慢调用里启一个线程 `store_lock().acquire(timeout=…)`，
      断言它**拿得到**。（注意 `_STORE_LOCK` 是可重入的，
      同一线程里 acquire 永远成功，所以这个探针必须在**另一个线程**里跑。）

另外要保住的现有测试：

- [ ] `tests/test_server_guards.py:145` `test_concurrent_writes_do_not_lose_updates` 照常绿
- [ ] `tests/test_import_flow.py`、`tests/test_providers.py`、`tests/test_bilibili.py`
      全部照常绿，**一条都不许删**

## 12. 验收

- [ ] `python3 -m tests.run` 全绿。当前基线 **172 passed, 0 failed**，本期**只增不减**。
- [ ] **单用户场景下行为不应有任何变化** → 用 `scripts/diff_render.py` 做改前改后
      **逐行全等**比对（现在是 123 行），diff 输出必须为空。
      跑它是为了证明「除了并发行为，真的什么都没动到」。
- [ ] **`data/` 零改动。** 验收脚本只 print，绝不调用 `save_store()`。
      比对文件写 `/tmp`，不要留在仓库里。
- [ ] 手动验一次「不再冻站」：一边导入一个大播放列表，一边在另一个标签页改备注，
      **备注请求应当立刻返回**，而不是等导入结束。
- [ ] 手动验一次 `sync/push`：push 期间另一个标签页改备注不被阻塞，
      且 push 返回的 commit 里是**发起时刻**的快照（§5.3 已接受的新鲜度取舍）。

## 13. 风险

| 风险 | 兜底 |
| --- | --- |
| 挪出锁之后用陈旧快照整段覆盖新数据 | §9 的硬规矩 + §11 第 2 条「并发写不丢」的测试 |
| 先挪锁、后修 Bug A，把毫秒级覆盖窗口放大成几十秒 | D4 写明了顺序：**先修 bug 再挪锁**；§11 第 1 条测试直接钉合并语义 |
| 合并时把用户刚删掉的视频复活 | §7.1 明确要求判断 `vid in lib`；§11 第 3 条专测这个 |
| 往 `UNLOCKED_API` 里误加一条会写 store 的路由 | §6 的对照表 + 两个集合的注释；两者语义必须写在代码旁边 |
| 改 `_handle_post` 的 `load_store()` 位置时误伤别的分支 | §10.1 要求逐条确认；`scripts/diff_render.py` 逐行全等 + 172 条测试是网 |
| **只给 `enrich_durations` 加了预算，漏掉 oEmbed 回退循环** | 这是本期首要目标（D6），§10.3 单列一条；§11 有专测。漏了等于本期最值钱的事没做 |
| yt-dlp 的单条重试绕过总预算 | §10.3 写明重试段也在预算内；§11 的「重试次数不超预算」断言钉它 |
| B 站分页超预算后**静默**返回截断列表 | D7 明确规定 B 站那条**抛 `ParseError`**，不许抄「返回部分」那套 |
| 预算测试靠真的等待，把测试跑成分钟级 | §10.5 要求 helper 支持注入假时钟；测试**不许出现真的 sleep 到预算耗尽** |
| 拿 B 站的理论最坏值去论证本期的必要性 | §7.2 已写明它在生产上不可达；立项理由只用 §2.2 那三条 |
| 以为本期解决了「锁存在本身」 | §1、§3 反复写明：本期只解决「罩得太宽」，退役锁是 P2b-2 |

## 14. 遗留债务：`/api/sync/pull`

**债：** `POST /api/sync/pull`（`app/server.py:352-358`）在锁内做 60 秒的 GitHub 下载，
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
