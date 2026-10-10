"""日子操作的随机序列 + 不变量（找还没被发现的 bug 用）。

每个序列：一份种子 store（过去三天随机打卡 / 没练 / 休息，今天打没打卡两种开局，
rotate / sequential 两种模式），然后 5–15 步随机操作，全部走 HTTP（`Boot`）。
每一步之后查一遍不变量，失败就把操作序列逐步删减到最短，连同那几天的日历打出来。

## 不变量（每条都写了依据；「Q」= 从今天起所有训练日主课按日期排成的队列流）

* ``no-5xx``：任何操作不许 500。
* ``refused-writes-nothing``：返回 4xx 的请求一个字节都不落库（`app/api/days.py`
  `add_day_extra` 那段注释：抛出去就**不会走到下面的 save_store**）。
* ``past-unchanged``：今天以前的每一行的课、每一份固定记录逐字节不变；已固定的今天
  也不变，除非这一步本来就是冲着今天的（打卡 / 取消打卡 / 拆开 / 加练 / 并到今天）
  （P5 spec §6，`tests/test_settled_leak_table.py`）。
* ``past-display-unchanged``：同上，比的是整行（标签、片单名……），不只是课。
* ``queue-consistent``（同一遍不重复 + 不跳号）：把「已固定且打了卡的主课和加练」、
  「未来每一个钉死日子的视频」、「未来日子上的加练」（P9 之前的过渡语义，见
  ``future-extra-is-inert``）先记成练过，再按
  日期往后走，每一节队列排出来的课必须正好是它那个片单「这一遍还没练过的第一节」。
  依据：P6 spec §4.2（下一节 = 这一遍没练过的第一节）、§4.5（改主课视频的视频，
  其他未来日子不会再排它）、P8-B spec §3.2 / §3.3（挪过去的视频练过次数照常计入，
  「后面的课都提前一天」）。未来日子上的加练也算（P9 之前的过渡语义，见 ``future-extra-is-inert``）。
  用户手动钉的日子（改主课视频 / 交换）可以重复、可以提前——这条只查队列排出来的那几节。
* ``swap-only-two-days``：交换只改那两天，两天的内容互换，别的日子一节不变
  （P6 spec §4.5 修订框：「除了被交换的两天，别的日子一节都不变」）。
* ``swap-is-own-undo``：同一对日子交换两次，日历回到原样
  （`tests/test_follow_playlists.py::test_a_swap_is_its_own_undo`）。被交换的那两天只比课、
  不比 workout / custom（换两次钉子还在，交换借用改主课视频的债，P9 一起还）。

## N2 放行（`docs/plans/2026-10-10-n2-swap-across-rounds.md`，留给 P9）

钉死的视频 / 未来的加练在进入推算时**不分遍数**先记一次练过。跨遍、或者 sequential 下让
还没开练的片单提前「开了头」时，会改到别的日子。只对能说清是这个根因的情形放行，判据都写在
`n2_swap_exempt` / `n2_prev_exempt` / `check_extra_holds_one_course` / 取消打卡那段里：

* 交换：被交换那天的课在今天到那天之间已经排过一次（跨遍）；sequential 下钉了它，
  它的片单在 `candidates()` 的排序键上排到了在练的那个前面。
* 放在前一天训练：挪的是下一遍的那一次；并进已打卡的今天而今天的课在未来又被钉了一次；
  碰到之前放行过的交换钉下的视频（`ctx.n2_videos`）。
* sequential 下加 / 删未来加练、取消打卡：同上两条判据（跨遍、排到前面）。
* ``prev-does-it``：「放在前一天训练」返回 200，那节课必须出现在目标日（主课或加练），
  这天不再是它（P8 spec §3、P8-B spec §3）。
* ``prev-available``：P8 §5.3 / P8-B §4 说按钮该出现的情形，服务端不许拒绝。「普通日、
  前一天钉死」热修第一轮起放行。有意的拒绝不算：目标日已经加练过这节、这节就是目标日的
  主课（409），往前跨过占轮转位的休息日（N3，400，按钮也不出现）。
* ``prev-queue-shifts``：队列日走 `courseCount + 1` 那条路，Q 不变，只是整体提前一天
  （P8 spec §3：「和旧的『＋ 并入下一节』结果完全一致」）。前一天钉死时这节课成了加练，
  Q 正好少它一节。
  **所有「Q 不变」的检查在 rotate 模式下、操作那天之后有交换留下的占位日子时都跳过**，
  见 `keeps_queue`（`takesTurn` 那笔债，会误报）。
* ``prev-pinned-block``：钉死日子那条路：块里其余钉死的课各提前一天，块之前的日子
  （目标日多一条加练除外）不变；全是交换留下的块（都占轮转位），块之后一天不动；
  全是改主课视频留下的块（都不占位），Q 不变（P8-B §3.2）。
* ``prev-undo``：队列日「放在前一天训练」之后在目标日「拆开」，日历回到原样
  （P8 §2 第 6 条：「并错了就在那天的卡片上点『拆开』」）。钉死日子那条路 spec **没有**
  承诺可逆（删掉加练不会把钉死块挪回去），不查。
* ``split-does-it`` / ``merge-does-it``：节数真的变了，Q 不变（P6 §4.5 修订表：拆开「回到
  并课之前，逐天相同」；`test_merging_pulls_the_next_course_and_moves_the_plan_earlier`）。
* ``rest-keeps-queue`` / ``rest-undo``：休息 / 取消休息不改 Q（「这节课挪到第二天」），
  休息再取消，日历回到原样。只在那天的记录里**没有**交换留下的 `takesTurn`、也没有
  藏着的改主课视频时查。
* ``pin-does-it`` / ``pin-off-keeps-queue``：改主课视频之后那天显示的就是它；改成一个不在
  任何跟练片单里的视频（原来是普通队列日），Q 不变（`test_an_override_with_a_video_outside_
  every_followed_playlist_shifts_the_plan_one_day`）。清掉一个片单外视频的改主课（不占位
  的那种），Q 也不变。
* ``future-extra-is-inert``（名字沿用）：**P9 之前的过渡语义**——未来日子（没固定）上的加练
  会占住那节课：别的日子上那节课被让掉，由同一个片单的下一节补位；删掉就还回来；其他一切
  不变（`check_extra_holds_one_course`）。P6 §4.2 修订 3（「用户自己加的练不影响排课」）
  由 P9 恢复（P9 把日历当时显示的每一天原样写进映射表）；在那之前用户裁定保留热修第一轮
  的行为。带走轮转位的那种加练删掉例外（形状本来就变）。
* ``checkin-keeps-calendar``：打卡 / 取消打卡今天（今天没有用户自己加的练），整张日历的
  课一节不变——打卡固定的正是此刻显示的那一行（`app/api/days.py` 尾部注释）。取消打卡时，
  如果未来某个钉死日子钉的就是今天这节（用户自己钉出来的重复），不查。

## 跑法

默认每种开局只跑几个种子（几秒钟）。想多跑：

    DAY_OPS_SEEDS=60 .venv/bin/python -m tests.run day_ops_invariants

排查被某条失败盖住的别的失败：`DAY_OPS_SKIP=swap,swap2`（不生成这几种操作）、
`DAY_OPS_MUTE=swap-only-two-days,...`（这几条不变量不查）、`DAY_OPS_TOLERATE_KNOWN=1`
（按已知三条 bug 还在的行为放行）。也可以直接 `python -m tests.test_day_ops_invariants 200 300`
（200 个种子、最多 300 秒，打印每条不变量的命中次数和最小化结果）。

文件末尾是随机测试找出来的 bug 各自的确定性复现（都已修好、是绿的）。N2 的两条挪进了
上面那份文档。
"""

from __future__ import annotations

import os
import random
import time
from collections import Counter
from datetime import date, timedelta

from app import models
from app.schedule import (
    build_schedule,
    extra_video_id,
    next_course,
    playlist_order,
    playlist_sequence,
    round_of,
    settled_of,
)
from tests.boot import Boot
from tests.playlist_store import d, rec, two_playlists

