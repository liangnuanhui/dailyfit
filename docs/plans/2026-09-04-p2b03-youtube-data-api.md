# P2b-0.3 · 视频解析换 YouTube Data API + B 站降级 — 设计

> 状态：**已交付** · 设计记录：2026-09-04 · 上线：2026-09-07（PR #4，`453b7ea`）
> 上游：`docs/plans/2026-09-03-handoff.md` §6「P2b-0.3」、`docs/future-fastapi-uvicorn.md`
> 前置：P2a ✅（SQLite）、P2b-0 ✅（数据层加固）。数据层与 HTTP 层这次**都不动**。
> 后续：P2b-0.5（慢调用移出全局锁）、P2b-1（FastAPI）

---

## 1. 目标

把 YouTube 的解析从 `yt-dlp` 子进程换成官方 **YouTube Data API v3**，
让线上从「100% 失败并冻结全站三分半钟」变成「1 秒内返回」；
同时给 B 站在线上的硬封一个说人话的降级提示。改动全部收在 `app/providers/` 里。

## 2. 背景与实测数据

以下七条都是实测确认的（①–⑥ 在本轮，⑦ 在 2026-09-07 用真 key 补测），**不要重新验证，也不要凭印象改写**。
这是以后回看时唯一能证明结论的东西。

**① 线上 YouTube 解析 100% 不通。** 容器内跑 `yt-dlp` 报：

```
ERROR: [youtube] <id>: Sign in to confirm you're not a bot.
```

exit=1。原因是机房 IP 触发了 youtube.com 的 bot 检测。

**② 失败方式很糟，比「不能用」还糟。**
列播放列表（`--flat-playlist`）在 VPS 上**是成功的**（实测 3s），只有补时长那一步失败。
而 `enrich_durations` 遇到 `ParseError` 会把整批拆成单条重试
（`app/providers/youtube.py:207-209`，注释写着「One bad URL fails the whole batch」）。
VPS 实测：12 个一批，整批失败 12s，单条重试 3s×12=36s，**即每 12 个视频 48s**。

> **50 个视频 ≈ 200 秒全程失败，且全程握着 `_STORE_LOCK`，整站冻结三分半钟。**

也就是说：现在的重试逻辑在「解析根本不通」的环境里，把一次失败放大成了一次拒绝服务。

**③ 官方 API 入口不受影响。** VPS 直接请求 `googleapis.com/youtube/v3/videos`，返回的是
正常业务响应：

```
403 "Method doesn't allow unregistered callers (callers without established identity).
Please use API Key or other form of API consumer identity to call this API."
```

请求**被正常处理了**，不是封禁。原因很直白：youtube.com 看 IP 信誉，
googleapis.com 看 API key。换入口就换掉了整个风控模型。

**④ 本机 yt-dlp 也慢。** 50 个视频实测 **79.9s**（5 批），其中 **86% 是等网络**
（一个批次 CPU 2.69s / wall 18.7s）。慢的根因不是并发不够，是
yt-dlp **每个视频**要抓一次观看页，而 Data API **一次请求收 50 个 id**。
所以换 API 不只是修线上，本机也顺带从 80s 变成 1 秒级。

**⑤ B 站在 VPS 上被硬封。** 同一段代码、同一组 header，本机 200、VPS 412。
两条最便宜的绕行都试过，都失败：

- 先取 `buvid3` 设备指纹再重试 → 仍然 412
- 换 `yt-dlp` 自带的 B 站 extractor → `HTTP Error 412`

结论：这是 **IP 级风控**，不是 header 问题，本地改不出来。
（注意别和 §4 不变量里那条「UA 必须诚实」搞混：那条解决的是**同一个 IP 下**
Chrome UA 比 `ForgeBoard/1.0` 更容易被拦；现在是整个 IP 段被拦，UA 已经不起作用了。）

