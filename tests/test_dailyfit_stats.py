import json
from datetime import datetime

from scripts.dailyfit_stats import ZONE, summarize


def test_traffic_aggregates_only_daily_totals():
    start = datetime(2026, 12, 17, tzinfo=ZONE)
    event = dict(ts=start.timestamp(), method="GET", path="/week.html", status=200,
                 source_ip="192.0.2.10", user_agent="Browser", channel="Google")
    records = [
        dict(event, ts=event["ts"] + 1, path="/", channel="本站"),
        event, dict(event, path="/api/demo/state"), dict(event, path="/api/demo/state"),
        dict(event, user_agent="Googlebot"), dict(event, user_agent="DailyFit-SEO-Check"),
        dict(event, path="/api/auth/status"), dict(event, status=404), dict(event, method="HEAD"),
        dict(event, ts=event["ts"] - 1), dict(event, source_ip="192.0.2.11", channel="ChatGPT"),
    ]
    row = summarize(records, {start.date()})[start.date()]
    assert row["sources"] == {"Google": 1, "ChatGPT": 1}
    assert row["pages"] == {"首页": 1, "周计划": 2}
    assert row["demo"] == row["bots"] == 1
    assert "192.0.2" not in json.dumps(row) and "Browser" not in json.dumps(row)
