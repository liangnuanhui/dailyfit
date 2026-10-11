"""日子操作的随机序列 + 不变量（找还没被发现的 bug 用）。

每个序列：一份种子 store（过去三天随机打卡 / 没练 / 休息，今天打没打卡两种开局，
rotate / sequential 两种模式），然后 5–15 步随机操作，全部走 HTTP（`Boot`）。
每一步之后查一遍不变量，失败就把操作序列逐步删减到最短，连同那几天的日历打出来。

P9-A 起这份文件是 P9 的验收之一（`docs/plans/2026-10-08-p9a-plan.md` Task 9）：
热修期间为 N2 做的放行全部删掉（`docs/plans/2026-10-10-n2-swap-across-rounds.md`），
和 P9 语义冲突的不变量按 P9 spec 改写，每一条后面写着依据。

## 不变量（每条都写了依据；「Q」= 从今天起所有训练日主课按日期排成的队列流）

* ``no-5xx``：任何操作不许 500。
* ``refused-writes-nothing``：返回 4xx 的请求一个字节都不落库（`app/api/days.py`
  `add_day_extra` 那段注释：抛出去就**不会走到下面的 save_store**）。
* ``past-unchanged``：今天以前的每一行的课、每一份写定的 `plan` 逐字节不变；已固定的今天
  也不变，除非这一步本来就是冲着今天的（打卡 / 取消打卡 / 拆开 / 加练 / 并到今天）
  （P5 spec §6，P9 spec §2.5，`tests/test_settled_leak_table.py`）。
* ``past-display-unchanged``：同上，比的是整行（标签、片单名……），不只是课。
* ``queue-consistent``：P9 spec §2.2 的规则从外面逐日重放一遍。「练过几次」= 已写定且
  打了卡的主课和加练，再**按日期**加上走过的每一天（排出来的课、手动行的课、那天的加练）；
  每一个**自动行**排出来的课必须正好是
  ``next_course(序列, 练过几次 + 后面占住的)``——「后面占住的」= 这天之后手动行里的
  自选视频（`playlistId` 为空）和这天及以后的加练（spec §2.2 第 3、4 条，P9 裁定 D1/D3）。
  手动行照表出，不查。
* ``manual-rows-stay``：一步操作之后，它没碰过的每一个手动行（`plan.manual`）逐字节不变
  （spec §2.4「谁打」表、§6 第 2 条：休息 / 放在前一天训练造成的顺延 / 提前，手动行不跟着动）。
* ``swap-only-two-days``：交换只改那两天，两天的内容互换，别的日子一节不变
  （P6 spec §4.5 修订框；P9 spec §3.1：先冻结整段再交换两端，构造性地成立）。
* ``swap-is-own-undo``：同一对日子交换两次，日历逐格回到原样（`kind` 也一样：P9 起
  交换搬的是 `kind` / `slots`，不再借改主课视频，spec §3.1）。
* ``swap-available``：两个不同的、没过去的日子（都在日历上）交换必须 200——P9-B 起并了课
  的日子也能换（spec §3.1 末段）。
* ``insert-only-range``：把 from 插到 to（P9 spec §3.2，P9-B）：区间之外每一天逐格不变
  （裁定第 4 条、spec §2.3）；区间之内是原来那一段循环移一位——to 是原来 from 的课，
  其余每天是原来相邻那天的课（`kind` 和主课一起比）；区间里每一天的 `turns` 和加练
  原地不动（spec §2.3、§3.2）。
* ``insert-is-undone-by-reverse``：from → to 之后再 to → from，日历逐格回到原样。
* ``insert-available``：两个不同的、没过去的日子插入必须 200（和 ``swap-available`` 同理）。
* ``prev-does-it``：「放在前一天训练」返回 200，那节课必须出现在目标日的主课里，
  这天回到自动行（P8 spec §3；P9 spec §3.5：被挪的课一律进目标日的 `slots`，不再变成加练；
  这天「删掉 `plan`、回到自动行，生成器会把下一节课填进来」——填进来的可以正好是下一遍的
  同一节，由 ``queue-consistent`` 查）。
* ``prev-available``：P8 §5.3 说按钮该出现的情形，服务端不许拒绝。P9 起往前跨休息日
  不再看它占不占轮转位（spec §3.5、P9 裁定 D5），目标日加上这天的课不超过 10 节就该放行。
* ``prev-queue-shifts``：「放在前一天训练」之后，这天起自动行排出来的课串整体提前一天：
  这天原来是自动行，课串正好少了它那一节；原来是手动行，课串不变（spec §3.5「后面整体
  提前一天」）。
* ``prev-undo``：自动排的日子「放在前一天训练」之后在目标日「拆开」，日历回到原样
  （P8 §2 第 6 条；spec §3.5「拆开反过来」）。
* ``split-does-it`` / ``merge-does-it``：节数真的变了，Q 不变（P6 §4.5 修订表；
  `test_merging_pulls_the_next_course_and_moves_the_plan_earlier`）。
* ``rest-keeps-queue`` / ``rest-undo``：自动行休息 / 取消休息不改 Q（「这节课挪到第二天」），
  休息再取消，日历回到原样（spec §3.4）。手动行上点休息会把手动内容换成休息，取消休息
  回到自动行（spec §3.4「删掉这一行的 plan」），不查 Q。
* ``pin-does-it`` / ``pin-keeps-streams``：改主课视频之后那天显示的就是它；改成一个不在
  任何跟练片单里的视频（原来是自动行），**后面不顺延**：每个片单自己的课串不变，只是被换掉
  的那节由它的片单的下一个训练日接着排（spec §3.3、§6 第 4 条）。清掉一个片单外视频的改主课
  同理（回到自动行，课串不变）。
* ``future-extra-holds-one-course``：没写定的日子上加一条加练 = 那节课的「一次出现」
  （P9 裁定 D3，取代 P6 §4.2 修订 3）：自动行里那节课（从今天起第一次出现的那次）让给这条
  加练，同一个片单的下一节补位；删掉就还回来；其他一切不变。
* ``restore-available`` / ``restore-does-it``：没过去的手动行「恢复自动排课」必须 200，
  之后这一天没有 `plan`（P9 spec §6 第 3 条，P9-C）。它造成的顺延 / 提前由
  ``queue-consistent`` 查，别的手动行由 ``manual-rows-stay`` 查。
* ``checkin-keeps-calendar``：打卡 / 取消打卡今天（今天没有加练），整张日历的课一节不变
  ——打卡固定的正是此刻显示的那一行（`app/api/days.py` 尾部注释）。取消打卡时，如果后面
  某个手动行的自选视频 / 某天的加练就是今天这节（用户自己排出来的重复，spec §2.2 第 3 条
  会让今天让开它），不查。

**和手动行有关的 Q / 课串比较**：spec §6 第 2 条定了休息 / 放在前一天训练 / 并课拆课造成
顺延或提前时，手动行原地不动，自动行绕着它们走——课串不再是「整体挪一天」。所以
``keeps_queue`` 和 ``*-keeps-streams`` 在操作那天之后还有带课（或占轮转位）的手动行时
不查，`manual-rows-stay` 和 `queue-consistent` 照查。sequential 下操作那天起有加练时同样
不查（``shift_unchecked``：加练让片单从那一天起算「开了头」，spec §2.2 第 5 条、§3.7）。
``split-does-it`` 拆的那天自己是手动行、而且它在某次「并进已固定的今天」之前就在
（``Ctx.stranded``）时也不比 Q：那次后面的自动行整体提前，它原地不动（spec §9.3 第 1 条）。
拆下来的那节被拆的那天之后、没写定的日子上的加练占着时也不比 Q（spec §3.7、D3、§9.3 第 1 条）。

## 跑法

默认每种开局只跑几个种子（几秒钟）。想多跑：

    DAY_OPS_SEEDS=200 DAY_OPS_BUDGET=600 .venv/bin/python -m tests.run day_ops_invariants

排查被某条失败盖住的别的失败：`DAY_OPS_SKIP=swap,swap2`（不生成这几种操作）、
`DAY_OPS_MUTE=swap-only-two-days,...`（这几条不变量不查）。也可以直接
`python -m tests.test_day_ops_invariants 200 300`（200 个种子、最多 300 秒，打印每条
不变量的命中次数和最小化结果）。单跑一个种子：`DAY_OPS_ONLY_SEED=508`。种子是 P9-C 加
「恢复自动排课」之前记下的，要配 `DAY_OPS_SKIP=restore` 才是当时那条序列。

文件末尾是随机测试找出来的 bug 各自的确定性复现（都已修好、是绿的）。N2 的两条在
`tests/test_plan_engine.py`。
"""