**⑥ 线上现存 73 个视频全是 YouTube，且都有时长**——因为它们是在**本机**解析完
再同步上去的。线上自己解析这条路一直没被踩到，所以这个故障到今天才暴露。

**⑦ 真 key 上线后从 VPS 实测通过（2026-09-07）。** 用户建好 key 并写进
`/opt/forgeboard/.env` 的 `YOUTUBE_API_KEY` 之后，在 VPS 上直接打 `videos.list`：

| 测法 | 结果 |
| --- | --- |
| 单条（`id=dQw4w9WgXcQ`，带 `snippet`） | **HTTP 200**，标题正常返回 |
| **50 条真实 id 一次请求**（取自线上片库，`part=contentDetails`） | **HTTP 200，0.31 秒，50/50 全部带时长** |

这一条同时锁死了三件事：

1. **③ 的推断被证实。** 同一台 VPS、同一个入口，没 key 是 403「unregistered callers」，
   配了 key 就是 200。机房 IP 对 `googleapis.com` **完全不构成问题**。
2. **④ 的性能主张被证实。** 同样 50 个视频：yt-dlp 本机 79.9s / 线上 ~200s 全败，
   Data API **0.31s**，一次请求，消耗 **1 个配额单位**（每日 10000）。
3. **⑥.3 的时长格式确认。** 返回的是 ISO 8601 duration（实测样例
   `PT48M43S` / `PT53M5S` / `PT47M14S`），正是 §6.3 要解析的形状。

> 注意一个实现细节：线上片库里 provider 字段的值是 **`yt`**，不是 `youtube`
> （id 形如 `yt:mqvrROSFacQ`，见 §4 不变量「视频 id 自带来源前缀」）。筛选时别写错。

**至此 P2b-0.3 的全部前提都已实测，没有待验证项，可以开工。**

## 3. 明确不做（D7）

- **不上代理。** 需要一个能出中国流量/干净住宅 IP 的出口，是新的钱和新的运维面。
- **不上 B 站 cookie / SESSDATA。** 现在不带 cookie 正是绕开风控的原因之一，
  引入登录态是反方向，而且是把一个真人账号押上去。
- **不做异步 worker，不做进度条。** Data API 1 秒内返回，没有需要展示进度的东西。
- **不加「用不用 API」的配置开关。** 见 D2/D6：有没有 key 本身就是开关。
- 不动 `app/server.py`、`app/models.py`、`app/db.py`、`app/schedule.py`、UI。

## 4. 已定的决策

| # | 决策 | 理由 |
| --- | --- | --- |
| D1 | key 叫 `YOUTUBE_API_KEY`，放 VPS 的 `.env`（chmod 600、在 rsync exclude 里、永不进 git），服务端读，**永不下发给浏览器** | 与 `MODELSCOPE_TOKEN` / `FORGEBOARD_PASSWORD` 同一套做法；key 不公开就没有配额被外人刷的问题 |
| D2 | **有 key 走 Data API，没 key 走 yt-dlp**。但 **API 报错时不自动回退 yt-dlp**（可以回退 oEmbed，见 §12） | 本机没配 key 也能开发；线上 yt-dlp 本来就不通，回退只会白烧 200 秒 |
| D3 | 端点与配额见 §5 | —— |
| D4 | 新增纯函数把 ISO 8601 duration 转秒 | 见 §6.3 |
| D5 | 错误映射成中文 `ParseError`，见 §8 | 沿用现有 `ParseError` 通道，不新增异常类型 |
| D6 | B 站：捕获 412 / 风控 HTML 响应，抛明确中文 `ParseError`；**不加配置开关**，按实际响应判断，本机照常可用 | 有开关就要维护两套行为；按响应判断在哪都对 |
| D7 | **不做**：不上代理、不上 B 站 cookie/SESSDATA、不做异步 worker 和进度条 | Data API 1 秒内返回，不需要进度条；代理和 cookie 都是以后真有需求再说 |
| D8 | 测试不打真实网络，见 §10 | 仓库现有测试全部零外部依赖 |
| D9 | 验收：本机用真实 key 导一个 50 视频播放列表，与 yt-dlp 结果**逐条比对 id / 标题 / 时长**，时长允许差 ≤1 秒 | 本项目一贯的验收方式（v2/v3/P2a 都是逐行全等比对） |

