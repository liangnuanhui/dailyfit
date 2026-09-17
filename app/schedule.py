"""Derive calendar from tracks + day overrides."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.providers import (
    ParseError,
    looks_like_url,
    parse_url,
    quick_lookup,
    video_id_from_url,
    watch_url,
)


def parse_date(s: str) -> date:
    return date.fromisoformat(s)


def fmt_date_cn(d: date) -> str:
    wd = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return f"{d.month}月{d.day}日（{wd[d.weekday()]}）"


def extra_video_id(extra: dict[str, Any] | None) -> str | None:
    extra = extra or {}
    vid = extra.get("videoId") or extra.get("id")
    if vid:
        return str(vid)
    for key in ("url", "title"):
        val = extra.get(key)
        if isinstance(val, str) and val.strip():
            found = video_id_from_url(val.strip())
            if found:
                return found
    return None


def _looks_like_url(value: Any) -> bool:
    return looks_like_url(value)


def hydrate_extra(store: dict[str, Any], extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fill title/duration/id from the video library when an extra is a bare URL."""
    extra = dict(extra or {})
    vid = extra_video_id(extra)
    if not vid:
        return extra
    extra["id"] = vid
    extra["videoId"] = vid
    extra["url"] = watch_url(vid, extra.get("url"))
    lib = (store.get("library") or {}).get("videos") or {}
    libv = lib.get(vid)
    if not libv:
        return extra
    if not extra.get("title") or _looks_like_url(extra.get("title")):
        extra["title"] = libv.get("title") or extra.get("title")
    if extra.get("durationSec") is None and libv.get("durationSec") is not None:
        extra["durationSec"] = libv.get("durationSec")
    if not extra.get("keywords"):
        extra["keywords"] = list(libv.get("keywords") or [])
    if extra.get("dayLabel") is None and libv.get("dayLabel") is not None:
        extra["dayLabel"] = libv.get("dayLabel")
    return extra