TODAY = date.today()
A_LEN, B_LEN = 7, 5
A_IDS = [f"yt:a{i}" for i in range(1, A_LEN + 1)]
B_IDS = [f"yt:b{i}" for i in range(1, B_LEN + 1)]
OFF_IDS = ["yt:x1", "yt:x2"]           # 不在任何片单里的视频
OP_SPAN = 12                            # 操作落在今天 / 明天起的 12 天里
CHECK_DAYS = 40                         # 日历比到 40 天后
DEFAULT_SEEDS = int(os.environ.get("DAY_OPS_SEEDS", "30"))
TIME_BUDGET = float(os.environ.get("DAY_OPS_BUDGET", "25"))


# ---------------------------------------------------------------------------
# 种子 store
# ---------------------------------------------------------------------------


def seed_store(mode: str, today_done: bool, past: tuple[str, ...]) -> dict:
    s = two_playlists(start=-len(past), a=A_LEN, b=B_LEN)
    s["settings"]["scheduleMode"] = mode
    for i, kind in enumerate(past):
        n = i - len(past)
        if kind == "done":
            rec(s, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
        elif kind == "rest":
            rec(s, n, status="rest", restReason="休息")
    return s


class Cfg:
    def __init__(self, mode: str, today_done: bool, past: tuple[str, ...]):
        self.mode, self.today_done, self.past = mode, today_done, past

    def __repr__(self) -> str:
        return f"Cfg({self.mode!r}, today_done={self.today_done}, past={self.past!r})"


# ---------------------------------------------------------------------------
# 日历快照
# ---------------------------------------------------------------------------


def calendar(store: dict) -> dict[str, dict]:
    rows = build_schedule(store, until=TODAY + timedelta(days=CHECK_DAYS))
    return {r["date"]: r for r in rows}


def mains_of(row: dict | None) -> tuple:
    return tuple((m.get("video") or {}).get("id") for m in (row or {}).get("mains") or [])


def extras_of(row: dict | None) -> tuple:
    return tuple(extra_video_id(e) for e in (row or {}).get("extras") or [])


def brief(row: dict | None) -> tuple:
    if row is None:
        return (None,)
    return (row.get("kind"), mains_of(row), extras_of(row))


def snapshot(cal: dict[str, dict], frm: int = -10) -> dict[str, tuple]:
    return {d(n): brief(cal.get(d(n))) for n in range(frm, CHECK_DAYS + 1)}


def queue_stream(cal: dict[str, dict]) -> list[str]:
    """从今天起，训练日（队列排出来的）主课按日期排成一串。"""
    out = []
    for n in range(0, CHECK_DAYS + 1):
        row = cal.get(d(n))
        if row and row.get("kind") == "workout":
            out.extend(mains_of(row))
    return out


def same_prefix(a: list, b: list, margin: int = 4) -> bool:
    k = max(0, min(len(a), len(b)) - margin)
    return a[:k] == b[:k]


def turn_taking_pins_from(cal: dict[str, dict], ds: str) -> list[str]:
    """`ds` 起（含）占着轮转位的钉死日子 / 休息日（交换留下的 `takesTurn`）。"""
    return [k for k, r in cal.items()
            if k >= ds and not r.get("settled") and r.get("kind") in ("custom", "rest")
            and r.get("turns")]


def keeps_queue(ctx, cal_b: dict, cal_a: dict, ds: str, inv: str, what: str,
                drop: str | None = None) -> None:
    """Q 不变（只是在日期上整体挪动）。

    **rotate 模式下 `ds` 之后有交换留下的、占轮转位的日子时不查**：那种日子在固定的
    日期上占一个固定的轮转序号，前面整体挪一天，它占到的就换成另一个片单的那一位，
    A/B 交替在它两边错开。这是 `docs/plans/2026-09-25-debt-dates-and-videos.md` 记着的
    那笔债（`takesTurn`），不是这一批要找的东西。sequential 模式不看轮转序号，照查。
    """
    if ctx.cfg.mode == "rotate" and (turn_taking_pins_from(cal_b, ds)
                                     or turn_taking_pins_from(cal_a, ds)):
        return
    qb, qa = queue_stream(cal_b), queue_stream(cal_a)
    if drop is not None:
        # 去掉的是 `ds` 那天（及以后）的那一次，不是今天已经固定的同一节。
        before_ds = sum(len(mains_of(cal_b.get(d(n)))) for n in range(0, CHECK_DAYS + 1)
                        if d(n) < ds and (cal_b.get(d(n)) or {}).get("kind") == "workout")
        qb = qb[:before_ds] + drop_first(qb[before_ds:], drop)
    check(same_prefix(qb, qa), inv,
          f"{what}之后队列流变了：\n      前 {qb[:14]}\n      后 {qa[:14]}")


def drop_first(seq: list, v) -> list:
    out = list(seq)
    if v in out:
        out.remove(v)
    return out


def streams(cal: dict[str, dict]) -> tuple[list, dict[str, list]]:
    """从今天起没固定的日子：每天「什么日子、几节、各来自哪个片单」，和每个片单排出来的课串。"""
    shape, per = [], {}
    for n in range(0, CHECK_DAYS + 1):
        row = cal.get(d(n))
        if not row or row.get("settled"):
            continue
        pids = tuple(m.get("playlistId") for m in row.get("mains") or [])
        shape.append((d(n), row.get("kind"), pids))
        if row.get("kind") == "workout":
            for m in row.get("mains") or []:
                per.setdefault(m.get("playlistId"), []).append((m.get("video") or {}).get("id"))
    return shape, per


def check_extra_holds_one_course(cal_b: dict, cal_a: dict, ds: str, vid: str,
                                 adding: bool, inv: str, what: str, mode: str = "rotate",
                                 store: dict | None = None) -> None:
    """P9 之前的过渡语义：没固定的日子上的加练会**占住**那节课（`schedule.start_simulating`
    把它先记成练过）。所以加一条加练 = 那节课在别的日子上被让掉、由同一个片单的下一节补位；
    删掉 = 还回来。**其他一切不变**：每天是什么日子、来自哪个片单不变，休息 / 钉死的日子
    一格不变，别的日子的加练不变。

    这不是 P6 §4.2 修订 3（「用户自己在未来加的练不影响排课」）的样子——那是 P9 要恢复的
    （P9 把日历当时显示的每一天原样写进映射表）；在那之前，热修第一轮为了让「放在前一天
    训练」挪成加练的课不被再排一次，未来日子上的加练全部占住（用户裁定保留到 P9）。"""
    shape_b, per_b = streams(cal_b)
    shape_a, per_a = streams(cal_a)
    if mode == "sequential":
        # 一个练完再练下一个：让掉一节，这个片单这一遍就少一天，下一个片单提前一天开始——
        # 每天来自哪个片单本来就会变。比的是整条队列流：正好少（多）这一节。
        # 让掉的那节属于还没开练的片单时，它在 `candidates()` 眼里成了「已开头」，今天起
        # 整个顺序都换——N2 的 sequential 那一半（`docs/plans/2026-10-10-n2-swap-across-rounds.md`），放行。
        # 加的时候比「加之前」那份日历、删的时候比「删之后」那份：都是这节**没**被占住的样子，
        # 再把它记一次，看会不会让它的片单排到在练的那个前面。
        free = cal_b if adding else cal_a
        lead = next((p for k, r in sorted(free.items()) if k >= d(0) and not r.get("settled")
                     and r.get("kind") == "workout"
                     for p in (m.get("playlistId") for m in r.get("mains") or [])), None)
        counts = held_counts(free)
        if store is not None:
            # 跨遍：这节在这一遍里已经练过 / 已经被占住了，再占一次落进下一遍，下一遍在
            # `candidates()` 眼里提前「开了头」——N2 的跨遍那一半。
            seq = next((playlist_sequence(store, p) for p in playlist_order(store)
                        if vid in playlist_sequence(store, p)), [])
            if seq and counts[vid] >= round_of(seq, counts)[0]:
                return
        counts[vid] += 1
        if store is not None and held_overtakes(store, counts, [vid], lead):
            return
        # 已固定的今天不算：让掉的是没固定的日子里排的那一次。
        qb = [v for k, kind, _p in shape_b if kind == "workout" for v in mains_of(cal_b[k])]
        qa = [v for k, kind, _p in shape_a if kind == "workout" for v in mains_of(cal_a[k])]
        want, got = (drop_first(qb, vid), qa) if adding else (qb, drop_first(qa, vid))
        check(same_prefix(want, got), inv,
              f"{what}：队列流应该只{'让掉' if adding else '还回'} {vid} 一次：\n"
              f"      前 {qb[:14]}\n      后 {qa[:14]}")
    else:
        check(shape_a == shape_b, inv,
              f"{what}改了日子的形状 / 片单分配：\n      前 {shape_b[:10]}\n      后 {shape_a[:10]}")
    for k in sorted(cal_b):
        if k < d(0) or k == ds:
            continue
        rb, ra = cal_b.get(k) or {}, cal_a.get(k) or {}
        check(extras_of(ra) == extras_of(rb), inv, f"{what}改了 {k} 的加练")
        if rb.get("kind") != "workout":
            check(brief(ra) == brief(rb), inv, f"{what}改了 {k}：{brief(rb)} → {brief(ra)}")
    for pid in (set(per_b) | set(per_a)) if mode != "sequential" else ():
        b, a = per_b.get(pid, []), per_a.get(pid, [])
        want, got = (drop_first(b, vid), a) if adding else (b, drop_first(a, vid))
        check(same_prefix(want, got), inv,
              f"{what}：{pid} 的课串应该只{'让掉' if adding else '还回'} {vid} 一次：\n"
              f"      前 {b[:10]}\n      后 {a[:10]}")


def pins(cal: dict[str, dict]) -> dict[str, str]:
    return {ds: mains_of(r)[0] for ds, r in cal.items()
            if r.get("kind") == "custom" and mains_of(r) and ds >= d(0)}


def render(cal: dict[str, dict], frm: int = -4, to: int = 14) -> str:
    lines = []
    for n in range(frm, to + 1):
        row = cal.get(d(n))
        if row is None:
            lines.append(f"  {d(n)} (+{n}) —")
            continue
        flag = "S" if row.get("settled") else " "
        done = "✓" if row.get("completed") else " "
        lines.append(f"  {d(n)} ({n:+d}) {flag}{done} {row['kind']:<7} "
                     f"mains={list(mains_of(row))} extras={list(extras_of(row))} "
                     f"turns={row.get('turns')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 不变量
# ---------------------------------------------------------------------------


class Violation(AssertionError):
    def __init__(self, inv: str, msg: str):
        super().__init__(f"[{inv}] {msg}")
        self.inv, self.msg = inv, msg
        self.step: int | None = None
        self.cal_before: dict | None = None
        self.cal_after: dict | None = None


def check(cond: bool, inv: str, msg: str) -> None:
    if not cond and inv not in MUTED:
        raise Violation(inv, msg)


def held_counts(cal: dict[str, dict]) -> Counter:
    """进入推算那一刻引擎眼里「每节练过几次」：已固定且打了卡的主课和加练，加上没固定的
    日子上钉着的视频和加练（先占住的那些）。"""
    counts: Counter = Counter()
    for ds in sorted(cal):
        row = cal[ds]
        if row.get("settled"):
            if row.get("completed"):
                counts.update(v for v in mains_of(row) if v)
                counts.update(v for v in extras_of(row) if v)
            continue
        if row.get("kind") == "custom":
            counts.update(v for v in mains_of(row) if v)
        # P9 之前的过渡语义：没固定的日子上的加练都先占住（见 `check_extra_holds_one_course`）。
        counts.update(v for v in extras_of(row) if v)
    return counts


def seq_key(store: dict, counts: Counter, pid: str) -> tuple:
    """sequential 模式 `schedule.build_forward_schedule` 里 `candidates()` 的排序键：
    这一遍是第几遍、这一遍开没开头、排列里的先后。最小的那个片单今天练。"""
    cur, done = round_of(playlist_sequence(store, pid), counts)
    order = playlist_order(store)
    return (cur, 0 if done else 1, order.index(pid) if pid in order else len(order))


def held_overtakes(store: dict, counts: Counter, vids, lead: str | None) -> bool:
    """N2 的 sequential 那一半：这几节被先记成练过之后，它们所在的某个片单在 `candidates()`
    的排序上排到了 `lead`（本来在练的那个）前面。`counts` 里已经算上它们。"""
    if lead is None:
        return False
    pids = {pid for pid in playlist_order(store) if pid != lead
            and any(v in playlist_sequence(store, pid) for v in vids)}
    return any(seq_key(store, counts, pid) < seq_key(store, counts, lead) for pid in pids)


def check_queue_consistent(store: dict, cal: dict[str, dict], moved: set) -> None:
    """见模块 docstring 的 ``queue-consistent``。"""
    seqs = {pid: playlist_sequence(store, pid) for pid in dict.fromkeys(playlist_order(store))}
    counts = held_counts(cal)
    for ds in sorted(cal):
        row = cal[ds]
        if row.get("settled") or row.get("kind") != "workout":
            continue
        for m in row.get("mains") or []:
            pid, v = m.get("playlistId"), (m.get("video") or {}).get("id")
            seq = seqs.get(pid) or []
            want = next_course(seq, counts)
            if v != want:
                current, _ = round_of(seq, counts)
                kind = ("同一遍里重复" if counts.get(v, 0) >= current else "跳号")
                raise Violation("queue-consistent",
                                f"{ds} 排到 {v}，按「这一遍没练过的第一节」应该是 {want}"
                                f"（{kind}；练过={dict(counts)}）")
            counts[v] += 1


def check_past(before: dict, after: dict, cal_b: dict, cal_a: dict, touches_today: str) -> None:
    """``past-unchanged``。touches_today: "" / "row" / "extras" / "slot0"。"""
    for ds in sorted(cal_b):
        if ds >= d(0):
            continue
        check(brief(cal_a.get(ds)) == brief(cal_b[ds]), "past-unchanged",
              f"{ds} 这一行的课变了：{brief(cal_b[ds])} → {brief(cal_a.get(ds))}")
    for ds in sorted(cal_b):
        if ds >= d(0):
            continue
        ra, rb = cal_a.get(ds) or {}, cal_b[ds]
        diff = {k: (rb.get(k), ra.get(k)) for k in set(ra) | set(rb)
                if k not in ("main", "mains") and ra.get(k) != rb.get(k)}
        check(not diff, "past-display-unchanged", f"{ds} 这一行显示的东西变了：{diff}")
    for ds, rec_b in (before.get("days") or {}).items():
        if ds >= d(0):
            continue
        sb = settled_of(rec_b)
        sa = settled_of((after.get("days") or {}).get(ds))
        check(sb == sa, "past-unchanged", f"{ds} 的固定记录变了：{sb} → {sa}")
    t = d(0)
    sb = settled_of((before.get("days") or {}).get(t))
    sa = settled_of((after.get("days") or {}).get(t))
    if sb is None or sa is None or touches_today == "row":
        return
    if touches_today == "slot0":
        check((sb.get("slots") or [None])[0] == (sa.get("slots") or [None])[0],
              "past-unchanged", f"今天固定记录的第一节变了：{sb} → {sa}")
        return
    check(sb == sa, "past-unchanged", f"今天的固定记录变了：{sb} → {sa}")
    if touches_today != "extras":
        check(brief(cal_a.get(t)) == brief(cal_b.get(t)), "past-unchanged",
              f"已固定的今天变了：{brief(cal_b.get(t))} → {brief(cal_a.get(t))}")


# ---------------------------------------------------------------------------
# 操作
# ---------------------------------------------------------------------------

OP_WEIGHTS = {
    "swap": 3, "swap2": 1, "pin": 3, "unpin": 2, "rest": 2, "unrest": 2, "rest_undo": 1,
    "prev": 6, "prev_undo": 2, "split": 2, "merge": 1, "extra": 2, "unextra": 2,
    "check": 1, "uncheck": 1,
}


# 排查用：`DAY_OPS_SKIP=swap,swap2` 把某几种操作拿掉，看被它们盖住的别的失败。
SKIP_OPS = {k for k in os.environ.get("DAY_OPS_SKIP", "").split(",") if k}
# 排查用：`DAY_OPS_TOLERATE_KNOWN=1` 按「已知三条 bug 还在」的行为放行，看它们盖住的别的失败。
TOLERATE_KNOWN = os.environ.get("DAY_OPS_TOLERATE_KNOWN") == "1"
# `DAY_OPS_MUTE=swap-only-two-days,...`：这几条不变量不查（看它们盖住的别的失败）。
MUTED = {k for k in os.environ.get("DAY_OPS_MUTE", "").split(",") if k}


def gen_ops(rng: random.Random) -> list[tuple]:
    kinds = [k for k in OP_WEIGHTS if k not in SKIP_OPS]
    weights = [OP_WEIGHTS[k] for k in kinds]
    ops = []
    for _ in range(rng.randint(5, 15)):
        k = rng.choices(kinds, weights)[0]
        if k in ("swap", "swap2"):
            ops.append((k, rng.randrange(OP_SPAN), rng.randrange(OP_SPAN)))
        elif k == "pin":
            ops.append((k, rng.randrange(100), rng.randrange(100), rng.random() < 0.35))
        elif k == "extra":
            ops.append((k, rng.randrange(100), rng.randrange(100)))
        elif k in ("check", "uncheck"):
            ops.append((k,))
        else:
            ops.append((k, rng.randrange(100)))
    return ops


class Ctx:
    def __init__(self, app: Boot, cfg: Cfg):
        self.app, self.cfg = app, cfg
        self.moved: set[tuple[str, str]] = set()    # (日期, 视频)：「放在前一天训练」挪成的加练
        # N2 放行过的交换钉下的视频（跨遍钉子）。它们留在日历上，之后碰到它们的「放在前一天
        # 训练」同样受 N2 影响（`n2_prev_exempt`）。
        self.n2_videos: set[str] = set()


def n2_swap_exempt(ctx, cal_b: dict[str, dict], a: str, b: str, store: dict | None = None) -> str:
    """这一次交换是不是 N2 的形状（`docs/plans/2026-10-10-n2-swap-across-rounds.md`，留给 P9）。
    是的话返回一句原因，`swap-only-two-days` / `swap-is-own-undo` 对它放行；不是返回空串。

    交换把两天各钉成一个视频，引擎进入推算时把钉死的视频**不分遍数**先记一次「练过」。
    只有两种情形会因此改到别的日子，放行只认这两种，别的交换照旧逐格比：

    1. **跨遍**：被交换的某一天（交换前）排的课 `v`，在今天到那天之间还有一个没固定的日子
       也排着 `v`——那天是 `v` 的下一遍。钉过去之后 `v` 被记进这一遍，这一遍那一次被让掉。
    2. **sequential，钉了还没开练的片单**：被交换的某一天（交换前）排的课，不属于今天起
       第一个队列日在练的那个片单，**并且**把它记成练过之后，它在 `candidates()` 的排序键
       （这一遍是第几遍、这一遍开没开头、排列里的先后）上排到了在练的那个前面——从今天起
       换去练它。排不到前面的（在练的那个这一遍已经开了头、或者它遍数更靠后），钉了也不影响，
       不放行。
    """
    days = sorted(k for k, r in cal_b.items() if k >= d(0) and not r.get("settled"))
    first_pid = next((m.get("playlistId") for k in days
                      for m in (cal_b[k].get("mains") or [])
                      if cal_b[k].get("kind") == "workout"), None)
    for x in (a, b):
        row = cal_b.get(x) or {}
        if row.get("kind") != "workout":
            continue
        for m in row.get("mains") or []:
            v = (m.get("video") or {}).get("id")
            if any(k < x and v in mains_of(cal_b[k]) for k in days):
                return f"{x} 的 {v} 是下一遍的那一次"
            pid = m.get("playlistId")
            if ctx.cfg.mode == "sequential" and pid != first_pid and store is not None:
                counts = held_counts(cal_b)
                counts[v] += 1
                if first_pid is None or held_overtakes(store, counts, [v], first_pid):
                    return f"sequential：{x} 的 {v} 让还没开练的片单排到了前面"
    return ""


def n2_prev_exempt(ctx, cal_b: dict[str, dict], ds: str, x: str, target: dict | None) -> str:
    """「放在前一天训练」碰上 N2 的根因（同一份文档）。是的话返回原因，`prev-*` 几条放行。

    1. **挪的是下一遍的那一次**：`ds` 的课 `x`，在今天到 `ds` 之间还有一个没固定的日子也排着
       `x`。挪成加练后它被不分遍数地先记成练过，这一遍那一次被让掉。
    2. **并进已打卡的今天、今天的课在未来又被钉了一次**（交换把下一遍的同一节钉到了未来）：
       recount 重推今天时，那节被钉的课先记成练过，重推出来的第一节和记录里的对不上，
       多出来的那一节就不是 `ds` 的课。
    3. **碰到之前 N2 放行过的交换钉下的视频**（`ctx.n2_videos`）：挪的就是它，或者目标日
       钉的就是它。那颗跨遍钉子还在，挪动之后它照样不分遍数地占位。
    """
    days = sorted(k for k, r in cal_b.items() if k >= d(0) and not r.get("settled"))
    if any(k < ds and x in mains_of(cal_b[k]) for k in days):
        return f"{ds} 的 {x} 是下一遍的那一次"
    tainted = ({x} | set(mains_of(target))) & ctx.n2_videos
    if tainted:
        return f"碰到之前跨遍交换钉下的 {sorted(tainted)}"
    if target is not None and target.get("settled") and target["date"] == d(0):
        pinned = {v for k, v in pins(cal_b).items() if k > d(0)}
        both = set(mains_of(target)) & pinned
        if both:
            return f"今天的 {sorted(both)} 在未来又被钉了一次"
    return ""


def open_days(store: dict) -> list[str]:
    """能做计划类操作的日子：今天（没固定的话）和之后 OP_SPAN 天。"""
    days = store.get("days") or {}
    return [d(n) for n in range(0, OP_SPAN + 1)
            if settled_of(days.get(d(n))) is None]


def pick(lst: list, i: int):
    return lst[i % len(lst)] if lst else None


def prev_training(cal: dict[str, dict], ds: str) -> dict | None:
    """P8 §3.1：往前只跨休息日，第一个有课的日子。占着轮转位的休息日（交换换出来的，
    `turns` > 0）不跨——跨过去挪的不是这节课（N3，`days_ops._previous_training_day`）。"""
    dd = date.fromisoformat(ds) - timedelta(days=1)
    while True:
        row = cal.get(dd.isoformat())
        if row is None:
            return None
        if row.get("kind") == "rest":
            if row.get("turns"):
                return None
            dd -= timedelta(days=1)
            continue
        if row.get("kind") in ("workout", "custom") and mains_of(row):
            return row
        return None


def patch(app: Boot, ds: str, body: dict):
    return app.request("PATCH", f"/api/days/{ds}", body)


def video_body(vid: str) -> dict:
    return {"id": vid, "title": vid.upper(), "durationSec": 600}


def run_op(ctx: Ctx, op: tuple) -> str:
    """执行一步并检查。返回一句描述（给最小化之后的输出用）。"""
    app = ctx.app
    before = app.store()
    cal_b = calendar(before)
    days_b = before.get("days") or {}
    opn = open_days(before)
    kind = op[0]
    touches_today = ""
    status, body, desc = None, None, ""
    extra_checks = []

    def rec_of(store, ds):
        return (store.get("days") or {}).get(ds) or {}

    if kind in ("swap", "swap2"):
        lo = 0 if d(0) in opn else 1
        a, b = d(lo + op[1] % OP_SPAN), d(lo + op[2] % OP_SPAN)
        desc = f"交换 {a} ↔ {b}"
        n2 = n2_swap_exempt(ctx, cal_b, a, b, before)
        if n2:
            desc += f"（N2 放行：{n2}）"
        status, body = app.request("POST", "/api/days/swap", {"dateA": a, "dateB": b})
        if n2 and status == 200:
            ctx.n2_videos.update(v for k in (a, b) for v in mains_of(cal_b.get(k)))
        if status == 200 and kind == "swap" and not n2:
            def _swap(after, cal_a, a=a, b=b):
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                for ds in sb:
                    if ds in (a, b):
                        continue
                    check(sa[ds] == sb[ds], "swap-only-two-days",
                          f"交换 {a}↔{b} 改到了 {ds}：{sb[ds]} → {sa[ds]}")
                for x, y in ((a, b), (b, a)):
                    want = (sb[y][0] == "rest", sb[y][1])
                    got = (sa[x][0] == "rest", sa[x][1])
                    check(got == want, "swap-only-two-days",
                          f"交换 {a}↔{b} 之后 {x} 应该是 {want}，实际 {got}")
            extra_checks.append(_swap)
        if status == 200 and kind == "swap2":
            desc = f"交换两次 {a} ↔ {b}" + (f"（N2 放行：{n2}）" if n2 else "")
            s2, b2 = app.request("POST", "/api/days/swap", {"dateA": a, "dateB": b})
            check(s2 == 200, "swap-is-own-undo", f"第二次交换返回 {s2} {b2}")

            def _swap2(after, cal_a):
                if n2:
                    return
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                # 被交换的那两天：交换把它们钉成了自选视频日（`kind` 从 workout 变 custom），
                # 换两次课回来了、钉子还在——那是交换借用改主课视频的债
                # （`docs/plans/2026-09-25-debt-dates-and-videos.md`，P9 一起还），
                # 只在这两天上不比 workout / custom 的区别；课、休息、加练照样逐格比。
                for k in (a, b):
                    sb[k], sa[k] = ((x[0] == "rest",) + x[1:] for x in (sb[k], sa[k]))
                diff = [ds for ds in sb if sb[ds] != sa[ds]]
                check(not diff, "swap-is-own-undo",
                      f"交换两次之后这些天变了：{[(x, sb[x], sa[x]) for x in diff[:4]]}")
            extra_checks.append(_swap2)

    elif kind == "pin":
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") != "rest"]
        ds = pick(cands, op[1])
        if ds is None:
            return "（改主课：没有可改的日子，跳过）"
        vid = pick(OFF_IDS, op[2]) if op[3] else pick(A_IDS + B_IDS, op[2])
        desc = f"改主课 {ds} → {vid}"
        status, body = patch(app, ds, {"overrideVideo": video_body(vid),
                                       "mainOverrideVideoId": vid})
        row_b = cal_b.get(ds) or {}

        def _pin(after, cal_a, ds=ds, vid=vid, row_b=row_b):
            check(mains_of(cal_a.get(ds)) == (vid,), "pin-does-it",
                  f"{ds} 改主课成 {vid}，实际 {brief(cal_a.get(ds))}")
            if vid in OFF_IDS and row_b.get("kind") == "workout" and not row_b.get("settled"):
                keeps_queue(ctx, cal_b, cal_a, ds, "pin-off-keeps-queue", f"{ds} 改成片单外的 {vid} ")
        if status == 200:
            extra_checks.append(_pin)

    elif kind == "unpin":
        cands = [x for x in opn if rec_of(before, x).get("mainOverrideVideoId")]
        ds = pick(cands, op[1])
        if ds is None:
            return "（清掉改主课：没有钉死的日子，跳过）"
        r = rec_of(before, ds)
        desc = f"清掉改主课 {ds}（原来 {r.get('mainOverrideVideoId')}）"
        status, body = patch(app, ds, {"mainOverrideVideoId": None})

        def _unpin(after, cal_a, ds=ds, r=dict(r)):
            if (r.get("mainOverrideVideoId") in OFF_IDS and not r.get("takesTurn")
                    and r.get("status") != "rest"):
                keeps_queue(ctx, cal_b, cal_a, ds, "pin-off-keeps-queue", f"清掉 {ds} 的片单外改主课")
        if status == 200:
            extra_checks.append(_unpin)

    elif kind in ("rest", "rest_undo"):
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") in ("workout", "custom")]
        ds = pick(cands, op[1])
        if ds is None:
            return "（休息：没有可休息的日子，跳过）"
        r = dict(rec_of(before, ds))
        plain = not r.get("takesTurn") and not r.get("mainOverrideVideoId")
        desc = f"休息 {ds}" + ("，再取消休息" if kind == "rest_undo" else "")
        status, body = patch(app, ds, {"status": "rest", "restReason": "休息", "completed": False})
        if status == 200 and kind == "rest":
            def _rest(after, cal_a, ds=ds, plain=plain):
                check((cal_a.get(ds) or {}).get("kind") == "rest", "rest-keeps-queue",
                      f"{ds} 点了休息还不是休息")
                if plain:
                    keeps_queue(ctx, cal_b, cal_a, ds, "rest-keeps-queue", f"休息 {ds} ")
            extra_checks.append(_rest)
        if status == 200 and kind == "rest_undo":
            s2, b2 = patch(app, ds, {"status": "planned", "restReason": ""})
            check(s2 == 200, "rest-undo", f"取消休息返回 {s2} {b2}")
            if ds == d(0):
                touches_today = "row"

            def _rest_undo(after, cal_a):
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                diff = [x for x in sb if sb[x] != sa[x]]
                check(not diff, "rest-undo",
                      f"休息再取消之后这些天变了：{[(x, sb[x], sa[x]) for x in diff[:4]]}")
            extra_checks.append(_rest_undo)
        if ds == d(0):
            touches_today = "row"

    elif kind == "unrest":
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") == "rest"]
        ds = pick(cands, op[1])
        if ds is None:
            return "（取消休息：没有休息日，跳过）"
        r = dict(rec_of(before, ds))
        plain = not r.get("takesTurn") and not r.get("mainOverrideVideoId")
        desc = f"取消休息 {ds}"
        status, body = patch(app, ds, {"status": "planned", "restReason": ""})

        def _unrest(after, cal_a, ds=ds, plain=plain):
            check((cal_a.get(ds) or {}).get("kind") != "rest", "rest-keeps-queue",
                  f"{ds} 取消休息还是休息")
            if plain:
                keeps_queue(ctx, cal_b, cal_a, ds, "rest-keeps-queue", f"取消休息 {ds} ")
        if status == 200:
            extra_checks.append(_unrest)

    elif kind in ("prev", "prev_undo"):
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") in ("workout", "custom")
                 and mains_of(cal_b.get(x))]
        ds = pick(cands, op[1])
        if ds is None:
            return "（放在前一天训练：没有可挪的日子，跳过）"
        row = cal_b[ds]
        x = mains_of(row)[0]
        target = prev_training(cal_b, ds)
        tdate = target["date"] if target else None
        desc = f"放在前一天训练 {ds}（{row['kind']} {x} → {tdate}）"
        n2 = n2_prev_exempt(ctx, cal_b, ds, x, target)
        if n2:
            desc += f"（N2 放行：{n2}）"
        if (TOLERATE_KNOWN and row["kind"] == "workout" and target is not None
                and target.get("settled")):
            return f"（{desc}：已知第 2 条，跳过）"
        status, body = patch(app, ds, {"trainWithPreviousDay": True})
        if tdate == d(0):
            touches_today = "slot0" if row["kind"] == "workout" else "extras"

        # 按钮该不该出现（P8 §5.3、P8-B §4），出现了服务端就不该拒绝。
        should_work = (
            target is not None
            and (not target.get("settled") or tdate == d(0))
            and not (target["kind"] == "workout" and len(mains_of(target)) >= 10)
            and x not in extras_of(target)          # 同一天不许重复加练同一个视频（两条挪成加练的路都是）
            # 防呆：挪过去的课就是目标日的主课（两天钉着同一个视频）→ 409「这节课就是这天的主课」
            and x not in mains_of(target)
            and not (TOLERATE_KNOWN and row["kind"] == "workout" and target["kind"] == "custom")
        )
        if should_work:
            check(status == 200, "prev-available",
                  f"{ds}（{row['kind']}）放在前一天训练，目标日 {tdate}"
                  f"（{target['kind']}{'，已固定' if target.get('settled') else ''}）"
                  f"按 spec 该放行，实际 {status} {body.get('error')}")
        if status == 200:
            if row["kind"] == "custom" or target["kind"] != "workout":
                ctx.moved.add((tdate, x))

            def _prev(after, cal_a, ds=ds, x=x, tdate=tdate, row=row, target=target):
                if n2:
                    return
                if (TOLERATE_KNOWN and row["kind"] == "workout" and tdate == d(0)
                        and target.get("settled")):
                    return
                trow = cal_a.get(tdate) or {}
                check(x in mains_of(trow) + extras_of(trow), "prev-does-it",
                      f"{ds} 的 {x} 放在前一天训练，目标日 {tdate} 上没有它："
                      f"{brief(cal_b.get(tdate))} → {brief(trow)}")
                check(x not in mains_of(cal_a.get(ds))
                      or (TOLERATE_KNOWN and row["kind"] == "custom" and x in A_IDS + B_IDS),
                      "prev-does-it",
                      f"{ds} 放在前一天训练之后还是 {x}")
                if row["kind"] == "workout" and target["kind"] != "workout":
                    # 队列课挪进钉死的日子：它成了目标日的加练（带走 `ds` 的轮转位），
                    # Q 里正好少了它这一节，其余整体提前一天。
                    keeps_queue(ctx, cal_b, cal_a, ds, "prev-queue-shifts",
                                f"{ds} 放在前一天训练（队列 → 钉死）", drop=x)
                    return
                if row["kind"] == "workout":
                    keeps_queue(ctx, cal_b, cal_a, ds, "prev-queue-shifts", f"{ds} 放在前一天训练（队列）")
                    return
                # 钉死那条路（P8-B §3.2）
                block = []
                dd = date.fromisoformat(ds)
                while True:
                    r = (cal_b.get(dd.isoformat()) or {})
                    if r.get("kind") != "custom" or r.get("settled"):
                        break
                    block.append(dd.isoformat())
                    dd += timedelta(days=1)
                for here, nxt in zip(block, block[1:]):
                    check(mains_of(cal_a.get(here)) == mains_of(cal_b.get(nxt)),
                          "prev-pinned-block",
                          f"钉死块前移：{here} 应该接过 {nxt} 的 {mains_of(cal_b.get(nxt))}，"
                          f"实际 {brief(cal_a.get(here))}")
                if TOLERATE_KNOWN and x in A_IDS + B_IDS:
                    return
                for n in range(-10, CHECK_DAYS + 1):
                    k = d(n)
                    if k >= tdate:
                        break
                    check(brief(cal_a.get(k)) == brief(cal_b.get(k)), "prev-pinned-block",
                          f"钉死块前移改到了块之前的 {k}：{brief(cal_b.get(k))} → "
                          f"{brief(cal_a.get(k))}")
                # spec §3.2 还说「交换留下的块（都占轮转位），块之后一天都不动」。这句话照字面
                # 不成立：块尾从「钉死、占位、不取课」变成「自动排课、占位、取一节」，块尾轮到的
                # 那个片单后面的课都提前一位（另一个片单不动，所以原测试只看块后第一天看不出来）。
                # 这正是「后面的课都提前一天」，不算 bug，不查。
                turns = [(cal_b.get(k) or {}).get("turns") for k in block]
                if all(t == 0 for t in turns):
                    keeps_queue(ctx, cal_b, cal_a, ds, "prev-pinned-block", "改主课留下的块前移")
            if kind == "prev_undo" and row["kind"] == "workout":
                desc += "，再在目标日拆开"
                mid = calendar(app.store())
                try:
                    _prev(None, mid)
                except Violation as v:
                    v.msg = f"{desc}（第一步）\n    {v.msg}"
                    v.cal_before, v.cal_after = cal_b, mid
                    raise
                n = len(mains_of(mid.get(tdate)))
                if n > 1:
                    s2, b2 = patch(app, tdate, {"courseCount": n - 1})
                    check(s2 == 200, "prev-undo", f"目标日 {tdate} 拆开返回 {s2} {b2}")

                    def _undo(after, cal_a):
                        if n2:
                            return
                        sb, sa = snapshot(cal_b, -10), snapshot(cal_a, -10)
                        diff = [k for k in sb if sb[k] != sa[k]]
                        check(not diff, "prev-undo",
                              f"放在前一天训练再拆开，这些天没回来："
                              f"{[(k, sb[k], sa[k]) for k in diff[:4]]}")
                    extra_checks.append(_undo)
                    if tdate == d(0):
                        touches_today = "slot0"
            else:
                extra_checks.append(_prev)

    elif kind == "split":
        cands = [x for x in opn + [d(0)]
                 if (cal_b.get(x) or {}).get("kind") == "workout"
                 and len(mains_of(cal_b.get(x))) > 1]
        ds = pick(sorted(set(cands)), op[1])
        if ds is None:
            return "（拆开：没有并了课的日子，跳过）"
        n = len(mains_of(cal_b[ds]))
        desc = f"拆开 {ds}（{n} → {n - 1} 节）"
        status, body = patch(app, ds, {"courseCount": n - 1})
        if ds == d(0):
            touches_today = "slot0"

        def _split(after, cal_a, ds=ds, n=n):
            check(len(mains_of(cal_a.get(ds))) == n - 1, "split-does-it",
                  f"{ds} 拆开之后应该 {n - 1} 节，实际 {brief(cal_a.get(ds))}")
            keeps_queue(ctx, cal_b, cal_a, ds, "split-does-it", f"拆开 {ds} ")
        if status == 200:
            extra_checks.append(_split)

    elif kind == "merge":
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") == "workout"
                 and len(mains_of(cal_b.get(x))) < 3]
        ds = pick(cands, op[1])
        if ds is None:
            return "（并课：没有训练日，跳过）"
        n = len(mains_of(cal_b[ds]))
        desc = f"并课 {ds}（{n} → {n + 1} 节）"
        status, body = patch(app, ds, {"courseCount": n + 1})

        def _merge(after, cal_a, ds=ds, n=n):
            check(len(mains_of(cal_a.get(ds))) == n + 1, "merge-does-it",
                  f"{ds} 并课之后应该 {n + 1} 节，实际 {brief(cal_a.get(ds))}")
            keeps_queue(ctx, cal_b, cal_a, ds, "merge-does-it", f"并课 {ds} ")
        if status == 200:
            extra_checks.append(_merge)

    elif kind == "extra":
        ds = pick([d(0)] + [x for x in opn if x != d(0)], op[1])
        vid = pick(A_IDS + B_IDS, op[2])
        desc = f"加练 {ds} + {vid}"
        status, body = patch(app, ds, {"addExtra": {"videoId": vid, "id": vid,
                                                    "title": vid.upper(), "durationSec": 600}})
        if ds == d(0):
            touches_today = "extras"
        settled_target = settled_of(days_b.get(ds)) is not None

        def _extra(after, cal_a, ds=ds, vid=vid, settled_target=settled_target):
            check(vid in extras_of(cal_a.get(ds)), "future-extra-is-inert",
                  f"{ds} 加练 {vid} 没加上")
            if not settled_target:
                check_extra_holds_one_course(cal_b, cal_a, ds, vid, True,
                                             "future-extra-is-inert", f"未来日子 {ds} 加练 {vid} ",
                                             ctx.cfg.mode, before)
        if status == 200:
            extra_checks.append(_extra)

    elif kind == "unextra":
        cands = [x for x in sorted(days_b) if x >= d(0) and (days_b[x].get("extras") or [])]
        ds = pick(cands, op[1])
        if ds is None:
            return "（删加练：没有加练，跳过）"
        exs = list(days_b[ds].get("extras") or [])
        gone = exs.pop(0)
        gvid = extra_video_id(gone)
        was_moved = (ds, gvid) in ctx.moved
        desc = f"删加练 {ds} − {gvid}" + ("（挪过来的那条）" if was_moved else "")
        status, body = patch(app, ds, {"extras": exs})
        if ds == d(0):
            touches_today = "extras"
        settled_target = settled_of(days_b.get(ds)) is not None
        if status == 200:
            ctx.moved.discard((ds, gvid))

            def _unextra(after, cal_a, ds=ds, gvid=gvid):
                check(gvid not in extras_of(cal_a.get(ds)), "future-extra-is-inert",
                      f"{ds} 删加练 {gvid} 没删掉")
                # 带走轮转位的那种（队列课挪进钉死日子）删掉，后面的课整体退回一天，
                # 形状变了，不在这条的范围里（`tests/test_merged_courses.py::
                # test_deleting_the_moved_extra_puts_everything_back` 钉着）。
                if not settled_target and not gone.get("takesTurn"):
                    check_extra_holds_one_course(cal_b, cal_a, ds, gvid, False,
                                                 "future-extra-is-inert",
                                                 f"未来日子 {ds} 删加练 {gvid} ", ctx.cfg.mode,
                                                 before)
            extra_checks.append(_unextra)

    elif kind in ("check", "uncheck"):
        t = d(0)
        today_rec = days_b.get(t) or {}
        user_extras = [extra_video_id(e) for e in today_rec.get("extras") or []
                       if (t, extra_video_id(e)) not in ctx.moved]
        if kind == "check":
            if today_rec.get("completed"):
                return "（打卡：今天已经打过卡，跳过）"
            desc = "打卡今天"
            status, body = app.request("POST", "/api/days/complete", {"date": t})
        else:
            if not today_rec.get("completed"):
                return "（取消打卡：今天没打卡，跳过）"
            desc = "取消打卡今天"
            status, body = patch(app, t, {"completed": False})
        touches_today = "row"

        # 取消打卡：今天回到「推算」，未来某个钉死日子如果钉的正是今天这节，推算会把它
        # 让给那一天（P6 §4.5）——这是用户自己钉出来的重复，不查。
        # P9 之前的过渡语义：未来日子上的加练和钉子一样占住那节课，同理。
        repinned = kind == "uncheck" and set(mains_of(cal_b.get(t))) & (
            {v for k, v in pins(cal_b).items() if k > t}
            | {v for k, r in cal_b.items() if k > t and not r.get("settled") for v in extras_of(r)})
        # sequential 下取消打卡：今天回到推算，未来日子上钉着 / 加练着（P9 之前的过渡语义，加练
        # 也占位）一节还没开练的片单的课，那个片单就成了「已开头」，今天改去练它——N2 的
        # sequential 那一半（`docs/plans/2026-10-10-n2-swap-across-rounds.md`），放行。
        if kind == "uncheck" and ctx.cfg.mode == "sequential":
            lead = next((m.get("playlistId") for m in (cal_b.get(t) or {}).get("mains") or []), None)
            held = [v for k, r in cal_b.items() if k > t and not r.get("settled")
                    for v in (mains_of(r) if r.get("kind") == "custom" else ()) + extras_of(r)]
            # 取消打卡之后今天不再算练过：从「进入推算时」的计数里把今天那几节拿掉。
            counts = held_counts(cal_b)
            counts.subtract(v for v in mains_of(cal_b.get(t)) + extras_of(cal_b.get(t)) if v)
            if held_overtakes(before, counts, held, lead):
                repinned = True

        def _check(after, cal_a, user_extras=user_extras):
            if repinned:
                return
            tb, ta = brief(cal_b.get(t)), brief(cal_a.get(t))
            check(tb == ta, "checkin-keeps-calendar", f"打卡 / 取消打卡改了今天的课：{tb} → {ta}")
            if not user_extras:
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                diff = [k for k in sb if sb[k] != sa[k]]
                check(not diff, "checkin-keeps-calendar",
                      f"打卡 / 取消打卡改了这些天：{[(k, sb[k], sa[k]) for k in diff[:4]]}")
        if status == 200:
            extra_checks.append(_check)
    else:
        raise ValueError(op)

    desc = f"{desc} → {status}" + (f" {body.get('error')}" if status != 200 and body else "")
    after = app.store()
    cal_a = calendar(after)
    try:
        check(status is None or status < 500, "no-5xx", f"{desc}")
        if status is not None and status != 200:
            check(after == before, "refused-writes-nothing", f"{desc} 却改了 store")
        check_past(before, after, cal_b, cal_a, touches_today)
        for fn in extra_checks:
            fn(after, cal_a)
        check_queue_consistent(after, cal_a, ctx.moved)
    except Violation as v:
        v.msg = f"{desc}\n    {v.msg}"
        v.cal_before, v.cal_after = cal_b, cal_a
        raise
    return desc