## 5. 端点与配额（D3）

基址 `https://www.googleapis.com/youtube/v3/`，所有请求带 `key=<YOUTUBE_API_KEY>`。

| 用途 | 请求 | 配额 |
| --- | --- | --- |
| 播放列表 | `playlistItems.list?part=contentDetails&playlistId=<id>&maxResults=50&pageToken=…` | 1 unit / 页 |
| 频道 URL | 先 `channels.list?part=contentDetails&forHandle=@x`（或 `&id=UC…`）拿 `contentDetails.relatedPlaylists.uploads`，再走上面的 playlistItems | 1 unit |
| 标题 + 时长 | `videos.list?part=snippet,contentDetails&id=<最多 50 个逗号分隔>` | 1 unit / 次 |

一个 50 个视频的播放列表总计约 **2–3 units**（1 页 playlistItems + 1 次 videos）。

**免费配额 10000 units/天**，太平洋时间午夜重置。
**这个 API 没有按量付费档位**——想要更多配额是提交申请走人工审核，不是花钱买。
所以：**不存在账单风险**，最坏结果是当天导入不可用，次日自动恢复。
按上面的量算，一天能导两三千个视频，正常使用碰不到天花板。

## 6. 改动清单（`app/providers/youtube.py`）

### 6.1 硬约束

**`parse_url` 和 `enrich_durations` 的签名与返回结构一个字节都不许变。**

```python
def parse_url(url: str) -> dict[str, Any]:                     # {type, playlistId, title, url, videos}
def enrich_durations(videos, limit=None, batch_size=12) -> list[dict[str, Any]]
```

`batch_size` 这个形参必须留着（哪怕 API 路径用不上它），因为它是现有对外形状的一部分。
`app/providers/__init__.py` 是靠**模块级符号**注册 provider 的（`_MODULES` / `PROVIDERS`），
所以这一组符号必须原样保留：

```
PROVIDER_ID · PROVIDER_NAME · matches · native_id_from_url · watch_url · parse_url · enrich_durations
```

外加注册表按 `getattr` 可选取用的 `playlist_url` / `quick_lookup`，也一并保留。
`app/server.py` 的 import 流程**零改动**，`app/static/app.js` **零改动**。

### 6.2 新增私有函数

| 函数 | 职责 |
| --- | --- |
| `_api_key() -> str` | `os.environ.get("YOUTUBE_API_KEY", "").strip()`，抄 `app/keywords.py:170,206` 的写法 |
| `api_configured() -> bool` | 「配没配」的单一判定入口，测试和分支都只问它 |
| `_api_get(path: str, params: dict[str, str]) -> dict` | **唯一的网络接缝**，测试 monkeypatch 的就是它。拼 URL、加 key、`urlopen(timeout=15)`、解 JSON、把错误映射成中文 `ParseError`（§8） |
| `_api_pages(path, params)` | `pageToken` 分页迭代器，页数设上限（参考 `bilibili._MAX_PAGES` 的做法，别写成可能无限的循环） |
| `_parse_iso8601_duration(text) -> int \| None` | 纯函数，见 §6.3 |
| `_videos_details(native_ids: list[str]) -> dict[str, dict]` | 把 id 列表切成 **50 一组**，逐组 `videos.list`，返回 `{native_id: {title, durationSec}}` |
| `_channel_uploads_playlist(url) -> str \| None` | `@handle` / `/channel/UC…` → uploads 播放列表 id |

`_api_get` 里**绝不能把 key 拼进任何异常消息或日志**——错误文案见 §8，一律是固定串。

### 6.3 时长解析（D4）

