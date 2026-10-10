"""Day-level operations: extras, swapping two days, changing a day's course."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.api.schemas import MAX_COURSE_COUNT
from app.models import ensure_day
from app.keywords import refine_keywords
from app.settle import SettledDayError, is_settled
from app.schedule import (
    build_schedule,
    extra_video_id,
    fetch_and_fill_extra,
    find_day,
    hydrate_extra,
    ensure_extra_duration,
    parse_date,
)
from app.legacy_schedule import extra_turns, settled_turns  # 临时：Task 6 删掉


class DuplicateExtra(ValueError):
    pass


def _refuse_the_days_own_main(store: dict[str, Any], date_str: str, vid: str | None,
                              row: dict[str, Any] | None = None) -> None:
    """加练不许是这一天自己的主课（任意一节）。

    未来日子上的加练会被引擎先占住（``start_simulating``），于是这一天的主课被换成下一节：
    用户想「这节再练一遍」，结果主课悄悄变了。``row`` 不给就现算一遍日历。
    """
    if not vid:
        return
    if row is None:
        row = find_day(build_schedule(store), date_str)
    mains = {(m.get("video") or {}).get("id") for m in (row or {}).get("mains") or []}
    if vid in mains:
        raise DuplicateExtra("这节课就是这天的主课")


def replace_day_extras(store: dict[str, Any], extras: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Replace extras with library/title hydration only — never hit YouTube."""
    return [ensure_extra_duration(hydrate_extra(store, ex)) for ex in extras or []]


def give_back_extra_turns(day: dict[str, Any], previous: list[dict[str, Any]] | None,
                          date_str: str) -> None:
    """整份替换加练之后，对一遍占位加练（``takesTurn``）的账。

    ``takesTurn`` 只有 ``train_with_previous_day`` 能写上：新列表里一条加练要保住它，
    原来的列表里就得有一条同一个视频、带着它的；凭空多出来的一律摘掉。前端删加练发的是
    整份列表（每条都原样带着 ``takesTurn``），所以正常删除走到这里只会「少」不会「多」。

    少掉的那几条，还回它们带走的轮转位：没固定的日子什么都不用做（引擎每次重推都现数）；
    **已固定的今天** ``settled.turns`` 照记录走，得在这里减掉，减到 0 为止。

    **真正过去的日子不还**（P5「过去不许改写」）：在那天删掉这条加练，改的是「那天练了
    什么」的记录，照样允许；但那天在轮转里占了几个位置是历史，``settled.turns`` 一格
    不动——减了它，今天以后整张日历错一位，界面上没有任何办法恢复。和 P8 的
    ``_can_recount`` 同一条边：今天在明天到来之前都还在发生，过去不是。
    """
    owed: dict[str, int] = {}
    for e in previous or []:
        if isinstance(e, dict) and e.get("takesTurn"):
            vid = extra_video_id(e) or ""
            owed[vid] = owed.get(vid, 0) + 1
    for e in day.get("extras") or []:
        if not e.get("takesTurn"):
            continue
        vid = extra_video_id(e) or ""
        if owed.get(vid):
            owed[vid] -= 1
        else:
            e.pop("takesTurn", None)
    released = sum(owed.values())
    settled = day.get("settled")
    if released and isinstance(settled, dict) and date_str == date.today().isoformat():
        settled["turns"] = max(0, settled_turns(settled) - released)


def add_day_extra(store: dict[str, Any], date_str: str, extra: dict[str, Any] | None) -> dict[str, Any]:
    """Fetch metadata, reject the same video twice on one day, then append."""
    day = ensure_day(store, date_str)
    filled = fetch_and_fill_extra(store, extra)
    title = (filled.get("title") or "").strip()
    if title and not _looks_like_url_title(title) and not filled.get("keywords"):
        filled["keywords"] = refine_keywords(title)
    # 轮转位只能由「放在前一天训练」带过来（`give_back_extra_turns`），手动加的加练不占。
    filled.pop("takesTurn", None)
    vid = extra_video_id(filled)
    if vid:
        for existing in day.get("extras") or []:
            if extra_video_id(existing) == vid:
                raise DuplicateExtra("该视频已加练")
        # 只管没固定的日子：已固定的日子主课照记录出，加练换不掉它；在过去的记录上补一条
        # 「这节又练了一遍」是 P5 §6 允许的。
        if not is_settled(store, date_str):
            _refuse_the_days_own_main(store, date_str, vid)
    day.setdefault("extras", []).append(filled)
    if vid and filled.get("title") and not _looks_like_url_title(filled.get("title")):
        lib = store.setdefault("library", {}).setdefault("videos", {})
        known = vid in lib
        prev = lib.get(vid, {})
        lib[vid] = {
            **prev,
            "id": vid,
            "title": filled.get("title") or prev.get("title"),
            # 片库里已有的视频：来源和链接是导入时定下的，加练不许改写（N4）。`sourceName`
            # 决定每一行的标签（`schedule.main_display_label`），盖成「加练」的话，这个视频
            # 排过的过去每一天都会从「A Day1」变成「加练 Day1」——P5「过去不许改写」。
            # `playlistId` 不在下面列出，`**prev` 原样带着。只有片库里原本没有这个视频，
            # 才用加练带来的值、用「加练」兜底。
            "url": prev.get("url") if known and prev.get("url") else (
                filled.get("url") or prev.get("url")),
            "durationSec": filled.get("durationSec")
            if filled.get("durationSec") is not None
            else prev.get("durationSec"),
            "keywords": filled.get("keywords") or prev.get("keywords") or [],
            "dayLabel": filled.get("dayLabel")
            if filled.get("dayLabel") is not None
            else prev.get("dayLabel"),
            "sourceName": (prev.get("sourceName") or "") if known else (
                filled.get("sourceName") or "加练"),
        }
    return filled


