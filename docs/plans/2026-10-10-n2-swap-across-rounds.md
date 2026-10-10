# N2 · 跨遍 / sequential 交换会改到别的日子（留给 P9）

> **2026-10 P9-A 修好了**（spec `docs/plans/2026-10-08-p9-date-video-table.md` §2.2、§3.1、§9 D1/D2/D7）：
> 生成器按日期消耗、只让开自选视频和加练，交换冻结整段。下面两条复现改写成
> `tests/test_plan_engine.py` 的 `test_swapping_across_a_round_is_its_own_undo`、
> `test_swapping_two_far_days_in_sequential_mode_leaves_today_alone`，随机测试里的放行全部删了。
> 本文其余部分是 P9 之前的记录。

> 随机测试 `tests/test_day_ops_invariants.py` 找出来的。热修第二轮（分支 `fix/day-ops-round2`）
> 裁定**不修**，挪给 P9：P9 会把日历当时显示的每一天原样写进映射表，这一类问题在那里一起解决。
> 两条确定性复现原来是那个文件里的 `test_known_bug_*`，原样搬到下面，供 P9 设计用。

## 现象

1. **跨遍交换不是它自己的撤销**（rotate）：B 有 5 节，d3 是 B 这一遍的 b2，d13 是下一遍的 b2。
   d2 ↔ d13 交换两次之后，d3 起 B 整串后错一位——用户什么都没改，三周的课变了。
   只交换一次也一样：除了 d2、d13，d3 起每个 B 日都变。
2. **sequential 模式交换两个遥远的日子，改掉了今天**：今天起 A 的 7 节、再 B 的 5 节。
   把 8、9 天后的 b2、b3 互换，今天就从 A 跳到 B。

两条都违反 P6 spec §4.5 修订框：「除了被交换的两天，别的日子一节都不变」。

## 根因

交换借用「改主课视频」表示（`days_ops.swap_days`，债见 `2026-09-25-debt-dates-and-videos.md`）：
两天都被**钉死**一个视频。引擎进入推算时（`schedule.build_forward_schedule` 的
`start_simulating`）把每个钉死的视频——以及（热修第一轮起、P9 之前的过渡语义）未固定日子上的
每条加练——**不分遍数**地先记一次「练过」：

- 跨遍：d13 钉的是**下一遍**的 b2，却在进入推算那一刻被记进**这一遍**，于是 d3 这一遍
  的 b2 被当成练过而让掉，B 后面整串错一位。
- sequential：`candidates()` 按 (这一遍是第几遍, 这一遍开没开头, 排列里的先后) 选片单；遥远
  日子上钉的 b2、b3 先被记成练过，B 在它眼里成了「已开头」，排到在练的 A 前面，今天就改去练 B。

「预先记一次练过」的设计前提是：钉死的视频和它被占住的那个位置在同一遍里。交换、改主课视频、
未来加练、「放在前一天训练」挪成的加练都可以打破这个前提。

## 同一个根因的其他表现（随机测试第二轮找到）

- **「放在前一天训练」挪的是下一遍的那一次**：被点那天的课 `x` 在今天到那天之间还排着一次
  （这一遍的那次）。挪成加练后 `x` 被先记成练过，这一遍那一次被让掉。
- **并进已打卡的今天、今天的课在未来又被钉了一次**：recount 重推今天时，被钉的那节先记成练过，
  重推出来的第一节和记录里的对不上。（「多出来的那一节不是被点的课」这一半已在热修第二轮修掉：
  多出来的那格直接取被点那天的课，见 `api/days._keep_recorded_slots` 的 `pulled`。）
- **sequential 下加 / 删一条未来加练、取消打卡**：同上两条判据。

## 随机测试里怎么放行的

`tests/test_day_ops_invariants.py` 里只对能说清是这个根因的情形放行，其余照旧逐格比：

- 交换（`n2_swap_exempt`，放行 `swap-only-two-days` / `swap-is-own-undo`）：
  1. 被交换的某一天（交换前）排的课，在今天到那天之间还有一个没固定的日子也排着它（跨遍）；
  2. sequential：把它记成练过之后，它的片单在 `candidates()` 的排序键上排到了在练的那个前面。
- 放在前一天训练（`n2_prev_exempt`，放行 `prev-*` 几条）：挪的是下一遍的那一次；并进已打卡的
  今天而今天的课在未来又被钉了一次；碰到之前放行过的交换钉下的视频（`ctx.n2_videos`）。
- sequential 下的 `future-extra-is-inert` / 取消打卡的 `checkin-keeps-calendar`：同样两条判据
  （这节在这一遍已经练过 / 被占住，再占落进下一遍；或者记上它之后它的片单排到了在练的前面）。

在 60 个种子 × 4 种开局上量过：rotate 交换 190 次里放行 48 次（片单只有 7 / 5 节，12 天里
跨遍很常见），sequential 交换 190 次里放行 32 次；「放在前一天训练」约五分之一。

不属于 N2、单独说明的一处：`swap-is-own-undo` 在被交换的那两天上不比 workout / custom 的区别
——换两次课回来了、钉子还在（交换借用改主课视频的债）。

P9 落地后把这些放行删掉，下面两条复现改回断言。

## 复现（原 `test_known_bug_*`，放回 `tests/test_day_ops_invariants.py` 就能跑）

```python
def test_known_bug_swapping_across_a_round_is_not_its_own_undo():
    """同一对日子交换两次，日历应该回到原样（`tests/test_follow_playlists.py::
    test_a_swap_is_its_own_undo`；P6 §4.5 修订框：「除了被交换的两天，别的日子一节都不变」）。

    rotate，B 有 5 节：d3 是 B 这一遍的 b2，d13 是下一遍的 b2。d2 ↔ d13 交换两次之后，
    d13 钉着 b2（`takesTurn`），`start_simulating` 进入推算就把它记成「练过」，d3 那节
    这一遍的 b2 被让掉，d3 起 B 整串后错一位——用户什么都没改，三周的课变了。
    只交换一次也一样：除了 d2、d13，d3 起每个 B 日都变（随机测试 `swap-only-two-days`）。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    with Boot(seed=_seed_with(store)) as app:
        before = _ids(app, 0, 16)
        assert before[13] == ("yt:b2",) and before[3] == ("yt:b2",), before
        for _ in range(2):
            status, body = app.request("POST", "/api/days/swap",
                                       {"dateA": d(2), "dateB": d(13)})
            assert status == 200, (status, body)
        after = _ids(app, 0, 16)
        assert after == before, f"\n交换前   {before}\n交换两次 {after}"


def test_known_bug_swapping_two_far_days_in_sequential_mode_reorders_from_today():
    """sequential（一个练完再练下一个）：今天起 A 的 7 节、再 B 的 5 节。把 8、9 天后的 b2、b3
    互换，两节都被预记成「练过」，B 在 `candidates()` 眼里成了「这一遍已经开了头」的片单，
    于是**今天**就从 A 跳到 B——交换两个遥远的日子，改掉了今天。"""
    store = two_playlists(start=0, a=A_LEN, b=B_LEN)
    store["settings"]["scheduleMode"] = "sequential"
    with Boot(seed=_seed_with(store)) as app:
        before = _ids(app, 0, 14)
        assert before[0] == ("yt:a1",) and before[8] == ("yt:b2",), before
        status, body = app.request("POST", "/api/days/swap", {"dateA": d(8), "dateB": d(9)})
        assert status == 200, (status, body)
        after = _ids(app, 0, 14)
        expected = list(before)
        expected[8], expected[9] = before[9], before[8]
        assert after == expected, f"\n期望 {expected}\n实际 {after}"
```