`contentDetails.duration` 是 ISO 8601，形如 `PT12M34S`。写一个纯函数转秒。
必须覆盖的边界（每条都要有测试）：

| 输入 | 输出 |
| --- | --- |
| `PT12M34S` | `754` |
| `PT1H2M3S` | `3723` |
| `PT45S` | `45` |
| `PT1H` | `3600` |
| `P0D` | `None`（直播或无时长） |
| `""` / `None` / 整个缺 `contentDetails` | `None` |

返回 `None` 的语义很重要：它会落到 `normalize_video` 的
`duration_from_title(title)` 兜底上（`app/providers/base.py:62-63`），
和现在 yt-dlp 拿不到时长时的行为一致。**不要拿 `0` 冒充 `None`。**

### 6.4 各函数的分支

| 函数 | 有 key | 没 key |
| --- | --- | --- |
| `parse_url` | 多一条频道 URL 分支（先 `channels.list` 拿 uploads），其余判定逻辑不变 | **一个字节都不变**（今天什么样就什么样） |
| `parse_playlist` | `playlistItems.list` 拿全部 id → `_videos_details` 一次补 50 条标题+时长 | 现有 `--flat-playlist --dump-single-json` |
| `parse_video` | `videos.list` 单 id | 现有 `--dump-single-json --no-playlist` |
| `enrich_durations` | `_videos_details`，50 一组，**没有单条重试**（见下） | 现有 yt-dlp 批处理 + 单条重试，原样保留 |
| `oembed_lookup` / `quick_lookup` | 函数本身不动；但 `parse_or_library` 的兜底顺序变成「先 `videos.list`，失败再 oEmbed」，见 §12 | 不动（oEmbed 仍是唯一的轻量兜底） |

**API 路径下不要抄那段单条重试。** 它存在的理由是「yt-dlp 一个坏 URL 会毁掉整批」，
而 `videos.list` 只是**不返回**查不到的 id，剩下的照常回来——重试没有意义，
而 §2② 已经证明了这段重试在故障环境里的代价是把 12s 放大成 48s。
API 报错就直接抛（D2：**不回退 yt-dlp**）。

两条路径的收尾共用现有逻辑不变：最后仍然对所有 `durationSec is None` 的条目跑一次
`duration_from_title(title)`（`youtube.py:222-224`）。

## 7. B 站降级（D6）

### 7.1 做法

改 `app/providers/bilibili.py` 的 `_api_get`（60 行）——它是那个文件里
**唯一的网络接缝**，所以只改这一处就覆盖了全部解析路径：

- `HTTPError` 且 `code == 412` → 抛降级消息
- 响应体不是 JSON（`ValueError`，即拿回了一个风控 HTML 页而不是接口 JSON）→ 抛降级消息
- 其余错误保持现状：`f"B 站接口请求失败: {e}"`

`_resolve_short`（79 行）自己开 opener 拿 302，不走 `_api_get`，
所以同一条判定要抽成一个小助手函数，两处共用。

固定文案：

> **B 站解析在当前部署环境不可用（IP 被风控拦截），请改用 YouTube 链接**

**按实际响应判断，不加配置开关。** 本机不会 412，所以本机行为一个字都不变；
线上第一次请求就 412，用户 1 秒内看到这句话，而不是等一个超时。

**不映射 `-352`。** `-352` 是 bilibili 在 JSON 里自报的风控码，含义有歧义：
文件头注释（`bilibili.py:14-15`）记着 `seasons_archives_list` 在**缺 `Referer`** 时也会答 `-352`。
那个 bug 已经修好了——`_HEADERS`（`:39`）带着 `Referer`，而 `_api_get`（`:63`）对所有请求都用它，
所以今天不存在漏发 Referer 的路径。

**正因为它修好了，`-352` 才更不能映射。** 现在再冒出一个 `-352`，
意味着出现了一条新的、我们还不知道的失败原因；把它归进「部署环境不可用」
就是把一个新 bug 伪装成一条已知限制，从此没人会再去看它。
本次只映射**实测确认过的 IP 级拦截形态**——HTTP 412 和风控 HTML 响应。
`-352` 继续走 `_api_data` 的现有通道，原样透出 bilibili 自己的中文 message。

