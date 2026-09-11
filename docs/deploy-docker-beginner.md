# ForgeBoard 部署（傻瓜版 · Docker + Caddy）

你只需要：**一台装了 Docker 的 VPS**、**域名已经指到 VPS**、**Caddy 已装好**。  
按顺序做，每一步复制粘贴即可。

---

## 先搞懂两件事

### 1. 密码是什么？谁设置？

- **是你自己设置的一串文字**（不是系统自动生成账号）。
- 写在服务器上的 `.env` 文件里。
- 以后打开 `https://workout.25125.xyz`，页面会要你输入这串密码。
- **只有你知道**；别人不知道就进不了、改不了计划。

### 2. Docker 是干什么的？

把 ForgeBoard「装进一个盒子」里跑。  
你不用在 VPS 上自己装 Python 细节，只要：`docker compose up`。

数据在 `data/store.json`，挂在盒子外面，**更新应用不会丢掉训练记录**。

---

## 准备：在你自己电脑上

确保项目里已经有：

- `Dockerfile`
- `docker-compose.yml`
- `.env.example`
- `data/store.json`（你现在的计划数据）

把整个项目上传到 VPS。任选一种方式：

### 方式 A：U 盘式（用 scp，最直观）

在**自己电脑**终端执行（把路径、IP 换成你的）：

```bash
cd ~/dailyfit

# 先不要上传 .env（还没有）；会带上 data/store.json
scp -r \
  app scripts data Dockerfile docker-compose.yml .env.example \
  root@203.0.113.10:/opt/forgeboard/
```

如果 VPS 登录用户不是 `root`，把 `root@` 改成你的用户名。

### 方式 B：Git（如果代码已在 GitHub）

在 VPS 上：

```bash
sudo mkdir -p /opt/forgeboard
sudo chown "$USER":"$USER" /opt/forgeboard
cd /opt/forgeboard
git clone <你的仓库地址> .
# 再单独把本机 data/store.json 拷上去（很重要！）
```

---

## 第 1 步：登录 VPS

```bash
ssh root@203.0.113.10
```

---

## 第 2 步：进入项目目录

```bash
cd /opt/forgeboard
ls
# 应能看到：Dockerfile  docker-compose.yml  app  data  .env.example
```

如果目录不存在，先：

```bash
sudo mkdir -p /opt/forgeboard
```

再回到电脑上执行上面的 `scp`。

---

## 第 3 步：自己设置密码（重要）

```bash
cd /opt/forgeboard
cp .env.example .env
nano .env
```

你会看到类似：

```
FORGEBOARD_PASSWORD=请改成你的强密码
```

**改成只有你知道的强密码**，例如：

```
FORGEBOARD_PASSWORD=WoYaoJianShen2026!xK9
```

保存：`Ctrl+O` 回车，退出：`Ctrl+X`。

权限收紧一点：

```bash
chmod 600 .env
```

> 密码就是你自己设的这一串。没有「注册账号」，只有这一个密码。

---

## 第 4 步：启动（Docker）

```bash
cd /opt/forgeboard
docker compose up -d --build
```

第一次会下载镜像、构建，等 1～3 分钟。

看是否在跑：

```bash
docker compose ps
docker compose logs --tail=30
```

日志里应出现类似：

```
ForgeBoard running at http://0.0.0.0:8765
  auth: 密码已启用
```

本机测一下（在 VPS 上）：

```bash
curl -s http://127.0.0.1:8765/api/auth/status
```

应看到 `"authRequired": true`。

---

## 第 5 步：Caddy 反代到 Docker

编辑 Caddy 配置（路径因安装方式可能不同，常见是下面之一）：

```bash
# 常见位置，有哪个就改哪个
sudo nano /etc/caddy/Caddyfile
# 或
sudo nano /etc/Caddyfile
```

加入（或改成）——**域名换成你的**：

```caddy
workout.25125.xyz {
    reverse_proxy 127.0.0.1:8765
}
```

重载 Caddy：

```bash
sudo systemctl reload caddy
# 如果上面报错，试：
sudo caddy reload --config /etc/caddy/Caddyfile
```