# ---------------------------------------------------------------------------
# 跑一个序列、最小化
# ---------------------------------------------------------------------------


def reseed(cfg: Cfg) -> None:
    """过去先按「今天还没打卡」固定一遍（真实用法里第一次打开页面就会这样），
    再打今天的卡。一次把昨天和今天一起固定，今天会按「昨天练过了」排——那是
    提前给未来日子打卡才会出现的形状，不是这里要测的。"""
    uid = models.owner_user_id()
    models.save_store(seed_store(cfg.mode, cfg.today_done, cfg.past), uid)
    store = models.load_store(uid)
    if cfg.today_done:
        rec(store, 0, status="completed", completed=True, completedAt=f"{d(0)}T09:00:00")
    models.save_store(store, uid)


def run_sequence(app: Boot, cfg: Cfg, ops: list[tuple]) -> tuple[Violation | None, list[str]]:
    reseed(cfg)
    ctx = Ctx(app, cfg)
    log = []
    for i, op in enumerate(ops):
        try:
            log.append(run_op(ctx, op))
        except Violation as v:
            v.step = i
            log.append(f"✗ {v.msg}")
            return v, log
    return None, log


def shrink(app: Boot, cfg: Cfg, ops: list[tuple], inv: str,
           budget: float = 20.0) -> tuple[list[tuple], Violation, list[str]]:
    """逐步删减：删掉一步还以同一条不变量失败，就删掉它。"""
    deadline = time.time() + budget
    v, log = run_sequence(app, cfg, ops)
    assert v is not None
    ops = ops[: v.step + 1]
    changed = True
    while changed and time.time() < deadline:
        changed = False
        for i in range(len(ops) - 1, -1, -1):
            trial = ops[:i] + ops[i + 1:]
            if not trial:
                continue
            tv, tlog = run_sequence(app, cfg, trial)
            if tv is not None and tv.inv == inv:
                ops, v, log = trial[: tv.step + 1], tv, tlog
                changed = True
                break
    return ops, v, log