### 7.2 记为已知限制

**线上不支持 B 站导入**，这是 IP 级风控的结果，不是代码问题，本次不解决。
已记入交接文档 §8 已知债务。

**将来的解法**（等真有用户要 B 站再做）：搞一个能出中国流量的出口——
国内或香港的一台小机器 / 一个代理，每月几十块，让 B 站请求从那儿出去。
成本不高，但它引入一台新机器要运维、要监控、要处理它挂掉时的降级，
在只有一个用户、而这个用户可以直接用 YouTube 链接的今天，不值得。

## 8. 错误映射（D5）

Data API 的错误体形如 `{"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}], ...}}`。
读 `HTTPError` 的 body 拿 `reason`，映射成中文 `ParseError`：

| API 返回 | 抛出的中文消息 |
| --- | --- |
| 403 `quotaExceeded` | 「YouTube 接口今日配额已用完，请明天再试」 |
| 403 其他 / 400 `keyInvalid` | 「YouTube API key 无效或未授权」 |
| 404 | 「找不到这个播放列表或视频，可能是私有的」 |
| 网络错误 / 超时 | 「YouTube 接口请求超时」 |

B 站（§7）：「B 站解析在当前部署环境不可用（IP 被风控拦截），请改用 YouTube 链接」

**不新增异常类型。** 全部走现有的 `ParseError`，`app/server.py` 已经把它映射成
400 `{"error": str(e)}`，前端 `app.js` 读的就是 `data.error`——所以这几句中文
会原样出现在用户面前，措辞要能直接看懂。

body 解析失败（比如 502 回了一个 HTML 网关页）时，按 HTTP 状态码落到上表最接近的一行，
**绝不要把响应体原样透给用户**，那里面可能带着 URL、也就带着 key。

## 9. 配置与部署

| 环境变量 | 值 | 位置 |
| --- | --- | --- |
| `YOUTUBE_API_KEY` | Google Cloud 控制台创建的 API key | VPS `/opt/forgeboard/.env` |

- **key 由用户本人在 Google Cloud 控制台创建并填进 `.env`，不由自动化流程代劳。**
  Agent 不申请、不代填、不代管，也不要写任何「自动创建 key」的脚本。
- `.env` 在 VPS 上 `chmod 600`，CD 的 rsync 有 `--exclude '.env'` 和 `--exclude '.env.*'`
  （`.github/workflows/deploy.yml:112-113`），所以部署不会覆盖它。
- `.gitignore` 已经忽略 `.env` / `.env.*`（只放行 `.env.example`），**key 永不进 git**。
- `docker-compose.yml` 是 `env_file: .env`，容器自动拿到，**compose 文件不用改**。
- 实现时在 `.env.example` 里加一行**注释掉的**示例和一句说明（照 `MODELSCOPE_TOKEN` 那几行的写法），
  绝不写真 key。
- **不下发给浏览器。** key 只在 `youtube.py` 内部读，不进任何响应体，
  `app/static/app.js` 不需要知道它的存在。
- 本机可以不配：没 key 就走 yt-dlp，开发体验不变（D2）。

## 10. 测试（D8）

**不打真实网络。** 全部 monkeypatch `youtube._api_get` / `bilibili._api_get`，
喂固定 JSON fixture——`tests/test_bilibili.py:190` 已经是这个套路
（`patch.object(b, "_api_get", …)`，stdlib `unittest.mock`），照抄即可。
**不引入 pytest、不引入 `google-api-python-client`、不引入任何 pip 依赖**；
HTTP 用 stdlib `urllib`，测试仍是 `tests/run.py` 里的朴素 `assert` 函数，
跑法仍是 `python3 -m tests.run`。