---

## 第 6 步：浏览器打开

1. 打开：`https://workout.25125.xyz`
2. 输入你在 `.env` 里设的密码
3. 能看到计划、能打卡，就成功了

手机也可以直接打开同一个网址。

---

## 以后怎么用

| 你想做的事 | 命令（在 VPS 的 `/opt/forgeboard`） |
|------------|-------------------------------------|
| 看日志 | `docker compose logs -f` |
| 重启 | `docker compose restart` |
| 停掉 | `docker compose down` |
| 改密码 | 改 `.env` 里那一行 → `docker compose up -d` |
| 更新代码 | 上传新代码后 → `docker compose up -d --build` |

**训练数据**在 `data/forgeboard.db`（SQLite，事实源），一般**不要删**这个文件/目录。
`data/store.json` 只是它的一份镜像，且只镜 owner 一个人——**别再手动 `cp` 这份 JSON
当备份**，第二个登录进来的人的数据不在里面。

备份已经自动化了，不用手动做：`scripts/backup_store.sh` 由 VPS 上的 cron 每天 4:17
跑一次（`crontab -e` 加一行 `17 4 * * * /opt/forgeboard/scripts/backup_store.sh >>
/var/log/forgeboard-backup.log 2>&1`），靠 `sqlite3 .backup` 拍一致性快照，存到
`/opt/forgeboard-backups/forgeboard.db.daily-*`。这台 VPS 需要装 `sqlite3` 命令行
工具（`apt-get install -y sqlite3`），没装备份会直接失败退出。

需要恢复时用 `scripts/restore_backup.sh`，**不要手动 `cp` 备份回 `data/forgeboard.db`**
——旁边的 `-wal` 会把恢复悄悄撤销。完整说明见仓库 README 的「备份」「恢复」两节。

---

## 出问题了？

### 网站打不开

```bash
docker compose ps
docker compose logs --tail=50
curl -s http://127.0.0.1:8765/api/auth/status
sudo systemctl status caddy
```

### 没有登录框 / 说开放模式

`.env` 里密码没生效：

```bash
cat /opt/forgeboard/.env
docker compose up -d
docker compose logs --tail=20
# 应显示：auth: 密码已启用
```

### 密码不对

就是 `.env` 里那一串；改完要：

```bash
docker compose up -d
```

### Cloudflare 代理

域名在 Cloudflare 开了「代理」（橙云）时：