def report(cfg: Cfg, seed: int, ops: list[tuple], v: Violation, log: list[str]) -> str:
    out = [f"=== 不变量 {v.inv} 失败（种子 {seed}，{cfg}，今天 {d(0)}）",
           f"最小化后的操作序列：{ops!r}",
           "逐步：", *[f"  {i + 1}. {line}" for i, line in enumerate(log)]]
    if v.cal_before is not None:
        out += ["失败那一步之前：", render(v.cal_before),
                "失败那一步之后：", render(v.cal_after)]
    return "\n".join(out)


CFGS = [(mode, today_done) for mode in ("rotate", "sequential") for today_done in (False, True)]
PAST_KINDS = ("done", "missed", "rest")


def cfg_for(seed: int, mode: str, today_done: bool) -> Cfg:
    rng = random.Random(seed * 7919 + 13)
    past = tuple(rng.choice(PAST_KINDS) if rng.random() < 0.5 else "done" for _ in range(3))
    return Cfg(mode, today_done, past)


def explore(seeds: range, *, budget: float = TIME_BUDGET, shrink_budget: float = 15.0,
            verbose: bool = False) -> dict[str, tuple]:
    """跑一批种子，每条不变量留第一个失败。返回 {inv: (cfg, seed, ops, v, log)}。"""
    found: dict[str, tuple] = {}
    hits: Counter = Counter()
    deadline = time.time() + budget
    with Boot(seed=lambda: reseed(Cfg("rotate", False, ("done",) * 3))) as app:
        for seed in seeds:
            for mode, today_done in CFGS:
                if time.time() > deadline:
                    break
                cfg = cfg_for(seed, mode, today_done)
                ops = gen_ops(random.Random(seed))
                v, log = run_sequence(app, cfg, ops)
                if v is None:
                    continue
                hits[v.inv] += 1
                if v.inv not in found:
                    found[v.inv] = (cfg, seed, ops, v, log)
        shrunk = {}
        for inv, (cfg, seed, ops, v, log) in found.items():
            sops, sv, slog = shrink(app, cfg, ops, inv, budget=shrink_budget)
            shrunk[inv] = (cfg, seed, sops, sv, slog)
    if verbose:
        print("命中次数：", dict(hits))
    return shrunk


