# ForgeBoard P1 Implementation Plan

> **历史存档（2026-07-24）。已全部实现，请勿照此施工。**
> 下面的数据模型是 **store v1**：`version: 1`，视频 id 是裸的（`EfYbelxNKfQ`）。
> 当前是 **v3**——id 带来源前缀（`yt:` / `bili:`），课程不再钉在日期上。
> 当前状态与后续计划见 **`docs/plans/2026-09-03-handoff.md`**。
> 保留这份是为了看懂两次迁移各自在拆什么。

**Goal:** Ship a local interactive training board (记录 + 计划 + 回顾) that supports rest / change-video / extra workouts, YouTube parse, dual-metric weekly review (count + duration), and Markdown export—replacing ad-hoc `workout.md` rewrites as the editing UI.

**Architecture:** Local-first JSON store as source of truth. Python stdlib HTTP server (no framework) wraps CRUD + `yt-dlp` parse + schedule reflow. Single-page static frontend (evolved from `mockup/dashboard.html`) talks JSON APIs. Calendar is **derived** from Tracks + Rules + day Overrides (rest / replace main / extras).

**Tech Stack:** Python 3 + stdlib `http.server`, `yt-dlp` CLI (already installed), vanilla HTML/CSS/JS. Data: `data/store.json`. Export: `workout.md`.

**Originally not in P1 (added in follow-up):** multi-month calendar + drag-swap, full duration enrich, optional password + GitHub sync. Still not building: multi-user SaaS, mobile native, AI planning.

---

## Data model (`data/store.json`)

```json
{
  "version": 1,
  "settings": {
    "startDate": "2026-07-24",
    "timezoneNote": "local calendar dates YYYY-MM-DD",
    "trackOrder": ["B", "A"]
  },
  "library": {
    "videos": {
      "EfYbelxNKfQ": {
        "id": "EfYbelxNKfQ",
        "title": "...",
        "url": "https://www.youtube.com/watch?v=EfYbelxNKfQ",
        "durationSec": 2100,
        "keywords": ["hiit", "有氧"],
        "dayLabel": 8,
        "playlistId": "PL9jpSjr09H4fVnDw6BwVqNn_jKlT5aX9D",
        "sourceName": "Level Up 2.0"
      }
    },
    "playlists": {
      "PL9jpSjr09H4fVnDw6BwVqNn_jKlT5aX9D": {
        "id": "PL9jpSjr09H4fVnDw6BwVqNn_jKlT5aX9D",
        "title": "Level Up 2.0",
        "url": "https://www.youtube.com/playlist?list=...",
        "videoIds": ["..."]
      }
    }
  },
  "tracks": {
    "A": {
      "id": "A",
      "name": "FORGE",
      "queue": ["vidId", "..."],
      "cursor": 0
    },
    "B": {
      "id": "B",
      "name": "Level Up → HIIT Hard",
      "queue": ["..."],
      "cursor": 0
    }
  },
  "days": {
    "2026-07-25": {
      "date": "2026-07-25",
      "status": "rest",
      "restReason": "外出休息",
      "shiftSchedule": true,
      "mainOverrideVideoId": null,
      "extras": [],
      "completed": false,
      "completedAt": null,
      "note": ""
    },
    "2026-07-24": {
      "date": "2026-07-24",
      "status": "planned",
      "shiftSchedule": true,
      "mainOverrideVideoId": null,
      "extras": [
        { "videoId": null, "title": "核心 10min", "url": "", "durationSec": 600 }
      ],
      "completed": false,
      "completedAt": null,
      "note": ""
    }
  }
}
```

### Schedule derivation rules

1. Walk calendar from `settings.startDate` forward.
2. If `days[date].status == "rest"` and `shiftSchedule != false`: emit rest row; **do not** advance any track cursor for that day.
3. Else assign next main from tracks in `trackOrder` alternating by **workout day index** (not calendar day index): day0→B, day1→A, …
4. If `mainOverrideVideoId` set, show that video as main (still counts as that track slot when completed—P1: completing advances the track that was scheduled for the slot).
5. `extras[]` never advance track cursors.
6. Completing a planned day advances the track cursor for the track that supplied the main (or was scheduled).

**P1 simplification for cursor:** Store only base cursors at “last completed”; generate future preview by simulating from startDate using completed/rest history. Prefer **simulation from start** so reflow is consistent:

- Inputs: startDate, track queues, rest dates, completed dates (with optional override video).
- Output: list of day projections for UI + export.

---

## API (all under `/api`)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/state` | Full store + computed `schedule` (next N days or full horizon) |
| GET | `/api/schedule?from=&to=` | Computed calendar slice |
| PATCH | `/api/days/{date}` | Set rest / note / extras / override / completed |
| POST | `/api/parse` | Body `{ "url": "..." }` → playlist or video metadata via yt-dlp |
| POST | `/api/library/import` | Body: selected videos + action `append_track` \| `library_only` |
| POST | `/api/export/md` | Write `workout.md`, return path + content |
| GET | `/api/review/weeks?n=12` | Weekly counts + durationSec totals from completed days |

