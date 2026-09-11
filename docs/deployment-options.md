# ForgeBoard 公网部署方案（草案）

> 状态：**当初的讨论稿，方案 B 已于 2026-07-31 落地**（RackNerd VPS + Docker + Caddy + 应用内口令，
> 推 `main` 自动 CD）。本文保留下来是为了那几张选型对照表，**不要再拿它当"待办"读**。  
> 更新：2026-07-24 · **2026-09-08 校正过时事实**（栈、入口、真相源、鉴权现状）  
> 背景：本地 P1 已可在 `http://127.0.0.1:8765` 使用；需要「互联网随时打开」，且**仅本人**可增删改日历等操作。  
> 资源：已有 **两台 VPS**。

---

## 1. 目标与约束

| 目标 | 说明 |
| --- | --- |
| 随时可开 | 浏览器访问固定 URL（手机/外出均可），不依赖自己的笔记本开机 |
| 仅本人可写 | 添加休息、改视频、加练、导入 playlist、完成打卡等必须鉴权 |
| 隐私 | 训练记录建议整站私有（读也不对公网匿名开放） |
| 能力保留 | 需继续跑 Python 服务 + 读写 `data/forgeboard.db` + 出网解析 YouTube（配了 `YOUTUBE_API_KEY` 走 Data API v3，否则回退容器内 `yt-dlp`） |

| 约束 | 说明 |
| --- | --- |
| 当前栈 | **FastAPI + Uvicorn**（P2b-1）+ **SQLite `data/forgeboard.db`**（P2a，`store.json` 降级成 JSON 镜像兼首启种子）+ 单口令登录墙（P0），无多用户账号体系 |
| 非目标（本期） | 多用户、社交、公开分享日历、复杂 CI/CD |
| GitHub | 私有仓库只存代码；**不等于**网站已上线 |

---

## 2. 架构总览

把问题拆成三层：

```
[ 你的设备 ] 
     │  HTTPS
     ▼
[ 入口 / 鉴权 ]     ← 挡陌生人；TLS 终结可在此
     │
     ▼
[ 应用进程 ForgeBoard ]  ← python3 -m app（唯一入口；反代在其前）
     │
     ▼
[ 持久磁盘 data/forgeboard.db ]  ← 必须卷持久化 + 备份（store.json 是它的镜像）
     +
[ yt-dlp + 出网 ]            ← 解析 YouTube
```

**双 VPS 可扮演的角色（见 §5）：**

- **App 节点**：跑 ForgeBoard + 数据盘  
- **入口节点**（可选）：Caddy/Nginx 反代、或 Cloudflare Tunnel 连接端、或仅作备用机  

也可以：**单机跑满**（一台 App+入口），另一台仅备份/灾备。

---

## 3. 方案对比

### 方案 A：VPS + Cloudflare Tunnel + Cloudflare Access（推荐讨论首选）

```
浏览器 → Cloudflare Access（仅你的邮箱）→ Tunnel → VPS 上 127.0.0.1:8765
```

| 项 | 内容 |
| --- | --- |
| 公网暴露 | VPS **可不开放 80/443 入站**；出站建隧道即可 |
| 鉴权 | Access 邮箱 OTP / 登录规则，整站私有 |
| HTTPS | Cloudflare 自动 |
| 域名 | 需要（可买便宜域名，接到 Cloudflare） |
| 费用 | Tunnel + Access 个人场景通常免费档够用；VPS 自有 |
| 优点 | 安全模型清晰；少改应用代码；不暴露源站端口 |
| 缺点 | 多一层 Cloudflare 账号与 Access 策略；依赖 CF 可用性 |
| 双 VPS | 主 VPS 跑应用+cloudflared；备 VPS 可预装同样栈，故障时改 Tunnel 指向或切换 |

### 方案 B：VPS + Caddy/Nginx 反代 + 应用密码 / Basic Auth

```
浏览器 → https://workout.example.com（Caddy 自动证书）
              → Basic Auth 或 应用 Session 密码
              → 127.0.0.1:8765
```

| 项 | 内容 |
| --- | --- |
| 公网暴露 | VPS 开放 443（建议防火墙仅 22+443） |
| 鉴权 | **反代 Basic Auth**（零改代码）或 **环境变量密码 + 应用改造** |
| HTTPS | Caddy 最省事；或 Nginx + certbot |
| 域名 | 需要（解析 A 记录到 VPS） |
| 优点 | 不依赖 Cloudflare；链路短；运维直观 |
| 缺点 | 源站端口暴露在公网；要自己管证书/防火墙/防爆破 SSH |
| 双 VPS | 主跑服务；备机同步 `data/` 或定时拉备份，主挂了改 DNS |

