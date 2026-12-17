# 持续部署（CD）失败复盘：SSH 密钥两连坑

> 日期：2026-07-31  
> 仓库：`liangnuanhui/dailyfit`  
> 环境：GitHub Actions → 仓库 → rsync → VPS（Docker + Caddy）
> 状态：**已修复**；Actions 跑通（例：run `30599234334`）

本文记录首次开通自动部署时的真实故障与修复，避免后人再踩同一类坑。

---

## 1. 目标架构（正确理解）

```text
本机 git push
    → GitHub Actions（云端）checkout 代码
    → SSH 登录 VPS + rsync 文件
    → VPS 上 docker compose up -d --build
```

要点：

| 谁 | 需要什么 |
|----|----------|
| **GitHub Actions** | 能 `checkout` 本仓库（自带 `GITHUB_TOKEN`） |
| **GitHub → VPS** | Secrets：`VPS_HOST` / `VPS_USER` / `VPS_PORT` / `VPS_SSH_KEY` |
| **VPS** | **不需要** 访问 GitHub（私有库不必在 VPS 上 `git clone` / `git pull`） |
| **保护数据** | rsync **排除** `.env`、`data/store.json` |

错误理解：「VPS 不能 git clone 私有库 → 就没法自动部署」——**不成立**。CD 是 Actions **推文件到 VPS**，不是 VPS **拉 GitHub**。

---

## 2. 现象

- 本地 `git push origin main` 后，Actions 里 **Deploy to VPS** 红叉  
- VPS `/opt/forgeboard` **没有** 新代码（例如横幅 `CD test · 2026-07-31` 未出现）  
- 首次手动 `rsync` + `docker compose` 是成功的 → 说明 **应用本身与 Docker 正常**，问题在 **CI 连 VPS**

---

## 3. 故障一：私钥写入 runner 后损坏

### 日志原文

```text
Load key "/home/runner/.ssh/vps_key": error in libcrypto
Permission denied, please try again.
***@***: Permission denied (publickey,password).
```

### 根因

Workflow 里用类似方式写密钥：

```bash
echo "${{ secrets.VPS_SSH_KEY }}" > ~/.ssh/vps_key
```

多行 OpenSSH 私钥（`-----BEGIN OPENSSH PRIVATE KEY-----` …）在 shell/`echo` 链路中容易：

- 换行丢失或变成错误空白  
- 混入 `\r`（从错误粘贴来源复制时）  
- 文件变成「看起来有内容但 libcrypto 无法解析」

于是 runner 上的密钥文件**无效**，SSH 只能失败。

本机同一文件 `~/.ssh/vps_new_hostb` 是完好的（`ssh-keygen -y -f` 可通过），问题不在钥匙本身，而在 **Secret 落盘方式 / 粘贴质量**。

### 修复

1. **用 API 重新写入**完整私钥到 Secret `VPS_SSH_KEY`（从本机正确文件加密上传，避免网页粘贴截断）。  
2. Workflow 改为 **`webfactory/ssh-agent`** 加载私钥，而不是手写 `echo > file`：

```yaml
- name: Start ssh-agent with deploy key
  uses: webfactory/ssh-agent@v0.9.1
  with:
    ssh-private-key: ${{ secrets.VPS_SSH_KEY }}
```

成功标志（日志里应出现）：

```text
Identity added: (stdin) (...)
Key(s) added:
256 SHA256:.... (ED25519)
```

### 警醒后人

| 做 | 不做 |
|----|------|
| 私钥全文含 `BEGIN`/`END` 两行 | 只贴中间、漏头尾 |
| 用 ssh-agent action 或 `env` + `printf` 写文件 | 想当然 `echo "$KEY"` 处理多行密钥 |
| 本机 `ssh-keygen -y -f key` 自检 | 把公钥当成私钥贴进 Secrets |
| Secret 更新后 **Re-run / 再 push** 验证 | 假定「填过一次就永远对」 |

---

## 4. 故障二：`IdentitiesOnly=yes` 把 agent 密钥「关在门外」

### 日志原文（密钥已能加载之后）

```text
# ssh-agent 步骤：成功
Identity added: (stdin) (…@users.noreply.github.com)

# Rsync 步骤：仍失败
Permission denied, please try again.
***@***: Permission denied (publickey,password).
```

### 根因

Rsync 使用的 SSH 命令类似：

```bash
ssh -p $PORT -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new ...
```

`IdentitiesOnly=yes` 的含义（OpenSSH）：

> **只使用配置文件里写明的 IdentityFile**，即使 ssh-agent 里已有可用身份，也可能**不用**。

此时：

- 没有指定 `-i` / `IdentityFile`  
- 密钥只在 **agent** 里  
- → SSH **故意不用 agent 密钥** → 对 VPS 表现为 `publickey` 被拒绝  

VPS 的 `authorized_keys` 里**其实已有**对应公钥（本机 `ssh rn1` 正常；指纹与 agent 日志一致）：