- SSL/TLS 模式建议：**Full** 或 **Full (strict）**
- 若证书报错，在 Cloudflare 面板把 SSL 模式改一下再试

---

## 你不需要做的事

- 不需要装数据库  
- 不需要注册多账号  
- 不需要懂 Python  
- 不需要在公网打开 8765 端口（只给本机 Caddy 用即可）

---

---

## 持续部署（可选）：GitHub 有更新就自动部署

### 这是什么？

你在电脑上改代码 → `git push` 到 GitHub → **几分钟后 VPS 自动更新网站**。  
你不用每次 SSH 上去敲命令。

### 私有仓库也能自动部署吗？（重要）

**能。而且 VPS 不需要 `git clone` / `git pull`。**

旧思路（已弃用）：VPS 自己去 GitHub 拉代码 → 私有仓库会失败，除非再配 Deploy Key。

**现在的做法：**

```text
你 push → GitHub Actions（云端）检出代码
              ↓ 用 SSH 把文件 rsync 到 VPS
         VPS 上 docker compose 重建
```

| 谁访问 GitHub | 谁 | 需要密钥 |
|---------------|-----|----------|
| 拉代码 | **GitHub Actions 自己** | 自动有，不用你配 |
| 登录 VPS | Actions → 你的 VPS | 你已配的 4 个 Secrets |

所以：**不是**「每次有更新还要手动在 VPS 同步」。  
配好 CD 后，`git push` 就会自动更新网站。

### 会自动更新什么？不会更新什么？

| 会自动更新 | 不会动（安全） |
|------------|----------------|
| 网站代码、界面、功能 | 你的密码 `.env` |
| Docker 镜像重建 | **训练数据** `data/store.json`（只在 VPS 上，不会被仓库盖掉） |

> 所以：**放心 push 代码**；打卡记录在 VPS 上，部署脚本专门保护它。

### 一次性准备（只需做一次）

#### A. VPS 上不必能访问 GitHub

首次只要目录里有代码 + `.env` + Docker 能跑即可（本机 `rsync`/`scp` 或 Actions 首次部署都行）。  
**不需要**在 VPS 上配置 GitHub 账号或 Deploy Key。

#### B. SSH 密钥（你已是「仅密钥登录 + 非 22 端口」时）

若本机 `~/.ssh/config` 类似：

```sshconfig
Host rn1
  HostName 203.0.113.10
  Port 2222
  User root
  IdentityFile ~/.ssh/vps_new_hostb
```

有两种做法：

**做法 1（更简单，推荐先这样）**：直接用你现有的登录私钥给 GitHub

- GitHub Secret `VPS_SSH_KEY` = 文件 `~/.ssh/vps_new_hostb` 的**全文**
- 不用再生成新钥匙、不用改 VPS 的 `authorized_keys`
- 本机测通：`ssh rn1 "echo ok"`

**做法 2（更规范）**：单独做一把「只给 GitHub 部署」的钥匙

```bash
# 在自己电脑生成
ssh-keygen -t ed25519 -C "github-deploy-forgeboard" -f ~/fb-deploy-key -N ""

# 用你已有的 rn1 登录，把「新公钥」追加到 VPS（密码登录已关也能用）
cat ~/fb-deploy-key.pub | ssh rn1 "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"

# 用新钥匙 + 正确端口测登录
ssh -i ~/fb-deploy-key -p 2222 root@203.0.113.10 "echo deploy-key-ok"
```

- 成功后，`VPS_SSH_KEY` 填 `~/fb-deploy-key` 私钥全文

> 注意：默认 22 端口会失败；你的端口是 **2222**，Secrets 里必须设 `VPS_PORT`。

#### C. 在 GitHub 填 Secrets（你这种环境要 4 个）

打开浏览器：

1. 打开仓库 `https://github.com/liangnuanhui/dailyfit`
2. **Settings** → **Secrets and variables** → **Actions** → **New repository secret**
3. 添加下面四个：

| Name | 填什么（按你当前 VPS） |
|------|------------------------|
| `VPS_HOST` | `203.0.113.10` |
| `VPS_USER` | `root` |
| `VPS_PORT` | `2222` |
| `VPS_SSH_KEY` | 私钥全文：做法1用 `cat ~/.ssh/vps_new_hostb`；做法2用 `cat ~/fb-deploy-key`（从 `-----BEGIN` 到 `END-----`） |

#### D. 工作流文件

仓库里已有：`.github/workflows/deploy.yml`  
推到 `main` 后就会启用。

### 日常怎么用？

在自己电脑：

```bash
cd ~/dailyfit
# 改完代码后
git add .
git commit -m "说明改了什么"
git push origin main
```

然后打开 GitHub → **Actions**，看 **Deploy to VPS** 是否绿勾。  
绿了 = 网站已更新。也可在 Actions 里点 **Run workflow** 手动部署一次。

### 自动部署适合你吗？

| 情况 | 建议 |
|------|------|
| 经常改界面/功能 | **值得做**，省得每次 SSH |
| 很少改代码，只打卡 | 不必急着上 CD，手动 `docker compose` 也行 |
| 还没第一次部署成功 | **先手动 Docker 跑通**，再开自动部署 |

推荐顺序：**先手动部署成功 → 再开 GitHub Actions**。

---

## 出过什么问题？（必读复盘）

首次开通 CD 时曾连续踩两个 SSH 坑（私钥写入损坏、`IdentitiesOnly` 屏蔽 agent）。  
完整现象、日志、修复与检查清单见：

**[cd-ssh-postmortem.md](./cd-ssh-postmortem.md)**

---

*搞不定某一步时：把你执行的命令 + 屏幕上的报错原文发给我，我按报错一步步带你过。*