Static: `/` → `app/static/index.html` and assets.

---

## UI views (from mockup)

1. **今日** — today’s main, actions, tracks progress, next 3 days  
2. **计划** — month calendar, click day → drawer (rest / 改视频 / 加练 / 完成)  
3. **记录** — timeline of past days  
4. **回顾** — dual bars: sessions count + total duration  
5. **片库** — paste URL, parse preview, import to track B/A or library  

---

### Task 1: Project skeleton + store schema

**Files:**
- Create: `data/store.json` (seed empty structure)
- Create: `app/__init__.py` (empty)
- Create: `app/models.py` — load/save/validate store
- Create: `requirements.txt` — empty or comment “stdlib + yt-dlp CLI”
- Create: `README.md` — how to run

**Step 1:** Implement `load_store` / `save_store` with atomic write.

**Step 2:** Unit test round-trip JSON.

**Step 3:** Commit optional.

---

### Task 2: Schedule engine

**Files:**
- Create: `app/schedule.py`
- Create: `tests/test_schedule.py`

**Behaviors to test:**
1. Alternate B,A from startDate with no rests.
2. Rest days do not consume queue; next workout continues sequence.
3. Override video shows on that date.
4. Extras appear without consuming queue.
5. Horizon ends when both track queues exhausted (from cursor simulation).

**Step 1:** Write tests.  
**Step 2:** Implement `build_schedule(store) -> list[DayView]`.  
**Step 3:** Pass tests.

---

### Task 3: YouTube parse + keyword/duration helpers

**Files:**
- Create: `app/youtube.py`
- Create: `tests/test_keywords.py`

**Behaviors:**
- Detect playlist vs video URL.
- Call `yt-dlp --dump-single-json` or flat playlist + duration fetch.
- Extract Day number from title; keywords from title (reuse logic from prior session; strip series noise like `HIIT IT HARD`).
- Return normalized `{ type, playlistId?, videos: [{id,title,url,durationSec,dayLabel,keywords}] }`.

**Step 1:** Keyword unit tests offline.  
**Step 2:** Parse implementation; graceful error if yt-dlp fails.

---

### Task 4: HTTP server + API

**Files:**
- Create: `app/server.py`
- Create: `app/export_md.py`

**Step 1:** Route table for static + API.  
**Step 2:** Wire PATCH day, parse, import, export, review.  
**Step 3:** Manual smoke: `python3 -m app.server` and curl.

---

### Task 5: Seed data from current plan

**Files:**
- Create: `scripts/seed_from_playlists.py` OR embed seed in `data/store.json` generated once.

Seed:
- Playlists FORGE, Level Up 2.0, HIIT Hard Comeback (fetch via yt-dlp).
- Track A queue FORGE Day 3–24; Track B = Level Up 8–14 + HIIT Hard 1–28.
- Rests: 2026-07-23 note optional; 2026-07-25, 2026-07-26 rest.
- startDate: 2026-07-24.

---

### Task 6: Frontend wire-up

**Files:**
- Create: `app/static/index.html` (from mockup)
- Create: `app/static/app.js`
- Create: `app/static/styles.css` (extract from mockup)

**Step 1:** Load `/api/state` on boot.  
**Step 2:** Tabs render real data.  
**Step 3:** Day drawer PATCH.  
**Step 4:** Library parse + import.  
**Step 5:** Review chart from `/api/review/weeks`.  
**Step 6:** Export button → download/show md.

---

### Task 7: Verification

**Commands:**
```bash
cd ~/dailyfit
python3 -m pytest tests/ -v
python3 -m app.server
# open http://127.0.0.1:8765
```

**Manual checklist:**
- [ ] Today shows Level Up Day 8 on 2026-07-24 (or “today” if we map system date—**P1: use real local today for “今日”, plan calendar still shows full schedule**)
- [ ] 7/25–26 rest, 7/27 FORGE Day 3
- [ ] Mark rest / add extra / complete persists after refresh
- [ ] Parse playlist lists days
- [ ] Review shows count + duration (zeros until completions)
- [ ] Export updates `workout.md`

**Date handling note:** Server uses **local date** `date.today()`. Schedule history includes past planned days; “今日” view binds to today if in range else next open day.

---

## Verification / success criteria

1. `pytest` green.  
2. Server starts without third-party Python packages.  
3. User can: rest, 改视频 (paste url → parse → set override), 加练, 完成, import playlist to track, export md.  
4. Weekly review API returns `{ weeks: [{ weekStart, sessions, durationSec }] }`.

---

## Rollback

Delete `data/store.json` changes; `workout.md` remains export artifact; mockup untouched under `mockup/`.