def _looks_like_url_title(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    t = value.strip().lower()
    from app.providers import looks_like_url

    return looks_like_url(value)


# 交换时跟着「课」一起走的日记录字段：它们说的是「这一天练什么、练没练」。
# 加练和备注属于日期，不动。
_SWAP_KEYS = ("status", "restReason", "mainOverrideVideoId", "takesTurn",
              "courseCount", "completed", "completedAt")


def _content(row: dict[str, Any] | None, rec: dict[str, Any]) -> dict[str, Any]:
    """这一天此刻显示的是什么，写成一份可以原样搬到另一天的日记录字段。

    * 休息：休息本身（和它的理由）；
    * 有主课（排出来的、改过主课视频的）：**把那节课写成改主课视频**；
    * 什么都没有（日历在这之前就收工了）：一个普通的日子。
    """
    moved = {"completed": bool(rec.get("completed")), "completedAt": rec.get("completedAt")}
    if row and row.get("kind") == "rest":
        return {**moved, "status": "rest", "restReason": rec.get("restReason") or "休息"}
    video = (row or {}).get("main") or {}
    if video.get("id"):
        return {**moved, "status": "completed" if moved["completed"] else "planned",
                "mainOverrideVideoId": video["id"]}
    return {**moved, "status": "completed" if moved["completed"] else "planned"}


def _put(store: dict[str, Any], date_str: str, content: dict[str, Any],
         takes_turn: bool) -> None:
    day = ensure_day(store, date_str)
    for key in _SWAP_KEYS:
        day.pop(key, None)
    day.setdefault("restReason", "")
    day.setdefault("mainOverrideVideoId", None)
    day.update(content)
    if takes_turn and (content.get("status") == "rest" or content.get("mainOverrideVideoId")):
        day["takesTurn"] = True


def swap_days(store: dict[str, Any], date_a: str, date_b: str) -> dict[str, Any]:
    """两天的课互换（P6 spec §4.5：「等于给两天各『改主课视频』一次」）。

    每一天此刻显示的东西（一节课，或者休息）原样写到另一天去：课写成那一天的改主课视频，
    所以它在别的日子上不会再被排到；休息就是休息。

    **和「改主课视频」按钮有一处不同：每一天在轮转里占不占位置，交换前后不变**
    （``takesTurn``）。spec 那句「等于给两天各改主课视频一次」照字面做，两天都不占位置：
    实测 ``[A, B]`` 里交换 A 隔一天的两节课，中间那天的 B 会变成 A，之后每一天都错开两位。
    位置留在日子上，两天之间、之后的每一天都一节不变（``tests/test_follow_playlists.py``）。
    一个排了课的日子换来休息，就是一个「占着轮转位置的休息」——课没有丢（下一节只看练过的
    记录），丢的只是这一天的轮次，和交换之前一样。

    并了课的日子不许换（「两节换一节」没有唯一的意思，先拆开）；已固定的日子不许换（P5 §6）。
    加练不跟着课走；「放在前一天训练」挪来的占位加练（``takesTurn``）连同它占的那一位
    也留在日期上，所以 ``takesTurn`` 只看这一天的课本身占不占位置。

    **交换借用「改主课视频」来表示，是债不是设计**：它让两天从「算出来的」变成
    「钉死的」，任何「整体前移 / 后移」的功能都得为它多写一份实现。
    见 `docs/plans/2026-09-25-debt-dates-and-videos.md`。
    """
    if date_a == date_b:
        raise ValueError("不能与自己交换")
    settled = [d for d in sorted((date_a, date_b)) if is_settled(store, d)]
    if settled:
        raise SettledDayError(f"{'、'.join(settled)} 已经过去了，不能再和别的日子交换")

    schedule = build_schedule(store)
    rows = {d: find_day(schedule, d) for d in (date_a, date_b)}
    for d, row in rows.items():
        if len((row or {}).get("mains") or []) > 1:
            raise ValueError(f"{d} 并了课，先拆开再交换")
    days = store.get("days") or {}
    content_a = _content(rows[date_a], days.get(date_a) or {})
    content_b = _content(rows[date_b], days.get(date_b) or {})
    # 占位的加练和加练一样属于日期、不跟着课走，它占的那一位也留在日期上：
    # 这里只问「这一天的课本身占不占位置」。
    own_a = int((rows[date_a] or {}).get("turns") or 0) - extra_turns(days.get(date_a))
    own_b = int((rows[date_b] or {}).get("turns") or 0) - extra_turns(days.get(date_b))
    _put(store, date_a, content_b, own_a > 0)
    _put(store, date_b, content_a, own_b > 0)
    return store


def override_day_course(store: dict[str, Any], date_str: str, video_id: str) -> None:
    """还没固定的日子改主课视频：这天练 ``video_id``，**不占轮转**（P6 spec §4.5）。

    原来排在这天的那节课没练，下一天推算时还是它（「原来这节课挪到明天」）。这个视频如果
    属于跟练中的片单，在这一天过去之前，其他日子不会再排它（引擎在进入推算时就把它记成
    练过一次）。这天过去了还没打卡，固定记录里它没练过，它会重新被排到。

    并课在这里失效：这天只练指定的这一个视频，``courseCount`` 一起清掉，免得它藏在记录里、
    哪天改回普通日子时又冒出来。交换留下的 ``takesTurn`` 也清掉：改主课视频就是不占位置。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，改它的课请改那一天的记录")
    day = ensure_day(store, date_str)
    day["mainOverrideVideoId"] = video_id
    day.pop("takesTurn", None)
    day.pop("courseCount", None)


def train_with_previous_day(store: dict[str, Any], date_str: str) -> str:
    """把这一天的课挪到上一个训练日一起练，后面的课提前一天。

    P8-B spec §3。三条路：

    * 这天是队列排出来的、目标日也是 → 目标日 `courseCount + 1`；
    * 这天是队列排出来的、目标日钉死了 → 这节课变成目标日的加练，并带走这天的轮转位
      （加练上的 `takesTurn`），后面的课整体提前一天；
    * 这天钉死了一个视频（改主课视频、或者交换留下的）→ 视频变成目标日的加练，
      钉死块整体前移一天（块内 `takesTurn` 跟着视频走，加练不占位）。

    挪成加练的视频不会在后面再排一次：引擎进入推算时把未来日子上的加练也记成练过。

    目标日是已打卡、已固定的今天、这天是队列课时，这里摘掉今天的 `settled` 再改
    `courseCount`——**调用方必须接着重固定今天、贴回原有几节**（`api/days.patch_day`
    尾部，和 `PATCH 今天 {"courseCount": n+1}` 同一套 recount，P8 spec §4.2–§4.4）。

    返回目标日的日期，给界面拼提示用。
    """
    if is_settled(store, date_str):
        raise SettledDayError(f"{date_str} 已经过去了，不能再挪")
    rows = build_schedule(store)
    row = find_day(rows, date_str)
    if not row or not (row.get("mains") or []):
        raise ValueError("这天没有课可以挪")
    if row.get("kind") not in ("workout", "custom"):
        raise ValueError("这天没有课可以挪")

    target = _previous_training_day(rows, date_str)
    if target is None:
        raise ValueError("前一天不是训练日，挪不过去")
    tdate = target["date"]
    if is_settled(store, tdate) and tdate != date.today().isoformat():
        raise SettledDayError(f"{tdate} 已经过去了，不能再往上加")

    if row["kind"] == "workout" and target["kind"] != "workout":
        # 队列课挪进钉死的日子（原 P8-B spec §4.3 的「本期不做」）：钉死的日子不吃
        # `courseCount`，这节课只能落在加练位上。光占住它不够——轮流来时这天还占着同一个
        # 轮转位，会排成同一个片单的下一节，而不是原来后一天的课。所以这条加练带走这天的
        # 轮转位（`takesTurn`，引擎记进目标日的 `turns`），后面的课才整体提前一天。
        # 删掉这条加练就撤销：位置和视频都还回去（`give_back_extra_turns`）。
        vid = (row["mains"][0].get("video") or {}).get("id")
        if not vid:
            raise ValueError("这天没有课可以挪")
        _add_library_extra(store, tdate, vid, takes_turn=True, target=target)
        settled = (store.get("days") or {})[tdate].get("settled")
        if isinstance(settled, dict):
            # 目标日是已打卡的今天：它的轮转账照固定记录走，得在记录上 +1。
            settled["turns"] = settled_turns(settled) + 1
        return tdate

    if row["kind"] == "workout":
        n = len(target.get("mains") or [])
        if n >= MAX_COURSE_COUNT:
            raise ValueError("前一天已经排满了")
        tday = ensure_day(store, tdate)
        # 前一天是已打卡的今天（P8 spec §1.2、§2 第 4 条）：引擎读的是它的 `settled`，
        # 只写 `courseCount` 什么都不会变。和 `PATCH 今天 {"courseCount": n+1}` 走同一条
        # recount：这里摘掉固定记录，由 `api/days.patch_day` 尾部重推、贴回原有几节。
        tday.pop("settled", None)
        tday["courseCount"] = n + 1
        return tdate

    vid = (store.get("days") or {}).get(date_str, {}).get("mainOverrideVideoId")
    if not vid:
        raise ValueError("这天没有课可以挪")
    _add_library_extra(store, tdate, vid, target=target)
    _shift_pinned_block(store, date_str)
    return tdate


def _previous_training_day(rows: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    """往前找，只跨过休息日，第一个有课的日子（P8 spec §3.1，P8-B §4.2 放宽了 kind）。

    能跨休息日的前提是「休息日不占队列位」（`turns` 为 0）。交换换出来的休息日占着轮转位
    （`takesTurn`，P6 §4.5 修订框）：跨过它，目标日多吃的是休息日那一位轮到的课，不是这天
    的课——按钮说「这节课挪到 X 日」就成了假话。所以遇到它就停，没有目标日。
    前端 `mergeTargetOf` 是同一条判据。
    """
    i = next((n for n, r in enumerate(rows) if r["date"] == date_str), -1)
    for j in range(i - 1, -1, -1):
        r = rows[j]
        if r.get("kind") == "rest":
            if r.get("turns"):
                return None
            continue
        if r.get("kind") in ("workout", "custom") and (r.get("mains") or []):
            return r
        return None
    return None


def _add_library_extra(store: dict[str, Any], date_str: str, vid: str,
                       takes_turn: bool = False,
                       target: dict[str, Any] | None = None) -> None:
    """把片库里的一个视频记成这一天的加练。**只查片库，不联网。**

    ``takes_turn``：这条加练带走一个轮转位（见 ``train_with_previous_day``）。
    ``target``：这一天的日历行，调用方手上已经有了，省一次重推。

    挪进来的视频照理不会是目标日的主课（引擎把钉死的视频占住了），但两天各改主课视频
    改成同一个时就会是——和 ``add_day_extra`` 同一条规矩，拒绝。两道检查都在写任何
    东西之前，`raise` 之后整次请求不落库。
    """
    day = ensure_day(store, date_str)
    for existing in day.get("extras") or []:
        if extra_video_id(existing) == vid:
            raise DuplicateExtra("那一天已经加练过这个视频了")
    _refuse_the_days_own_main(store, date_str, vid, target)
    extra = ensure_extra_duration(hydrate_extra(store, {"videoId": vid, "id": vid}))
    if takes_turn:
        extra["takesTurn"] = True
    day.setdefault("extras", []).append(extra)


def _shift_pinned_block(store: dict[str, Any], date_str: str) -> None:
    """从这天起，连续钉死的日子每一天接过后一天钉着的视频；块尾回到自动排课。

    `takesTurn` 跟着视频走，所以块内每天占的轮转位不变；块尾从「钉死占 N 位」变成
    「自动排课占 1 位」。交换留下的块（`takesTurn` 为真）前后账平，块之后一天不动；
    改主课视频留下的块（占 0 位）块尾多吃一位，后面的课正好提前一天。
    """
    days = store.setdefault("days", {})
    block: list[str] = []
    d = parse_date(date_str)
    while True:
        ds = d.isoformat()
        rec = days.get(ds) or {}
        if is_settled(store, ds) or not rec.get("mainOverrideVideoId"):
            break
        block.append(ds)
        d += timedelta(days=1)
    if not block:
        return
    for here, nxt in zip(block, block[1:]):
        days[here]["mainOverrideVideoId"] = days[nxt]["mainOverrideVideoId"]
        if days[nxt].get("takesTurn"):
            days[here]["takesTurn"] = True
        else:
            days[here].pop("takesTurn", None)
    tail = days[block[-1]]
    tail["mainOverrideVideoId"] = None
    tail.pop("takesTurn", None)
    tail.pop("courseCount", None)