def extras_view(store: dict[str, Any], extras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [hydrate_extra(store, ex) for ex in extras or []]


def extra_needs_fetch(extra: dict[str, Any] | None) -> bool:
    extra = extra or {}
    if not extra_video_id(extra) and not _looks_like_url(extra.get("url") or extra.get("title")):
        return False
    if not extra.get("title") or _looks_like_url(extra.get("title")):
        return True
    return extra.get("durationSec") is None


def ensure_extra_duration(extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fill durationSec from the title ('35 MIN') when still missing."""
    extra = dict(extra or {})
    if extra.get("durationSec") is not None:
        return extra
    from app.keywords import duration_from_title

    sec = duration_from_title(extra.get("title") or "")
    if sec is not None:
        extra["durationSec"] = sec
    return extra


def _remember_library_video(store: dict[str, Any], video: dict[str, Any]) -> None:
    vid = video.get("id")
    if not vid:
        return
    lib = store.setdefault("library", {}).setdefault("videos", {})
    prev = lib.get(vid, {})
    merged = {**prev, **{k: video[k] for k in video if video.get(k) is not None}, "id": vid}
    if _looks_like_url(merged.get("title")):
        return
    lib[vid] = merged


def apply_fetched_video(
    store: dict[str, Any], extra: dict[str, Any], video: dict[str, Any]
) -> dict[str, Any]:
    extra = dict(extra)
    vid = video.get("id") or extra_video_id(extra)
    if vid:
        extra["id"] = vid
        extra["videoId"] = vid
    if not extra.get("title") or _looks_like_url(extra.get("title")):
        extra["title"] = video.get("title") or extra.get("title")
    if extra.get("durationSec") is None and video.get("durationSec") is not None:
        extra["durationSec"] = video.get("durationSec")
    if not extra.get("keywords"):
        extra["keywords"] = list(video.get("keywords") or [])
    if extra.get("dayLabel") is None and video.get("dayLabel") is not None:
        extra["dayLabel"] = video.get("dayLabel")
    extra["url"] = watch_url(vid, extra.get("url") or video.get("url"))
    if vid:
        _remember_library_video(store, {**video, "id": vid, "url": watch_url(vid, extra.get("url"))})
    return extra


def fetch_and_fill_extra(store: dict[str, Any], extra: dict[str, Any] | None) -> dict[str, Any]:
    """Library first, then yt-dlp for extras that still lack a real title or duration."""
    extra = ensure_extra_duration(hydrate_extra(store, extra))
    if not extra_needs_fetch(extra):
        return extra
    url = extra.get("url") if _looks_like_url(extra.get("url")) else None
    if not url and extra_video_id(extra):
        url = watch_url(extra_video_id(extra))
    if not url:
        return ensure_extra_duration(extra)
    oe = quick_lookup(url)
    if oe:
        extra = apply_fetched_video(store, extra, oe)
        extra = ensure_extra_duration(extra)
        if not extra_needs_fetch(extra):
            return extra
    try:
        result = parse_url(url)
    except ParseError:
        return ensure_extra_duration(extra)
    videos = result.get("videos") or []
    if not videos:
        return ensure_extra_duration(extra)
    return ensure_extra_duration(apply_fetched_video(store, extra, videos[0]))


def hydrate_store_extras(store: dict[str, Any]) -> int:
    """Library + title-duration only. No YouTube network. Returns extras changed."""
    changed = 0
    for rec in (store.get("days") or {}).values():
        extras = rec.get("extras") or []
        if not extras:
            continue
        repaired = [ensure_extra_duration(hydrate_extra(store, ex)) for ex in extras]
        if repaired != extras:
            rec["extras"] = repaired
            changed += sum(1 for a, b in zip(repaired, extras) if a != b)
    return changed


def repair_store_extras(store: dict[str, Any]) -> int:
    """Persist title/duration onto URL-only extras. Returns extras changed."""
    changed = 0
    for rec in (store.get("days") or {}).values():
        extras = rec.get("extras") or []
        if not extras:
            continue
        repaired = [fetch_and_fill_extra(store, ex) for ex in extras]
        if repaired != extras:
            rec["extras"] = repaired
            changed += sum(1 for a, b in zip(repaired, extras) if a != b)
    return changed


def video_view(store: dict[str, Any], video_id: str | None) -> dict[str, Any] | None:
    if not video_id:
        return None
    v = store.get("library", {}).get("videos", {}).get(video_id)
    if not v:
        return {
            "id": video_id,
            "title": video_id,
            "url": watch_url(video_id),
            "durationSec": None,
            "keywords": [],
            "dayLabel": None,
            "sourceName": "",
        }
    return v


def short_source_name(source_name: str) -> str:
    """Map long playlist titles to short series labels."""
    s = (source_name or "").strip()
    if not s:
        return ""
    u = s.upper()
    if "FORGE" in u:
        return "FORGE"
    if "LEVEL UP" in u:
        return "Level Up"
    if "HIIT IT HARD" in u or "HIIT HARD" in u:
        return "HIIT Hard"
    return s if len(s) <= 32 else s[:29] + "…"


def main_display_label(row: dict[str, Any]) -> str:
    """
    Human label for a schedule row's main session.

    The video's own series wins. A track is only the slot a course was drawn from —
    after a 交换 it may well hold a course from the other series, and Track B is two
    playlists glued together ("Level Up → HIIT Hard"), so its name says less than the
    video does. Fall back to the track only when the video carries no series.
    """
    main = row.get("main") or {}
    day = main.get("dayLabel")
    day_s = f" Day{day}" if day is not None else ""

    src = short_source_name(main.get("sourceName") or "")
    if src:
        return f"{src}{day_s}"

    track = (row.get("trackName") or "").strip()
    if day is not None and track:
        return f"{track}{day_s}"

    title = (main.get("title") or "").strip()
    if title:
        return title[:72]
    return track or "—"


def main_entry(
    store: dict[str, Any],
    video_id: str | None,
    *,
    track_id: str | None = None,
    track_name: str | None = None,
) -> dict[str, Any]:
    """One main session on a day. A day holds a list of these — usually just one."""
    video = video_view(store, video_id)
    entry = {
        "trackId": track_id,
        "trackName": track_name,
        "scheduledVideoId": video_id if track_id else None,
        "video": video,
    }
    entry["label"] = main_display_label({"main": video, "trackName": track_name})
    return entry


def course_count(rec: dict[str, Any]) -> int:
    """
    How many courses this date pulls off the queues. 1 unless 并课 raised it.

    Reads the *store* field ``courseCount``. Schedule rows report what was actually
    taken as ``coursesConsumed``, which differs at the end of the program and is 0
    for 休息 and 自定义主课 days.
    """
    try:
        return max(1, int(rec.get("courseCount") or 1))
    except (TypeError, ValueError):
        return 1


def day_record(store: dict[str, Any], d: date) -> dict[str, Any]:
    return store.get("days", {}).get(d.isoformat(), {})


def is_rest(rec: dict[str, Any]) -> bool:
    return rec.get("status") == "rest"


def is_completed(rec: dict[str, Any]) -> bool:
    return bool(rec.get("completed"))


class SettledHistoryError(RuntimeError):
    """已固定的日子和课表对不上 —— **这是 bug，不是用户数据的一种形状**。

    spec P5 §5.2：已固定区里每条轨道的 ``index`` 必须恰好是 ``0..k-1``，而且已固定的
    日子必须从开练日起连续。任何一条不成立，都说明有一条写路径在固定之后又动了
    课表的已消耗部分（或者在已固定的日子前面插进了没固定的日子）。

    **不许静默兜底。** 兜底的意思是「猜一个游标接着排」，猜错了，未来的每一天都会
    排错课，而且再也没有人知道是从哪天开始错的。所以它是 ``RuntimeError``（500），
    不是 ``ValueError``（400）：错的是服务端，不是这次请求。
    """


def settled_of(rec: dict[str, Any] | None) -> dict[str, Any] | None:
    """这一天固定下来的那份记录；没固定就是 None。

    形状见 spec P5 §4：``{"kind", "slots": [{trackId, trackName, videoId, index}],
    "restored"}``。认不出来的值（不是 dict）当作没固定——那样最坏是这一天被重新
    模拟一次，而 ``SettledHistoryError`` 会在下一个已固定的日子上把它拦下来。
    """
    settled = (rec or {}).get("settled")
    return settled if isinstance(settled, dict) else None


def is_freestyle_day(rec: dict[str, Any]) -> bool:
    """
    Custom main that does NOT pull a Track queue item.

    Explicit consumeTrack=False → freestyle.
    Explicit consumeTrack=True  → still a track slot (swap / skip-and-advance).
    Missing consumeTrack + override → freestyle (safe default for pasted URLs).
    """
    override = rec.get("mainOverrideVideoId")
    if not override:
        return False
    flag = rec.get("consumeTrack")
    if flag is True:
        return False
    if flag is False:
        return True
    # unset: freestyle (do not burn the program just because the video was swapped)
    return True


# ---------------------------------------------------------------------------
# 「遍」—— 一条轨道是一叠遍，不是一条扁平队列（P4-B，store v4）
# ---------------------------------------------------------------------------


def track_rounds(track: dict[str, Any]) -> list[dict[str, Any]]:
    """这条轨道的各「遍」，按顺序。

    没有 ``rounds`` 的轨道（v3 及更早）当场合成一遍。**这个兜底不是为了让老形状
    永远能用**，是因为迁移链本身要用：``migrate_date_pins_to_queue``（v1→v2）就在
    一个还没分遍的 store 上跑 ``build_forward_schedule``。合成的那一遍持有
    ``track["queue"]`` **本身**（不是副本），所以 ``days_ops`` 的写入照样落回去。
    """
    rounds = track.get("rounds")
    if isinstance(rounds, list) and rounds:
        return rounds
    queue = track.get("queue")
    return [{
        "n": 1,
        "queue": queue if isinstance(queue, list) else [],
        "cursor": int(track.get("cursor") or 0),
        "done": False,
    }]


def materialize_rounds(track: dict[str, Any]) -> list[dict[str, Any]]:
    """写路径专用：就地把老形状转成 ``rounds``，扁平的两个键随之退场。"""
    if not (isinstance(track.get("rounds"), list) and track["rounds"]):
        track["rounds"] = track_rounds(track)
        track.pop("queue", None)
        track.pop("cursor", None)
    return track["rounds"]


def open_round(track: dict[str, Any]) -> dict[str, Any] | None:
    """还能往里加课的那一遍 —— ``rounds`` 里最后一个 ``done`` 为假的。

    ``done`` 的含义是**封存：不许再编排**（spec §7 「改已封存的遍 → 不提供入口」），
    **不是**「模拟看不见它」。两者的区别在真实数据上是一整本训练记录：轨道 A 第 1 遍
    22 格，模拟今天才走到第 21 格，而第 2 遍早就被用户排在队列后面了。封存的遍要是
    退出模拟，7 月 24 日以来每一个 A 日都会换成另一个视频，不报错、无声无息。
    所以 ``track_slots`` 照样把每一遍首尾相接地走完。
    """
    for rnd in reversed(track_rounds(track)):
        if not rnd.get("done"):
            return rnd
    return None


def track_slots(track: dict[str, Any]) -> list[tuple[list[Any], int]]:
    """模拟会取到的每一格，按顺序，表示成 ``(那一遍的 queue, 下标)``。

    返回的是 queue **列表本身**，所以调用方可以顺手改写它（``days_ops`` 的交换 /
    改主课就是这么用的）。每遍的 ``cursor`` 还是老意思：模拟从这一遍的第几格开始。
    """
    out: list[tuple[list[Any], int]] = []
    for rnd in track_rounds(track):
        queue = rnd.get("queue")
        if not isinstance(queue, list):
            continue
        start = max(0, min(int(rnd.get("cursor") or 0), len(queue)))
        out.extend((queue, i) for i in range(start, len(queue)))
    return out


def track_queue(track: dict[str, Any]) -> list[Any]:
    """各遍首尾相接的那条流水线 —— 模拟真正吃的东西。"""
    return [queue[i] for queue, i in track_slots(track)]


def order_prefix(store: dict[str, Any]) -> list[str]:
    """已经发出去的那截轮转：第 i 个训练槽位当初取的是哪条轨道。

    见 ``freeze_order_prefix`` —— 这个键是「改 ``trackOrder`` 从明天生效」唯一的
    实现手段。没有这个键（P4-C 之前的每一份 store）就是空列表，模拟的行为与
    今天逐字节相同。
    """
    prefix = (store.get("settings") or {}).get("trackOrderPrefix")
    return list(prefix) if isinstance(prefix, list) else []


SCHEDULE_MODES = ("rotate", "sequential")


def schedule_mode(store: dict[str, Any]) -> str:
    """这份计划怎么取课：``"rotate"`` 逐格轮流，``"sequential"`` 一条练完再下一条。

    **缺席即 ``"rotate"``**，和 ``trackOrderPrefix`` 同一个规矩：没有这个键的
    store（P4-E 之前的每一份）行为与 P4-D 逐字节相同，所以**这个键不需要迁移**。
    这个键因此**不进 ``DEFAULT_STORE``**——写进去
    等于给每一份老 store 悄悄补一个字段，而它唯一的作用是把「没设过」和
    「设成了默认值」两件事混成一件。

    认不出来的值也当 ``"rotate"``：手改过的库、旧备份、别的分支写进去的实验值
    都可能出现在这里，而日历不该因为一个字符串停摆。
    """
    mode = (store.get("settings") or {}).get("scheduleMode")
    return mode if mode in SCHEDULE_MODES else "rotate"


def build_forward_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = 400,
    until: date | None = None,
    cursors_out: dict[str, int] | None = None,
    picks_out: list[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Simulate calendar from startDate.
    Rest days do not consume track queues.
    Freestyle days (override with consumeTrack=False) do not consume track queues
    and do not count toward Track progress — only toward the training log.
    Work days pull next item from alternating tracks in settings.trackOrder.

    ``cursors_out``：模拟结束时每条轨道吃到第几格，写进调用方给的 dict。
    ``consumed_index()`` 要的就是这个数，而它**只能**从这一次模拟里拿——顺延
    （``shiftSchedule: False``）吃掉一格却不出任何一行课，照着返回的日历行数一遍
    的推算法会在那里少算一格。

    ``picks_out``：每个被吃掉的槽位当初取的是哪条轨道，按槽位顺序。顺延吃掉的
    那一格**也记**（它不出行，所以同样数不出来）。``freeze_order_prefix()`` 要
    的就是这个序列。

    ## 轨道轮转分两截：已经发出去的（``trackOrderPrefix``）和之后的（``trackOrder``）

    没有前缀时 ``preferred = order[workout_i % len(order)]``，与 P4-B 逐字相同。
    有前缀时，前 ``len(prefix)`` 个槽位照前缀走，之后才按 ``trackOrder`` 轮转。

    **这是「改顺序从明天生效」唯一能兑现的方式。** 日历每次都从 ``startDate``
    重算、没有任何东西钉在日期上（``days_ops.normalize_day_pin``），所以把
    ``["B","A"]`` 改成 ``["A","B"]`` 会让**过去每一天**换一条轨道：真实库实测
    64 个已过去的日子里 43 天的主课变了，无声无息。归档一条轨道（42/64）、
    新导入一个片单让 ``trackOrder`` 长一格（39/64）都是同一个坑——后者在
    P4-A 就已经存在了，本期一并堵上。

    前缀钉的是**槽位**，不是日期：休息/顺延照样整体滑动，槽位跟着走。§10 那条
    「休息/顺延/并课一行不动」因此仍然成立。

    ## 前缀之后取哪条，由 ``settings.scheduleMode`` 决定（P4-E）

    * ``"rotate"``（默认，缺席即此）：``order[workout_i % len(order)]``，逐格轮流；
    * ``"sequential"``：``order`` 里**第一条还有课的**——一条练完再换下一条。

    模式只管「这一格取哪条轨道」，**不管哪天出不出课、出几节**：休息 / 顺延 /
    并课 / 自定义主课走的还是下面同一段代码，一行没动。

    换模式和换 ``trackOrder`` 一样会把过去每一天重算成别的课（前缀不存在时），
    所以它同样只有一个入口：``set_schedule_mode()``，先冻前缀再落新值。

    ## 已固定的日子不模拟，照记录出行（P5-A，spec P5 §5.2）

    日记录上有 ``settled`` 的日子，这一行**照记录出**：课、轨道、``kind`` 取自
    ``settled``，打卡 / 备注 / 加练照旧取日记录上的字段。记录里的每一格被当作
    「刚刚被取出」：对应轨道的游标 +1、``workout_i`` +1、``picks_out`` 也记一笔，
    所以已固定区之后的模拟和不固定时走的是同一条路。

    两条性质靠 ``SettledHistoryError`` 大声守着（不兜底）：

    * 已固定的日子从开练日起**连续**——模拟过一个没固定的日子之后，不许再碰到
      一个已固定的；
    * 每条轨道在已固定区里的 ``index`` 恰好是 ``0..k-1``——「已固定了 k 格」
      就是「游标在 k」，引擎不需要拿 ``index`` 去推算。

    固定下来的课是记录，不是推导：**改计划不会再改到它们**，哪怕改动绕过了
    ``set_track_order()`` 那几道闸。这是 P5-B 能拆闸的前提。
    """
    settings = store.get("settings", {})
    start = parse_date(settings.get("startDate", "2026-07-24"))
    order: list[str] = list(settings.get("trackOrder", ["B", "A"]))
    prefix: list[str] = order_prefix(store)
    mode: str = schedule_mode(store)
    tracks = store.get("tracks", {})

    # working cursors (index into the round-by-round stream). 每遍的 cursor 已经在
    # `track_queue` 里吃掉了，所以这里从 0 起算。
    # 前缀里的轨道也要备好队列：归档之后它已经不在 `order` 里了，但它发出去的
    # 那些日子还得渲染得出来。
    involved = list(dict.fromkeys(order + prefix))
    cursors = {tid: 0 for tid in involved}
    queues = {tid: track_queue(tracks.get(tid, {})) for tid in involved}

    out: list[dict[str, Any]] = []
    d = start
    workout_i = 0
    end_limit = until or (start + timedelta(days=horizon_days))
    safety = 0

    def candidates() -> list[str]:
        """这一格优先取哪条轨道，取不到再顺着 `trackOrder` 找。

        前缀之后仍然是 ``order[workout_i % len(order)]``，**槽位序号不重新起算**。
        重新起算（``(workout_i - len(prefix)) % len(order)``）会让「今天刚导入的
        第二个片单明天才轮到」变成「后天才轮到」：今天那一格已经冻给了第一条轨道，
        轮转再从头开始，第一条就连着出两天。守着这条的是
        `tests/test_tracks_from_playlists.py` 的
        `test_a_second_playlist_becomes_a_second_track_and_both_reach_the_calendar`。
        代价是改完顺序后头一个周期可能是从中间接上的（``["A","A","B"]`` 可能先
        看到 A、B 再进入 A、A、B），稳态的比例不受影响。
        """
        if workout_i < len(prefix):
            preferred = prefix[workout_i]
        elif not order:
            return []
        elif mode == "sequential":
            # 「一个片单练完再练下一个」：`order` 在这个模式下不是逐格轮转的
            # 模板，而是**先后顺序**——取里面第一条还有课的。
            #
            # 队列长度**不出现在这个表达式里**，这正是它比「把轨道重复到队列
            # 长度」那种写法强的地方：用户随时能改队列（`PATCH /rounds/current`），
            # 而硬编码进 `trackOrder` 的那份长度改不动，一改就散架
            # （`["A"]*3 + ["B"]*3` 配 5 节的队列 → `AAABBBAABB`）。
            #
            # 重复元素在这里是无害的噪声：`["A","A","B"]` 与 `["A","B"]` 同解。
            preferred = next(
                (t for t in order
                 if cursors.get(t, 0) < len(queues.get(t, []))),
                order[0],
            )
        else:
            preferred = order[workout_i % len(order)]
        return [preferred] + [t for t in order if t != preferred]

    def tracks_exhausted() -> bool:
        if workout_i < len(prefix):
            tid = prefix[workout_i]
            if cursors.get(tid, 0) < len(queues.get(tid, [])):
                return False
        return all(cursors.get(tid, 0) >= len(queues.get(tid, [])) for tid in order)

    def take_slot() -> tuple[str, str] | None:
        """吃掉一格，返回 (轨道, 视频 id)。全空了就是 None。"""
        nonlocal workout_i
        for tid in candidates():
            q = queues.get(tid, [])
            c = cursors.get(tid, 0)
            if c < len(q):
                cursors[tid] = c + 1
                workout_i += 1
                if picks_out is not None:
                    picks_out.append(tid)
                return tid, q[c]
        return None

    def pull_course() -> tuple[str, str] | None:
        """Take the next course off the alternating queues. None once all are spent."""
        return take_slot()

    def emit_custom(date_str: str, d: date, rec: dict[str, Any]) -> dict[str, Any]:
        main = video_view(store, rec.get("mainOverrideVideoId"))
        mains = [main_entry(store, rec.get("mainOverrideVideoId"))] if main else []
        custom = {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
            "kind": "custom",
            "status": "completed" if is_completed(rec) else (rec.get("status") or "planned"),
            "restReason": "",
            "trackId": None,
            "trackName": None,
            "scheduledVideoId": None,
            "overridden": True,
            "consumesTrack": False,
            "main": main,
            "mains": mains,
            "coursesConsumed": 0,
            "extras": extras_view(store, rec.get("extras") or []),
            "extrasOnly": False,
            "completed": is_completed(rec),
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
            "shiftSchedule": True,
        }
        custom["displayLabel"] = main_display_label(custom)
        return custom

    # 训练日 / 休息日的行形状各只有一份：模拟出来的和照固定记录出的必须逐键相同，
    # 否则「固定之后日历逐行不变」就只是碰巧。
    def workout_row(date_str: str, d: date, rec: dict[str, Any],
                    mains: list[dict[str, Any]]) -> dict[str, Any]:
        first = mains[0]
        status = "completed" if is_completed(rec) else (rec.get("status") or "planned")
        row = {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
            "kind": "workout",
            "status": status,
            "restReason": "",
            "trackId": first["trackId"],
            "trackName": first["trackName"],
            "scheduledVideoId": first["scheduledVideoId"],
            # Courses are not attached to dates, so a day cannot be "overridden".
            # Only a 自定义主课 row (kind "custom") carries its video on the date.
            "overridden": False,
            "consumesTrack": True,
            "main": first["video"],
            "mains": mains,
            "coursesConsumed": len(mains),
            "extras": extras_view(store, rec.get("extras") or []),
            "extrasOnly": False,
            "completed": is_completed(rec),
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
            "shiftSchedule": True,
        }
        row["displayLabel"] = first["label"]
        return row

    def rest_row(date_str: str, d: date, rec: dict[str, Any],
                 eaten_here: list[dict[str, Any]]) -> dict[str, Any]:
        shift = rec.get("shiftSchedule", True)
        # 加了就算: a rest day carrying 加练 counts as training on its own,
        # no manual 标记完成 needed. Derived here only — the store record and
        # the queue semantics (顺延 / 跳过) stay exactly as they were.
        rest_extras = extras_view(store, rec.get("extras") or [])
        extras_only = bool(rest_extras)
        return {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
            "kind": "rest",
            "status": "rest",
            "restReason": rec.get("restReason") or ("跳过" if shift is False else "休息"),
            "trackId": None,
            "trackName": None,
            "main": None,
            "mains": [],
            "coursesConsumed": 1 if shift is False else 0,
            "consumesTrack": shift is False,
            # 顺延真的吃到了哪一格。空列表 = 什么都没吃（普通休息，或者
            # 队列已经见底的顺延）。`coursesConsumed` 保持原样不动：
            # 它是页面的口径，本期不改 §10 的任何行为。
            "consumedSlots": eaten_here,
            "extras": rest_extras,
            "extrasOnly": extras_only,
            "completed": is_completed(rec) or extras_only,
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
            "shiftSchedule": shift is not False,
        }

    def take_settled(slot: dict[str, Any], date_str: str) -> tuple[str, str]:
        """把已固定记录里的一格当作「刚刚被取出」。index 对不上就大声报错。"""
        nonlocal workout_i
        tid = slot.get("trackId")
        idx = slot.get("index")
        if tid not in cursors:
            cursors[tid] = 0
            queues[tid] = track_queue(tracks.get(tid, {}))
        if idx != cursors[tid]:
            raise SettledHistoryError(
                f"{date_str} 固定下来的是轨道 {tid} 的第 {idx} 格，但已固定区里它前面"
                f"只有 {cursors[tid]} 格——有写路径在固定之后动了课表的已消耗部分")
        cursors[tid] += 1
        workout_i += 1
        if picks_out is not None:
            picks_out.append(tid)
        return tid, slot.get("videoId")

    simulated_one = False
    while d <= end_limit and safety < horizon_days + 50:
        safety += 1
        rec = day_record(store, d)
        date_str = d.isoformat()

        settled = settled_of(rec)
        if settled is not None:
            if simulated_one:
                raise SettledHistoryError(
                    f"{date_str} 已固定，但它前面有没固定的日子——已固定的日子必须"
                    "从开练日起连续")
            kind = settled.get("kind")
            slots = list(settled.get("slots") or [])
            if kind == "workout":
                if not slots:
                    raise SettledHistoryError(f"{date_str} 固定成训练日，却一格课都没记")
                mains = []
                for slot in slots:
                    tid, vid = take_settled(slot, date_str)
                    name = (tracks.get(tid) or {}).get("name") or slot.get("trackName") or tid
                    mains.append(main_entry(store, vid, track_id=tid, track_name=name))
                row = workout_row(date_str, d, rec, mains)
            elif kind == "rest":
                eaten = []
                for slot in slots:
                    tid, vid = take_settled(slot, date_str)
                    eaten.append({"trackId": tid, "videoId": vid})
                row = rest_row(date_str, d, rec, eaten)
            elif kind == "custom":
                row = emit_custom(date_str, d, rec)
            elif kind == "empty":
                # 这一天当初什么都没排出来：轨道全空、模拟在这里收工了。轨道还空着
                # 就照旧收工（与不固定时逐行相同）；后来加了课，**也不许**把课补进
                # 这些已经过去的空日子里——跳过它，从下一天接着排。
                if tracks_exhausted():
                    break
                if rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"):
                    row = emit_custom(date_str, d, rec)
                else:
                    d += timedelta(days=1)
                    continue
            else:
                raise SettledHistoryError(f"{date_str} 固定记录的 kind 认不出来: {kind!r}")
            row["settled"] = True
            row["restored"] = bool(settled.get("restored"))
            row["missed"] = (kind == "workout" and not row.get("completed")
                             and not row["restored"])
            out.append(row)
            d += timedelta(days=1)
            continue
        simulated_one = True

        if is_rest(rec):
            # shiftSchedule True (default): rest freezes queues → later workouts push out.
            # shiftSchedule False: skip one queue slot so the plan does not stretch.
            shift = rec.get("shiftSchedule", True)
            eaten_here: list[dict[str, Any]] = []
            if shift is False and not tracks_exhausted():
                # 顺延吃掉一格却不出任何一行课 —— 走同一个 `take_slot()`，所以
                # `picks_out` 也记得住它。
                #
                # **这一格也必须写进行里**（`consumedSlots`，P4-D）。在那之前，
                # 唯一记着它的是模拟自己的游标；`consuming_slots` 是
                # `for entry in row_mains(row)` 数的，而这一行的 `mains` 是空的
                # ——一次都不循环，计数器不走，于是顺延之后该轨道**所有下标整体
                # 偏早一格**，任何走 `days_ops` 的交换 / 改主课只要目标日在顺延日
                # 之后，改的就是错的那一条（spec §12.1、handoff §8）。
                #
                # 记在一个**新键**里，而不是补 `trackId` / `mains`：那两个键都有
                # 行为挂在上面——`days_ops._consumes_slot` 读 `trackId`，页面按
                # `mains` 决定画不画主课。补它们等于把顺延日变成一个训练日，
                # 而本期要的是「行为一格不变，只是把吃掉的槽位记下来」。
                taken = take_slot()
                if taken is not None:
                    eaten_here.append({"trackId": taken[0], "videoId": taken[1]})
            out.append(rest_row(date_str, d, rec, eaten_here))
            d += timedelta(days=1)
            continue

        # Freestyle / custom main: log the session, leave Track queues untouched
        if is_freestyle_day(rec):
            out.append(emit_custom(date_str, d, rec))
            d += timedelta(days=1)
            continue

        # if all tracks done, stop unless there are future day records with overrides/extras
        if tracks_exhausted():
            if rec.get("mainOverrideVideoId") or rec.get("extras") or rec.get("note"):
                out.append(emit_custom(date_str, d, rec))
                d += timedelta(days=1)
                continue
            break

        # The course is whatever sits in the queue slot. Nothing is pinned to a date
        # any more (see days_ops.normalize_day_pin), so 休息/顺延 can slide the whole
        # program without stranding a video on the day it was parked on.
        # 并课 (courseCount > 1) pulls several in a row — the mirror of 休息, which
        # pulls none: the plan moves earlier instead of later.
        mains = []
        while len(mains) < course_count(rec):
            picked = pull_course()
            if picked is None:
                break
            tid, vid = picked
            mains.append(
                main_entry(
                    store,
                    vid,
                    track_id=tid,
                    track_name=tracks.get(tid, {}).get("name", tid),
                )
            )
        if not mains:
            break

        out.append(workout_row(date_str, d, rec, mains))
        d += timedelta(days=1)

    if cursors_out is not None:
        cursors_out.update(cursors)
    return out


def consumed_total(
    store: dict[str, Any], track_id: str, *, as_of: date | None = None
) -> int:
    """模拟到 ``as_of``（默认今天），这条轨道**整条流水线**上被吃掉了几格。

    下标口径是 ``track_slots()`` 返回的那条流水线（各遍首尾相接、每遍的 ``cursor``
    已经吃掉），所以 ``track_slots(track)[consumed_total:]`` 正好是「还没发出去
    的那些格子」——本期所有编排动作的下界。
    """
    cursors: dict[str, int] = {}
    build_forward_schedule(store, until=as_of or date.today(), cursors_out=cursors)
    return int(cursors.get(track_id, 0))


def consumed_index(
    store: dict[str, Any], track_id: str, *, as_of: date | None = None
) -> int:
    """模拟到 ``as_of``（默认今天），返回**当前这一遍**被吃到第几格。

    「只能改未来」要可执行就得有个精确边界，而 ``cursor`` **不是**那个边界：它是
    模拟的起点。真实库里轨道 A 的 cursor 是 0，模拟却已经吃掉 21 格。

    返回值是 ``open_round()["queue"]`` 上的下标：小于它的位置已经发出去过，只读。
    模拟还没走到当前这一遍时返回这一遍的起点（整遍都还能改），走过头了就是整遍长度。
    """
    track = (store.get("tracks") or {}).get(track_id) or {}
    return index_in_open_round(track, consumed_total(store, track_id, as_of=as_of))


def index_in_open_round(track: dict[str, Any], eaten: int) -> int:
    """`consumed_total` 那个流水线下标 → **可编辑的那一遍**里的下标。

    单独拆出来是因为 `track_progress()` 已经跑过一次模拟了（`cursors_out`），
    没有理由为了同一个数字再跑一次——`consumed_index()` 只是「先跑模拟，
    再调这里」。
    """
    current = open_round(track)
    if current is None:
        return 0
    before = 0
    for rnd in track_rounds(track):
        if rnd is current:
            break
        queue = rnd.get("queue") or []
        before += len(queue) - max(0, min(int(rnd.get("cursor") or 0), len(queue)))
    queue = current.get("queue") or []
    start = max(0, min(int(current.get("cursor") or 0), len(queue)))
    return min(len(queue), start + max(0, eaten - before))


# ---------------------------------------------------------------------------
# 编排（P4-C）—— 每一个动作都只许碰「还没发出去的那截」
# ---------------------------------------------------------------------------


def freeze_order_prefix(store: dict[str, Any], *, as_of: date | None = None) -> list[str]:
    """把「已经发出去的那截轮转」钉下来，写进 ``settings.trackOrderPrefix``。

    **改 ``trackOrder`` 之前必须先调它**，否则改动会往回重写用户的训练记录。
    实测（真实库副本，2026-09-16，64 个已过去的日子）：

        ["B","A"] → ["A","B"]        43 天的主课变了
        ["B","A"] → ["B","A","A"]    41 天
        归档 A（从 order 里拿掉）      42 天
        新导入一个片单（order 长一格） 39 天   ← P4-A 起就有，本期一并堵上

    一个字节的报错都没有：日历每次都从 ``startDate`` 重算，轮转是
    ``order[workout_i % len(order)]``，换了 order 就是换了每一格的归属。

    幂等：order 没变、日记录没变时，再冻一次拿到的是同一串。用户事后把过去某天
    改成休息，前缀会跟着缩短——那一截本来就没发生过，缩短是对的。
    """
    picks: list[str] = []
    build_forward_schedule(store, until=as_of or date.today(), picks_out=picks)
    store.setdefault("settings", {})["trackOrderPrefix"] = picks
    return picks


def set_track_order(
    store: dict[str, Any], order: list[str], *, as_of: date | None = None
) -> list[str]:
    """改 ``settings.trackOrder`` 的**唯一入口**：先冻前缀，再落新顺序。

    这是 ``ensure_track`` 那条「建轨道和进 order 是同一个动作」的姊妹条款。
    绕过它直接 ``settings["trackOrder"] = [...]``（重排、归档、删除、导入新片单
    都会想这么干）就是上面那张表里的 39~43 天。

    允许重复元素：``["A","A","B"]`` 就是「两天 A 一天 B」（spec §7.1），引擎按
    **位置**索引 order，本来就支持。
    """
    freeze_order_prefix(store, as_of=as_of)
    store.setdefault("settings", {})["trackOrder"] = list(order)
    return store["settings"]["trackOrder"]


def set_schedule_mode(
    store: dict[str, Any], mode: str, *, as_of: date | None = None
) -> str:
    """改 ``settings.scheduleMode`` 的**唯一入口**：先冻前缀，再落新值。

    和 ``set_track_order()`` 是同一条理由，不是抄的保险：**取课规则也是轮转的
    一部分**。日历每次从 ``startDate`` 整条重算，`"rotate"` 和 `"sequential"`
    对同一个槽位给的是不同的轨道，所以直接
    ``settings["scheduleMode"] = "sequential"`` 会把早已过去的那些天换成别的课
    ——一个字节的报错都没有，和 spec §7 修订框里那张 39~43 天的表一模一样。

    spec §14.6 写的「和冻结前缀天然兼容，所以不需要迁移」只说对了后半句：
    **不需要迁移是真的**（缺席即 rotate，老 store 逐字节不变），**天然兼容是
    有前提的**——前缀得先存在。而真实库那份快照里根本没有 ``trackOrderPrefix``
    这个键（它是 P4-C 之后才写出来的），所以「换模式」这个动作必须自己把它冻上。

    幂等：连着换两次同一个值，前缀不变（``freeze_order_prefix`` 自己是幂等的）。
    """
    if mode not in SCHEDULE_MODES:
        raise ValueError(f"没有这种排课模式: {mode}")
    freeze_order_prefix(store, as_of=as_of)
    store.setdefault("settings", {})["scheduleMode"] = mode
    return mode


def upcoming_slots(
    track: dict[str, Any], consumed: int
) -> list[tuple[dict[str, Any], int]]:
    """还没发出去的那些格子，按顺序，表示成 ``(那一遍, 该遍 queue 里的下标)``。

    ``consumed`` 是 ``consumed_total()``。返回列表里的每一格都 **>= 已消耗边界**，
    所以删掉它们不会动到日历上任何一个过去的日子。
    """
    out: list[tuple[dict[str, Any], int]] = []
    seen = 0
    for rnd in track_rounds(track):
        queue = rnd.get("queue")
        if not isinstance(queue, list):
            continue
        start = max(0, min(int(rnd.get("cursor") or 0), len(queue)))
        for i in range(start, len(queue)):
            if seen >= consumed:
                out.append((rnd, i))
            seen += 1
    return out


def drop_slots(slots: list[tuple[dict[str, Any], int]]) -> int:
    """把这些格子从各自的 queue 里删掉。**从后往前删**，否则下标边删边错位。"""
    for rnd, i in sorted(slots, key=lambda s: s[1], reverse=True):
        queue = rnd.get("queue") or []
        if 0 <= i < len(queue):
            del queue[i]
    return len(slots)


def current_round(track: dict[str, Any], consumed: int) -> dict[str, Any] | None:
    """模拟此刻站在哪一遍里 —— 拥有下一个待发格子的那一遍。

    **不是** ``open_round()``。真实库的轨道 A 第 1 遍已封存（22 格）而模拟才走到
    第 21 格：站着的是第 1 遍，能编辑的是第 2 遍。「跳到下一遍」要跳的是前者。
    """
    ahead = upcoming_slots(track, consumed)
    if ahead:
        return ahead[0][0]
    rounds = track_rounds(track)
    return rounds[-1] if rounds else None


def build_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = 400,
    until: date | None = None,
) -> list[dict[str, Any]]:
    """整张日历：从开练日起，每一天都是同一种日子（store v6 起）。

    v6 之前这里还拼着一段 ``build_history_rows``：开练日之前那些补录的日子从
    ``tracks[*].history`` 渲染，**不读日记录**，于是点开那几天做的任何操作都不生效。
    v6 把它们并成了普通的日记录（``app/migrations.py`` 的
    ``migrate_history_into_days``），这里就只剩模拟一件事。
    """
    return build_forward_schedule(store, horizon_days=horizon_days, until=until)


def track_progress(store: dict[str, Any], schedule: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """
    每条轨道（课表）的**排课**状态，给计划页的片单卡和片库页用。**不报「练了几遍」**。

    P4-B 到 P5-A2 这里还报过 ``roundCount`` / ``roundNumber`` / ``roundCompletedCount`` /
    ``roundQueueLen`` / ``roundPercent``：把这条课表里打了卡的格子按「遍」切段来数，
    页面显示成「第 N 遍 · x/y」。它默认一个片单的课表里只排这个片单的课，而用户的真实
    数据里不是（FORGE 课表打了卡的 19 格里只有 10 格是 FORGE 视频）。P5-A3 把「练了
    几遍」换成按片单、按视频算（``playlist_progress``），这几个键连同
    ``locate_in_rounds`` 一起删了——留着，迟早又被哪个界面显示成「第 N 遍」。

    ``archived`` / ``consumedCount`` / ``deletable`` 是 P4-C 的编排界面要的：
    哪条轨道还在排期、已经发出去几格、能不能真删。``deletable`` 的判据是
    **一格都没发出去过**，不是「没打过卡」——已经在日历上露过面的轨道一删，那些天
    就算不出课来了（spec §7 的「删轨道（练过的）→ 归档」）。

    ``skippableCount``：「剩下的不排了」（``POST /rounds`` 的 ``skipRemaining``）会去掉
    几节。它只去掉**模拟此刻站着的那一段**（``current_round``）里还没排出去的课，
    不是整条课表剩下的——真实库 FORGE 那一段只剩 2 节，后面还排着 24 节。确认框
    报出这个数，用户才知道点下去去掉的是哪些。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    order = store.get("settings", {}).get("trackOrder", ["B", "A"])
    tracks = store.get("tracks", {})
    eaten: dict[str, int] = {}
    build_forward_schedule(store, until=date.today(), cursors_out=eaten)
    result = {}
    for tid in tracks:
        q = track_queue(tracks[tid])
        name = tracks[tid].get("name", tid)
        next_row = next(
            (
                row
                for row in schedule
                if row.get("trackId") == tid
                and not row.get("completed")
            ),
            None,
        )
        consumed = int(eaten.get(tid, 0))
        standing = current_round(tracks[tid], consumed)
        editable = open_round(tracks[tid])
        editable_from = index_in_open_round(tracks[tid], consumed)
        result[tid] = {
            "id": tid,
            "name": name,
            "queueLen": len(q),
            "next": next_row,
            "archived": bool(tracks[tid].get("archived")),
            "consumedCount": consumed,
            "deletable": not consumed,
            "skippableCount": sum(
                1 for rnd, _ in upcoming_slots(tracks[tid], consumed) if rnd is standing),
            # P4-D 的队列编辑器要的两个数：**哪一段**能编、这一段**从第几格起**
            # 能编。前者是 `open_round`（封存的段不提供编辑入口，spec §7），
            # 后者是 `consumed_index`——页面得把只读的那截画成只读的，不然用户
            # 会以为自己能拖动一节早就练过的课。
            "editableRound": (editable or {}).get("n"),
            "editableFrom": editable_from,
        }
    # preserve order
    ordered = {tid: result[tid] for tid in order if tid in result}
    for tid in result:
        if tid not in ordered:
            ordered[tid] = result[tid]
    return ordered


# ---------------------------------------------------------------------------
# 片单练了几遍（P5-A3）—— 按视频数，不按课表数
# ---------------------------------------------------------------------------


def practiced_counts(schedule: list[dict[str, Any]]) -> dict[str, int]:
    """每个视频练过几次。

    **「练过」= 这一天打了卡**（行上的 ``completed``），数这一天的主课和加练：

    * 从课表排的训练日：那天实际发出的视频（``mains``；已固定的日子照记录出行，
      P5-A 之后改过主课视频的，记录里就是改后的那个）；并课那天每节都算；
    * 自选视频的日子（``kind: custom``）：那个视频；
    * 加练：每一条，id 由 ``extra_video_id`` 解析（``videoId`` / ``id`` / ``url`` / ``title``）。

    判据直接用行上的 ``completed``，**不另造一套**：休息日「加了就算」已经在
    ``rest_row`` 里折进了 ``completed``（``is_completed(rec) or extras_only``）；训练日
    和自选日子要点「标记完成」。周 / 月回顾（``completed_duration_by_day``）用的是
    同一个判据，所以「回顾里算了一次训练」和「进度里算练过」永远是同一批日子。
    """
    counts: dict[str, int] = {}
    for row in schedule:
        if not row.get("completed"):
            continue
        for entry in row_mains(row):
            vid = (entry.get("video") or {}).get("id")
            if vid:
                counts[vid] = counts.get(vid, 0) + 1
        for extra in row.get("extras") or []:
            vid = extra_video_id(extra)
            if vid:
                counts[vid] = counts.get(vid, 0) + 1
    return counts


def _playlist_courses(playlist: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(str(v) for v in (playlist.get("videoIds") or []) if v))


def active_playlist_ids(store: dict[str, Any]) -> list[str]:
    """计划里正在用的片单，按片库里的顺序（导入顺序）。

    **一个片单被计划引用 = 有一条没「不练了」（``archived``）的轨道满足下面任一条**：

    1. 轨道的 ``playlistId`` 指着它；
    2. 轨道课表的任何一段（封存的也算、排出去的也算）里有这个片单的课。

    只认第 1 条不够：真实库「HIIT It Hard」那条轨道的 ``playlistId`` 是 None（P4-B
    迁移按「覆盖率 >= 90%」判，那一刻它课表里的 HIIT 不够 90%），可它排的几乎全是
    HIIT。第 2 条算**整条课表**、不只算还没排出去的，是为了一个片单的最后一节刚排出去、
    却还有几节没练的时候，卡片不在最需要它的时候消失（FORGE Day 10 就是这种课）。

    没有课的空片单不出卡片：它没有「一遍」可言。
    """
    library = store.get("library") or {}
    playlists = library.get("playlists") or {}
    pointed: set[str] = set()
    queued: set[str] = set()
    for track in (store.get("tracks") or {}).values():
        if track.get("archived"):
            continue
        if track.get("playlistId"):
            pointed.add(track["playlistId"])
        for rnd in track_rounds(track):
            queued.update(v for v in (rnd.get("queue") or []) if v)
    out = []
    for pid, playlist in playlists.items():
        courses = _playlist_courses(playlist)
        if not courses:
            continue
        if pid in pointed or any(v in queued for v in courses):
            out.append(pid)
    return out


def playlist_progress(
    store: dict[str, Any], schedule: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """进度卡：每个在用的片单练到第几遍（spec P5 §13）。

    用户定的规则：**一遍 = 片单里每一节都至少练过一次。** 所以

        completedRounds = min(每一节练过的次数)
        round           = completedRounds + 1
        done            = 练过次数 >= round 的节数
        total           = 片单节数（``videoIds`` 去重）

    用户的反例「day 5 连续练了 5 遍，会显示这个 list 练了 5 遍？」——不会：别的节
    只练过一次，``min`` 是 1，显示「第 2 遍 · 1/N」。

    **按视频数，不按课表数。** 一个视频从哪张课表里排出来的、是不是自选的、是不是
    加练，都不影响它算进哪个片单：它在哪个片单的 ``videoIds`` 里就算哪个（在两个片单里
    就两个都算）。

    **每一节都练满时不换显示方式**：``done`` 正好等于 ``total`` 的那一刻，``round``
    已经进到下一遍，所以同一个片单只有「第 N 遍 · x/y」这一种样子；刚练满时是
    「第 N+1 遍 · 0/y」（或者更多——有几节早就多练过）。``completedRounds`` 另外给出，
    页面不重复显示它（它恒等于 ``round - 1``）。

    ``missing``：这一遍还差哪几节，带视频标题。片单的 ``videoIds`` 顺序不一定是
    Day 1..N（真实库 FORGE 是倒的），所以有 ``dayLabel`` 的按它排，没有的保持片单顺序。

    ``name``：有一条在用的轨道从这个片单来（``playlistId`` 指着它）就用轨道名——片单
    标题往往很长，轨道名是用户自己能改的短名；没有就用片单标题。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    counts = practiced_counts(schedule)
    library = store.get("library") or {}
    playlists = library.get("playlists") or {}
    names = {}
    for track in (store.get("tracks") or {}).values():
        pid = track.get("playlistId")
        if pid and not track.get("archived") and pid not in names:
            names[pid] = (track.get("name") or "").strip()

    cards = []
    for pid in active_playlist_ids(store):
        playlist = playlists[pid]
        courses = _playlist_courses(playlist)
        times = [counts.get(v, 0) for v in courses]
        completed_rounds = min(times)
        current = completed_rounds + 1
        done = sum(1 for n in times if n >= current)
        missing = [v for v, n in zip(courses, times) if n < current]
        position = {v: i for i, v in enumerate(courses)}

        def day_key(vid: str) -> tuple[int, int, int]:
            label = (library.get("videos") or {}).get(vid, {}).get("dayLabel")
            try:
                return (0, int(label), position[vid])
            except (TypeError, ValueError):
                return (1, 0, position[vid])

        cards.append({
            "id": pid,
            "name": names.get(pid) or playlist.get("title") or pid,
            "title": playlist.get("title") or pid,
            "round": current,
            "done": done,
            "total": len(courses),
            "percent": round(100 * done / len(courses), 1),
            "completedRounds": completed_rounds,
            "missing": [
                {"id": v, "title": (video_view(store, v) or {}).get("title") or v}
                for v in sorted(missing, key=day_key)
            ],
        })
    return cards


def row_mains(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Main sessions on a day — several when 并课 merged courses into one date."""
    mains = row.get("mains")
    if mains is not None:
        return mains
    main = row.get("main")
    return [{"video": main}] if main else []


def row_consumed_tracks(row: dict[str, Any]) -> list[str]:
    """这一行从轨道队列里吃掉的那些格子，每格一个 ``trackId``，按顺序。

    **数「吃掉了几格」只能用这个，不能用 ``row_mains``**（P4-D 还的那笔债，
    spec §12.1 / handoff §8）。顺延（``shiftSchedule: False``）那天吃掉一格却
    一节课都不出：行是 ``consumesTrack: True`` / ``coursesConsumed: 1``，但
    ``mains`` 是空的。``for entry in row_mains(row)`` 在那里一次都不循环，于是
    该轨道之后的**所有下标整体偏早一格**，走 ``days_ops`` 的交换 / 改主课就会
    改错条目——不报错，只是改错。

    并课那天 ``mains`` 有几节就是吃了几格；自定义主课行一格都不吃。
    """
    if not row.get("consumesTrack", True):
        return []
    mains = row_mains(row)
    if mains:
        return [e["trackId"] for e in mains if e.get("trackId")]
    return [s["trackId"] for s in (row.get("consumedSlots") or []) if s.get("trackId")]


def row_duration_sec(row: dict[str, Any]) -> int:
    secs = 0
    for entry in row_mains(row):
        video = entry.get("video") or {}
        if video.get("durationSec"):
            secs += int(video["durationSec"])
    for ex in row.get("extras") or []:
        if ex.get("durationSec"):
            secs += int(ex["durationSec"])
    return secs


def completed_duration_by_day(
    schedule: list[dict[str, Any]],
) -> dict[str, dict[str, int]]:
    by_day: dict[str, dict[str, int]] = {}
    for row in schedule:
        if not row.get("completed"):
            continue
        # A rest day with 加练 has no main session; a 并课 day has several.
        main_count = len(row_mains(row))
        extras = row.get("extras") or []
        sessions = main_count + len(extras)
        if not sessions:
            continue
        by_day[row["date"]] = {
            "sessions": sessions,
            "mainSessions": main_count,
            "durationSec": row_duration_sec(row),
        }
    return by_day


def _sum_by_day(
    by_day: dict[str, dict[str, int]], start: date, end: date
) -> dict[str, int]:
    sessions = 0
    main_sessions = 0
    duration = 0
    d = start
    while d <= end:
        rec = by_day.get(d.isoformat())
        if rec:
            sessions += rec["sessions"]
            main_sessions += rec["mainSessions"]
            duration += rec["durationSec"]
        d += timedelta(days=1)
    return {
        "sessions": sessions,
        "mainSessions": main_sessions,
        "durationSec": duration,
    }


def duration_in_range(
    store: dict[str, Any],
    start: date,
    end: date,
    schedule: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Inclusive completed-session duration between start and end."""
    if end < start:
        start, end = end, start
    schedule = schedule if schedule is not None else build_schedule(store)
    totals = _sum_by_day(completed_duration_by_day(schedule), start, end)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        **totals,
    }


def review_weeks(
    store: dict[str, Any],
    n: int = 12,
    schedule: list[dict[str, Any]] | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Aggregate completed sessions and duration for last n ISO weeks (Mon-start)."""
    schedule = schedule if schedule is not None else build_schedule(store)
    today = today or date.today()
    by_day = completed_duration_by_day(schedule)
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for i in range(n - 1, -1, -1):
        start = monday - timedelta(days=7 * i)
        end = start + timedelta(days=6)
        totals = _sum_by_day(by_day, start, end)
        weeks.append(
            {
                "weekStart": start.isoformat(),
                "weekEnd": end.isoformat(),
                "label": f"W{n - i}" if i else "今",
                **totals,
            }
        )
    for i, w in enumerate(weeks):
        w["label"] = "今" if i == len(weeks) - 1 else f"W{i + 1}"
    return weeks


def review_months(
    store: dict[str, Any],
    n: int = 12,
    schedule: list[dict[str, Any]] | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Aggregate completed duration for the last n calendar months."""
    schedule = schedule if schedule is not None else build_schedule(store)
    today = today or date.today()
    by_day = completed_duration_by_day(schedule)
    months: list[dict[str, Any]] = []
    y, m = today.year, today.month
    for _ in range(n):
        start = date(y, m, 1)
        if m == 12:
            end = date(y, 12, 31)
        else:
            end = date(y, m + 1, 1) - timedelta(days=1)
        totals = _sum_by_day(by_day, start, end)
        months.append(
            {
                "year": y,
                "month": m,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "label": f"{y}年{m}月",
                **totals,
            }
        )
        if m == 1:
            y, m = y - 1, 12
        else:
            m -= 1
    months.reverse()
    return months


def find_day(schedule: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    return next((r for r in schedule if r["date"] == date_str), None)