要覆盖的（每条一个 `test_*` 函数）：

- [ ] **播放列表分页**：两页 fixture（第一页带 `nextPageToken`），断言两页的视频都在、顺序正确
- [ ] **50 个 id 的分批**：120 个 id 的输入 → `_api_get` 被调 3 次，每次 `id` 参数不超过 50 个
- [ ] **时长解析全部边界**：§6.3 那张表的 6 行逐行断言
- [ ] **每一条错误码映射**：403 `quotaExceeded` / 403 其他 / 400 `keyInvalid` / 404 / 超时，
      逐条断言抛的是 `ParseError` 且消息是 §8 的中文原文
- [ ] **无 key 时走 yt-dlp 分支**：`YOUTUBE_API_KEY` 不在环境里时，
      patch 掉 `_run_yt_dlp` 仍然能走通今天的路径（等于现有 `test_providers.py:87` 那条继续绿）
- [ ] **有 key 时不回退**：API 抛错后 `_run_yt_dlp` **一次都没被调用**（D2 的钉子）
- [ ] **B 站 412 降级消息**：`_api_get` 抛 412 → 消息是 §7 的固定串；
      非 412 的错误仍是原来的 `B 站接口请求失败: …`
- [ ] **key 不泄漏**：断言任何一条抛出的 `ParseError` 消息里都不含 key 的值

环境变量要用 `patch.dict(os.environ, …)` 之类的方式设/清，**测完必须还原**，
否则会污染同一进程里后面的测试（`tests/run.py` 是一个进程跑完所有 suite 的）。

## 11. 验收（D9）

### 11.1 本机：新旧两条路径逐条比对

这是本项目一贯的验收方式（v2 / v3 / P2a 都是逐行全等比对）。照着做：

1. 挑一个**约 50 个视频**的真实 YouTube 播放列表，确认本机 yt-dlp 能解析它。
2. **不设** `YOUTUBE_API_KEY`，导出旧路径结果：

   ```bash
   cd /path/to/dailyworkout
   env -u YOUTUBE_API_KEY python3 - <<'PY' > /tmp/fb-ytdlp.tsv
   from app.providers import youtube
   r = youtube.parse_url("<PLAYLIST_URL>")
   for v in youtube.enrich_durations(r["videos"]):
       print(f'{v["nativeId"]}\t{v["playlistIndex"]}\t{v["durationSec"]}\t{v["title"]}')
   PY
   ```

3. **设上真实 key**，同一条命令导出新路径结果到 `/tmp/fb-api.tsv`
   （`YOUTUBE_API_KEY=... python3 - <<'PY' ... PY`）。
4. 逐条比对：

   ```bash
   cut -f1,2,4 /tmp/fb-ytdlp.tsv | sort > /tmp/a && cut -f1,2,4 /tmp/fb-api.tsv | sort > /tmp/b
   diff /tmp/a /tmp/b && echo "id/顺序/标题 全等"
   ```

   **id 集合、`playlistIndex` 顺序、标题必须逐字全等，diff 输出必须为空。**
5. 时长单独比：按 id join 两份，**每一条的差 ≤1 秒**（API 给的是整秒，
   yt-dlp 偶尔差 1 秒是编码时长与容器时长的区别，不是 bug）。差 >1 秒的**一条都不许有**。
6. 记录并写进 PR 描述：两侧耗时（预期 yt-dlp ≈80s、API <2s）与本次消耗的 units（预期 2–3）。

**验收脚本只 print，绝不调用 `save_store()`，全程不碰 `data/`。**
比对文件写 `/tmp`，不要留在仓库里。

### 11.2 测试与回归

- `python3 -m tests.run` 全绿，测试数量只增不减（现有 172 条）。
- `scripts/diff_render.py` 对线上 store 副本仍输出**逐行全等**（现在是 123 行）——
  这次不该有任何变化，跑它是为了证明「真的什么都没动到」。
- 没配 key 的本机跑一遍导入，行为与改动前一致。