```text
SHA256:Zq2RF3TQIUNPneTKZlThDzviOln8WfpPebLKFS0sWm4
```

所以这不是「VPS 没配钥匙」，而是 **客户端选项把钥匙废了**。

### 修复

去掉 `IdentitiesOnly=yes`，改为：

```bash
ssh -p ${PORT} -o BatchMode=yes -o StrictHostKeyChecking=accept-new
```

- `BatchMode=yes`：禁止交互输密码，失败立刻退出（适合 CI）  
- 密钥由 `SSH_AUTH_SOCK`（ssh-agent）提供  

对应 commit 信息：`Fix CD SSH: stop IdentitiesOnly so agent key is used.`

### 警醒后人

| 场景 | 建议 |
|------|------|
| 密钥在 **ssh-agent** | **不要** 随便加 `IdentitiesOnly=yes`，除非同时配置了 `IdentityFile` |
| 密钥在 **文件** `-i ~/.ssh/key` | 可用 `IdentitiesOnly=yes` 避免误用 agent 里其它钥匙 |
| CI 调试 | 先确认 agent 日志有 `Identity added`，再查是否 `Permission denied`——若仍 denied，优先查 **客户端选项 / 端口 / 用户名**，不要只怀疑 VPS |

---

## 5. 其它易混点（同期踩过或差点踩）

### 5.1 域名多写/少写字符

- 错误：`workout.25125.xyz` → DNS **NXDOMAIN**，Caddy 申请证书失败  
- 正确：`workout.251125.xyz`（与同机其它站点 `*.251125.xyz` 一致）  

证书失败时应用仍可在 `127.0.0.1:8765` 正常，**不要**把「本机 curl 通」当成「域名一定对」。

### 5.2 非 22 SSH 端口

VPS：`Port 2222`。Secrets 必须有 **`VPS_PORT=2222`**（示例端口，按实际配置填写）。
缺端口时，行为是连默认 22 → 超时或拒绝，日志常被误判成密钥问题。

### 5.3 首次 vs 日常

| 次数 | 内容 |
|------|------|
| **首次** | 代码上 VPS、`.env` 密码、`docker compose up`、Caddy 反代 |
| **日常** | `git push` → Actions 自动 rsync + rebuild |

`.env` **只在 VPS**，永不进 Git；首次没有 `.env` 时 CD 应明确报错退出。

### 5.4 私有仓库与 VPS

VPS 无 GitHub 凭证时 `git clone` 失败是预期行为。  
**不要**为了 CD 强行在 VPS 上配 Deploy Key（除非你选「VPS pull」架构）。当前最佳实践是 **Actions rsync 推送**。

---

## 6. 修复后的检查清单

部署一次成功后，应同时满足：

- [ ] Actions：`Deploy to VPS` 全绿（Checkout / ssh-agent / Rsync / Rebuild）  
- [ ] 日志含 `ssh_ok`、`Rsync done`、`Deploy OK`  
- [ ] VPS：`docker compose ps` 中 `forgeboard` 为 Up，端口 `127.0.0.1:8765`  
- [ ] `curl -s http://127.0.0.1:8765/api/auth/status` → `"authRequired": true`  
- [ ] 浏览器：`https://workout.251125.xyz` 能登录，新前端文案可见（必要时强制刷新）

本机快速对照密钥是否与 VPS 一致：

```bash
# 指纹
ssh-keygen -lf ~/.ssh/vps_new_hostb

# VPS 是否已授权该公钥
ssh rn1 'grep -F "$(ssh-keygen -y -f ~/.ssh/vps_new_hostb | awk "{print \$2}")" ~/.ssh/authorized_keys && echo OK'
```

---

## 7. 相关文件

| 路径 | 说明 |
|------|------|
| `.github/workflows/deploy.yml` | 当前 CD 工作流（rsync + docker compose） |
| `docs/deploy-docker-beginner.md` | 首次 Docker / 密码 / Caddy 傻瓜步骤 |
| `docs/deployment-options.md` | 部署方案讨论（历史草案） |
| `Dockerfile` / `docker-compose.yml` | 生产容器 |
| VPS `/opt/forgeboard/.env` | `FORGEBOARD_PASSWORD`（勿提交） |
| VPS `/opt/forgeboard/data/store.json` | 训练数据（CD 不覆盖） |

---

## 8. 一句话总结

> **CD 失败时先分清：是「密钥文件坏了」，还是「密钥好了但 SSH 选项/端口/用户不用它」。**  
> 本次两连坑分别是：`echo` 写坏多行私钥，以及 `IdentitiesOnly=yes` 屏蔽 ssh-agent。

后人改 deploy 脚本时：优先保持 **agent 加载密钥 + 简单 `ssh -p $PORT -o BatchMode=yes`**，不要为了「安全感」加不理解的 SSH 选项。

---

*文档随 2026-07-31 排障过程整理；若架构从 rsync 改为镜像 Registry 等，请另开章节，勿直接删掉本复盘。*
