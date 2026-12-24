#!/usr/bin/python3
"""DailyFit daily traffic report, run on the VPS with Python 3.11+."""

import argparse
import fcntl
import gzip
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


ZONE = timezone(timedelta(hours=8))
LOGS = Path("/var/log/caddy")
ARCHIVE = Path("/var/lib/dailyfit-stats")
DATABASE = Path("/opt/forgeboard/data/forgeboard.db")
PAGES = {
    "/": "首页", "/index.html": "首页", "/zh": "首页", "/zh/": "首页",
    "/en": "英文首页", "/en/": "英文首页",
    "/demo": "演示", "/zh/demo": "演示", "/en/demo": "英文演示",
    "/about.html": "介绍", "/en/about.html": "英文介绍",
    "/privacy.html": "隐私条款", "/en/privacy.html": "隐私条款", "/zh/privacy.html": "隐私条款",
    "/week.html": "周计划", "/review.html": "回顾",
    "/bilibili.html": "B站指南", "/youtube.html": "YouTube指南",
}
DEMO = "/api/demo/state"
UTM_CHANNELS = frozenset(("Reddit", "小红书", "微信", "知乎", "X", "B站", "YouTube", "GitHub",
                          "Google", "Bing", "百度", "ChatGPT", "Perplexity", "Gemini",
                          "Claude", "Copilot"))
BOT = re.compile(r"bot|spider|crawl|preview|facebookexternalhit|headless|inspectiontool|"
                 r"fetcher|slurp|curl/|wget/|python-|httpclient|scanner|monitor|googleother|"
                 r"google-read-aloud|googleweblight|chatgpt-user|perplexity-user|claude-user", re.I)


def entries():
    for path in LOGS.glob("dailyfit-seo*.json*"):
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as stream:
            for line in stream:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def summarize(records, days):
    visitors = defaultdict(dict)
    tagged = defaultdict(lambda: defaultdict(set))
    demos = defaultdict(set)
    pages = defaultdict(Counter)
    bots = Counter()
    crawlers = defaultdict(Counter)
    for item in records:
        path = item.get("path")
        if path not in PAGES and path != DEMO:
            continue
        if item.get("method") != "GET" or item.get("status") not in (200, 304):
            continue
        stamp = item["ts"]
        day = datetime.fromtimestamp(stamp, ZONE).date()
        if day not in days:
            continue
        agent = item.get("user_agent") or ""
        if agent.startswith("DailyFit-SEO-Check"):
            continue
        if not agent or BOT.search(agent):
            bots[day] += 1
            name = next((name for name in ("Googlebot", "Bingbot", "GPTBot", "OAI-SearchBot", "ClaudeBot")
                         if name.lower() in agent.lower()), "其他")
            crawlers[day][name] += 1
            continue
        visitor = (item["source_ip"], agent)
        if path == DEMO:
            demos[day].add(visitor)
            continue
        pages[day][PAGES[path]] += 1
        channel = item.get("utm")
        if channel in UTM_CHANNELS:
            tagged[day][channel].add(visitor)
        else:
            channel = item.get("channel") or "历史未知"
        first = visitors[day].get(visitor)
        if not first or stamp < first[0]:
            visitors[day][visitor] = (stamp, channel)
    return {
        day: dict(pages=pages[day], sources=Counter(source for _, source in visitors[day].values()),
                  utm={channel: len(group) for channel, group in tagged[day].items()},
                  demo=len(demos[day]), bots=bots[day], crawlers=crawlers[day])
        for day in days
    }


def accounts():
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as conn:
        return dict(conn.execute(
            "SELECT substr(created_at,1,10), count(*) FROM users "
            "WHERE id NOT IN (SELECT value FROM meta WHERE key='owner_user_id') GROUP BY 1"
        ))


def report(days, data, registrations):
    totals = Counter()
    sources = Counter()
    tagged = Counter()
    print("DailyFit · UTC+8  日期     浏览量  估算访客  演示访客  新账号  爬虫请求")
    for day in days:
        key = day.isoformat()
        row = data.get(day)
        if row is None:
            print(f"{key}  无访问统计")
            continue
        totals.update(row["pages"])
        sources.update(row["sources"])
        tagged.update(row.get("utm", {}))
        print(f"{key}             {sum(row['pages'].values()):6} {sum(row['sources'].values()):9}"
              f" {row['demo']:9} {registrations.get(key, 0):7} {row['bots']:9}")
    for label, counts in (("页面浏览量", totals), ("每日首次来源（访客人日）", sources),
                          ("UTM 推广（渠道内每日去重）", tagged)):
        print(label, "  ".join(f"{name} {count}" for name, count in counts.most_common()) or "暂无")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("days", nargs="?", type=int, default=7)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archive", action="store_true")
    mode.add_argument("--snapshot", action="store_true")
    mode.add_argument("--refresh", action="store_true")
    options = parser.parse_args()
    if not 1 <= options.days <= 366:
        parser.error("days must be 1–366")
    today = datetime.now(ZONE).date()
    days = [today - timedelta(days=offset) for offset in reversed(range(options.days))]
    if options.archive or options.snapshot or options.refresh:
        os.umask(0o077)
        ARCHIVE.mkdir(exist_ok=True)
        with (ARCHIVE / ".stats.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            today = datetime.now(ZONE).date()
            day = today - timedelta(days=1) if options.archive else today
            target = ARCHIVE / (f"{day}.json" if options.archive else "current.json")
            if options.archive and target.exists():
                return
            result = summarize(entries(), {day})[day]
            result["date"] = day.isoformat()
            result["updated"] = datetime.now(ZONE).isoformat(timespec="seconds")
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            temporary.replace(target)
        if options.refresh:
            print("1", end="", flush=True)
        return
    data = {}
    for day in days:
        target = ARCHIVE / f"{day}.json"
        if target.exists():
            data[day] = json.loads(target.read_text(encoding="utf-8"))
    data.update(summarize(entries(), {today}))
    report(days, data, accounts())


if __name__ == "__main__":
    main()
