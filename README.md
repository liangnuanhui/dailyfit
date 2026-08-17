# ForgeBoard · 本地健身训练看板

综合 **训练记录 / 计划 / 回顾** 的本地 Web App。数据存 `data/store.json`，可导出 `workout.md`。

## 依赖

- Python 3.10+
- [yt-dlp](https://github.com/yt-dlp/yt-dlp)（解析 YouTube）

```bash
brew install yt-dlp   # 若尚未安装
```

无需 pip 安装 Web 框架（stdlib `http.server`）。

## 快速开始

```bash
cd ~/dailyfit

# 首次：从三个 playlist 生成计划（需网络）
python3 scripts/seed_store.py

# 启动（默认开启热更新：改 app/**/*.py 或 static 后自动重启）
python3 -m app
# 或
python3 -m app.server

# 浏览器打开 http://127.0.0.1:8765
```

热更新说明：

| 启动方式 | 行为 |
| --- | --- |
| `python3 -m app` / `python3 -m app.server` | **默认热更新 ON**（轮询 `app/` 下 `.py` 与 static） |
| `FORGEBOARD_RELOAD=0 python3 -m app` | 关闭热更新 |
| `python3 -m app --no-reload` | 关闭热更新 |

改后端 `.py` 后终端会出现 `[reload] change detected` 并自动重启；前端 `static/` 保存后刷新浏览器即可（已 `Cache-Control: no-store`）。

## 功能

| 能力 | 说明 |
| --- | --- |
| 双轨排期 | Track B（Level Up→HIIT Hard）与 Track A（FORGE）隔天交替 |
| 当天休息 | **休息/顺延**（不消耗队列）或 **跳过今日课**（消耗槽位、不顺延） |
| 改主课 / 加练 | 粘贴 YouTube 单集链接 |
| 片库导入 | Playlist / 单集解析；**默认批量 yt-dlp 补全全部 duration** |
| 计划日历 | **多月翻页**；**拖拽两天交换**内容 |
| 回顾 | 近 12 周 **次数 + 总时长**；可一键补全片库时长 |
| 账号 | 可选 `FORGEBOARD_PASSWORD` 登录墙 |
| 云同步 | 可选 GitHub Contents API 推送/拉取 `store.json`；本地 JSON 备份上传 |
| 导出 | 写入项目根目录 `workout.md` |

## 可选环境变量

```bash
export FORGEBOARD_PASSWORD='your-secret'   # 启用登录
export FORGEBOARD_HOST=0.0.0.0
export FORGEBOARD_PORT=8765
export FORGEBOARD_RELOAD=1                 # 热更新（默认 1；0 关闭）
export GITHUB_TOKEN=ghp_xxx                # 云同步
export GITHUB_REPO=liangnuanhui/dailyfit
export GITHUB_STORE_PATH=data/store.json
export GITHUB_BRANCH=main
export MODELSCOPE_TOKEN=ms-xxxxxxxx   # 可选：用标题补关键词；不设则仍用规则
export MODELSCOPE_MODEL=deepseek-ai/DeepSeek-V4-Flash-0731
```

## 测试

```bash
python3 -c "
import importlib
for mod in ('tests.test_schedule', 'tests.test_swap', 'tests.test_keywords', 'tests.test_extras'):
    m = importlib.import_module(mod)
    for name in dir(m):
        if name.startswith('test_') and callable(getattr(m, name)):
            getattr(m, name)()
            print('PASS', name)
print('OK')
"
```

## 部署到 VPS（推荐 Docker）

只有你一个人用时：设一个强密码即可，**不需要数据库、不需要多账号**。

完整傻瓜步骤（复制粘贴）：**[docs/deploy-docker-beginner.md](docs/deploy-docker-beginner.md)**

摘要：

```bash
# 1. 项目拷到 VPS 的 /opt/forgeboard
# 2. 自己设密码
cp .env.example .env && nano .env   # 改 FORGEBOARD_PASSWORD=...
# 3. 启动
docker compose up -d --build
# 4. Caddy 反代 127.0.0.1:8765 → https://你的域名
```

**持续部署（可选）**：推送到 GitHub `main` 后自动在 VPS 更新。  
工作流：`.github/workflows/deploy.yml` —— **VPS 不需要 git clone**（Actions 拉代码再 rsync 上去，私有仓库也行）。  
会保护 `data/store.json` 和 `.env`，不会盖掉你的打卡与密码。

CD 故障复盘（私钥 / IdentitiesOnly 两连坑）：**[docs/cd-ssh-postmortem.md](docs/cd-ssh-postmortem.md)**

## 文档

- **VPS 部署（Docker 傻瓜版）**：`docs/deploy-docker-beginner.md`
- 部署方案讨论：`docs/deployment-options.md`
- 实现计划：`docs/plans/2026-07-24-forgeboard-p1.md`
- UI 原型（静态）：`mockup/dashboard.html`
- **后续**：产品化时迁 **FastAPI + Uvicorn**（暂不实施）→ `docs/future-fastapi-uvicorn.md`

## 数据

- `data/store.json` — 真相源（library / tracks / days）
- 日历由 `app/schedule.py` 根据 tracks + 休息/覆盖 **推导**