def test_random_day_op_sequences_keep_the_invariants():
    """随机序列 + 不变量。默认每种开局 `DAY_OPS_SEEDS`（5）个种子、总时长 ≤ `DAY_OPS_BUDGET`。"""
    found = explore(range(DEFAULT_SEEDS))
    if found:
        text = "\n\n".join(report(cfg, seed, ops, v, log)
                           for _inv, (cfg, seed, ops, v, log) in sorted(found.items()))
        print(text)
        raise AssertionError(f"{len(found)} 条不变量失败：{sorted(found)}\n\n{text}")


# ---------------------------------------------------------------------------
# 随机测试找到的 bug：确定性复现（都已修好）
# ---------------------------------------------------------------------------
#
# 每条都是随机测试最小化之后的样子，改写成具体日期。热修第一轮的三条（钉死日子挪成加练后
# 又被排一次 / 并到已打卡的今天什么都没变 / 队列日的前一天钉死就 409）在
# `tests/test_merged_courses.py`，不在这里重复写。N2 的两条（跨遍 / sequential 交换）留给 P9，
# 复现在 `docs/plans/2026-10-10-n2-swap-across-rounds.md`。


def _seed_with(store: dict):
    return lambda: models.save_store(store, models.owner_user_id())


def _ids(app: Boot, frm: int, to: int) -> list:
    cal = calendar(app.store())
    return [mains_of(cal.get(d(n))) if (cal.get(d(n)) or {}).get("kind") != "rest" else "rest"
            for n in range(frm, to)]


