import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from app import db as db_module
from app.migrations import STORE_VERSION
from scripts.diff_render import render_lines

ROOT = Path(__file__).resolve().parent.parent


def _store():
    # `STORE_VERSION`，不是写死的数字：这份 fixture 被 `test_models_sqlite` /
    # `test_db_guard` 当成「存进去再读出来必须一模一样」的样本用，而 `load_store`
    # 会顺手跑一遍待办的迁移。写死一个旧版本号，每次升版这几条都会红在
    # 「version 不相等」上，掩盖真正要验的那件事。内容本身保持当前版的形状。
    return {
        "version": STORE_VERSION,
        "settings": {"startDate": "2026-07-20", "trackOrder": ["A", "B"]},
        "library": {
            "videos": {
                "yt:a1": {
                    "id": "yt:a1", "provider": "yt", "nativeId": "a1",
                    "title": "全身训练 Day 1", "url": "https://www.youtube.com/watch?v=a1",
                    "durationSec": 600, "keywords": ["全身"], "dayLabel": 1,
                    "playlistId": None, "sourceName": "教练甲",
                },
                "bili:BV1x": {
                    "id": "bili:BV1x", "provider": "bili", "nativeId": "BV1x",
                    "title": "睡前拉伸", "url": "https://www.bilibili.com/video/BV1x",
                    "durationSec": 300, "keywords": ["拉伸"], "dayLabel": None,
                    "playlistId": None, "sourceName": "帕梅拉PamelaReif",
                },
            },
            "playlists": {},
        },
        "tracks": {
            "A": {"id": "A", "name": "甲", "playlistId": None, "archived": False,
                  "rounds": [{"n": 1, "queue": ["yt:a1"], "cursor": 0,
                              "done": False, "finishedAt": None}]},
            "B": {"id": "B", "name": "乙", "playlistId": None, "archived": False,
                  "rounds": [{"n": 1, "queue": ["bili:BV1x"], "cursor": 0,
                              "done": False, "finishedAt": None}]},
        },
        "days": {
            "2026-07-21": {"date": "2026-07-21", "status": "rest", "restReason": "膝盖不舒服",
                           "shiftSchedule": True, "mainOverrideVideoId": None, "consumeTrack": None,
                           "extras": [], "completed": False, "completedAt": None, "note": ""},
        },
    }


def test_render_is_deterministic():
    s = _store()
    assert render_lines(s) == render_lines(copy.deepcopy(s))
    assert len(render_lines(s)) > 5


def test_render_covers_schedule_progress_and_reviews():
    lines = render_lines(_store())
    assert any(line.startswith("2026-") for line in lines)
    assert any(line.startswith("progress|A|") for line in lines)
    assert any(line.startswith("week|") for line in lines)
    assert any(line.startswith("month|") for line in lines)


def test_render_sees_a_changed_title():
    a, b = _store(), _store()
    b["library"]["videos"]["yt:a1"]["title"] = "换了个标题"
    assert render_lines(a) != render_lines(b)


def test_cli_db_mode_refuses_empty_db_and_never_touches_real_store():
    real_store = ROOT / "data" / "store.json"
    before = real_store.read_bytes() if real_store.exists() else None
    before_mtime = real_store.stat().st_mtime_ns if real_store.exists() else None

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        store_json = tmpdir / "store.json"
        store_json.write_text(json.dumps(_store()), encoding="utf-8")

        empty_db = tmpdir / "empty.db"
        conn = db_module.connect(empty_db)   # schema created, no rows dumped
        conn.close()

        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "diff_render.py"),
             str(store_json), "--db", str(empty_db)],
            cwd=str(ROOT), capture_output=True, text=True,
        )
        assert result.returncode != 0
        assert "空库" in result.stderr or "空库" in result.stdout

    after = real_store.read_bytes() if real_store.exists() else None
    after_mtime = real_store.stat().st_mtime_ns if real_store.exists() else None
    assert before == after
    assert before_mtime == after_mtime


def test_render_sees_a_rest_day_and_a_custom_day():
    """store v6 之前这里验的是 `history` 行（开练日之前补录的日子）。v6 把它们并成了
    普通的自定义主课日子，`history` 不再是当前版本的形状，所以换成验一个自定义主课。"""
    s = _store()
    s["days"]["2026-07-22"] = {"date": "2026-07-22", "mainOverrideVideoId": "yt:a1",
                               "consumeTrack": False, "completed": True, "note": "补录"}
    lines = render_lines(s)
    assert "膝盖不舒服" in "\n".join(lines)
    custom = next(line for line in lines if line.startswith("2026-07-22|"))
    assert "|custom|" in custom and "补录" in custom


def test_render_fingerprints_the_playlist_progress_card():
    """P5-A3 把进度卡从「每条轨道第 N 遍」换成「每个片单第 N 遍」。指纹跟着换，
    而且**不许变短**：少了这一行，一次悄悄改了「练过」判据的改动能全身而退。"""
    s = _store()
    s["library"]["playlists"]["yt:PL"] = {"id": "yt:PL", "title": "甲片单", "url": "",
                                          "videoIds": ["yt:a1", "bili:BV1x"]}
    s["tracks"]["A"]["playlistId"] = "yt:PL"
    card = [line for line in render_lines(s) if line.startswith("playlist|yt:PL|")]
    assert len(card) == 1 and "|1|0|2|" in card[0], card

    s["days"]["2026-07-22"] = {"date": "2026-07-22", "status": "rest", "shiftSchedule": True,
                               "extras": [{"videoId": "bili:BV1x"}]}
    after = [line for line in render_lines(s) if line.startswith("playlist|yt:PL|")]
    assert after != card and "|1|1|2|" in after[0], after


def test_render_fingerprints_what_the_plan_page_reads_off_a_track():
    row = next(line for line in render_lines(_store()) if line.startswith("progress|A|"))
    # progress / id / name / queueLen / archived / consumedCount / deletable /
    # skippableCount / editableRound / editableFrom / next.date：计划页和片库页读的全在这一行。
    assert len(row.split("|")) == 11, row
