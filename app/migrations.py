"""Store migrations.

Each migration bumps ``store["version"]``. ``load_store`` runs pending ones and
persists the result, so a migration must be idempotent and must never change
what the calendar shows.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

STORE_VERSION = 9

# 一个片单要被队列覆盖到这个比例，才算「这条轨道是从它来的」（v4，spec §5.4）。
PLAYLIST_COVERAGE = 0.9


def namespaced_video_id(value: Any) -> Any:
    """裸 id → 带来源前缀的 id。已经带前缀的原样返回。

    **判据是分隔符在不在，不是「这个 id 像不像 YouTube 的」**：11 位的 YouTube id
    和 `BV` 开头的 B 站 id 按形状分不开，而分P id（`BV1x?p=2`）在 YouTube 那边
    根本没有对应物。所以已经带前缀的一律不碰（幂等，也不会迁出 `yt:yt:…` 或者
    把一条 `bili:` 改写成 `yt:`）。

    v3（`migrate_namespace_video_ids`）和 v5（`migrate_history_video_ids`）共用
    这一份。**两处各写一份是这笔债的成因**：v3 当初就是漏了一个字段没跟上，
    而漏掉的那处一直在页面上可见（见 v5 的 docstring）。
    """
    from app.providers.base import DEFAULT_PROVIDER, SEP, make_id

    if not isinstance(value, str) or not value or SEP in value:
        return value
    return make_id(DEFAULT_PROVIDER, value)


def consuming_slots(schedule: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    """``(date, trackId, index)``：旧引擎的行上，每一格被吃掉的课。P6 起只有 v1 → v2 用它。"""
    from app.legacy_tracks import consuming_slots as legacy

    return legacy(schedule)


def migrate_date_pins_to_queue(store: dict[str, Any]) -> dict[str, int]:
    """
    v1 → v2: stop pinning swapped videos to dates; bake them into the queues.

    v1 recorded a 交换 (and 改主课 · 推进 Track) as ``days[D].mainOverrideVideoId``
    with ``consumeTrack: true`` — the video anchored to a *date* while the queue
    slot it displaced stayed wherever the simulation put it. 休息/顺延 shifts the
    *queue*, so resting a pinned day dropped its video and slid the counterpart
    slot forward, showing it twice.

    Writing the currently displayed video into the slot that day consumes makes
    the queue itself the single source of order, so the pins can go. Freestyle
    days (``consumeTrack: false``) keep their override — a custom main genuinely
    belongs to a date and consumes no slot.

    The calendar is identical before and after; only the representation changes.
    """
    # 按 v1 的规则模拟：P6 之后 `app.schedule` 已经不认轨道了。
    from app.legacy_tracks import build_forward_schedule

    days = store.get("days") or {}
    tracks = store.get("tracks", {})

    # Which slot each date consumed never depended on the pins: a pinned day still
    # ate its slot. So the current simulation gives the same mapping v1 used, and
    # the video v1 *showed* is simply the pin, falling back to the slot.
    slots = consuming_slots(build_forward_schedule(store))
    slots_written = 0
    for date_str, tid, idx in slots:
        rec = days.get(date_str) or {}
        if rec.get("consumeTrack") is not True:
            continue
        pinned = rec.get("mainOverrideVideoId")
        queue = tracks.get(tid, {}).get("queue") or []
        if not pinned or idx >= len(queue) or queue[idx] == pinned:
            continue
        queue[idx] = pinned
        slots_written += 1

    pins_dropped = 0
    for rec in days.values():
        if rec.get("consumeTrack") is True and rec.get("mainOverrideVideoId"):
            rec["mainOverrideVideoId"] = None
            rec["consumeTrack"] = None
            pins_dropped += 1

    return {"slotsWritten": slots_written, "pinsDropped": pins_dropped}


def migrate_namespace_video_ids(store: dict[str, Any]) -> dict[str, int]:
    """
    v2 → v3: prefix every video and playlist id with the provider that owns it.

    A bare id could only ever mean YouTube. Once the library also holds bilibili,
    the key has to say where the video came from — you cannot tell an 11-char
    YouTube id from a ``BV`` id by shape in any way worth betting the calendar on,
    and 分P ids (``BV1x?p=2``) have no YouTube analogue at all.

    Only the spelling of the ids changes. Queue order, day overrides and extras
    all keep pointing at the same videos, so the calendar is identical.

    **这一版漏了 `tracks[*].history`**，那一处由 v5 补（`migrate_history_video_ids`）。
    """
    from app.providers.base import DEFAULT_PROVIDER, SEP

    ns = namespaced_video_id

    stats = {"videos": 0, "playlists": 0, "queued": 0, "overrides": 0, "extras": 0}

    library = store.setdefault("library", {})
    videos = library.get("videos") or {}
    renamed: dict[str, dict[str, Any]] = {}
    for old_id, video in videos.items():
        new_id = ns(old_id)
        rec = {**video, "id": new_id}
        provider, native = (new_id.split(SEP, 1) + [""])[:2] if SEP in new_id else (DEFAULT_PROVIDER, new_id)
        rec["provider"] = provider
        rec["nativeId"] = native
        rec["playlistId"] = ns(rec.get("playlistId"))
        renamed[new_id] = rec
        if new_id != old_id:
            stats["videos"] += 1
    library["videos"] = renamed

    playlists = library.get("playlists") or {}
    library["playlists"] = {}
    for old_pid, pl in playlists.items():
        new_pid = ns(old_pid)
        library["playlists"][new_pid] = {
            **pl,
            "id": new_pid,
            "videoIds": [ns(v) for v in (pl.get("videoIds") or [])],
        }
        if new_pid != old_pid:
            stats["playlists"] += 1

    for track in (store.get("tracks") or {}).values():
        queue = track.get("queue") or []
        for i, vid in enumerate(queue):
            new = ns(vid)
            if new != vid:
                queue[i] = new
                stats["queued"] += 1

    for day in (store.get("days") or {}).values():
        override = day.get("mainOverrideVideoId")
        if override:
            new = ns(override)
            if new != override:
                day["mainOverrideVideoId"] = new
                stats["overrides"] += 1
        for extra in day.get("extras") or []:
            for key in ("id", "videoId"):
                val = extra.get(key)
                if val:
                    new = ns(val)
                    if new != val:
                        extra[key] = new
                        stats["extras"] += 1

    return stats


def split_queue_into_rounds(queue: list[Any]) -> list[list[Any]]:
    """从头扫队列，遇到一个本遍已出现过的 id 就在那里断开、开新一遍。

    落到真实库轨道 A 的 41 格上是 ``[0..21]`` + ``[22..40]`` = 22 + 19，两段内部
    各自无重复，第 2 遍相对第 1 遍新增的正好是那 5 条。不是挑出来的巧合，是这条
    规则在那份数据上的唯一解。没有重复 id 的轨道原样变成一遍。
    """
    rounds: list[list[Any]] = []
    current: list[Any] = []
    seen: set[Any] = set()
    for vid in queue:
        if vid in seen:
            rounds.append(current)
            current, seen = [], set()
        current.append(vid)
        seen.add(vid)
    rounds.append(current)
    return rounds


def infer_playlist_id(store: dict[str, Any], ids: set[Any]) -> Any | None:
    """这条轨道是从哪个片单来的：**按「片单被覆盖了多少」判**，不按众数判。

    众数（队列里哪个来源的视频最多）在真实数据上会给出站不住脚的结果：轨道 B 的
    队列里 HIIT 有 28 条、Level Up 只有 4 条，众数说「B 是 HIIT」——可那 4 条不是
    噪声，B 的名字就叫「Level Up → HIIT Hard」，是用户手工把两个片单接起来的。
    众数只是碰巧答对，理由是错的。

    覆盖率 >= 90% 且只有一个这样的片单才取它；否则 ``None``。留空不是失败分支，
    是正常状态——手搭的、混了几个片单的轨道本来就没有单一来源。
    """
    hits = []
    for pid, playlist in ((store.get("library") or {}).get("playlists") or {}).items():
        video_ids = set(playlist.get("videoIds") or [])
        if not video_ids:
            continue
        if len(video_ids & ids) / len(video_ids) >= PLAYLIST_COVERAGE:
            hits.append(pid)
    return hits[0] if len(hits) == 1 else None


def migrate_tracks_into_rounds(store: dict[str, Any]) -> dict[str, int]:
    """
    v3 → v4: 一条扁平队列 → 一叠「遍」，外加 ``playlistId`` / ``archived``。

    起因是用户报的一句话：「forge 这个 list 我已经练第 2 遍了，但是前端显示
    FORGE 完成 24 · 剩 22」。数字没错，**口径错了**——数据模型里没有「遍」这个
    概念，23 集练两遍只能被报成「一套 46 节的课」。第 2 遍在老模型里是**物理拼在
    同一条队列后面**的。

    **这个迁移只换写法，一格课都不挪。** ``rounds`` 各遍首尾相接就是原来那条队列，
    老 ``cursor`` 按各遍长度摊下去，于是 ``build_schedule()`` 迁移前后逐字节相等
    （交接文档 §4：「迁移必须幂等，且不能改变日历显示的内容」）。**这一点上本文件
    与 spec §4/§5.2 的字面写法不同**，理由写在 ``app/schedule.py`` 的
    ``open_round()`` 上：让封存的遍退出模拟、或者给它填「该遍长度」当游标，都会把
    用户 7 月 24 日以来的整本训练记录静默改写成另一批视频。

    ``done`` 因此只有一个意思：**封存，不许再往里编排**（spec §7）。最后一遍是
    敞开的那一遍。
    """
    from app.legacy_tracks import track_rounds

    stats = {"tracks": 0, "rounds": 0, "playlistIds": 0}
    for track in (store.get("tracks") or {}).values():
        track.setdefault("archived", False)
        if isinstance(track.get("rounds"), list) and track["rounds"]:
            track.setdefault("playlistId", None)
            continue
        queue = list(track_rounds(track)[0]["queue"])
        cursor = max(0, int(track.pop("cursor", 0) or 0))
        track.pop("queue", None)

        chunks = split_queue_into_rounds(queue)
        rounds = []
        for i, chunk in enumerate(chunks):
            take = min(cursor, len(chunk))
            cursor -= take
            rounds.append({
                "n": i + 1,
                "queue": chunk,
                "cursor": take,
                # 最后一遍敞开，之前每一遍封存。`finishedAt` 只能是 None：哪天练完
                # 的从来没被存过（排期是现算的），编一个日期出来就是编数据。
                "done": i < len(chunks) - 1,
                "finishedAt": None,
            })
        track["rounds"] = rounds
        if not track.get("playlistId"):
            track["playlistId"] = infer_playlist_id(store, set(queue))
        stats["tracks"] += 1
        stats["rounds"] += len(rounds)
        if track["playlistId"]:
            stats["playlistIds"] += 1
    return stats


def migrate_history_video_ids(store: dict[str, Any]) -> dict[str, int]:
    """v4 → v5: `tracks[*].history` 的裸 id 也加来源前缀 —— v3 漏掉的那一处。

    ## 这笔债当初被判成「无害」，判错了

    v3 给 `library.videos` / `library.playlists` / `days[*].mainOverrideVideoId` /
    `days[*].extras` / `tracks[*].queue` 都加了前缀，**唯独没遍历
    `tracks[*].history`**。spec §10 和交接文档 §8 把它记成「不影响本期任何断言」
    ——断言确实不受影响，**但页面受影响**，而且从 v3 上线那天起一直可见：

    `build_history_rows` 拿 `h["videoId"]` 去 `video_view()` 查库，裸 id 在一个
    全是带前缀键的库里必然查不到。于是 `main` 是 `None`，标题退化成 id 本身
    （用户看到一串乱码），`mains` 是空的（那天在周/月统计里一节课都不算）。
    用户报的「7 月 14–22 日的课名称显示错误」就是这个。

    ## 这次迁移改的是**数据**

    日历的骨架——行数、日期、`kind`、`status`、`completed`、`completedAt`、
    归属轨道——一列都不许变。会变的是那几行终于查得到视频了：标题、链接、时长，
    以及**跟着回来的周 / 月统计**（那几天本来就练过，只是统计里少算了）。
    第二条比「只有标题会变」要多，它是这笔债的本体，不是回归。

    只处理 `videoId` / `id` 和 `extras`，`date` / `completed` / `note` 一概不碰。
    """
    stats = {"history": 0, "extras": 0}

    for track in (store.get("tracks") or {}).values():
        for entry in track.get("history") or []:
            if not isinstance(entry, dict):
                continue
            for key in ("videoId", "id"):
                val = entry.get(key)
                if val:
                    new = namespaced_video_id(val)
                    if new != val:
                        entry[key] = new
                        stats["history"] += 1
            # 历史行的加练走的是同一个 `extras_view()`，所以同一个坑
            # （v3 只处理了 `days[*].extras`）。
            for extra in entry.get("extras") or []:
                if not isinstance(extra, dict):
                    continue
                for key in ("id", "videoId"):
                    val = extra.get(key)
                    if val:
                        new = namespaced_video_id(val)
                        if new != val:
                            extra[key] = new
                            stats["extras"] += 1

    return stats


def _v6_settled(kind: str) -> dict[str, Any]:
    return {"kind": kind, "slots": [], "restored": False}


def _v6_extras(*lists: Any) -> list[dict[str, Any]]:
    """几份加练首尾相接，同一个视频只留第一份。"""
    from app.schedule import extra_video_id

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for extras in lists:
        for extra in extras or []:
            if not isinstance(extra, dict):
                continue
            vid = extra_video_id(extra)
            if vid and vid in seen:
                continue
            if vid:
                seen.add(vid)
            out.append(extra)
    return out


def _v6_note(*notes: Any) -> str:
    parts: list[str] = []
    for note in notes:
        text = note.strip() if isinstance(note, str) else ""
        if text and text not in parts:
            parts.append(text)
    return "\n".join(parts)


def migrate_history_into_days(store: dict[str, Any]) -> dict[str, Any]:
    """v5 → v6: 补录的历史（`tracks[*].history`）并进普通的日记录，`history` 退场。

    ## 为什么

    开练日之前的日子由 `build_history_rows` 从 `history` 渲染，**根本不读日记录**。
    用户点开 7/15，休息·顺延、并课、取消完成都能点，服务端回 200、库里也写进一条
    7/15 的日记录，页面一个字不变。用户的裁定：「把7月17日开始的所有日期看作和平常
    一样的训练日即可，不需要存两个逻辑、分类！！！！」（实际数据最早是 7/14。）

    ## 怎么并

    * **开练日之前的历史** → 一个普通日记录：那天练的视频、完成状态（没写就是完成）、
      `completedAt`（没写就是 None——老的历史行显示的 `T12:00:00` 是渲染时编的）、
      备注。表达成**自定义主课·不占课表**（`consumeTrack: False`），并写上 P5-A
      固定 custom 日子的那种 `settled`（`slots` 为空）。**不能**写成占课表的训练日：
      B 的 Level Up Day 1–7 根本不在 B 的课表里，而已固定区里每条轨道消耗的格子必须
      从 0 连续（P5 §5.2）。
    * **开练日挪到最早那条历史。** 新旧开练日之间每一天都在这里写好固定记录：有历史
      的是上面那种日子，没历史的是**空日子**（`kind: empty`）。少了空日子，引擎会从
      新开练日起给那几天排课，把之后所有课往前挪——正是 P5 要杜绝的「过去被改写」。
      这些日子一格课都不占，所以模拟走到旧开练日时游标和轮转序号都还是 0，**旧开练日
      起的每一行逐行不变**。
    * **开练日之后的历史**（那几天已经有日记录）：以日记录为准，只在日记录备注为空时
      补上历史备注。对不上的（没有日记录、视频不同、完成状态不同、加练对不上）**不覆盖**，
      原样挪进 `tracks[tid].historyConflicts`（没有任何代码读它，只是不丢），记进统计。
    * **新旧开练日之间已经存在的日记录**（上面那个 bug 写进去的）：计划类字段
      （休息、顺延、并课、跳过、改主课）丢弃——那条记录从来没被读过，那些字段从来
      没生效过；有历史的日子完成状态和视频以历史为准；没有历史的日子
      完成状态也丢弃（那天没有课，完成什么）；非空的备注和加练留下。
      **比新开练日还早的日记录一个字节不碰**：它们迁移前后都不在日历上，没有理由改；
      老界面里开练日之前没有行的格子是点不开的，那个 bug 只可能写在有历史行的日子上。
      没有历史的 store 同理，整份原样不动（开练日可能被挪到过已有日记录之后）。

    不读今天的日期：同一份 store 什么时候迁移结果都一样。开练日之后的日子由
    `load_store` 里的 `settle_past` 照常固定，这里不替它做。
    """
    stats: dict[str, Any] = {"startDate": None, "historyToDays": 0, "emptyDays": 0,
                             "matched": 0, "notesFilled": 0, "strayRecords": 0,
                             "conflicts": []}
    tracks = store.get("tracks") or {}
    days = store.setdefault("days", {})
    settings = store.setdefault("settings", {})
    try:
        old_start = date.fromisoformat(settings.get("startDate") or "").isoformat()
    except (TypeError, ValueError):
        old_start = None

    conflicts: dict[str, list[dict[str, Any]]] = {}

    def conflict(tid: str, entry: Any, reason: str) -> None:
        kept = {**entry, "reason": reason} if isinstance(entry, dict) else {
            "entry": entry, "reason": reason}
        conflicts.setdefault(tid, []).append(kept)
        stats["conflicts"].append({"trackId": tid, "date": kept.get("date"),
                                   "videoId": kept.get("videoId") or kept.get("id"),
                                   "reason": reason})

    before: dict[str, dict[str, Any]] = {}        # 日期 → 开练日之前的那条历史
    after: list[tuple[str, dict[str, Any]]] = []
    for tid, track in tracks.items():
        for entry in track.get("history") or []:
            ds = entry.get("date") if isinstance(entry, dict) else None
            vid = (entry.get("videoId") or entry.get("id")) if isinstance(entry, dict) else None
            try:
                ds = date.fromisoformat(ds).isoformat()
            except (TypeError, ValueError):
                ds = None
            if not ds or not vid:
                # `build_history_rows` 也跳过它们：从来没出现在页面上。
                conflict(tid, entry, "缺日期或视频，从来没显示过")
            elif old_start is None:
                conflict(tid, entry, "开练日不是合法日期，没法判断它在开练日之前还是之后")
            elif ds < old_start:
                if ds in before:
                    conflict(tid, entry, "同一天已经有一条历史，一天只放得下一节主课")
                else:
                    before[ds] = {**entry, "date": ds, "videoId": vid}
            else:
                after.append((tid, {**entry, "date": ds, "videoId": vid}))

    # 开练日之后：日记录为准。
    for tid, entry in after:
        rec = days.get(entry["date"])
        completed = bool(entry.get("completed", True))
        if not rec:
            conflict(tid, entry, "那天没有日记录")
            continue
        slot_videos = [s.get("videoId") for s in
                       ((rec.get("settled") or {}).get("slots") or [])
                       if isinstance(rec.get("settled"), dict)]
        if rec.get("mainOverrideVideoId") != entry["videoId"] and \
                entry["videoId"] not in slot_videos:
            conflict(tid, entry, "日记录上是另一节课")
            continue
        if bool(rec.get("completed")) != completed:
            conflict(tid, entry, "日记录上的完成状态不同")
            continue
        if len(_v6_extras(rec.get("extras"), entry.get("extras"))) != \
                len(_v6_extras(rec.get("extras"))):
            conflict(tid, entry, "历史里有日记录上没有的加练")
            continue
        stats["matched"] += 1
        if not (rec.get("note") or "").strip() and (entry.get("note") or "").strip():
            rec["note"] = entry["note"]
            stats["notesFilled"] += 1

    new_start = min(before) if before else old_start

    if before:
        # 新旧开练日之间已经存在的日记录（那个 bug 写的）：下面按普通日子重写。
        stats["strayRecords"] = sum(1 for ds in days if new_start <= ds < old_start)
        d = date.fromisoformat(new_start)
        end = date.fromisoformat(old_start)
        while d < end:
            ds = d.isoformat()
            rec = days.get(ds) or {}
            entry = before.get(ds)
            note = _v6_note((entry or {}).get("note"), rec.get("note"))
            if entry is not None:
                completed = bool(entry.get("completed", True))
                days[ds] = {
                    "date": ds,
                    "status": "completed" if completed else "planned",
                    "restReason": "",
                    "shiftSchedule": True,
                    "mainOverrideVideoId": entry["videoId"],
                    "consumeTrack": False,
                    "extras": _v6_extras(entry.get("extras"), rec.get("extras")),
                    "completed": completed,
                    "completedAt": entry.get("completedAt") if completed else None,
                    "note": note,
                    "settled": _v6_settled("custom"),
                }
                stats["historyToDays"] += 1
            else:
                kept: dict[str, Any] = {"date": ds}
                if note:
                    kept["note"] = note
                if _v6_extras(rec.get("extras")):
                    kept["extras"] = _v6_extras(rec.get("extras"))
                kept["settled"] = _v6_settled("empty")
                days[ds] = kept
                stats["emptyDays"] += 1
            d += timedelta(days=1)
        settings["startDate"] = new_start
        stats["startDate"] = {"from": old_start, "to": new_start}

    for tid, track in tracks.items():
        if "history" in track:
            track.pop("history")
        if conflicts.get(tid):
            track.setdefault("historyConflicts", []).extend(conflicts[tid])
    return stats


# 还没固定的日子上，P6 之后不再有含义的字段。
_V7_DROPPED_DAY_KEYS = ("shiftSchedule", "consumeTrack")


def has_track_shape(store: dict[str, Any]) -> bool:
    """store 里还留着轨道那一套键吗？"""
    settings = store.get("settings") or {}
    return "tracks" in store or "trackOrder" in settings or "trackOrderPrefix" in settings


def migrate_tracks_into_playlists(store: dict[str, Any]) -> dict[str, Any]:
    """v6 → v7：去掉轨道，排课直接按片单（P6 spec §7.2）。

    1. **跟练**：被一条没「不练了」（``archived``）的轨道用 ``playlistId`` 指着的片单 →
       ``following: True``，其余 ``False``。每个片单补一个空的 ``excluded``。
    2. **排列**：``trackOrder`` 里每个轨道 id 换成它的 ``playlistId``，保留重复和先后。
       跟练中、却一次都不在排列里的片单（``trackOrder`` 之外的「幽灵轨道」指着的）
       接到末尾：跟练和在排列里是同一件事，否则它开着跟练却永远排不到。
    3. **没关联片单的轨道**：没法映射，从排列里去掉；名字和它还没排出去的课记进统计，
       **不猜**它该关联哪个片单。「还没排出去」= 旧流水线上、已固定的日子用掉的格子之后的
       那些（数的是固定记录，不是今天的日期）。
    4. 删掉 ``tracks``、``trackOrder``、``trackOrderPrefix``。v6 挪进
       ``tracks[tid].historyConflicts`` 的东西不丢，搬到 ``settings.legacyHistoryConflicts``。
    5. **已固定的日子一个字节不动。** 还没固定的日子：「跳过」（休息 + ``shiftSchedule:
       False``）改成普通休息，理由写着「跳过」的改成「休息」；``shiftSchedule`` /
       ``consumeTrack`` 删掉。``consumeTrack: True`` 还带着改主课视频的（「替换课表里这节」，
       正常情况下 ``normalize_day_pin`` 不会让它留下来）换成 ``takesTurn: True``——它本来
       就占着那天的轮转位置。休息、并课、改主课视频、打卡、备注、加练原样保留。

    **幂等，不读今天的日期。** 第二次跑时轨道那套键已经不在了，跟练和排列都不再被改写
    （``following`` / ``excluded`` 只在缺席时补）。
    """
    from app.legacy_tracks import track_queue

    stats: dict[str, Any] = {
        "following": [], "notFollowing": [], "playlistOrder": [], "appendedToOrder": [],
        "unlinkedTracks": [], "archivedTracks": [],
        "days": {"skipToRest": 0, "skipReasonRenamed": 0, "shiftScheduleDropped": 0,
                 "consumeTrackDropped": 0, "consumeTrackToTakesTurn": 0,
                 "restKept": 0, "courseCountKept": 0, "overrideKept": 0,
                 "completedKept": 0, "noteKept": 0, "extrasKept": 0},
    }
    playlists = store.setdefault("library", {}).setdefault("playlists", {})
    settings = store.setdefault("settings", {})
    days = store.get("days") or {}
    tracks = store.get("tracks") or {}
    legacy = has_track_shape(store)

    if legacy:
        pointed = {t.get("playlistId") for t in tracks.values()
                   if t.get("playlistId") and not t.get("archived")}
        for pid, playlist in playlists.items():
            playlist.setdefault("following", pid in pointed)
        stats["archivedTracks"] = [t.get("name") or tid for tid, t in tracks.items()
                                   if t.get("archived")]

        settled_slots: dict[str, int] = {}
        for rec in days.values():
            settled = rec.get("settled") if isinstance(rec, dict) else None
            if not isinstance(settled, dict):
                continue
            for slot in settled.get("slots") or []:
                if isinstance(slot, dict) and slot.get("trackId"):
                    settled_slots[slot["trackId"]] = settled_slots.get(slot["trackId"], 0) + 1

        order: list[str] = []
        for tid in settings.get("trackOrder") or []:
            track = tracks.get(tid) or {}
            pid = track.get("playlistId")
            if pid and pid in playlists and not track.get("archived"):
                order.append(pid)
        for tid, track in tracks.items():
            if track.get("playlistId") and track["playlistId"] in playlists:
                continue
            if track.get("archived"):
                continue
            stats["unlinkedTracks"].append({
                "id": tid, "name": track.get("name") or tid,
                "inOrder": tid in (settings.get("trackOrder") or []),
                "unsent": track_queue(track)[settled_slots.get(tid, 0):],
            })
        for pid, playlist in playlists.items():
            if playlist.get("following") and pid not in order:
                order.append(pid)
                stats["appendedToOrder"].append(pid)
        settings["playlistOrder"] = order

        conflicts = [{**c, "trackId": tid} for tid, t in tracks.items()
                     for c in t.get("historyConflicts") or [] if isinstance(c, dict)]
        if conflicts:
            settings.setdefault("legacyHistoryConflicts", []).extend(conflicts)

        store.pop("tracks", None)
        settings.pop("trackOrder", None)
        settings.pop("trackOrderPrefix", None)

    settings.setdefault("playlistOrder", [])
    for pid, playlist in playlists.items():
        playlist.setdefault("following", False)
        playlist.setdefault("excluded", [])
        (stats["following"] if playlist["following"] else stats["notFollowing"]).append(pid)
    stats["playlistOrder"] = list(settings["playlistOrder"])

    counts = stats["days"]
    for rec in days.values():
        if not isinstance(rec, dict) or rec.get("settled") is not None:
            continue
        if rec.get("status") == "rest" and rec.get("shiftSchedule") is False:
            counts["skipToRest"] += 1
            if rec.get("restReason") == "跳过":
                rec["restReason"] = "休息"
                counts["skipReasonRenamed"] += 1
        if rec.get("consumeTrack") is True and rec.get("mainOverrideVideoId"):
            rec["takesTurn"] = True
            counts["consumeTrackToTakesTurn"] += 1
        if "shiftSchedule" in rec:
            rec.pop("shiftSchedule")
            counts["shiftScheduleDropped"] += 1
        if "consumeTrack" in rec:
            rec.pop("consumeTrack")
            counts["consumeTrackDropped"] += 1
        counts["restKept"] += rec.get("status") == "rest"
        counts["courseCountKept"] += bool(rec.get("courseCount") and rec["courseCount"] != 1)
        counts["overrideKept"] += bool(rec.get("mainOverrideVideoId"))
        counts["completedKept"] += bool(rec.get("completed"))
        counts["noteKept"] += bool(rec.get("note"))
        counts["extrasKept"] += bool(rec.get("extras"))
    return stats


def has_no_display_name(store: dict[str, Any]) -> bool:
    """还有片单**没有** ``displayName`` 这个键——v8 的形状判据（和 v7 的 `has_track_shape` 同一套）。

    判的是**键在不在**，不是名字空不空。用户把名字清空了，键还在（空串），所以
    重跑一次不会把他刚删掉的名字又填回去。
    """
    playlists = ((store.get("library") or {}).get("playlists") or {}).values()
    return any("displayName" not in pl for pl in playlists)


# P6-B 之前，片单在页面上的名字是一张写死的映射表算出来的（`schedule.short_source_name`
# 和 `app.js` 的 `shortSourceName` 各一份）：标题里含左边这个串，屏幕上就显示右边那个名字。
# 表删了——它只认原主人当时的三个片单，第四个片单和以后导入的都走截断，而用户一个字
# 都改不了。但**屏幕上已经在显示的东西不能因为一次重构就变样**：不把这三条写进数据，
# 上线那一刻日历每一格、两张进度卡都会从「FORGE」变成「FORGE | 8 Week Strength Train…」，
# 用户得先手动改三个片单才能回到前一天的样子。
#
# 所以这张表在这里**再用最后一次**，把它的结论固化成初始的 `displayName`，然后随着这个
# 迁移一起变成历史包袱。它只活在这个函数里：显示路径（`schedule.short_name` /
# `app.js` 的 `shortName`）里不许再有任何片单名，`tests/test_subsets_and_names.py` 守着。
_LEGACY_DISPLAY_NAMES = (
    ("FORGE", "FORGE"),
    ("LEVEL UP", "Level Up"),
    ("HIIT IT HARD", "HIIT Hard"),
    ("HIIT HARD", "HIIT Hard"),
)


def legacy_display_name(title: str | None) -> str:
    """这个标题在 P6-B 之前的屏幕上显示成什么。认不出来就是空串（那时候它走的就是截断）。"""
    upper = str(title or "").strip().upper()
    if not upper:
        return ""
    for needle, name in _LEGACY_DISPLAY_NAMES:
        if needle in upper:
            return name
    return ""


def migrate_add_display_name(store: dict[str, Any]) -> dict[str, Any]:
    """v8：片单加一个用户可编辑的短名字，settings 加一个「引导展开过没有」的记号。

    进度卡、日历标签、今日页、片库卡显示的一直是 YouTube 全名（「FORGE | 8 Week
    Strength Training Program | …」），长到一个格子放不下。P6-B 之前是一张写死的
    映射表（FORGE / Level Up / HIIT Hard）在代码里替它改名，只对原主人的三个片单
    成立。现在片单自己带名字。

    **初始值 = 这个片单今天已经在屏幕上显示的那个名字**（`legacy_display_name`，
    就是那张即将作废的映射表）。这不是替用户猜名字，是保住迁移前后页面一个字不变：
    不填，上线当天每一格日历、每张进度卡都会变成截断的全名，用户必须先手动改三个
    片单才能回到前一天的样子。填了，名字从此是他随时能改的数据，不再是代码里的 if。

    认不出来的片单（PROJECT ROX 和以后导入的任何片单）**留空**，照旧回退到
    `playlist_display_name` 的全名截断——和迁移前一模一样。

    **幂等，不读今天的日期。** 判据是「有没有 `displayName` 这个键」：已经有名字的
    一个字不动，用户手动清空过的（键在、值是空串）也不动，重跑填不回去。
    """
    stats = {"playlists": 0, "named": 0, "kept": 0}
    playlists = store.setdefault("library", {}).setdefault("playlists", {})
    for playlist in playlists.values():
        if "displayName" in playlist:
            stats["kept"] += 1
            continue
        name = legacy_display_name(playlist.get("title"))
        playlist["displayName"] = name
        stats["playlists"] += 1
        if name:
            stats["named"] += 1
    store.setdefault("settings", {}).setdefault("rotationHintSeen", False)
    return stats


def _legacy_extras(rec: dict[str, Any]) -> bool:
    """加练上还带着 v9 之前「放在前一天训练」写的 `takesTurn`。"""
    return any(isinstance(e, dict) and "takesTurn" in e for e in rec.get("extras") or [])


def has_legacy_day_fields(store: dict[str, Any]) -> bool:
    """v9 的形状判据：还有日记录带着 v9 之前的字段（含加练上的 `takesTurn`）。"""
    from app.plan import LEGACY_DAY_KEYS

    return any(isinstance(rec, dict) and (any(k in rec for k in LEGACY_DAY_KEYS)
                                          or _legacy_extras(rec))
               for rec in (store.get("days") or {}).values())


def _settled_to_plan(rec: dict[str, Any], settled: dict[str, Any]) -> dict[str, Any]:
    from app.legacy_schedule import settled_turns

    kind = settled.get("kind")
    plan = {"kind": kind,
            "slots": [dict(s) for s in settled.get("slots") or [] if isinstance(s, dict)],
            "turns": settled_turns(settled),
            "settled": True}
    # 旧引擎对 custom / 有内容的 empty 现读日记录上的 mainOverrideVideoId。
    if kind in ("custom", "empty") and rec.get("mainOverrideVideoId"):
        plan["slots"] = [{"playlistId": None, "videoId": rec["mainOverrideVideoId"]}]
    if kind == "rest":
        plan["restReason"] = rec.get("restReason") or "休息"
    return plan


def _is_pinned(rec: dict[str, Any]) -> bool:
    """没写定、但旧字段让它不是「普通的一天」：迁成手动行。"""
    from app.legacy_schedule import course_count

    return bool(rec.get("status") == "rest" or rec.get("mainOverrideVideoId")
                or rec.get("takesTurn") or course_count(rec) > 1
                or any(isinstance(e, dict) and e.get("takesTurn")
                       for e in rec.get("extras") or []))


def _signature(row: dict[str, Any]) -> tuple:
    return (row.get("kind"), tuple((m.get("playlistId"), (m.get("video") or {}).get("id"))
                                   for m in row.get("mains") or []),
            row.get("restReason"), row.get("turns"), row.get("completed"),
            row.get("displayLabel"), row.get("settled"))


def _strip_legacy_keys(rec: dict[str, Any]) -> None:
    from app.plan import LEGACY_DAY_KEYS

    for key in LEGACY_DAY_KEYS:
        rec.pop(key, None)
    # 「放在前一天训练」带走的轮转位已经记在这一天的 plan.turns 里（钉住的，或者
    # 写定的 settled.turns）：加练上不再留这个标记（P9 spec §5.2 第 2 条）。
    for extra in rec.get("extras") or []:
        if isinstance(extra, dict):
            extra.pop("takesTurn", None)


def _one_to_one_plan(rec: dict[str, Any]) -> dict[str, Any] | None:
    """不靠旧引擎、只看日记录本身能翻译的那几样：休息、改主课视频（`takesTurn` 就是一位，
    加练上的 `takesTurn` 每条再一位——和旧引擎那一行的 `turns` 同一个算法）。`courseCount`
    没有引擎说不清是哪几节，翻不出来，返回 None。"""
    from app.legacy_schedule import extra_turns

    turns = (1 if rec.get("takesTurn") else 0) + extra_turns(rec)
    if rec.get("status") == "rest":
        return {"kind": "rest", "slots": [], "turns": turns,
                "restReason": rec.get("restReason") or "休息", "manual": True}
    if rec.get("mainOverrideVideoId"):
        return {"kind": "custom", "turns": turns, "manual": True,
                "slots": [{"playlistId": None, "videoId": rec["mainOverrideVideoId"]}]}
    return None


def _strip_stray_legacy_fields(days: dict[str, Any], stats: dict[str, int]) -> dict[str, int]:
    """已经是 v9 的 store 又带上了旧字段（回滚过，或者有进程照旧形状写了一条）。

    已有的 `plan` 为准，一个字不动。没有 `plan` 的日子只翻译能一对一翻译的：写定的记录、
    休息、改主课视频（`takesTurn` 就是 `turns: 1`）；`courseCount` 没有引擎就说不清是哪几节，
    丢掉。**不和旧引擎比**：旧引擎读不懂 `plan`，它算出来的「迁移前」不是用户看到的。
    """
    from app.legacy_schedule import settled_of

    for ds in list(days):
        rec = days[ds]
        if not isinstance(rec, dict):
            continue
        if "plan" not in rec:
            settled = settled_of(rec)
            if settled is not None:
                rec["plan"] = _settled_to_plan(rec, settled)
                stats["recorded"] += 1
            else:
                plan = _one_to_one_plan(rec)
                if plan is not None:
                    rec["plan"] = plan
                    stats["pinned"] += 1
        _strip_legacy_keys(rec)
        if set(rec) <= {"date"}:
            del days[ds]
    return stats


def migrate_days_to_plan(store: dict[str, Any], *, today: date | None = None) -> dict[str, int]:
    """v8 → v9：日记录上描述「这天练什么」的旧字段 → 一个 `plan`（P9 spec §5）。

    **日历一格都不许变**（本模块开头的约定）。新旧引擎排课的规则不完全一样（P9 spec §5.3：
    sequential 下谁「开了头」只看走过的日子；旧引擎把未来改主课 / 加练的课先记成练过），
    所以迁完立刻用新引擎重算、和旧引擎逐日比：哪一格不同，就把它之前还在自动排的日子也
    钉成手动行，直到一致。宁可多钉几天，不许改用户看到的东西。

    ``today``：先按旧规则固定过去时的「今天」（P9 spec §5.2 第 0 条）。不给就是真的今天；
    测试传一个固定日期，场景才不随运行那天变。
    """
    from app.legacy_schedule import build_forward_schedule as legacy_build, settled_of
    from app.legacy_schedule import settle_past as legacy_settle_past
    from app.plan import plan_from_row
    from app.schedule import build_forward_schedule as new_build

    days = store.setdefault("days", {})
    stats = {"recorded": 0, "pinned": 0, "widened": 0}
    if not has_legacy_day_fields(store):
        return stats
    if any(isinstance(rec, dict) and "plan" in rec for rec in days.values()):
        return _strip_stray_legacy_fields(days, stats)

    # 先照旧规则把过去固定好——P9 之前每次读取 `load_store` 都这么做，用户看到的就是固定
    # 之后的日历。不先固定的话，没打卡的过去日子在迁移这一刻还算「练过」，钉住的手动行
    # 是按那个算法排出来的；固定之后旧引擎会把那节课还回来、后面的日子跟着变，钉住的
    # 手动行却不动，日历就对不上了（P9 spec §5.2 第 0 条）。
    legacy_settle_past(store, today=today)

    # 「迁移前」= 旧代码此刻真正显示的那张日历：默认窗口，从第一个没写定的日子起 FUTURE_DAYS
    # 天，和新引擎的窗口是同一段。**不许为了够到远处钉死的日子加宽**：旧引擎进入推算时把
    # 窗口里的改主课视频和加练先记成练过，窗口一宽，远处的也算进来，眼前这几天就排得和
    # 用户看到的不一样了（P9 spec §5.2 第 2 条）。
    before = legacy_build(store)
    by_date = {row["date"]: row for row in before}

    def pin(ds: str) -> bool:
        row = by_date.get(ds)
        if row is None or row.get("kind") not in ("workout", "custom", "rest"):
            return False
        rec = days.setdefault(ds, {"date": ds})
        plan = {**plan_from_row(row), "manual": True}
        # 改主课视频照日记录写（`_settled_to_plan` 同一个理由）：行上的主课是展示用的。
        if plan["kind"] == "custom" and rec.get("mainOverrideVideoId"):
            plan["slots"] = [{"playlistId": None, "videoId": rec["mainOverrideVideoId"]}]
        rec["plan"] = plan
        return True

    for ds in sorted(days):
        rec = days[ds]
        settled = settled_of(rec)
        if settled is not None:
            rec["plan"] = _settled_to_plan(rec, settled)
            stats["recorded"] += 1
    for ds in sorted(ds for ds, rec in days.items()
                     if settled_of(rec) is None and _is_pinned(rec)):
        if pin(ds):
            stats["pinned"] += 1
            continue
        # 旧日历够不到的日子（窗口之外、开练日之前、排课在这之前收工了）：用户从没看到
        # 旧引擎给它排什么，只翻译日记录本身说清楚了的（§5.2 第 6 条同一套），不丢。
        plan = _one_to_one_plan(days[ds])
        if plan is not None:
            days[ds]["plan"] = plan
            stats["pinned"] += 1

    for ds in list(days):
        rec = days[ds]
        _strip_legacy_keys(rec)
        if set(rec) <= {"date"}:
            del days[ds]

    while True:
        after = {row["date"]: row for row in new_build(store)}
        dates = sorted(set(by_date) | set(after))
        bad = next((ds for ds in dates
                    if _signature(by_date.get(ds) or {}) != _signature(after.get(ds) or {})), None)
        if bad is None:
            return stats
        widened = 0
        for ds in dates:
            if ds > bad:
                break
            if "plan" not in (days.get(ds) or {}) and pin(ds):
                widened += 1
        if not widened:
            raise RuntimeError(f"v9 迁移改变了 {bad} 的日历，而且没法靠钉住前面的日子修好")
        stats["widened"] += widened


def _never(_store: dict[str, Any]) -> bool:
    return False


# 「版本号说跑过了，形状说没有」——哪几步能靠形状认出来（见 `run_migrations`）。
SHAPE_CHECKS = {
    7: has_track_shape,
    8: has_no_display_name,
    9: has_legacy_day_fields,
}


def run_migrations(store: dict[str, Any], *, stop_at: int = STORE_VERSION) -> dict[str, Any] | None:
    """Apply pending migrations in order. Returns stats, or None if up to date.

    ``stop_at`` 只给迁移测试用：v7 之前的每一步都在轨道的形状上验「日历不动」，得停在
    v6、用冻结的旧引擎（``app/legacy_tracks.py``）去读。
    """
    version = int(store.get("version") or 1)
    target = min(stop_at, STORE_VERSION)
    steps = (
        (2, "dropDatePins", migrate_date_pins_to_queue),
        (3, "namespaceIds", migrate_namespace_video_ids),
        (4, "tracksIntoRounds", migrate_tracks_into_rounds),
        (5, "namespaceHistoryIds", migrate_history_video_ids),
        (6, "historyIntoDays", migrate_history_into_days),
        (7, "tracksIntoPlaylists", migrate_tracks_into_playlists),
        (8, "displayNames", migrate_add_display_name),
        (9, "daysToPlan", migrate_days_to_plan),
    )
    stats: dict[str, Any] = {"from": version, "to": target}
    for to, key, step in steps:
        if to > target:
            continue
        # 版本号说这一步没跑过 —— 正常路径。
        due = version < to
        # 版本号说跑过了，**形状说没有**。`meta.version` 是库级的（交接文档 §8）：
        # owner 迁到 v7 / v8 之后，别的用户的 store 读出来已经标着新版本，迁移不会
        # 再为它跑。v7 删的是轨道，一个带着轨道的 store 被当成 v7 读，排课就空了。
        # 所以每一步都可以再声明一个**形状判据**；这些迁移都是幂等的。
        rerun = not due and SHAPE_CHECKS.get(to, _never)(store)
        if due or rerun:
            stats[key] = step(store)
    if version >= target and len(stats) == 2:
        return None
    store["version"] = target
    return stats