def test_check_in_settles_the_course_that_was_shown():
    """打卡固定的必须是此刻显示的那一行（`app/api/days.py` 尾部注释）。

    今天排到 a1；把 3 天后改主课成 a1（P6 §4.5：其他日子不再排它），今天显示 a2。
    打卡 → 今天固定成了 **a1**：`settle_past` 调 `build_forward_schedule(until=今天)`，
    `start_simulating` 只预记 `[今天, until]` 之间的改主课视频，3 天后那天的 a1 没被记上。
    于是用户练的是 a2，记录里是 a1，a1 这一遍出现两次，a2 还会再排一次。
    """
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    with Boot(seed=_seed_with(store)) as app:
        status, body = patch(app, d(3), {"overrideVideo": video_body("yt:a1"),
                                         "mainOverrideVideoId": "yt:a1"})
        assert status == 200, (status, body)
        shown = _ids(app, 0, 1)[0]
        assert shown == ("yt:a2",), shown

        status, body = app.request("POST", "/api/days/complete", {"date": d(0)})
        assert status == 200, (status, body)
        fixed = settled_of(app.store()["days"][d(0)])
        assert [s["videoId"] for s in fixed["slots"]] == ["yt:a2"], (
            f"今天显示 a2，打卡后固定成了 {fixed['slots']}")


