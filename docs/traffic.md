# DailyFit 流量统计

在有 VPS 访问权限的终端运行 `ssh rn1 dailyfit-stats 7`，参数是含今天的天数（1–366）。时间按 UTC+8。2026-12-17 15:23 起有部分浏览数据，20:12 起有来源与演示数据。无统计的日期不会补零。

页面浏览指六个公开页面成功的 GET（200 或 304），含刷新。按常见 User-Agent 排除部分自动访问。访客按当天 IP 和 User-Agent 组合在内存中去重，共用设备、网络变化及未识别爬虫会影响结果。来源取每日首次访问的来源域名分类，无来源可能是隐私设置或应用内跳转。演示访客是成功请求演示数据的去重访客。新账号从当前数据库按创建日汇总，排除站主。各项独立统计，无法把注册追溯到某个访客或来源。搜索词在 GSC 和 Bing 查看。

仅 VPS 管理员可以读取报表。原始 Caddy 专项日志含 IP 和 User-Agent，按文件大小轮转，归档只保留每日计数。每日 00:05 归档前一天。若任务中断，在次日结束前可手动执行 `dailyfit-stats --archive`。网站部署不会更新这些主机配置。

## 站主看板

站主登录后从电脑侧栏或手机「账号」进入站点统计，或打开 `/#analytics`。后端按有效登录会话验证站主身份，读取只读挂载的 /var/lib/dailyfit-stats 和账号创建日期。仅挂载统计汇总，勿挂载 Caddy 原始日志。更新 VPS 上的脚本时保留原每日归档任务，并新增以下定时任务刷新当天数据。首次部署后手动执行一次 `/usr/local/bin/dailyfit-stats --snapshot`。

    4,19,34,49 * * * * root /usr/local/bin/dailyfit-stats --snapshot

当日快照在 current.json，日期不符会被忽略。过去的归档缺少爬虫分类时显示为未分类。CSV 仅含每日四个汇总指标。

## VPS 重建

安装 scripts/dailyfit_stats.py 到 /usr/local/bin/dailyfit-stats（root，0700），创建 /var/lib/dailyfit-stats（root，0700），并安装 scripts/dailyfit-traffic.cron 到 /etc/cron.d/dailyfit-traffic（root，0644）。服务器时区为 UTC+8。

在 dailyfit.cc 站点的 reverse_proxy 前使用以下配置，确保 /var/log/caddy 可由 caddy 写入。先校验再热加载。

```caddyfile
    map {http.request.header.Referer} {df_source} {
        "" 直接或未知
        ~(?i)^https?://([a-z0-9-]+\.)*(dailyfit\.cc)([:/?#]|$) 本站
        ~(?i)^https?://([a-z0-9-]+\.)*(chatgpt\.com|chat\.openai\.com)([:/?#]|$) ChatGPT
        ~(?i)^https?://([a-z0-9-]+\.)*(gemini\.google\.com)([:/?#]|$) Gemini
        ~(?i)^https?://([a-z0-9-]+\.)*(perplexity\.ai)([:/?#]|$) Perplexity
        ~(?i)^https?://([a-z0-9-]+\.)*(claude\.ai)([:/?#]|$) Claude
        ~(?i)^https?://([a-z0-9-]+\.)*(copilot\.microsoft\.com)([:/?#]|$) Copilot
        ~(?i)^https?://([a-z0-9-]+\.)*(google\.com|google\.com\.hk|google\.com\.sg|google\.co\.jp|google\.co\.uk|google\.com\.tw|google\.cn)([:/?#]|$) Google
        ~(?i)^https?://([a-z0-9-]+\.)*(bing\.com)([:/?#]|$) Bing
        ~(?i)^https?://([a-z0-9-]+\.)*(baidu\.com)([:/?#]|$) 百度
        ~(?i)^https?://([a-z0-9-]+\.)*(github\.com)([:/?#]|$) GitHub
        ~(?i)^https?://([a-z0-9-]+\.)*(weixin\.qq\.com|wechat\.com)([:/?#]|$) 微信
        ~(?i)^https?://([a-z0-9-]+\.)*(xiaohongshu\.com|xhslink\.com)([:/?#]|$) 小红书
        ~(?i)^https?://([a-z0-9-]+\.)*(zhihu\.com)([:/?#]|$) 知乎
        ~(?i)^https?://([a-z0-9-]+\.)*(youtube\.com)([:/?#]|$) YouTube
        ~(?i)^https?://([a-z0-9-]+\.)*(bilibili\.com)([:/?#]|$) B站
        default 其他外链
    }
    log_append <channel {df_source}
    @outsideSeo not path / /about.html /week.html /bilibili.html /youtube.html /review.html /sitemap.xml /robots.txt /llms.txt /index.html /api/demo/state
    log_skip @outsideSeo
    log_append <source_ip {http.request.remote.host}
    log_append <user_agent {http.request.header.User-Agent}
    log_append <path {http.request.uri.path}
    log_append <method {http.request.method}
    log {
        output file /var/log/caddy/dailyfit-seo.json {
            mode 0600
            roll_size 5MiB
            roll_keep 3
            roll_keep_for 168h
        }
        format filter {
            wrap json
            fields {
                request delete
                resp_headers delete
                user_id delete
            }
        }
    }
```