### 方案 C：VPS + Tailscale（仅私有网络）

```
仅装了 Tailscale 的设备 → http://100.x.x.x:8765
```

| 项 | 内容 |
| --- | --- |
| 「互联网随时打开」 | **不满足**「任意浏览器无客户端」；满足「自己的手机/电脑随时」 |
| 鉴权 | 零信任网络本身即门槛；仍可再加密码 |
| 优点 | 极简、不暴露公网服务 |
| 缺点 | 不能当普通书签公网站；需装客户端 |
| 何时选 | 若你接受「只在自己设备上打开」可作默认 |

### 方案 D（不推荐作主路径）

| 做法 | 原因 |
| --- | --- |
| 裸奔 `0.0.0.0:8765` 无鉴权 | 任何人可改日历 |
| 仅靠「隐藏 URL」 | 不安全 |
| 静态托管（Pages 等） | 无 yt-dlp、无可靠写 JSON |
| 把笔记本当 24h 服务 | 休眠/断网即挂；两台 VPS 更适合常驻 |

---

## 4. 鉴权策略（「只有我能操作」）

建议默认：**整站私有**（未登录不能读、不能写）。

| 方式 | 实现位置 | 体验 | 备注 |
| --- | --- | --- | --- |
| Cloudflare Access | 边缘 | 邮箱验证码，体验好 | 与方案 A 绑定 |
| HTTP Basic Auth | Caddy/Nginx | 浏览器弹密码框 | 与方案 B 最快落地，几乎不改代码 |
| 应用 Session 密码 | ForgeBoard 改造 | 可做登录页 | 需开发；密码用环境变量，勿提交 git |
| mTLS / 客户端证书 | 反代 | 很强，麻烦 | 一般个人不必 |

**写操作清单（均应在鉴权之后）：**

- PATCH 当天（休息 / 完成 / 改视频 / 加练）  
- POST 解析 YouTube、导入片库、导出 md（若导出含敏感笔记也需保护）  
- 未来的任何管理 API  

~~P1 现状：**进程无鉴权**，完全依赖「谁能连到端口」。~~ **已解决（P0）**：应用内 Session 口令
（`FORGEBOARD_PASSWORD`）已上线，容器只绑 `127.0.0.1:8765`，公网入口是 Caddy + HTTPS。

---

## 5. 双 VPS 分工建议

不必两台同时跑写流量（易导致 `store.json` 冲突）。推荐：

### 5.1 主备（推荐）

| 机器 | 角色 |
| --- | --- |
| **VPS-1（主）** | ForgeBoard + `data/` 磁盘 +（Tunnel 或 Caddy） |
| **VPS-2（备）** | 定期同步备份；紧急时启动服务并切换 DNS/Tunnel |

备份示例思路（实施阶段再写脚本）：

- 每日 `data/store.json` rsync / object storage / 加密后进私有 git **不推荐明文长期推含隐私的笔记**  
- 保留最近 N 份时间戳副本  

### 5.2 入口与应用分离（可选）

| 机器 | 角色 |
| --- | --- |
| **VPS-1** | 仅 Caddy/Nginx 或 cloudflared |
| **VPS-2** | 仅应用 + 数据（内网或防火墙仅允许 VPS-1 访问 8765） |

复杂度更高，个人项目通常 **5.1 单机主备** 足够。

### 5.3 避免的模式

- 两台同时写同一逻辑日历且无分布式锁 → **禁止**  
- 用 git push/pull `store.json` 当实时同步 → 冲突多，只可作冷备份  

---

## 6. 部署时技术要点（实施检查单）

与具体方案无关、上线前必须想清楚：

1. **进程守护**  
   - 实际落地的是 Docker + `restart: unless-stopped`（`docker-compose.yml`），不是 systemd  
   - 容器入口固定 `python3 -m app --no-reload`（Uvicorn，单 worker）。**不许改成直接调 `uvicorn` 命令行**——那会跳过启动时的陈旧库自检，见 `app/__main__.py`  
   - 崩溃自动拉起；日志进 journald 或文件  

2. **监听地址**  
   - 公网反代场景：仅 `127.0.0.1:8765`  
   - 禁止无鉴权绑定 `0.0.0.0`  

3. **持久化**  
   - `data/`（`forgeboard.db` + `-wal` / `-shm` + `store.json` 镜像）整目录放在持久卷上  
   - 部署更新代码时**不要覆盖** data 卷  

4. **yt-dlp**  
   - 镜像/主机安装并定期 `yt-dlp -U`  
   - 出网访问 YouTube；注意 VPS 区域是否被限制（若不能解析再议代理）  

5. **时区**  
   - 容器/主机 `TZ=Asia/Shanghai`（或你所在时区），避免「今日」错位  