def test_overnight_settle_fixes_the_course_that_was_shown():
    """同一个根因，不需要打卡：过了零点，昨天按 `until=昨天` 固定，后面钉着的视频没被预记，
    昨天的固定记录里是一节它那天从来没显示过的课（P5：过去就是那天看到的样子）。"""
    from app.settle import settle_past

    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    rec(store, 3, mainOverrideVideoId="yt:a1", status="planned")
    shown_today = mains_of(calendar(store).get(d(0)))
    assert shown_today == ("yt:a2",), shown_today
    settle_past(store, today=TODAY + timedelta(days=1))     # 明天打开页面
    fixed = settled_of(store["days"][d(0)])
    assert [s["videoId"] for s in fixed["slots"]] == ["yt:a2"], (
        f"昨天显示的是 a2，固定成了 {fixed['slots']}")


def test_train_with_previous_day_stops_at_a_rest_day_that_holds_a_turn():
    """N3（原 `test_known_bug_train_with_previous_day_across_a_swapped_in_rest_moves_the_wrong_course`）。

    P8 §3.1 能跨休息日的理由是「休息日不占队列位（turns 为 0）」。可交换把休息换到一个
    训练日上时，那天的休息**占着**轮转位（`takesTurn`，P6 §4.5 修订框）。跨过它并课，目标日
    多吃的是休息日那一位轮到的片单的课，不是被点的那天的课——按钮说「这节课挪到 X 日」，
    挪过去的是别的课。所以往前找遇到占位的休息日就停：没有目标日，按钮不出现，
    服务端 400「前一天不是训练日，挪不过去」，一个字节不落库。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    rec(store, 5, status="rest", restReason="休息")
    with Boot(seed=_seed_with(store)) as app:
        status, body = app.request("POST", "/api/days/swap", {"dateA": d(2), "dateB": d(5)})
        assert status == 200, (status, body)
        cal = calendar(app.store())
        assert cal[d(2)]["kind"] == "rest" and cal[d(2)]["turns"] == 1, cal[d(2)]

        before = app.store()
        status, body = patch(app, d(3), {"trainWithPreviousDay": True})
        assert status == 400, (status, body.get("error"))
        assert body["error"] == "前一天不是训练日，挪不过去", body
        assert app.store() == before


def test_train_with_previous_day_still_crosses_a_plain_rest_day():
    """反面：普通休息日（turns 为 0）照旧跨得过去（P8 §3.1）。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    rec(store, 2, status="rest", restReason="休息")
    with Boot(seed=_seed_with(store)) as app:
        clicked = mains_of(calendar(app.store())[d(3)])[0]
        status, body = patch(app, d(3), {"trainWithPreviousDay": True})
        assert status == 200, (status, body.get("error"))
        assert clicked in mains_of(calendar(app.store())[d(1)])


