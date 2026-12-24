import json
import socket
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import auth, db, models


ARCHIVE = Path("/var/lib/dailyfit-stats")
ZONE = timezone(timedelta(hours=8))


def is_owner(uid):
    if not uid or not auth.auth_required():
        return False
    with closing(db.connect(models.DB_PATH)) as conn:
        return uid == db.owner_id(conn)


def refresh():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(12)
        client.connect(str(ARCHIVE / "refresh.sock"))
        if client.recv(1) != b"1":
            raise OSError("Snapshot refresh failed")


def snapshot():
    today = datetime.now(ZONE).date()
    first = today - timedelta(days=365)
    methods = Counter()
    daily = {}
    utm_funnel = []
    with closing(db.connect(models.DB_PATH)) as conn:
        owner = db.owner_id(conn)
        for day, method, count in conn.execute(
            "SELECT substr(created_at,1,10), coalesce(signup_method,'unknown'), count(*) "
            "FROM users WHERE id != ? GROUP BY 1,2", (owner,)
        ):
            methods[method] += count
            if day and first.isoformat() <= day <= today.isoformat():
                daily.setdefault(day, {})[method] = count
        utm_users = conn.execute(
            "SELECT id, utm_source FROM users WHERE id != ? AND utm_source IS NOT NULL AND utm_source != ''",
            (owner,),
        ).fetchall()
        if utm_users:
            imported_ids = {
                row[0] for row in conn.execute(
                    "SELECT DISTINCT user_id FROM playlists UNION SELECT DISTINCT user_id FROM videos"
                )
            }
            utm_id_set = {uid for uid, _ in utm_users}
            checked_in_ids = set()
            for uid, payload in conn.execute("SELECT user_id, payload FROM days"):
                if uid not in utm_id_set or uid in checked_in_ids:
                    continue
                try:
                    day_obj = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if isinstance(day_obj, dict) and (day_obj.get("completed") or day_obj.get("extras")):
                    checked_in_ids.add(uid)
            buckets = {}
            for uid, source in utm_users:
                entry = buckets.setdefault(source, {"source": source, "signups": 0, "imported": 0, "checkedIn": 0})
                entry["signups"] += 1
                if uid in imported_ids:
                    entry["imported"] += 1
                if uid in checked_in_ids:
                    entry["checkedIn"] += 1
            utm_funnel = sorted(buckets.values(), key=lambda x: (-x["signups"], x["source"]))
    rows = []
    files = list(ARCHIVE.glob("????-??-??.json")) + [ARCHIVE / "current.json"]
    for path in sorted(files):
        current = path.stem == "current"
        if not current and not first.isoformat() <= path.stem < today.isoformat():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        day = data.get("date") if current else path.stem
        if current and day != today.isoformat():
            continue
        rows.append({
            "date": day, "pages": data["pages"], "sources": data["sources"],
            "utm": data.get("utm", {}),
            "demo": data["demo"], "accounts": sum(daily.get(day, {}).values()),
            "crawlers": data.get("crawlers", {"未分类": data["bots"]}),
            "updated": data.get("updated"),
        })
    return {"today": today.isoformat(), "rows": rows,
            "registrations": {"total": sum(methods.values()), "methods": methods, "daily": daily},
            "utmFunnel": utm_funnel}