### 11.3 线上

- 部署后在 VPS 上确认 `.env` 里有 `YOUTUBE_API_KEY`，容器 `env` 里能读到。
- 在页面上导入一个**真的打算用**的播放列表（不为验收造垃圾数据），确认：
  **1 秒内返回、时长零缺失、导入期间页面不卡**。
- 贴一个 B 站链接，确认看到的是 §7 那句中文提示，而不是超时或英文报错。

## 12. oEmbed 的去留（已实测，已定）

写这份 spec 时缺一份数据：`youtube.com/oembed` 在 VPS 上通不通。**补测了，通。**

```
VPS → https://www.youtube.com/oembed?url=…&format=json
      带 ForgeBoard 自己的 UA
HTTP 200，正常返回 title / author_name / thumbnail_url
```

所以 **`youtube.com` 的 bot 检测只罩着观看页那条路（yt-dlp 要抓页面 + 跑播放器 JS），
不罩 oEmbed**。oEmbed 是个轻量接口，不需要播放器，机房 IP 照样能用。

由此定下 `oembed_lookup` / `quick_lookup` 的去留：

| 情况 | 走哪条 | 拿到什么 |
| --- | --- | --- |
| 配了 key | `videos.list`（1 unit） | 标题 **+ 时长** |
| 没配 key，或 API 报错/配额用尽 | oEmbed（保留现状） | 只有标题，时长为 `None` |

理由：`videos.list` 一次调用同时给标题和时长，严格优于只给标题的 oEmbed，配了 key 就没理由不用；
但 oEmbed 不需要 key、在哪都通、一次 HTTP 调用 12s 超时、没有重试放大，
是一条便宜且真实可用的降级路径，删掉它等于让「没配 key」和「配额烧完」两种情况从降级变成硬失败。

**这里要对 §4 的 D2 作一处收紧，别混淆：**

> **API 报错时可以回退 oEmbed，不可以回退 yt-dlp。**

两者的代价差着两个数量级——oEmbed 是一次 12 秒封顶的 HTTP 调用；
yt-dlp 是 §2② 那个「整批失败再逐条重试」的结构，50 个视频 200 秒，还全程握着全局锁。
D2 当初禁的是后者，不是前者。实现时 §10 那条「API 抛错后 `_run_yt_dlp` 一次都没被调用」的
断言照旧成立，oEmbed 不受它约束。

## 13. 风险

| 风险 | 兜底 |
| --- | --- |
| key 泄漏进日志/异常/响应体 | §8 规定错误文案全是固定串；§10 有一条专门断言消息里不含 key |
| 配额被烧完 | 免费 10000 units/天、一次导入 2–3 units，且**没有付费档位所以不会产生账单**；最坏是当天不可用，次日午夜（太平洋时间）自动恢复 |
| API 返回的标题与 yt-dlp 不一致（转义、emoji、被截断） | §11.1 第 4 步的逐字 diff 就是钉这个的；不一致必须查清是哪边对，不许「差不多就行」 |
| 私有/已删视频在 `videos.list` 里静默消失 | `_videos_details` 返回的 dict 里查不到的 id，`durationSec` 保持 `None` 走标题兜底——和今天 yt-dlp 拿不到时长的行为一致，不额外报错 |
| 把 yt-dlp 那段单条重试抄进 API 路径 | §6.4 写明了不许抄，以及抄了会付出 §2② 那个 4 倍放大的代价 |
| 改 `parse_url` 时不小心动了签名或返回结构 | §6.1 的硬约束 + 现有 `tests/test_providers.py` 的解析契约测试 |
| 有 key 时静默回退 yt-dlp，线上又卡三分半钟 | §10 那条「API 抛错后 `_run_yt_dlp` 一次都没被调用」的测试 |
| B 站降级消息误伤本机 | 判定基于**实际响应**（412 / 非 JSON），本机永远不会命中；不加开关就没有「忘了关」的第二套行为 |