def test_adding_an_extra_does_not_relabel_past_days():
    """P5：已固定的日子一格都不变。加练一节片库里的视频，`add_day_extra` 把片库记录的
    `sourceName` 改成「加练」（原来是空串时），这个视频**排在过去某天的主课**上，那一行的
    标签就从「A Day1」变成「加练 Day1」——往后的每一天也一样。只在片库记录既没有 `playlistId`
    也没有 `sourceName` 时出现（老数据、片库里没有记录的视频）。"""
    store = two_playlists(start=-2, a=A_LEN, b=B_LEN)
    rec(store, -2, status="completed", completed=True, completedAt=f"{d(-2)}T09:00:00")
    with Boot(seed=_seed_with(store)) as app:
        past = calendar(app.store())[d(-2)]
        assert past["displayLabel"] == "A Day1", past["displayLabel"]
        vid = mains_of(past)[0]
        status, body = patch(app, d(3), {"addExtra": {"videoId": vid, "id": vid,
                                                       "title": vid.upper(), "durationSec": 600}})
        assert status == 200, (status, body)
        label = calendar(app.store())[d(-2)]["displayLabel"]
        assert label == "A Day1", f"过去那天的标签变成了 {label!r}"



def test_adding_an_extra_does_not_rewrite_the_library_record():
    """N4 的一般形：加练只能给片库里**没有**的视频建记录；已有记录的 `sourceName` /
    `playlistId` / `url` 一个字都不许改（它们决定过去每一行的标签和链接）。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    store["library"]["videos"]["yt:a3"]["playlistId"] = "yt:PLA"
    with Boot(seed=_seed_with(store)) as app:
        lib_before = dict(app.store()["library"]["videos"]["yt:a3"])
        status, body = patch(app, d(3), {"addExtra": {
            "videoId": "yt:a3", "id": "yt:a3", "title": "YT:A3", "durationSec": 600,
            "url": "https://www.youtube.com/watch?v=a3", "sourceName": "别的来源"}})
        assert status == 200, (status, body)
        lib_after = app.store()["library"]["videos"]["yt:a3"]
        for key in ("sourceName", "playlistId", "url"):
            assert lib_after.get(key) == lib_before.get(key), (key, lib_before, lib_after)

        status, body = patch(app, d(4), {"addExtra": {
            "videoId": "yt:zz", "id": "yt:zz", "title": "ZZ", "durationSec": 300}})
        assert status == 200, (status, body)
        assert app.store()["library"]["videos"]["yt:zz"]["sourceName"] == "加练"


if __name__ == "__main__":
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    res = explore(range(n), budget=float(sys.argv[2]) if len(sys.argv) > 2 else 600,
                  shrink_budget=30, verbose=True)
    for inv, (cfg, seed, ops, v, log) in sorted(res.items()):
        print(report(cfg, seed, ops, v, log))
        print()