6. **HTTPS**  
   - 必须；Access 或 Caddy 均可  

7. **SSH**  
   - 密钥登录、关密码、改端口或 fail2ban；安全组最小开放  

8. **备份恢复演练**  
   - 至少验证一次：停容器 → `scripts/restore_backup.sh` 一份 `forgeboard.db.daily-*` →
     核对脚本打出的「每个用户各有多少行」→ 排期仍在。**不要手动 `cp` 备份到
     `data/forgeboard.db`**——旁边那个属于旧库的 `-wal` 会把恢复静默撤销，
     `integrity_check` 照样报 `ok`；细节见 README「恢复」一节  

9. **密钥**  
   - 密码、CF Token、API 密钥只放环境变量或 root 可读配置，**不进 git**  

10. **资源**  
    - 本应用很轻；1 核 1G 通常够用；解析 playlist 时短时 CPU/网络会高一点  

---

## 7. 推荐路径（供下一步拍板）

结合「两台 VPS + 仅本人 + 随时打开」：

| 优先级 | 路径 | 理由 |
| --- | --- | --- |
| **P0 推荐** | **VPS-1 部署应用 + Cloudflare Tunnel + Access**；VPS-2 备份 | 少暴露端口；鉴权成熟；双机主备清晰 |
| **P0 备选** | **VPS-1 + Caddy + Basic Auth**；VPS-2 备份 | 无 CF 依赖；落地快；需自己管防火墙 |
| **补充** | 自己设备再装 Tailscale 作运维通道 | 与公网入口不冲突 |

**应用侧后续小改造（可选，非阻塞）：**

- 环境变量 `FORGEBOARD_PASSWORD` + 简单登录中间件（若不用 Basic Auth / Access）  
- `HOST`/`PORT` 可配置  
- 健康检查 `GET /api/health`  
- 导出/备份 API 仅登录后可用（已在整站鉴权后自动满足）  

---

## 8. 待决问题（讨论清单）

实施前建议明确：

1. **域名**：是否已有？是否愿意接到 Cloudflare？  
2. **鉴权偏好**：邮箱 Access vs 单一强密码（Basic Auth）？  
3. **主 VPS**：两台里哪台作主（地区、带宽、是否能稳定访问 YouTube）？  
4. **系统**：Debian/Ubuntu？是否已有 Docker 习惯？  
5. **备份**：只磁盘快照 / rsync 到 VPS-2 / 加密对象存储？  
6. **可用性目标**：主挂了是否要求 &lt;1h 切备，还是次日再恢复即可？  
7. **是否改代码**：能否接受「零改代码 + 反代鉴权」先上线？  

---

## 9. 建议的实施阶段（批准后再做）

| 阶段 | 内容 | 完成标准 |
| --- | --- | --- |
| 0 | 选定方案 A 或 B、主 VPS、域名/鉴权方式 | 本文 §8 问题有答案 |
| 1 | VPS-1 安装依赖、拉代码、seed/同步 `data/`、systemd 本机可访问 | `curl 127.0.0.1:8765/api/state` 成功 |
| 2 | 接入 Tunnel+Access 或 Caddy+Auth + HTTPS | 公网 URL 未登录拒绝；登录后可用 |
| 3 | 备份到 VPS-2 或快照；做一次恢复演练 | 文档化恢复步骤 |
| 4 | （可选）应用内密码、health、监控告警 | 按需 |

---

## 10. 相关仓库路径

| 路径 | 说明 |
| --- | --- |
| `README.md` | 本地运行方式 |
| `docs/plans/2026-07-24-forgeboard-p1.md` | P1 功能实现计划 |
| `app/__main__.py` | 当前服务入口 `python3 -m app`（默认 `127.0.0.1:8765`）；`app/asgi.py` 是 ASGI 应用，路由在 `app/api/` |
| `data/forgeboard.db` | 运行时真相源（部署时务必持久化） |
| `data/store.json` | JSON 镜像兼首启种子，**不再是真相源** |
| `mockup/dashboard.html` | 早期 UI 原型，非生产入口 |

---

## 11. 结论（草案）

- **可以**用现有两台 VPS 做到「随时打开 + 仅本人操作」。  
- **优先讨论**：主 VPS 跑 ForgeBoard；**Cloudflare Tunnel + Access** 或 **Caddy + Basic Auth**；另一台做备份/灾备。  
- **上公网前必须**加鉴权与 HTTPS，且 **data 持久化 + 备份**。  
- 本文仅作决策与实施备忘；**具体选型确认前不改生产环境、不写死某一家云厂商脚本**。

---

*下一步：你方确认 §8 待决问题后，再单开「实施计划 / runbook」按选定方案逐步落地。*
