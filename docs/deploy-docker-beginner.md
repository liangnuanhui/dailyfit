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
  app scripts data Dockerfile docker-compose.yml .env.example workout.md \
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

**训练数据**在 `data/store.json`，一般**不要删**这个文件/目录。

备份（很重要，定期做）：

```bash
cp /opt/forgeboard/data/store.json /opt/forgeboard/data/store.json.bak-$(date +%F)
```

或拷回自己电脑：

```bash
# 在自己电脑上
scp root@203.0.113.10:/opt/forgeboard/data/store.json ~/Desktop/store-backup.json
```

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

### 会自动更新什么？不会更新什么？

| 会自动更新 | 不会动（安全） |
|------------|----------------|
| 网站代码、界面、功能 | 你的密码 `.env` |
| Docker 镜像重建 | **训练数据** `data/store.json`（脚本会备份并写回） |

> 所以：**放心 push 代码**；打卡记录在 VPS 上，部署脚本专门保护它。

### 一次性准备（只需做一次）

#### A. VPS 上改成用 Git 拉代码（不要只用 scp）

SSH 登录 VPS 后：

```bash
# 若 /opt/forgeboard 里还没有 git 仓库，重新 clone 一次更干净：
sudo mkdir -p /opt
# 先备份已有数据和密码
sudo cp -a /opt/forgeboard/data /tmp/fb-data-bak 2>/dev/null || true
sudo cp -a /opt/forgeboard/.env /tmp/fb-env-bak 2>/dev/null || true

sudo rm -rf /opt/forgeboard
sudo git clone https://github.com/liangnuanhui/dailyfit.git /opt/forgeboard
# 若仓库是私有的，用 SSH 地址：
# sudo git clone git@github.com:liangnuanhui/dailyfit.git /opt/forgeboard

# 恢复数据和密码
sudo mkdir -p /opt/forgeboard/data
sudo cp -a /tmp/fb-data-bak/. /opt/forgeboard/data/ 2>/dev/null || true
sudo cp /tmp/fb-env-bak /opt/forgeboard/.env 2>/dev/null || true

# 给部署用的用户写权限（若用 root 部署可跳过 chown）
sudo chown -R root:root /opt/forgeboard
cd /opt/forgeboard
# 若还没有 .env，按前面「第 3 步」创建
docker compose up -d --build
```

私有仓库时，VPS 需要能 `git pull`（配置 GitHub Deploy Key 或 token）。公共仓库可直接 https clone。

#### B. 做一把「只给部署用」的 SSH 密钥

在**自己电脑**上生成（不要用你日常登录的那把也行，单独一把更清晰）：

```bash
ssh-keygen -t ed25519 -C "github-deploy-forgeboard" -f ~/fb-deploy-key -N ""
```

会得到两个文件：

- `~/fb-deploy-key` ← **私钥**（交给 GitHub Secrets，不要发给别人）
- `~/fb-deploy-key.pub` ← **公钥**（放到 VPS）

把公钥放进 VPS：

```bash
# 在自己电脑执行（用户名按你的改）
ssh-copy-id -i ~/fb-deploy-key.pub root@203.0.113.10
```

测一下（应能免密登录）：

```bash
ssh -i ~/fb-deploy-key root@203.0.113.10 "echo ok"
```

#### C. 在 GitHub 填 Secrets

打开浏览器：

1. 打开仓库 `https://github.com/liangnuanhui/dailyfit`
2. **Settings** → **Secrets and variables** → **Actions** → **New repository secret**
3. 添加下面三个：

| Name | 填什么 |
|------|--------|
| `VPS_HOST` | `203.0.113.10`（或你的域名，若 SSH 用域名） |
| `VPS_USER` | `root`（或你的 SSH 用户名） |
| `VPS_SSH_KEY` | 私钥**全文**：`cat ~/fb-deploy-key` 复制粘贴，从 `-----BEGIN` 到 `END-----` |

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

*搞不定某一步时：把你执行的命令 + 屏幕上的报错原文发给我，我按报错一步步带你过。*
