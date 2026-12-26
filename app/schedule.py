"""Derive the calendar: settled days from their records, the future from followed playlists."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from app.plan import is_manual, is_recorded, plan_of, plan_slots, plan_turns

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
    return [ensure_extra_duration(hydrate_extra(store, ex)) for ex in extras or []]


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
    # Bili previews are account-gated. Existing records still hydrate offline.
    from app.providers import bilibili
    if bilibili.matches(url):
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


def short_name(text: str) -> str:
    """一个名字在页面上能占多长：超过 32 个字就截断。**这里没有任何片单名**。

    P6-B 之前这个函数叫 `short_source_name`，开头是一张写死的映射表：标题里有
    `FORGE` 就显示「FORGE」、有 `LEVEL UP` 就显示「Level Up」、有 `HIIT IT HARD`
    就显示「HIIT Hard」。那张表只对原主人当时的三个片单成立——第四个片单
    （PROJECT ROX）和以后导入的任何片单都走截断，于是同一个页面上有的片单有短
    名字、有的没有，而用户一个字都改不了。P6-B 换成片单自己的 `displayName`
    （用户可编辑），表删掉了。
    """
    s = (text or "").strip()
    return s if len(s) <= 32 else s[:29] + "…"


def playlist_display_name(playlist: dict[str, Any] | None) -> str:
    """片单在页面上的名字：用户起的短名字，没起就把 YouTube 全名截断。

    只影响显示：排课、进度、已固定的日子都不读它。
    """
    if not playlist:
        return ""
    return str(playlist.get("displayName") or "").strip() or short_name(
        str(playlist.get("title") or ""))


def playlist_by_title(store: dict[str, Any], title: str) -> dict[str, Any] | None:
    """按 YouTube 全名找片单。视频上的 ``sourceName`` 记的就是导入时那个片单的标题，
    这是从一节课回到它所属片单的唯一线索（片库里的视频不带 ``playlistId`` 的老数据也有）。"""
    if not title:
        return None
    for playlist in ((store or {}).get("library") or {}).get("playlists", {}).values():
        if (playlist.get("title") or "") == title:
            return playlist
    return None


def series_display_name(store: dict[str, Any] | None, video: dict[str, Any] | None) -> str:
    """这节课属于哪个片单——显示用的名字。没有来源就是空串。

    **先认视频自己的 `playlistId`，认不到再退回 `sourceName`**（P7 spec §3.4，还的是
    交接文档 §8 那笔债）。`sourceName` 记的是**导入时那个片单的标题**：片单在
    YouTube 上改了名再重新导入，片单的 `title` 更新了，老视频的 `sourceName` 还是
    旧标题，于是这些课的标签退回「旧标题的截断」，而不是用户起的短名字。而同步
    （P7-A）本来就是「YouTube 上变了」的场合，不先还这笔债，同步只会把它放大。

    **认的是视频自己的字段，不是「在哪个片单的 `videoIds` 里出现过」**——债务表
    那句警告要当真：按 id 去各个片单的 `videoIds` 里搜，会让加练、片库里根本没有
    记录的视频凭空长出一个片单标签，正好盖住「这节课取不到标题」这件事。
    线上 `yt:ptjqXKyhOwY` 就是这种：它在 HIIT 的 `videoIds` 里，片库里没有记录，
    `video_view` 只好现编一个占位（没有 `playlistId`、`sourceName` 是空串），
    于是这里照样返回空串，日历上仍然一眼看得出它取不到标题。

    `playlistId` 指着一个已经从片库里删掉的片单时也退回 `sourceName`：那个 id
    换不出名字，而旧标题至少是句人话。
    """
    playlists = ((store or {}).get("library") or {}).get("playlists") or {}
    pid = str((video or {}).get("playlistId") or "").strip()
    if pid and pid in playlists:
        return playlist_display_name(playlists[pid])

    src = str((video or {}).get("sourceName") or "").strip()
    if not src:
        return ""
    playlist = playlist_by_title(store or {}, src)
    return playlist_display_name(playlist) if playlist is not None else short_name(src)


def main_display_label(row: dict[str, Any], store: dict[str, Any] | None = None) -> str:
    """
    Human label for a schedule row's main session.

    The video's own series wins: a day's course is named after the playlist the *video*
    belongs to, not after where it was drawn from. Fall back to the playlist name
    (for days settled before P6 that is the old track name, kept as a snapshot) only
    when the video carries no series.

    ``store`` 是可选的，因为 `app/legacy_tracks.py`（冻结的旧引擎，只给迁移测试用）
    也调它，而那边没有必要知道片单的短名字。给了 store 就能把 `sourceName` 换成
    用户起的名字。
    """
    main = row.get("main") or {}
    day = main.get("dayLabel")
    day_s = f" Day{day}" if day is not None else ""

    src = series_display_name(store, main)
    if src:
        return f"{src}{day_s}"

    # 这节课是从哪个片单排出来的。**认 id，不认名字**：名字是 P6 之前存下的轨道名
    # 快照（`playlistId` 是 None），那时候没有片单，照原样显示。
    from_list = ((store or {}).get("library") or {}).get("playlists", {}).get(
        row.get("playlistId"))
    name = playlist_display_name(from_list) if from_list is not None else (
        row.get("playlistName") or "").strip()
    if day is not None and name:
        return f"{name}{day_s}"

    title = (main.get("title") or "").strip()
    if title:
        return title[:72]
    return name or "—"


def main_entry(
    store: dict[str, Any],
    video_id: str | None,
    *,
    playlist_id: str | None = None,
    playlist_name: str | None = None,
) -> dict[str, Any]:
    """One main session on a day. A day holds a list of these — usually just one."""
    video = video_view(store, video_id)
    entry = {
        "playlistId": playlist_id,
        "playlistName": playlist_name,
        "video": video,
    }
    entry["label"] = main_display_label(
        {"main": video, "playlistId": playlist_id, "playlistName": playlist_name}, store)
    return entry


def day_record(store: dict[str, Any], d: date) -> dict[str, Any]:
    return store.get("days", {}).get(d.isoformat(), {})


def is_completed(rec: dict[str, Any]) -> bool:
    return bool(rec.get("completed"))


class SettledHistoryError(RuntimeError):
    """已固定的日子形状不对 —— **这是 bug，不是用户数据的一种形状**。

    P5 §5.2 的两条里，P6 只剩一条还有意义：已固定的日子必须从开练日起**连续**。
    另一条「每条轨道已固定的格子从 0 连续」随轨道一起删了（P6 spec §4.4）：排课不再
    有游标，下一节只看练过的记录，已固定区里记着哪一格也就无从校验。

    **不许静默兜底**，所以是 ``RuntimeError``（500），不是 ``ValueError``（400）。
    """


# ---------------------------------------------------------------------------
# 片单：排课顺序、跟练、下一节（P6 spec §4）
# ---------------------------------------------------------------------------


def playlist_courses(playlist: dict[str, Any]) -> list[str]:
    """片单里的节：``videoIds`` 去重，导入顺序。"""
    return list(dict.fromkeys(str(v) for v in (playlist.get("videoIds") or []) if v))


def _day_number(store: dict[str, Any], vid: str) -> int | None:
    label = ((store.get("library") or {}).get("videos") or {}).get(vid, {}).get("dayLabel")
    if isinstance(label, bool):
        return None
    try:
        return int(label)
    except (TypeError, ValueError):
        return None


def manual_order(playlist: dict[str, Any] | None) -> list[str]:
    """用户在片库里排过的顺序（P7 spec §3.3）。没排过就是空列表。

    **整份顺序，不是逐条插队**：一旦保存，这个片单就整份走手动顺序。理由是可解释性
    ——「这个片单我自己排」比「Day 数字和手动顺序混在一起、谁赢看情况」好懂得多，
    而用户的原话正是「我自己排就可以」（spec §5 第 5 条）。
    """
    return [str(v) for v in ((playlist or {}).get("order") or []) if v]


def playlist_sequence(store: dict[str, Any], pid: str, *,
                      include_excluded: bool = False) -> list[str]:
    """一个片单**排课的顺序**（P6 spec §4.1、P7 spec §3.3）。

    ``include_excluded=True`` 把取消勾选的也排进来，位置不变——片库那张勾选清单用它，
    这样清单的顺序和排课的顺序是**同一套**，取消勾选也不会让一节课在清单里跳位置。

    三条规则，从上到下第一条命中的赢：

    0. **用户在片库里手动排过**这个片单（``playlist["order"]``）→ 用手动顺序。
       手动顺序里已经不在片单里的节自动跳过，片单里而手动顺序没提到的节
       （同步之后新接进来的那几节）接在末尾、保持 ``videoIds`` 的先后。
    1. 有 Day 数字的按数字从小到大，数字相同的保持导入顺序；
    2. 没有 Day 数字的排在后面，彼此保持导入顺序；
    3. 一个数字都没有的片单，完全是导入顺序（2 的特例）。

    **官方序号（``playlistIndex``）不是排序依据**，哪怕 P7-A 之后它有值了：
    线上 FORGE 的官方第 1 条是 Day 24（这个片单在 YouTube 上是倒序的），用户已经
    裁定「官方没有顺序」（spec §5 第 5 条）。没手动排过的片单仍然按 Day 数字排，
    P6 那条规则一个字没改。
    """
    playlist = ((store.get("library") or {}).get("playlists") or {}).get(pid) or {}
    excluded = set(playlist.get("excluded") or [])
    courses = playlist_courses(playlist)

    manual = manual_order(playlist)
    if manual:
        known = set(courses)
        ordered = [v for v in dict.fromkeys(manual) if v in known]
        seen = set(ordered)
        ordered += [v for v in courses if v not in seen]
    else:
        def key(item: tuple[int, str]) -> tuple[int, int, int]:
            i, vid = item
            n = _day_number(store, vid)
            return (0, n, i) if n is not None else (1, 0, i)

        ordered = [vid for _i, vid in sorted(enumerate(courses), key=key)]

    return [v for v in ordered if include_excluded or v not in excluded]


def is_following(playlist: dict[str, Any] | None) -> bool:
    return bool((playlist or {}).get("following"))


def playlist_order(store: dict[str, Any]) -> list[str]:
    """参与排课的轮转：``settings.playlistOrder`` 里**跟练中、有课**的那些位置，
    保留重复和先后（``[FORGE, FORGE, HIIT]`` = 两天 FORGE 一天 HIIT）。

    关掉跟练的路由会把它从排列里摘掉；这里再过滤一次，是给手改过的库、半截的写入兜底：
    一个不跟练的片单留在排列里，也不该排出课来。
    """
    playlists = (store.get("library") or {}).get("playlists") or {}
    order = (store.get("settings") or {}).get("playlistOrder") or []
    return [pid for pid in order
            if is_following(playlists.get(pid)) and playlist_sequence(store, pid)]


SCHEDULE_MODES = ("rotate", "sequential")


def schedule_mode(store: dict[str, Any]) -> str:
    """``"rotate"`` 轮流来（缺席或认不出来都是它），``"sequential"`` 一个练完再练下一个。"""
    mode = (store.get("settings") or {}).get("scheduleMode")
    return mode if mode in SCHEDULE_MODES else "rotate"


def round_of(sequence: list[str], counts: dict[str, int]) -> tuple[int, int]:
    """``(当前这一遍, 这一遍已经练过的节数)``，按 P5-A3 的定义：
    当前这一遍 = min(每一节练过的次数) + 1。"""
    if not sequence:
        return 1, 0
    current = min(counts.get(v, 0) for v in sequence) + 1
    return current, sum(1 for v in sequence if counts.get(v, 0) >= current)


def next_course(sequence: list[str], counts: dict[str, int]) -> str | None:
    """下一节 = 按排课顺序，这一遍还没练过的第一节（P6 spec §4.2）。

    这一遍的最后一节练完，``min`` 就 +1，下一次调用自然从第 1 节开始——
    自动进入下一遍（§9 第 3 条）。
    """
    if not sequence:
        return None
    current, _done = round_of(sequence, counts)
    return next(v for v in sequence if counts.get(v, 0) < current)


def count_practised_row(counts: dict[str, int], row: dict[str, Any]) -> None:
    """一行打了卡：它的每一节主课、每一条加练各练过一次（P5-A3 §13.1 的口径）。"""
    if not row.get("completed"):
        return
    for entry in row_mains(row):
        vid = (entry.get("video") or {}).get("id")
        if vid:
            counts[vid] = counts.get(vid, 0) + 1
    for extra in row.get("extras") or []:
        vid = extra_video_id(extra)
        if vid:
            counts[vid] = counts.get(vid, 0) + 1


# 没给 `until` 时，从第一个没固定的日子起往后排多少天。
FUTURE_DAYS = 120


def build_forward_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = FUTURE_DAYS,
    until: date | None = None,
) -> list[dict[str, Any]]:
    """整张日历：从开练日起逐日往后走（P9 spec §2.2）。

    每一天是三种之一：

    * **已写定**（``plan.settled``）：照 ``plan`` 出行，打了卡的计入「练过几次」。
      必须从开练日起连续，否则 ``SettledHistoryError``；
    * **手动**（``plan.manual``）：照 ``plan`` 出行；
    * **没有 plan**：生成器取一节。

    ``turns`` 照 ``plan`` 走（属于日期，不属于课，spec §2.3）；生成的日子每天 1。

    ### 练过几次：按日期消耗（spec §2.2 第 1 条）

    ``counts`` 只记「走到这一天为止」的：已写定、打了卡的主课和加练；没写定的日子上，
    排出来的课、手动行的课、这一天的加练——走到那一天才 +1。

    ### 后面占住的（spec §2.2 第 3、4 条）

    生成一天 D 时，``ahead`` = D 之后手动行里的**自选视频**（``playlistId`` 为空的
    那几格），加上 D 当天及以后没写定日子上的**加练**，都只算推算窗口之内的。取课用
    ``next_course(序列, counts + ahead)``：这一遍还没练、又在后面占着一次的课，D 不抢先
    排它；这一遍剩下的全被占住了，就进下一遍。从片单排出来的那几格（``playlistId`` 有值：
    交换冻结的、并课的、迁移钉住的）**不占**——它们就是生成器当初排在那一天的，后面
    怎么排不该反过来看它们。

    ### 轮到哪个片单

    轮转序号 ``turn`` = 这之前占过的位置数。``"rotate"``：``order[turn % len(order)]``；
    ``"sequential"``：当前这一遍（按 ``counts + ahead`` 算）最小的那个片单，一样小的
    先练这一遍已经开了头的（按 ``counts`` 算，只看已经走过的日子），再一样按排列里的先后。

    没有跟练中的片单时，排到第一个没 plan、也没内容的日子就收工。
    """
    settings = store.get("settings", {})
    start = parse_date(settings.get("startDate") or date.today().isoformat())
    order = playlist_order(store)
    mode = schedule_mode(store)
    playlists = (store.get("library") or {}).get("playlists") or {}
    sequences = {pid: playlist_sequence(store, pid) for pid in dict.fromkeys(order)}

    counts: dict[str, int] = {}
    # (日期, 视频, 是不是加练)：没写定的日子上还没走到的自选视频和加练（见上面「后面占住的」）。
    holds: list[tuple[str, str, bool]] = []
    turn = 0
    out: list[dict[str, Any]] = []
    d = start
    end_limit = until
    simulating = False

    def title_of(pid: str | None) -> str | None:
        if not pid:
            return None
        return (playlists.get(pid) or {}).get("title") or pid

    def ahead_of(ds: str) -> dict[str, int]:
        """生成 ``ds`` 这一天时后面占住的：之后的自选视频、当天及以后的加练。"""
        held: dict[str, int] = {}
        for when, vid, is_extra in holds:
            if when > ds or (is_extra and when == ds):
                held[vid] = held.get(vid, 0) + 1
        return held

    def effective(held: dict[str, int]) -> dict[str, int]:
        return {v: counts.get(v, 0) + held.get(v, 0) for v in set(counts) | set(held)}

    def candidates(held: dict[str, int]) -> str | None:
        if not order:
            return None
        if mode == "sequential":
            first_at = {pid: i for i, pid in reversed(list(enumerate(order)))}
            eff = effective(held)

            def key(pid: str) -> tuple[int, int, int]:
                seq = sequences[pid]
                current, _ = round_of(seq, eff)
                # 「这一遍开了头」只认已经走过的日子：后面占住的不算（P9 spec §2.2）。
                started = any(counts.get(v, 0) >= current for v in seq)
                return (current, 0 if started else 1, first_at[pid])

            return min(dict.fromkeys(order), key=key)
        return order[turn % len(order)]

    def take(ds: str) -> tuple[str, str] | None:
        nonlocal turn
        held = ahead_of(ds)
        pid = candidates(held)
        if pid is None:
            return None
        vid = next_course(sequences[pid], effective(held))
        counts[vid] = counts.get(vid, 0) + 1
        turn += 1
        return pid, vid

    def consume(ds: str, vids: list[str | None]) -> None:
        """走到 ``ds``：这一天的课和加练练过一次，不再算「后面占住的」。"""
        nonlocal holds
        holds = [h for h in holds if h[0] != ds]
        for vid in vids:
            if vid:
                counts[vid] = counts.get(vid, 0) + 1

    def base(date_str: str, d: date, _rec: dict[str, Any]) -> dict[str, Any]:
        return {
            "date": date_str,
            "dateLabel": fmt_date_cn(d),
        }

    def tail(rec: dict[str, Any], extras: list[dict[str, Any]], completed: bool) -> dict[str, Any]:
        return {
            "extras": extras,
            "completed": completed,
            "completedAt": rec.get("completedAt"),
            "note": rec.get("note") or "",
        }

    def status_of(rec: dict[str, Any]) -> str:
        return "completed" if is_completed(rec) else "planned"

    def custom_row(date_str: str, d: date, rec: dict[str, Any],
                   slots: list[dict[str, Any]], turns: int) -> dict[str, Any]:
        mains = []
        for slot in slots:
            pid = slot.get("playlistId")
            if video_view(store, slot.get("videoId")) is None:
                continue
            mains.append(main_entry(store, slot.get("videoId"), playlist_id=pid,
                                    playlist_name=title_of(pid) if pid else None))
        main = mains[0]["video"] if mains else None
        row = {
            **base(date_str, d, rec),
            "kind": "custom",
            "status": status_of(rec),
            "restReason": "",
            "playlistId": None,
            "playlistName": None,
            "overridden": True,
            "main": main,
            "mains": mains,
            "extrasOnly": False,
            "turns": turns,
            **tail(rec, extras_view(store, rec.get("extras") or []), is_completed(rec)),
        }
        row["displayLabel"] = main_display_label(row, store)
        return row

    # 训练日 / 休息日的行形状各只有一份：生成的和照 plan 出的必须逐键相同。
    def workout_row(date_str: str, d: date, rec: dict[str, Any],
                    mains: list[dict[str, Any]], turns: int) -> dict[str, Any]:
        first = mains[0]
        row = {
            **base(date_str, d, rec),
            "kind": "workout",
            "status": status_of(rec),
            "restReason": "",
            "playlistId": first["playlistId"],
            "playlistName": first["playlistName"],
            "overridden": False,
            "main": first["video"],
            "mains": mains,
            "extrasOnly": False,
            "turns": turns,
            **tail(rec, extras_view(store, rec.get("extras") or []), is_completed(rec)),
        }
        row["displayLabel"] = first["label"]
        return row

    def rest_row(date_str: str, d: date, rec: dict[str, Any], reason: str | None,
                 turns: int) -> dict[str, Any]:
        # 加了就算：休息日有加练，不用点「标记完成」也算练过（P4 起的口径）。
        extras = extras_view(store, rec.get("extras") or [])
        return {
            **base(date_str, d, rec),
            "kind": "rest",
            "status": "rest",
            "restReason": reason or "休息",
            "playlistId": None,
            "playlistName": None,
            "main": None,
            "mains": [],
            "extrasOnly": bool(extras),
            "turns": turns,
            **tail(rec, extras, is_completed(rec) or bool(extras)),
        }

    def has_content(rec: dict[str, Any], plan: dict[str, Any] | None) -> bool:
        return bool((plan and plan_slots(plan)) or rec.get("extras") or rec.get("note"))

    def plan_row(date_str: str, d: date, rec: dict[str, Any], plan: dict[str, Any],
                 turns: int) -> dict[str, Any]:
        kind = plan.get("kind")
        slots = plan_slots(plan)
        if kind == "rest":
            return rest_row(date_str, d, rec, plan.get("restReason"), turns)
        if kind == "custom":
            return custom_row(date_str, d, rec, slots, turns)
        if kind == "workout":
            if not slots:
                raise SettledHistoryError(f"{date_str} 是训练日，却一节课都没记")
            mains = []
            for slot in slots:
                pid = slot.get("playlistId")
                # P6 之前写定的记录没有 playlistId，只有 trackName（轨道名快照）。
                name = title_of(pid) if pid else (slot.get("trackName") or None)
                mains.append(main_entry(store, slot.get("videoId"),
                                        playlist_id=pid, playlist_name=name))
            return workout_row(date_str, d, rec, mains, turns)
        raise SettledHistoryError(f"{date_str} 的 plan.kind 认不出来: {kind!r}")

    def start_simulating(d0: date) -> None:
        """第一个没写定的日子：定下推算到哪天，记下窗口里后面占住的那些。"""
        nonlocal end_limit
        if end_limit is None:
            end_limit = d0 + timedelta(days=horizon_days)
        lo, hi = d0.isoformat(), end_limit.isoformat()
        for ds, rec in sorted((store.get("days") or {}).items()):
            if not (lo <= ds <= hi) or is_recorded(rec):
                continue
            plan = plan_of(rec) if is_manual(rec) else None
            if plan is not None and plan.get("kind") in ("workout", "custom"):
                for slot in plan_slots(plan):
                    if slot.get("playlistId") is None and slot.get("videoId"):
                        holds.append((ds, slot["videoId"], False))
            for extra in rec.get("extras") or []:
                vid = extra_video_id(extra)
                if vid:
                    holds.append((ds, vid, True))

    while end_limit is None or d <= end_limit:
        if until is not None and d > until:
            break
        rec = day_record(store, d)
        date_str = d.isoformat()
        plan = plan_of(rec)

        if is_recorded(rec):
            if simulating:
                raise SettledHistoryError(
                    f"{date_str} 已固定，但它前面有没固定的日子——已固定的日子必须"
                    "从开练日起连续")
            turns = plan_turns(plan)
            if plan.get("kind") == "empty":
                # 这一天当初什么都没排出来。后来有了课，**也不许**补进这些已经过去的
                # 空日子里；现在也没课的话，和当初一样在这里收工。
                if not order:
                    break
                if not has_content(rec, plan):
                    turn += turns
                    d += timedelta(days=1)
                    continue
                row = custom_row(date_str, d, rec, plan_slots(plan), turns)
            else:
                row = plan_row(date_str, d, rec, plan, turns)
            turn += turns
            row["settled"] = True
            count_practised_row(counts, row)
            out.append(row)
            d += timedelta(days=1)
            continue

        if not simulating:
            simulating = True
            start_simulating(d)
            if d > end_limit:
                break

        extras = [extra_video_id(e) for e in rec.get("extras") or []]
        if is_manual(rec) and plan.get("kind") != "empty":
            turns = plan_turns(plan)
            turn += turns
            row = plan_row(date_str, d, rec, plan, turns)
            consume(date_str, [s.get("videoId") for s in plan_slots(plan)] + extras)
            out.append(row)
        elif not order:
            if not has_content(rec, None):
                break
            consume(date_str, extras)
            out.append(custom_row(date_str, d, rec, [], 0))
        else:
            picked = take(date_str)
            if picked is None:
                break
            pid, vid = picked
            consume(date_str, extras)
            mains = [main_entry(store, vid, playlist_id=pid, playlist_name=title_of(pid))]
            out.append(workout_row(date_str, d, rec, mains, 1))
        d += timedelta(days=1)

    return out


def build_schedule(
    store: dict[str, Any],
    *,
    horizon_days: int = FUTURE_DAYS,
    until: date | None = None,
) -> list[dict[str, Any]]:
    """整张日历。见 ``build_forward_schedule``。"""
    return build_forward_schedule(store, horizon_days=horizon_days, until=until)


def practiced_counts(schedule: list[dict[str, Any]]) -> dict[str, int]:
    """每个视频练过几次（P5-A3）。

    **「练过」= 这一天打了卡**（行上的 ``completed``），数这一天的主课和加练。判据直接用
    行上的 ``completed``：休息日「加了就算」已经折进去了；训练日和自选视频的日子要打卡。
    周 / 月回顾（``completed_duration_by_day``）用的是同一个判据。
    """
    counts: dict[str, int] = {}
    for row in schedule:
        count_practised_row(counts, row)
    return counts


def following_playlist_ids(store: dict[str, Any]) -> list[str]:
    """跟练中的片单，按片库里的顺序。"""
    playlists = (store.get("library") or {}).get("playlists") or {}
    return [pid for pid, pl in playlists.items() if is_following(pl)]


def playlist_progress(
    store: dict[str, Any], schedule: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """每个片单练到第几遍（P5-A3 §13 的规则，P6 起按片单、不再经过轨道）。

    **一遍 = 片单里（勾选的）每一节都至少练过一次**::

        completedRounds = min(每一节练过的次数)
        round           = completedRounds + 1
        done            = 练过次数 >= round 的节数
        total           = 参与排课的节数（去重、去掉取消勾选的）

    片库里有课的片单**每个都出一张**，``following`` 标明跟没跟练：首页只显示跟练中的
    （「跟练中的片单进度」），片库页每个都显示——关掉跟练，练过的记录不会消失。

    ``missing``：这一遍还差哪几节，按排课顺序（``playlist_sequence``）。

    ``courses``：**片库那张勾选清单**（P6-B，spec §5）——这个片单的每一节，按排课
    顺序，取消勾选的也在里面，各自带着 ``excluded`` / ``titleMissing`` / ``practiced``。
    它和 ``total`` 共一套顺序和一套「练过几次」，页面不用自己再算一遍。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    counts = practiced_counts(schedule)
    library = store.get("library") or {}
    playlists = library.get("playlists") or {}

    cards = []
    for pid, playlist in playlists.items():
        sequence = playlist_sequence(store, pid)
        if not sequence:
            continue
        excluded = set(playlist.get("excluded") or [])
        times = [counts.get(v, 0) for v in sequence]
        completed_rounds = min(times)
        current = completed_rounds + 1
        done = sum(1 for n in times if n >= current)
        everything = playlist_sequence(store, pid, include_excluded=True)
        cards.append({
            "id": pid,
            "name": playlist_display_name(playlist) or pid,
            "title": playlist.get("title") or pid,
            "displayName": str(playlist.get("displayName") or "").strip(),
            "following": is_following(playlist),
            # P7-A：片库那张清单要能说「这个片单我自己排过」，以及「上次检查是什么
            # 时候、改了什么 / 为什么失败」（spec §3.3、§3.5 ③）。两个都只影响显示。
            "manualOrder": bool(manual_order(playlist)),
            "lastSync": playlist.get("lastSync") or None,
            "round": current,
            "done": done,
            "total": len(sequence),
            "totalCourses": len(everything),
            "percent": round(100 * done / len(sequence), 1),
            "completedRounds": completed_rounds,
            "missing": [
                {"id": v, "title": course_title(store, v) or v}
                for v, n in zip(sequence, times) if n < current
            ],
            "courses": [
                {
                    "id": v,
                    "title": course_title(store, v) or "",
                    "titleMissing": course_title(store, v) is None,
                    "dayLabel": _day_number(store, v),
                    "excluded": v in excluded,
                    "practiced": counts.get(v, 0),
                }
                for v in everything
            ],
        })
    return cards