from __future__ import annotations

import os
import random
import time
from collections import Counter
from datetime import date, timedelta

from app import models
from app.plan import is_manual, is_recorded, plan_of, plan_slots
from app.schedule import (
    build_schedule,
    extra_video_id,
    next_course,
    playlist_order,
    playlist_sequence,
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
# 只跑这一个种子（四种开局都跑），复现报告里的某个种子用。
ONLY_SEED = os.environ.get("DAY_OPS_ONLY_SEED")
TIME_BUDGET = float(os.environ.get("DAY_OPS_BUDGET", "25"))
REST_PLAN = {"kind": "rest", "slots": [], "turns": 0, "restReason": "休息", "manual": True}


# ---------------------------------------------------------------------------
# 种子 store
# ---------------------------------------------------------------------------


def seed_store(mode: str, today_done: bool, past: tuple[str, ...]) -> dict:
    s = two_playlists(start=-len(past), a=A_LEN, b=B_LEN)
    s["settings"]["scheduleMode"] = mode
    for i, kind in enumerate(past):
        n = i - len(past)
        if kind == "done":
            rec(s, n, completed=True, completedAt=f"{d(n)}T09:00:00")
        elif kind == "rest":
            rec(s, n, plan=dict(REST_PLAN))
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



def manual_rows_from(store: dict, ds: str) -> list[str]:
    """`ds` 之后（不含）还没写定、带课或者占轮转位的手动行。

    spec §6 第 2 条：顺延 / 提前时它们原地不动，自动行绕着它们走，课串不再是「整体挪
    一天」——有它们时 ``keeps_queue`` / ``keeps_streams`` 不查。不占位、没课的手动休息日
    不影响课串，不算。
    """
    out = []
    for k, r in (store.get("days") or {}).items():
        if k <= ds or not is_manual(r):
            continue
        p = plan_of(r)
        if plan_slots(p) or p.get("turns"):
            out.append(k)
    return sorted(out)


def dated_extras_from(store: dict, ds: str) -> list[str]:
    """`ds` 起（含）还没写定、带着加练的日子。"""
    return sorted(k for k, r in (store.get("days") or {}).items()
                  if k >= ds and not is_recorded(r) and (r.get("extras") or []))


def shift_unchecked(ctx, store_b: dict, store_a: dict, ds: str) -> bool:
    """「课串整体挪一天」比不了的情形：`ds` 之后有手动行（见 ``manual_rows_from``），或者
    sequential 下 `ds` 起有加练。

    后一条（P9-B 加插入操作之后随机序列变了，撞出来的；main 上的 P9-A 代码同样复现）：
    加练属于日期（spec §3.7），sequential 里「这一遍开没开头」只看走过的日子（spec §2.2
    第 5 条），所以一条加练让它的片单**从那一天起**算开了头。课串整体挪一天之后，两个片单
    打平的那一天落在加练的前面还是后面就变了，谁先练也跟着变——这是规则本身，不是 bug。
    rotate 不受影响：轮到哪个片单只看 `turn`，取哪一节看的是 `counts + ahead`，加练在
    前在后加起来是同一个数。
    """
    if manual_rows_from(store_b, ds) or manual_rows_from(store_a, ds):
        return True
    return ctx.cfg.mode == "sequential" and bool(
        dated_extras_from(store_b, ds) or dated_extras_from(store_a, ds))


def keeps_queue(ctx, store_b: dict, store_a: dict, cal_b: dict, cal_a: dict, ds: str,
                inv: str, what: str) -> None:
    """Q 不变（只是在日期上整体挪动）。比不了的时候不查（见 ``shift_unchecked``）。"""
    if shift_unchecked(ctx, store_b, store_a, ds):
        return
    qb, qa = queue_stream(cal_b), queue_stream(cal_a)
    check(same_prefix(qb, qa), inv,
          f"{what}之后队列流变了：\n      前 {qb[:14]}\n      后 {qa[:14]}")


def keeps_streams(ctx, store_b: dict, store_a: dict, cal_b: dict, cal_a: dict, ds: str,
                  inv: str, what: str) -> None:
    """一天在自动行和「片单外的自选视频」之间换来换去（改主课 / 清掉改主课，spec §3.3）：
    rotate 下每个片单自己的课串不变；sequential 下 Q 不变。比不了的时候不查（见
    ``shift_unchecked``）。"""
    if shift_unchecked(ctx, store_b, store_a, ds):
        return
    if ctx.cfg.mode == "sequential":
        qb, qa = queue_stream(cal_b), queue_stream(cal_a)
        check(same_prefix(qb, qa), inv,
              f"{what}之后队列流变了：\n      前 {qb[:14]}\n      后 {qa[:14]}")
        return
    _shape_b, per_b = streams(cal_b)
    _shape_a, per_a = streams(cal_a)
    for pid in set(per_b) | set(per_a):
        b, a = per_b.get(pid, []), per_a.get(pid, [])
        check(same_prefix(b, a), inv,
              f"{what}之后 {pid} 的课串变了：\n      前 {b[:10]}\n      后 {a[:10]}")


def other_manual_rows(store: dict, ds: str) -> list[str]:
    """除了 `ds`，还没写定的手动行（休息也算）。"""
    return sorted(k for k, r in (store.get("days") or {}).items() if k != ds and is_manual(r))


def auto_stream_from(store: dict, cal: dict[str, dict], ds: str) -> list[str]:
    """`ds` 起（含）没写定的**自动行**排出来的课，按日期排成一串。"""
    days = store.get("days") or {}
    out = []
    for k in sorted(cal):
        row = cal[k]
        if k < ds or row.get("settled") or row.get("kind") != "workout":
            continue
        if is_manual(days.get(k)):
            continue
        out.extend(mains_of(row))
    return out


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



def check_extra_holds_one_course(store_b: dict, store_a: dict, cal_b: dict, cal_a: dict,
                                 ds: str, vid: str, adding: bool, inv: str, what: str,
                                 mode: str) -> None:
    """P9 裁定 D3（取代 P6 §4.2 修订 3）：没写定的日子上的一条加练，是那节课的「一次出现」
    ——走到那天算练过一次，在那之前的自动行不抢先排它（spec §2.2 第 3 条）。所以加一条加练
    = 从今天起那节课第一次出现的那次让给它、由同一个片单的下一节补位；删掉 = 还回来。
    **其他一切不变**：每天是什么日子、来自哪个片单不变，休息 / 自选视频的日子一格不变，
    别的日子的加练不变。

    sequential（一个练完再练下一个）：让掉一节，这个片单这一遍就少一天，下一个片单提前一天
    开始——每天来自哪个片单本来就会变，比的是整条队列流：正好少（多）这一节。

    今天起有带课的手动行时，课串不比（自动行让位之后绕着它们走，spec §6 第 2 条，同
    ``keeps_queue``），后面那几条照比。
    """
    shape_b, per_b = streams(cal_b)
    shape_a, per_a = streams(cal_a)
    if manual_rows_from(store_b, d(-1)) or manual_rows_from(store_a, d(-1)):
        pass
    elif mode == "sequential":
        qb = [v for k, kind, _p in shape_b if kind == "workout" for v in mains_of(cal_b[k])]
        qa = [v for k, kind, _p in shape_a if kind == "workout" for v in mains_of(cal_a[k])]
        want, got = (drop_first(qb, vid), qa) if adding else (qb, drop_first(qa, vid))
        check(same_prefix(want, got), inv,
              f"{what}：队列流应该只{'让掉' if adding else '还回'} {vid} 一次：\n"
              f"      前 {qb[:14]}\n      后 {qa[:14]}")
    else:
        check(shape_a == shape_b, inv,
              f"{what}改了日子的形状 / 片单分配：\n      前 {shape_b[:10]}\n      后 {shape_a[:10]}")
        for pid in set(per_b) | set(per_a):
            b, a = per_b.get(pid, []), per_a.get(pid, [])
            want, got = (drop_first(b, vid), a) if adding else (b, drop_first(a, vid))
            check(same_prefix(want, got), inv,
                  f"{what}：{pid} 的课串应该只{'让掉' if adding else '还回'} {vid} 一次：\n"
                  f"      前 {b[:10]}\n      后 {a[:10]}")
    for k in sorted(cal_b):
        if k < d(0) or k == ds:
            continue
        rb, ra = cal_b.get(k) or {}, cal_a.get(k) or {}
        check(extras_of(ra) == extras_of(rb), inv, f"{what}改了 {k} 的加练")
        if rb.get("kind") != "workout":
            check(brief(ra) == brief(rb), inv, f"{what}改了 {k}：{brief(rb)} → {brief(ra)}")


def held_later(store: dict, cal: dict[str, dict]) -> list[tuple[str, str, bool]]:
    """(日期, 视频, 是不是加练)：没写定的日子上的自选视频（手动行里 `playlistId` 为空的格）
    和加练——P9 spec §2.2 第 4 条里「后面占住的」那些。"""
    days = store.get("days") or {}
    out = []
    for k in sorted(cal):
        row = cal[k]
        if row.get("settled"):
            continue
        rec_k = days.get(k) or {}
        if is_manual(rec_k):
            out += [(k, s["videoId"], False) for s in plan_slots(plan_of(rec_k))
                    if s.get("playlistId") is None and s.get("videoId")]
        out += [(k, v, True) for v in extras_of(row) if v]
    return out


def pins(store: dict, cal: dict[str, dict]) -> dict[str, str]:
    """今天起手动排的自选视频日子：{日期: 视频}。"""
    days = store.get("days") or {}
    return {ds: mains_of(r)[0] for ds, r in cal.items()
            if r.get("kind") == "custom" and mains_of(r) and ds >= d(0)
            and is_manual(days.get(ds))}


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


def check_queue_consistent(store: dict, cal: dict[str, dict]) -> None:
    """见模块 docstring 的 ``queue-consistent``（P9 spec §2.2，从外面重放一遍）。"""
    seqs = {pid: playlist_sequence(store, pid) for pid in dict.fromkeys(playlist_order(store))}
    days = store.get("days") or {}
    counts: Counter = Counter()
    holds = held_later(store, cal)
    for ds in sorted(cal):
        row = cal[ds]
        if row.get("settled"):
            if row.get("completed"):
                counts.update(v for v in mains_of(row) if v)
                counts.update(v for v in extras_of(row) if v)
            continue
        if row.get("kind") == "workout" and not is_manual(days.get(ds)):
            ahead = Counter(v for k, v, extra in holds if k > ds or (extra and k == ds))
            for m in row.get("mains") or []:
                pid, v = m.get("playlistId"), (m.get("video") or {}).get("id")
                seq = seqs.get(pid) or []
                want = next_course(seq, counts + ahead)
                if v != want:
                    raise Violation("queue-consistent",
                                    f"{ds} 排到 {v}，按「练过几次 + 后面占住的」应该是 {want}"
                                    f"（练过={dict(counts)}，占住={dict(ahead)}）")
                counts[v] += 1
        else:
            counts.update(v for v in mains_of(row) if v)
        counts.update(v for v in extras_of(row) if v)
        holds = [h for h in holds if h[0] != ds]


def check_manual_rows_stay(before: dict, after: dict, touched: set[str]) -> None:
    """见模块 docstring 的 ``manual-rows-stay``。"""
    db, da = before.get("days") or {}, after.get("days") or {}
    for ds, rb in db.items():
        if ds in touched or not is_manual(rb):
            continue
        check(plan_of(da.get(ds)) == plan_of(rb), "manual-rows-stay",
              f"没碰过的手动行 {ds} 变了：{plan_of(rb)} → {plan_of(da.get(ds))}")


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

    def recorded(store, ds):
        rec_ = (store.get("days") or {}).get(ds)
        return plan_of(rec_) if is_recorded(rec_) else None

    for ds in (before.get("days") or {}):
        if ds >= d(0):
            continue
        sb, sa = recorded(before, ds), recorded(after, ds)
        check(sb == sa, "past-unchanged", f"{ds} 写定的 plan 变了：{sb} → {sa}")
    t = d(0)
    sb, sa = recorded(before, t), recorded(after, t)
    if sb is None or sa is None or touches_today == "row":
        return
    if touches_today == "slot0":
        check((sb.get("slots") or [None])[0] == (sa.get("slots") or [None])[0],
              "past-unchanged", f"今天写定的 plan 第一节变了：{sb} → {sa}")
        return
    check(sb == sa, "past-unchanged", f"今天写定的 plan 变了：{sb} → {sa}")
    if touches_today != "extras":
        check(brief(cal_a.get(t)) == brief(cal_b.get(t)), "past-unchanged",
              f"已固定的今天变了：{brief(cal_b.get(t))} → {brief(cal_a.get(t))}")


# ---------------------------------------------------------------------------
# 操作
# ---------------------------------------------------------------------------

OP_WEIGHTS = {
    "swap": 3, "swap2": 1, "insert": 3, "insert2": 1, "pin": 3, "unpin": 2,
    "rest": 2, "unrest": 2, "rest_undo": 1,
    "prev": 6, "prev_undo": 2, "split": 2, "merge": 1, "extra": 2, "unextra": 2,
    "check": 1, "uncheck": 1, "restore": 2,
}


# 排查用：`DAY_OPS_SKIP=swap,swap2` 把某几种操作拿掉，看被它们盖住的别的失败。
SKIP_OPS = {k for k in os.environ.get("DAY_OPS_SKIP", "").split(",") if k}
# `DAY_OPS_MUTE=swap-only-two-days,...`：这几条不变量不查（看它们盖住的别的失败）。
MUTED = {k for k in os.environ.get("DAY_OPS_MUTE", "").split(",") if k}


def gen_ops(rng: random.Random) -> list[tuple]:
    kinds = [k for k in OP_WEIGHTS if k not in SKIP_OPS]
    weights = [OP_WEIGHTS[k] for k in kinds]
    ops = []
    for _ in range(rng.randint(5, 15)):
        k = rng.choices(kinds, weights)[0]
        if k in ("swap", "swap2", "insert", "insert2"):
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
        # 「放在前一天训练」并进已固定的今天时，后面已经在的手动行（见 ``_split``）。
        # 手动行一旦回到自动行就划掉。
        self.stranded: set[str] = set()


def open_days(store: dict) -> list[str]:
    """能做计划类操作的日子：今天（没固定的话）和之后 OP_SPAN 天。"""
    days = store.get("days") or {}
    return [d(n) for n in range(0, OP_SPAN + 1) if not is_recorded(days.get(d(n)))]


def pick(lst: list, i: int):
    return lst[i % len(lst)] if lst else None


def prev_training(cal: dict[str, dict], ds: str) -> dict | None:
    """P8 §3.1：往前只跨休息日，第一个有课的日子。P9 起占着轮转位的休息日也跨
    （spec §3.5、P9 裁定 D5：目标日接过的是这天的 `slots` 和 `turns`）。"""
    dd = date.fromisoformat(ds) - timedelta(days=1)
    while True:
        row = cal.get(dd.isoformat())
        if row is None:
            return None
        if row.get("kind") == "rest":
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
    touched: set[str] = set()       # 这一步本来就要改的手动行（`manual-rows-stay` 不查它们）
    status, body, desc = None, None, ""
    extra_checks = []

    def rec_of(store, ds):
        return (store.get("days") or {}).get(ds) or {}

    if kind in ("swap", "swap2"):
        lo = 0 if d(0) in opn else 1
        a, b = d(lo + op[1] % OP_SPAN), d(lo + op[2] % OP_SPAN)
        desc = f"交换 {a} ↔ {b}"
        # 冻结整段：a 到 b 之间每一天都写成手动行（spec §3.1），内容不变。
        touched = {x for x in cal_b if min(a, b) <= x <= max(a, b)}
        status, body = app.request("POST", "/api/days/swap", {"dateA": a, "dateB": b})
        if a != b:
            check(status == 200, "swap-available",
                  f"交换 {a} ↔ {b}（{brief(cal_b.get(a))} ↔ {brief(cal_b.get(b))}）"
                  f"按 spec 该放行，实际 {status} {body.get('error')}")
        if status == 200 and kind == "swap":
            def _swap(after, cal_a, a=a, b=b):
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                for ds in sb:
                    if ds in (a, b):
                        continue
                    check(sa[ds] == sb[ds], "swap-only-two-days",
                          f"交换 {a}↔{b} 改到了 {ds}：{sb[ds]} → {sa[ds]}")
                for x, y in ((a, b), (b, a)):
                    want = (sb[y][0], sb[y][1])
                    got = (sa[x][0], sa[x][1])
                    check(got == want, "swap-only-two-days",
                          f"交换 {a}↔{b} 之后 {x} 应该是 {want}，实际 {got}")
            extra_checks.append(_swap)
        if status == 200 and kind == "swap2":
            desc = f"交换两次 {a} ↔ {b}"
            s2, b2 = app.request("POST", "/api/days/swap", {"dateA": a, "dateB": b})
            check(s2 == 200, "swap-is-own-undo", f"第二次交换返回 {s2} {b2}")

            def _swap2(after, cal_a):
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                diff = [ds for ds in sb if sb[ds] != sa[ds]]
                check(not diff, "swap-is-own-undo",
                      f"交换两次之后这些天变了：{[(x, sb[x], sa[x]) for x in diff[:4]]}")
            extra_checks.append(_swap2)

    elif kind in ("insert", "insert2"):
        lo = 0 if d(0) in opn else 1
        a, b = d(lo + op[1] % OP_SPAN), d(lo + op[2] % OP_SPAN)
        desc = f"插入 {a} → {b}"
        span = sorted(x for x in cal_b if min(a, b) <= x <= max(a, b))
        # 冻结整段再循环移一位（spec §3.2）：这一段每一天都被碰了。
        touched = set(span)
        status, body = app.request("POST", "/api/days/insert", {"from": a, "to": b})
        if a != b:
            check(status == 200, "insert-available",
                  f"插入 {a} → {b} 按 spec 该放行，实际 {status} {body.get('error')}")
        if status == 200 and kind == "insert":
            # 目标日 ← 来源日：往前插 to 接 from、其余接前一天；往后插反过来。
            sources = [a] + span[:-1] if a > b else span[1:] + [a]
            source_of = dict(zip(span, sources))

            def _insert(after, cal_a, a=a, b=b, source_of=source_of):
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                for ds in sb:
                    if ds in source_of:
                        continue
                    check(sa[ds] == sb[ds], "insert-only-range",
                          f"插入 {a} → {b} 改到了区间外的 {ds}：{sb[ds]} → {sa[ds]}")
                for x, y in source_of.items():
                    want, got = sb[y][:2], sa[x][:2]
                    check(got == want, "insert-only-range",
                          f"插入 {a} → {b} 之后 {x} 应该是原来 {y} 的 {want}，实际 {got}")
                    check(sa[x][2] == sb[x][2], "insert-only-range",
                          f"插入 {a} → {b} 搬动了 {x} 的加练：{sb[x][2]} → {sa[x][2]}")
                    tb, ta = (cal_b.get(x) or {}).get("turns"), (cal_a.get(x) or {}).get("turns")
                    check(ta == tb, "insert-only-range",
                          f"插入 {a} → {b} 改了 {x} 的 turns：{tb} → {ta}")
            extra_checks.append(_insert)
        if status == 200 and kind == "insert2":
            desc = f"插入 {a} → {b} 再插回 {b} → {a}"
            s2, b2 = app.request("POST", "/api/days/insert", {"from": b, "to": a})
            check(s2 == 200, "insert-is-undone-by-reverse", f"插回去返回 {s2} {b2}")

            def _insert2(after, cal_a):
                sb, sa = snapshot(cal_b, 0), snapshot(cal_a, 0)
                diff = [ds for ds in sb if sb[ds] != sa[ds]]
                check(not diff, "insert-is-undone-by-reverse",
                      f"插入再插回之后这些天变了：{[(x, sb[x], sa[x]) for x in diff[:4]]}")
            extra_checks.append(_insert2)

    elif kind == "pin":
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") != "rest"]
        ds = pick(cands, op[1])
        if ds is None:
            return "（改主课：没有可改的日子，跳过）"
        vid = pick(OFF_IDS, op[2]) if op[3] else pick(A_IDS + B_IDS, op[2])
        desc = f"改主课 {ds} → {vid}"
        touched = {ds}
        status, body = patch(app, ds, {"overrideVideo": video_body(vid),
                                       "mainOverrideVideoId": vid})
        was_auto = not is_manual(rec_of(before, ds))
        row_b = cal_b.get(ds) or {}

        def _pin(after, cal_a, ds=ds, vid=vid, row_b=row_b, was_auto=was_auto):
            check(mains_of(cal_a.get(ds)) == (vid,), "pin-does-it",
                  f"{ds} 改主课成 {vid}，实际 {brief(cal_a.get(ds))}")
            if vid in OFF_IDS and was_auto and row_b.get("kind") == "workout":
                keeps_streams(ctx, before, after, cal_b, cal_a, ds, "pin-keeps-streams",
                              f"{ds} 改成片单外的 {vid} ")
        if status == 200:
            extra_checks.append(_pin)

    elif kind == "unpin":
        cands = [x for x in opn if is_manual(rec_of(before, x))
                 and plan_of(rec_of(before, x)).get("kind") == "custom"]
        ds = pick(cands, op[1])
        if ds is None:
            return "（清掉改主课：没有改过主课的日子，跳过）"
        p = plan_of(rec_of(before, ds))
        vids = [s.get("videoId") for s in plan_slots(p)]
        desc = f"清掉改主课 {ds}（原来 {vids}）"
        touched = {ds}
        status, body = patch(app, ds, {"mainOverrideVideoId": None})

        def _unpin(after, cal_a, ds=ds, vids=vids):
            if vids and all(v in OFF_IDS for v in vids):
                keeps_streams(ctx, before, after, cal_b, cal_a, ds, "pin-keeps-streams",
                              f"清掉 {ds} 的片单外改主课")
        if status == 200:
            extra_checks.append(_unpin)

    elif kind in ("rest", "rest_undo"):
        cands = [x for x in opn if (cal_b.get(x) or {}).get("kind") in ("workout", "custom")]
        ds = pick(cands, op[1])
        if ds is None:
            return "（休息：没有可休息的日子，跳过）"
        plain = not is_manual(rec_of(before, ds))
        desc = f"休息 {ds}" + ("，再取消休息" if kind == "rest_undo" else "")
        touched = {ds}
        status, body = patch(app, ds, {"status": "rest", "restReason": "休息", "completed": False})
        if status == 200 and kind == "rest":
            def _rest(after, cal_a, ds=ds, plain=plain):
                check((cal_a.get(ds) or {}).get("kind") == "rest", "rest-keeps-queue",
                      f"{ds} 点了休息还不是休息")
                if plain:
                    keeps_queue(ctx, before, after, cal_b, cal_a, ds, "rest-keeps-queue",
                                f"休息 {ds} ")
            extra_checks.append(_rest)
        if status == 200 and kind == "rest_undo":
            s2, b2 = patch(app, ds, {"status": "planned", "restReason": ""})
            check(s2 == 200, "rest-undo", f"取消休息返回 {s2} {b2}")
            if ds == d(0):
                touches_today = "row"

            def _rest_undo(after, cal_a, plain=plain):
                if not plain:
                    return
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
        p = plan_of(rec_of(before, ds)) or {}
        plain = not p.get("turns")
        desc = f"取消休息 {ds}"
        touched = {ds}
        status, body = patch(app, ds, {"status": "planned", "restReason": ""})

        def _unrest(after, cal_a, ds=ds, plain=plain):
            check((cal_a.get(ds) or {}).get("kind") != "rest", "rest-keeps-queue",
                  f"{ds} 取消休息还是休息")
            if plain:
                keeps_queue(ctx, before, after, cal_b, cal_a, ds, "rest-keeps-queue",
                            f"取消休息 {ds} ")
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
        was_auto = not is_manual(rec_of(before, ds))
        target = prev_training(cal_b, ds)
        tdate = target["date"] if target else None
        desc = f"放在前一天训练 {ds}（{'自动' if was_auto else '手动'} {row['kind']} {x} → {tdate}）"
        touched = {ds, tdate}
        status, body = patch(app, ds, {"trainWithPreviousDay": True})
        if tdate == d(0):
            touches_today = "slot0"

        # 按钮该不该出现（P8 §5.3），出现了服务端就不该拒绝（spec §3.5）。
        should_work = (
            target is not None
            and (not target.get("settled") or tdate == d(0))
            and len(mains_of(target)) + len(mains_of(row)) <= 10
        )
        if should_work:
            check(status == 200, "prev-available",
                  f"{ds}（{row['kind']}）放在前一天训练，目标日 {tdate}"
                  f"（{target['kind']}{'，已固定' if target.get('settled') else ''}）"
                  f"按 spec 该放行，实际 {status} {body.get('error')}")
        if status == 200 and is_recorded(days_b.get(tdate)):
            # 目标日是已固定的今天：它不算手动行，后面的自动行整体提前一天，这一刻已经在的
            # 手动行原地不动（spec §6 第 2 条），轮转跟它们错开了一格（spec §9.1 E5 末段、§9.3）。
            ctx.stranded |= set(manual_rows_from(before, tdate))
        if status == 200:
            def _prev(after, cal_a, ds=ds, x=x, tdate=tdate, was_auto=was_auto):
                trow = cal_a.get(tdate) or {}
                check(x in mains_of(trow), "prev-does-it",
                      f"{ds} 的 {x} 放在前一天训练，目标日 {tdate} 的主课里没有它："
                      f"{brief(cal_b.get(tdate))} → {brief(trow)}")
                # 这一天回到自动行（spec §3.5）。生成器填进来的可以正好又是 x——x 是它那个
                # 片单这一遍的最后一节、挪走之后这天轮到下一遍的第一节就是它（P9-B 随机序列
                # 撞出来的，main 上同样复现），那一节对不对由 `queue-consistent` 查。
                check(plan_of(rec_of(after, ds)) is None, "prev-does-it",
                      f"{ds} 放在前一天训练之后没有回到自动行：{plan_of(rec_of(after, ds))}")
                if shift_unchecked(ctx, before, after, ds):
                    return
                sb, sa = auto_stream_from(before, cal_b, ds), auto_stream_from(after, cal_a, ds)
                want = drop_first(sb, x) if was_auto else sb
                check(same_prefix(want, sa), "prev-queue-shifts",
                      f"{ds} 放在前一天训练之后，自动行的课串应该"
                      f"{'少了 ' + x if was_auto else '不变'}：\n      前 {sb[:14]}\n      后 {sa[:14]}")
            if kind == "prev_undo" and was_auto:
                desc += "，再在目标日拆开"
                mid_store = app.store()
                mid = calendar(mid_store)
                try:
                    _prev(mid_store, mid)
                except Violation as v:
                    v.msg = f"{desc}（第一步）\n    {v.msg}"
                    v.cal_before, v.cal_after = cal_b, mid
                    raise
                n = len(mains_of(mid.get(tdate)))
                if n > 1:
                    s2, b2 = patch(app, tdate, {"courseCount": n - 1})
                    check(s2 == 200, "prev-undo", f"目标日 {tdate} 拆开返回 {s2} {b2}")

                    def _undo(after, cal_a):
                        sb, sa = snapshot(cal_b, -10), snapshot(cal_a, -10)
                        diff = [k for k in sb if sb[k] != sa[k]]
                        check(not diff, "prev-undo",
                              f"放在前一天训练再拆开，这些天没回来："
                              f"{[(k, sb[k], sa[k]) for k in diff[:4]]}")
                    extra_checks.append(_undo)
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
        touched = {ds}
        status, body = patch(app, ds, {"courseCount": n - 1})
        if ds == d(0):
            touches_today = "slot0"
        stranded = ds in ctx.stranded

        def _split(after, cal_a, ds=ds, n=n, stranded=stranded):
            check(len(mains_of(cal_a.get(ds))) == n - 1, "split-does-it",
                  f"{ds} 拆开之后应该 {n - 1} 节，实际 {brief(cal_a.get(ds))}")
            # 拆开 = 并课反过来，只在「这一天之外没有手动行」时比 Q：这一天是更早的操作并出来的
            # 手动行，别的日子在那之后顺延 / 提前过的话，它原地不动（spec §6 第 2 条），还回去的
            # 那节不一定就是下一个自动行要排的那节。
            # 这一天自己是那样的手动行时同理：它在「并进已固定的今天」之前就在，那次后面的
            # 自动行整体提前、它原地不动，轮转跟它错开了一格，「别的手动行」却可能一个都不剩
            # （种子 508；spec §9.1 E5 末段、§9.3 第 1 条，用户 2026-10-11 接受这个代价）。
            # 还回去的那节被 `ds` 之后某个没写定的日子上的加练占着时同理：加练 = 那节课的
            # 「一次出现」（spec §3.7、P9 裁定 D3），还回去的那节不会排在它前面（不然就练两遍），
            # 后面的课先顶上来（种子 403；spec §9.3 第 1 条，2026-10-11 接受）。
            removed = list(mains_of(cal_b.get(ds)))
            for v in mains_of(cal_a.get(ds)):
                removed = drop_first(removed, v)
            held = any(v in extras_of(r) for k, r in cal_a.items()
                       if k > ds and not r.get("settled") for v in removed)
            if not other_manual_rows(before, ds) and not stranded and not held:
                keeps_queue(ctx, before, after, cal_b, cal_a, ds, "split-does-it", f"拆开 {ds} ")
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
        # 并课 = 后面第一个有课的日子「放在前一天训练」（spec §3.5），那一天也被碰了。
        nxt = next((k for k in sorted(cal_b) if k > ds and cal_b[k].get("kind") != "rest"), None)
        touched = {ds, nxt}
        status, body = patch(app, ds, {"courseCount": n + 1})

        def _merge(after, cal_a, ds=ds, n=n):
            check(len(mains_of(cal_a.get(ds))) == n + 1, "merge-does-it",
                  f"{ds} 并课之后应该 {n + 1} 节，实际 {brief(cal_a.get(ds))}")
            keeps_queue(ctx, before, after, cal_b, cal_a, ds, "merge-does-it", f"并课 {ds} ")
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
        settled_target = is_recorded(days_b.get(ds))

        def _extra(after, cal_a, ds=ds, vid=vid, settled_target=settled_target):
            check(vid in extras_of(cal_a.get(ds)), "future-extra-holds-one-course",
                  f"{ds} 加练 {vid} 没加上")
            if not settled_target:
                check_extra_holds_one_course(before, after, cal_b, cal_a, ds, vid, True,
                                             "future-extra-holds-one-course",
                                             f"未来日子 {ds} 加练 {vid} ", ctx.cfg.mode)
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
        desc = f"删加练 {ds} − {gvid}"
        status, body = patch(app, ds, {"extras": exs})
        if ds == d(0):
            touches_today = "extras"
        settled_target = is_recorded(days_b.get(ds))
        if status == 200:
            def _unextra(after, cal_a, ds=ds, gvid=gvid):
                check(gvid not in extras_of(cal_a.get(ds)), "future-extra-holds-one-course",
                      f"{ds} 删加练 {gvid} 没删掉")
                if not settled_target:
                    check_extra_holds_one_course(before, after, cal_b, cal_a, ds, gvid, False,
                                                 "future-extra-holds-one-course",
                                                 f"未来日子 {ds} 删加练 {gvid} ", ctx.cfg.mode)
            extra_checks.append(_unextra)

    elif kind == "restore":
        cands = [x for x in opn if is_manual(rec_of(before, x))]
        ds = pick(cands, op[1])
        if ds is None:
            return "（恢复自动排课：没有手动行，跳过）"
        desc = f"恢复自动排课 {ds}（原来 {brief(cal_b.get(ds))}）"
        touched = {ds}
        status, body = patch(app, ds, {"restoreAuto": True})
        check(status == 200, "restore-available",
              f"{ds} 是没过去的手动行，恢复自动排课按 spec 该放行，实际 {status} "
              f"{(body or {}).get('error')}")

        def _restore(after, cal_a, ds=ds):
            check(plan_of(rec_of(after, ds)) is None, "restore-does-it",
                  f"{ds} 恢复自动排课之后还有 plan：{plan_of(rec_of(after, ds))}")
        if status == 200:
            extra_checks.append(_restore)
        if ds == d(0):
            touches_today = "row"

    elif kind in ("check", "uncheck"):
        t = d(0)
        today_rec = days_b.get(t) or {}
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
        touched = {t}

        # 取消打卡：今天回到「推算」。后面某个手动行的自选视频 / 某天的加练如果正是今天这节，
        # 推算会让开它（spec §2.2 第 3 条）——这是用户自己排出来的重复，不查。
        repinned = kind == "uncheck" and set(mains_of(cal_b.get(t))) & {
            v for k, v, _extra in held_later(before, cal_b) if k > t}

        def _check(after, cal_a, extras_today=bool(today_rec.get("extras"))):
            if repinned:
                return
            tb, ta = brief(cal_b.get(t)), brief(cal_a.get(t))
            check(tb == ta, "checkin-keeps-calendar", f"打卡 / 取消打卡改了今天的课：{tb} → {ta}")
            if not extras_today:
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
    ctx.stranded = {k for k in ctx.stranded if is_manual(rec_of(after, k))}
    try:
        check(status is None or status < 500, "no-5xx", f"{desc}")
        if status is not None and status != 200:
            check(after == before, "refused-writes-nothing", f"{desc} 却改了 store")
        check_past(before, after, cal_b, cal_a, touches_today)
        if status == 200:
            check_manual_rows_stay(before, after, touched)
        for fn in extra_checks:
            fn(after, cal_a)
        check_queue_consistent(after, cal_a)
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
        rec(store, 0, completed=True, completedAt=f"{d(0)}T09:00:00")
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


def explore(seeds, *, budget: float = TIME_BUDGET, shrink_budget: float = 15.0,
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
    seeds = [int(ONLY_SEED)] if ONLY_SEED else range(DEFAULT_SEEDS)
    found = explore(seeds)
    if found:
        text = "\n\n".join(report(cfg, seed, ops, v, log)
                           for _inv, (cfg, seed, ops, v, log) in sorted(found.items()))
        print(text)
        raise AssertionError(f"{len(found)} 条不变量失败：{sorted(found)}\n\n{text}")


# ---------------------------------------------------------------------------
# 随机测试找到的 bug：确定性复现（都已修好）
# ---------------------------------------------------------------------------
#
# 每条都是随机测试最小化之后的样子，改写成具体日期。热修第一轮的三条在
# `tests/test_merged_courses.py`，不在这里重复写。N2 的两条（跨遍 / sequential 交换）P9 修好了，
# 在 `tests/test_plan_engine.py`。


def _seed_with(store: dict):
    return lambda: models.save_store(store, models.owner_user_id())


def _ids(app: Boot, frm: int, to: int) -> list:
    cal = calendar(app.store())
    return [mains_of(cal.get(d(n))) if (cal.get(d(n)) or {}).get("kind") != "rest" else "rest"
            for n in range(frm, to)]


def test_check_in_settles_the_course_that_was_shown():
    """打卡固定的必须是此刻显示的那一行（`app/api/days.py` 尾部注释）。

    今天排到 a1；把 3 天后改主课成 a1（自选视频，P9 spec §2.2 第 3 条：在那之前的日子
    让开它），今天显示 a2。打卡 → 今天写定的必须是 **a2**：曾经 `settle_past` 调
    `build_forward_schedule(until=今天)`，推算窗口截在今天，3 天后那天的 a1 没被算作
    「后面占住的」，于是写定成了 a1（P9 裁定 D6：窗口和显示时同一个）。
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
        fixed = plan_of(app.store()["days"][d(0)])
        assert fixed["settled"] is True, fixed
        assert [s["videoId"] for s in fixed["slots"]] == ["yt:a2"], (
            f"今天显示 a2，打卡后写定成了 {fixed['slots']}")


def test_overnight_settle_fixes_the_course_that_was_shown():
    """同一个根因，不需要打卡：过了零点，昨天写定的必须是昨天显示的那节（P5：过去就是
    那天看到的样子）。"""
    from app.settle import settle_past

    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    rec(store, 3, plan={"kind": "custom", "turns": 1, "manual": True,
                        "slots": [{"playlistId": None, "videoId": "yt:a1"}]})
    shown_today = mains_of(calendar(store).get(d(0)))
    assert shown_today == ("yt:a2",), shown_today
    settle_past(store, today=TODAY + timedelta(days=1))     # 明天打开页面
    fixed = plan_of(store["days"][d(0)])
    assert [s["videoId"] for s in fixed["slots"]] == ["yt:a2"], (
        f"昨天显示的是 a2，写定成了 {fixed['slots']}")


def test_train_with_previous_day_crosses_a_rest_day_that_holds_a_turn():
    """原 N3（`test_train_with_previous_day_stops_at_a_rest_day_that_holds_a_turn`）的 P9 版本。

    热修第二轮让服务端在占轮转位的休息日前停下：那时并课靠 `courseCount + 1` 从队列现取，
    跨过这种休息日，目标日多吃的是休息日那一位轮到的课。P9 里「放在前一天训练」是把这一天的
    `slots` 和 `turns` 整份接到目标日上（spec §3.5），休息日那一位原地不动，挪过去的就是被点
    的那节，所以服务端照常跨过去（P9 裁定 D5）。前端 `mergeTargetOf` 从 P9-C 起同样跨过去
    （`tests/test_plan_editing.py` 的 `test_the_button_crosses_a_rest_day_that_holds_a_turn`）。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    rec(store, 5, plan=dict(REST_PLAN))
    with Boot(seed=_seed_with(store)) as app:
        status, body = app.request("POST", "/api/days/swap", {"dateA": d(2), "dateB": d(5)})
        assert status == 200, (status, body)
        cal = calendar(app.store())
        assert cal[d(2)]["kind"] == "rest" and cal[d(2)]["turns"] == 1, cal[d(2)]
        clicked = mains_of(cal[d(3)])
        after_d3 = [mains_of(cal[d(n)]) for n in range(4, 8)]

        status, body = patch(app, d(3), {"trainWithPreviousDay": True})
        assert status == 200, (status, body.get("error"))
        cal = calendar(app.store())
        assert mains_of(cal[d(1)])[-1:] == clicked, cal[d(1)]
        assert cal[d(2)]["kind"] == "rest" and cal[d(2)]["turns"] == 1, cal[d(2)]
        # d3 回到自动行，交换冻结的 d4、d5 原地不动（spec §6 第 2 条）。
        assert [mains_of(cal[d(n)]) for n in (4, 5)] == after_d3[:2], cal


def test_train_with_previous_day_still_crosses_a_plain_rest_day():
    """反面：普通休息日（turns 为 0）照旧跨得过去（P8 §3.1）。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    rec(store, 2, plan=dict(REST_PLAN))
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
    rec(store, -2, completed=True, completedAt=f"{d(-2)}T09:00:00")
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
