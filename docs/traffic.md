# DailyFit 流量统计

在有 VPS 访问权限的终端运行 `ssh rn1 dailyfit-stats 7`，参数是含今天的天数（1–366）。时间按 UTC+8。2026-12-17 15:23 起有部分浏览数据，20:12 起有来源与演示数据。无统计的日期不会补零。

页面浏览指六个公开页面成功的 GET（200 或 304），含刷新。按常见 User-Agent 排除部分自动访问。访客按当天 IP 和 User-Agent 组合在内存中去重，共用设备、网络变化及未识别爬虫会影响结果。来源取每日首次访问的有效 UTM 标记或来源域名分类，无来源可能是隐私设置或应用内跳转。演示访客是成功请求演示数据的去重访客。新账号从当前数据库按创建日汇总，排除站主。各项独立统计，无法把注册追溯到某个访客或来源。搜索词在 GSC 和 Bing 查看。

命令行报表仅供 VPS 管理员读取。原始 Caddy 专项日志含 IP 和 User-Agent，按文件大小轮转，归档只保留每日计数。每日 00:05 归档前一天。若任务中断，在次日结束前可手动执行 `dailyfit-stats --archive`。网站部署不会更新这些主机配置。

## 站主看板

站主登录后从电脑侧栏或手机「账号」进入站点统计，或打开 `/#analytics`。后端按有效登录会话验证站主身份，读取只读挂载的 /var/lib/dailyfit-stats 和账号创建日期。仅挂载统计汇总，勿挂载 Caddy 原始日志。更新 VPS 上的脚本时保留原每日归档任务，并新增以下定时任务刷新当天数据。首次部署后手动执行一次 `/usr/local/bin/dailyfit-stats --snapshot`。

    4,19,34,49 * * * * root /usr/local/bin/dailyfit-stats --snapshot

当日快照在 current.json，日期不符会被忽略。过去的归档缺少爬虫分类时显示为未分类。CSV 仅含每日四个汇总指标。

打开看板或整页刷新只读取已有快照，不会重算来源与访问量。站主点击「刷新」会触发当天统计重算，并在完成后保留当前日期范围和指标。新增账号数每次读取时直接查询数据库。定时任务仍按原频率运行，完整重算受原始日志保留时间约束。

## 推广渠道

在站主看板「UTM 推广渠道」展开「生成推广链接」，选择渠道和落地页，复制推广链接。示例地址为 `https://dailyfit.cc/week.html?utm_source=xiaohongshu`。使用小写参数名，值忽略大小写。仅按 scripts/dailyfit-utm.caddy 中列出的来源分类，未知值回退至原始来源。utm_medium、utm_campaign、utm_content、utm_term 不进入统计。仅在公开落地页移除上述营销参数后向应用转发，浏览器地址不变。

每天首次访问按有效 utm_source 优先、来源域名其次归类。UTM 排行独立计算，同一访客同一天重复打开同渠道算一次，不同渠道分别计入。来源标签由链接提供，反映标记链接访问，不能作为平台身份凭据。上线前的历史记录不补推渠道。

更新主机时将 scripts/dailyfit-utm.caddy 安装为 /etc/caddy/dailyfit-utm.caddy，替换旧的来源 map 和 log_append <channel 两项，保留其他日志指令。验证 Caddyfile 后热加载。同步安装统计脚本并运行 --snapshot。

## VPS 重建

安装 scripts/dailyfit_stats.py 到 /usr/local/bin/dailyfit-stats（root，0700），创建 /var/lib/dailyfit-stats（root，0700），并安装 scripts/dailyfit-traffic.cron 到 /etc/cron.d/dailyfit-traffic（root，0644）。服务器时区为 UTC+8。

将 scripts/dailyfit-refresh.socket 与 scripts/dailyfit-refresh@.service 安装到 /etc/systemd/system（root，0644），执行 `systemctl daemon-reload && systemctl enable --now dailyfit-refresh.socket`。套接字文件位于已只读挂载给容器的 /var/lib/dailyfit-stats，仅宿主机 root 可访问。站主刷新时容器发送一次本地请求，由主机执行 `/usr/local/bin/dailyfit-stats --refresh`，与定时快照共用锁，避免并发覆盖。

在 dailyfit.cc 站点的 reverse_proxy 前使用以下配置，确保 /var/log/caddy 可由 caddy 写入。先校验再热加载。

```caddyfile
    import /etc/caddy/dailyfit-utm.caddy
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