def course_title(store: dict[str, Any], vid: str) -> str | None:
    """这节课的标题，``None`` = **取不到**。

    取不到有两种：片库里根本没有这个视频的记录（`video_view` 只好拿 id 当标题），
    或者有记录但标题是空的。两种都是同一件事——YouTube 不肯给标题，多半这个视频
    已经删除或设为私享。线上 HIIT IT HARD 的第一节（`yt:ptjqXKyhOwY`）就是前一种，
    而它照样会被排到课上，所以片库里必须标出来（spec §5）。
    """
    video = ((store.get("library") or {}).get("videos") or {}).get(vid) or {}
    title = str(video.get("title") or "").strip()
    return title or None


def today_stats(store: dict[str, Any],
                schedule: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """首页那三个数。**三个都只说「跟练 + 一遍」这套模型里有意义的事**：

    * ``remainingThisRound`` —— 跟练中的片单里，这一遍还没练过的节数合计；
    * ``practicedCourses`` —— 打过卡的日子上一共练了多少节主课；
    * ``practicedExtras`` —— 打过卡的日子上一共做了多少次加练。

    P6-B 之前这三格是「计划总节数 / 已完成主课 / 加练次数」，三个都不可解释：

    1. 「计划总节数」数的是**整个渲染窗口**（已固定的过去 + 往后 120 天）里的课。
       线上是 158/162，窗口多长它就多大，和用户练到哪了没有关系。
    2. 「已完成主课」只数 ``kind == "workout"`` 的行，**改过主课视频的日子一节都不算**
       ——线上有 16 天是这么练的（P5 spec §12.4 也记过这个数字变化）。
    3. 「加练次数」数的是整个窗口里的加练，**连还没到的日子上预先写好的加练都算**。

    这里的两个「练过」和进度卡、下一节用的是同一套口径（``practiced_counts``：
    行上 ``completed`` 为真的那一天，数它的主课和加练），所以三个数彼此对得上。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    cards = playlist_progress(store, schedule)
    done = [row for row in schedule if row.get("completed")]
    return {
        "remainingThisRound": sum(c["total"] - c["done"] for c in cards if c["following"]),
        "practicedCourses": sum(len(row_mains(row)) for row in done),
        "practicedExtras": sum(len(row.get("extras") or []) for row in done),
    }


# ---------------------------------------------------------------------------
# 跟练开关与排列（P6 spec §4.3）。改的都是「从第一个没固定的日子起」怎么排：
# 已固定的日子读记录，这里改什么都够不着它们。
# ---------------------------------------------------------------------------


def set_following(store: dict[str, Any], pid: str, following: bool) -> None:
    """打开跟练：加到排列末尾（已经在里面就不再加）；关掉：从排列里去掉它的**所有**位置。"""
    playlist = store["library"]["playlists"][pid]
    playlist["following"] = bool(following)
    settings = store.setdefault("settings", {})
    order = list(settings.get("playlistOrder") or [])
    if following:
        if pid not in order:
            order.append(pid)
    else:
        order = [p for p in order if p != pid]
    settings["playlistOrder"] = order


def row_mains(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Main sessions on a day — several when 并课 merged courses into one date."""
    mains = row.get("mains")
    if mains is not None:
        return mains
    main = row.get("main")
    return [{"video": main}] if main else []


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


# ---------------------------------------------------------------------------
# 回顾页那四样（P7-B，P7 spec §4.1）。**都从 `days` 现算，服务端算好放进 payload**：
# 前端自己再算一遍一定会和这里漂开（`PROVIDERS` 表、短名字映射表都是这么漂的）。
#
# 「练过」只有一个判据，就是上面 `completed_duration_by_day`：周 / 月柱状图、区间总
# 时长、进度卡（`practiced_counts`）用的都是它。所以休息日有加练算练过（`rest_row`
# 把「加了就算」折进了 `completed`），打了卡却一节课都没有的日子不算。
#
# **今天既不算练过、也不算断了**：这一天还没过完。今天真练了它就进当前连续（练了是
# 事实），没练不算断（还不是事实）。
# ---------------------------------------------------------------------------


def _practice_days(
    schedule: list[dict[str, Any]], today: date | None = None
) -> list[str]:
    """真的练了的日子，按日期。`today` 之后的一概不算。"""
    end = (today or date.today()).isoformat()
    return sorted(d for d in completed_duration_by_day(schedule) if d <= end)


def _runs(days: list[str]) -> list[list[str]]:
    """把日期切成一段段连着的。"""
    out: list[list[str]] = []
    for s in days:
        d = parse_date(s)
        if out and parse_date(out[-1][-1]) + timedelta(days=1) == d:
            out[-1].append(s)
        else:
            out.append([s])
    return out


def _span(run: list[str] | None) -> dict[str, Any]:
    if not run:
        return {"days": 0, "start": None, "end": None}
    return {"days": len(run), "start": run[0], "end": run[-1]}


def review_streaks(
    schedule: list[dict[str, Any]], today: date | None = None
) -> dict[str, Any]:
    """连着练了几天：当前一段 + 历史最长（spec §4.1 第 1 条）。

    **休息算断**（用户裁定 2026-09-22）：只看有没有真的练，主动点「休息」的日子
    也会清零。所以这个数字经常是 1 或 2 ——**它不是一个需要「保住」的东西**
    （spec §4.1 原话），页面上按事实写，别做成打卡游戏。

    「当前」= 到今天或昨天为止的那一段。今天还没过完，所以今天没练不算断了；
    昨天也没练，当前就是 0（那一段已经结束，它只在「最长」里留着）。
    """
    today = today or date.today()
    days = _practice_days(schedule, today)
    runs = _runs(days)
    live = {today.isoformat(), (today - timedelta(days=1)).isoformat()}
    current = runs[-1] if runs and runs[-1][-1] in live else None
    return {
        "current": _span(current),
        "longest": _span(max(runs, key=len) if runs else None),
        "practiceDays": len(days),
        "firstDay": days[0] if days else None,
        "lastDay": days[-1] if days else None,
    }


def review_gaps(
    schedule: list[dict[str, Any]], today: date | None = None
) -> list[dict[str, Any]]:
    """哪几段断了：连着没练的日子，新→旧（spec §4.1 第 4 条）。

    窗口是**第一次练到昨天**：开练之前没有「断」可言，今天还没过完。所以今天没练
    不会凭空多出一段。挨着昨天的那一段 ``open`` = True —— 它还没结束。

    ``restDays`` 是这一段里主动点了休息的天数；差额是没记录的日子（线上
    2026-07-23 就是一天：迁移 v6 写下的已固定空日子，日历上根本没有它）。
    """
    today = today or date.today()
    days = _practice_days(schedule, today)
    if not days:
        return []
    practised = set(days)
    rests = {row["date"] for row in schedule if row.get("kind") == "rest"}
    gaps: list[dict[str, Any]] = []
    run: list[str] = []
    d = parse_date(days[0])
    last = today - timedelta(days=1)
    while d <= last:
        s = d.isoformat()
        if s in practised:
            if run:
                gaps.append(run)
                run = []
        else:
            run.append(s)
        d += timedelta(days=1)
    if run:
        gaps.append(run)
    out = [
        {
            "start": g[0],
            "end": g[-1],
            "days": len(g),
            "restDays": sum(1 for s in g if s in rests),
            "open": g[-1] == last.isoformat(),
        }
        for g in gaps
    ]
    out.reverse()
    return out


def review_playlists(
    store: dict[str, Any], schedule: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """每个片单练了多少（spec §4.1 第 2 条）。

    **第几遍、x/y 直接取 `playlist_progress`，不另算一遍**（spec 点名：「和首页进度卡
    同一套算法，不要再写一份」）。这里只加三个它没有的合计：

    * ``sessions`` —— 这个片单的课一共练过多少次（同一节练两遍算两次）；
    * ``courses``  —— 练过的节数（去重）；
    * ``durationSec`` —— 那些次数 × 各自的时长。

    三个都只数**参与排课的节**（`playlist_sequence`，取消勾选的不算），和
    ``total`` / ``done`` 共一套范围：取消勾选的节不在 ``total`` 里，那它也不该
    出现在时长里，否则同一张卡上的数彼此对不上。线上四个片单的 ``excluded`` 里
    一节都没练过，所以这个选择今天看不见。

    出现在列表里的是**跟练中的 + 练过的**；导入了没跟练也没练过的不出现。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    counts = practiced_counts(schedule)
    videos = (store.get("library") or {}).get("videos") or {}
    rows = []
    for card in playlist_progress(store, schedule):
        sequence = playlist_sequence(store, card["id"])
        times = [counts.get(v, 0) for v in sequence]
        sessions = sum(times)
        if not sessions and not card["following"]:
            continue
        rows.append({
            **{k: card[k] for k in (
                "id", "name", "title", "displayName", "following",
                "round", "done", "total", "percent", "completedRounds")},
            "sessions": sessions,
            "courses": sum(1 for n in times if n),
            "durationSec": sum(
                n * int((videos.get(v) or {}).get("durationSec") or 0)
                for v, n in zip(sequence, times)
            ),
        })
    rows.sort(key=lambda r: not r["following"])   # 跟练中的排前面，其余保持片库顺序
    return rows


def review_rounds(
    store: dict[str, Any], schedule: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """一遍用了多久：每练满一遍，记它从哪天到哪天（spec §4.1 第 3 条）。

    判定哪天练满照 **P5-A3 的定义**（片单里每一节都至少练过一次）：逐日累加
    「练过几次」，``min(每一节)`` 从 N-1 变成 N 的那一天，就是第 N 遍练满的日子。
    这和 `playlist_progress` 的 ``completedRounds`` 是同一个 ``min``，所以列表长度
    恒等于卡片上的 ``completedRounds``。

    一遍的**起点** = 这一遍第一次练到这个片单的那天（不是上一遍结束的第二天）：
    中间隔的那几天没练这个片单，算进「用了多久」只会让这个数说谎。``days`` 是起止
    之间的日历天数（含两端），``practiceDays`` 是其中真的练了这个片单的天数。

    **按今天的片单判定**：节数用今天的 `playlist_sequence`。片单同步之后加了 / 删了
    节，过去那几遍会按新的节数重算——和进度卡一样（`playlist_progress` 也是按今天
    的片单数 `done`/`total`），一个片单只有一套「一遍是哪些节」。

    新→旧，和「训练记录」那一页同一个方向。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    daily: list[tuple[str, dict[str, int]]] = []
    for row in schedule:
        counts: dict[str, int] = {}
        count_practised_row(counts, row)
        if counts:
            daily.append((row["date"], counts))

    out: list[dict[str, Any]] = []
    playlists = (store.get("library") or {}).get("playlists") or {}
    for pid, playlist in playlists.items():
        sequence = playlist_sequence(store, pid)
        if not sequence:
            continue
        members = set(sequence)
        running: dict[str, int] = {}
        completed = 0
        start: str | None = None
        practice_days = 0
        for day, counts in daily:
            touched = False
            for vid, n in counts.items():
                if vid in members:
                    running[vid] = running.get(vid, 0) + n
                    touched = True
            if touched:
                start = start or day
                practice_days += 1
            while min(running.get(v, 0) for v in sequence) > completed:
                completed += 1
                out.append({
                    "playlistId": pid,
                    "name": playlist_display_name(playlist) or pid,
                    "round": completed,
                    "start": start,
                    "end": day,
                    "days": (parse_date(day) - parse_date(start)).days + 1,
                    "practiceDays": practice_days,
                })
                start, practice_days = None, 0
    out.sort(key=lambda r: (r["end"], r["round"]), reverse=True)
    return out


def review_stats(
    store: dict[str, Any],
    schedule: list[dict[str, Any]] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """回顾页新加的四样，一次算完（`/api/state` 的 ``reviewStats``）。

    **服务端算好**，前端只负责画。别在页面上再算一份——见本节开头的注释。
    """
    schedule = schedule if schedule is not None else build_schedule(store)
    today = today or date.today()
    return {
        "today": today.isoformat(),
        "streaks": review_streaks(schedule, today),
        "playlists": review_playlists(store, schedule),
        "rounds": review_rounds(store, schedule),
        "gaps": review_gaps(schedule, today),
    }


def find_day(schedule: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    return next((r for r in schedule if r["date"] == date_str), None)
