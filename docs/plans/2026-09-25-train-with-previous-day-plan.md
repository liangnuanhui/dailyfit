# P8「放在前一天训练」实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在未来日子的详情卡片上加一个「放在前一天训练」按钮，把这天的课挪到上一个训练日一起练，后面的课整体提前一天；同时删掉旧的「＋ 并入下一节」。

**Architecture:** 引擎侧一行新代码都不写——这件事就是已有的并课（`day["courseCount"]`）。改动只有两处：① 后端放开「已打卡的今天改练了几节」，改完摘掉今天的固定记录、借函数尾部现成的 `settle_past` 重推一遍，并把原记录里那几节原样贴回去（护住「改过的主课视频」）；② 前端把入口从前一天那张卡搬到后一天那张卡，目标日按「往前跨过休息日、第一个训练日」算。

**Tech Stack:** Python 3.14 / FastAPI（后端），原生 ES2020（`app/static/app.js`，无构建、无框架），自研测试跑子 `python3 -m tests.run`（**不是 pytest**，测试就是模块里名字以 `test_` 开头的普通函数）。

**Spec:** `docs/plans/2026-09-25-train-with-previous-day.md`

## Global Constraints

- **测试怎么跑**：`.venv/bin/python -m tests.run <关键字>` 跑匹配的 suite，不带参数跑全量。**必须走 `.venv/bin/python`**——系统 python3 没装 uvicorn，`tests/boot.py` 直接 ImportError。没有 pytest，**不许引入**；测试是普通函数，用 `assert`。前端另外跑 `node --check app/static/app.js`。
- **`model_dump(exclude_unset=True)` 和字段处理次序不许动**（`app/api/days.py:101-105` 的注释）：「没传」和「传了 null」是两件事。新代码只许**插进**现有次序，不许重排。
- **`PLAN_KEYS = ("status", "restReason", "courseCount", "mainOverrideVideoId")`**（`app/settle.py:47`）保持原样，本期不增删。
- **`MAX_COURSE_COUNT = 10`**（`app/api/schemas.py:42`）；`DayPatch.courseCount` 的 `Field(ge=1, le=MAX_COURSE_COUNT)` 不动，越界仍然是 400。
- **按钮说明句只写结果，不写原理**（`app/static/app.js:817-821`）：不许出现「队列」「顺延」「轮转位」「课表」。
- **新按钮文案逐字**：`放在前一天训练` / `放在 9月25日 训练`；说明句 `这节课挪到前一天一起练，后面的课都提前一天。` / `这节课挪到 9月25日 一起练，后面的课都提前一天。`
- **短日期格式逐字**：`9月25日`（月和日都不补零，不带星期）。
- **`app/static/` 下不许新增文件**，改动落在现有的 `app.js`。
- **每个任务结束提交一次**，提交信息用中文，结尾带 `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`。

## Review Focus

spec 蕴含、但任务自带的测试不一定碰得到的五种输入，按「真出事了最疼」排序。每一条都已经在下面某个任务里配了对应的钉子：

1. **同一次 PATCH 既改 `courseCount` 又把今天取消打卡** —— 尾部会把 `settled` 摘掉，贴回逻辑拿到的是 `None`。期望：不抛异常，今天回到未固定、按新的 `courseCount` 排。→ Task 1 步骤 1 的 `test_recount_together_with_uncheck_does_not_blow_up`。
2. **已固定的今天不是训练日**（改过主课视频的 `custom`、或休息日）—— 期望：仍然 409，store 一个字节不变。→ Task 1 步骤 1 的 `test_a_settled_custom_today_still_refuses_a_recount`。
3. **前一天是休息日，后面还连着更多休息日** —— 期望：跨过去找到上一个训练日，按钮文案写成日期而不是「前一天」。→ Task 1 步骤 1 的引擎钉 `test_merging_across_a_rest_day_keeps_the_rest_day`（引擎侧）＋ Task 3 手动清单第 4 条（文案侧）。
4. **目标日不在 `schedule()` 里**（日历翻到很远的月份、或这天是排课的第一天）—— 期望：按钮不渲染，绝不拿 `undefined` 去发 PATCH。→ Task 2 的 `mergeTargetOf` 对 `i <= 0` 和「往前走到头」都返回 `null`，Task 3 手动清单第 7 条。
5. **重推今天的记录之后反而变短了**（走得到的路：今天固定成训练日之后，用户把所有片单都退出跟练） —— 期望：409「后面没有课可以挪过来了」，store 未落库，绝不把今天的记录悄悄换成一条空的。→ Task 1 步骤 1 的 `test_merging_with_nothing_left_to_pull_refuses`。

---

## File Structure

| 文件 | 改什么 |
| --- | --- |
| `app/api/days.py` | 修改。`_refuse_planning_a_settled_day` 多收一个 `settled` 参数并放行今天的 `courseCount`；新增 `_can_recount` / `_keep_recorded_slots` 两个模块私有函数；`courseCount` 分支摘掉今天的固定记录；尾部 `settle_past` 之后贴回原有的那几节 |
| `app/static/app.js` | 修改。新增 `shiftDateStr` / `shortDateCn` / `mergeTargetOf` 三个纯函数；`openDrawer` 换掉 `canMerge`、加「放在前一天训练」一行、让「拆开」对已打卡的今天也出现；`onDayAction` 换掉 `merge-next` 分支 |
| `tests/test_merged_courses.py` | 修改。文件末尾新增一节「P8」，装下 spec §7.1 那张表的九条 |
| `tests/test_follow_playlists.py` | 修改。`test_merge_takes_the_next_course_too_and_pulls_the_rest_forward` 的 docstring 换成新文案 |
| `tests/test_plan_editing.py` | 修改。新增一条读 `app/static/app.js` 原文的文案锁：旧按钮字样必须绝迹、新按钮字样必须在 |
| `README.md` | 修改。功能表里「并课」那一行的描述 |

`app/schedule.py`、`app/settle.py`、`app/api/schemas.py`、迁移代码**一个字都不改**。

---

## Task 1: 后端放开「已打卡的今天改练了几节」

**Files:**
- Modify: `app/api/days.py:118-120`（调用点）、`:137-143`（`courseCount` 分支）、`:183-187`（尾部）、`:195-207`（`_refuse_planning_a_settled_day`）
- Test: `tests/test_merged_courses.py`（文件末尾追加一节）

**Interfaces:**
- Consumes: `app.settle.settle_past`、`app.settle.SettledDayError`、`app.schedule.settled_of`（`app/api/days.py` 已经全都 import 了，不用加 import）
- Produces: 供后续任务依赖的只有 HTTP 行为：`PATCH /api/days/{今天}` 带 `{"courseCount": n}` 在今天已打卡且是训练日时返回 200；别的已固定日子仍然 409

- [ ] **Step 1: 写下九条失败测试**

在 `tests/test_merged_courses.py` **文件末尾**追加。先把文件顶部的 import 补齐：

```python
from app import models
from app.schedule import settled_of
from tests.boot import Boot
from tests.playlist_store import d, rec, two_playlists
```

（`build_schedule`、`find_day` 文件顶部已经 import 过了；`rest` / `merge` 是这个文件
自己的辅助函数，`tests/test_merged_courses.py:25-45`。）

然后追加这一整节：

```python
# ---------------------------------------------------------------------------
# P8 · 放在前一天训练（docs/plans/2026-09-25-train-with-previous-day.md）
#
# 今天在明天到来之前都还在发生：它练了几节，今天自己说了算（spec §4.1）。
# 真正过去的日子一格都不许动——下面一半的用例钉的是那条边。
# ---------------------------------------------------------------------------


def _first_main(store: dict, date_str: str) -> str | None:
    """这一天排到的第一节课的视频 id；不是训练日就是 None。"""
    row = find_day(build_schedule(store), date_str)
    mains = (row or {}).get("mains") or []
    return (mains[0].get("video") or {}).get("id") if mains else None


def _store_with_today_done(**today_fields) -> dict:
    """开练日 5 天前、今天是已打卡的训练日。load 时 `settle_past` 会把今天固定下来。"""
    store = two_playlists(start=-5, a=20, b=20)
    rec(store, 0, status="completed", completed=True,
        completedAt=f"{d(0)}T09:00:00", **today_fields)
    return store


def _seed_today_done() -> None:
    models.save_store(_store_with_today_done(), models.owner_user_id())


def test_todays_count_goes_up_after_check_in():
    """spec §7.1-1：下午又练了一节——补记进今天，明天排成原来后天的课。"""
    with Boot(seed=_seed_today_done) as app:
        before = app.store()
        was_tomorrow = _first_main(before, d(1))
        was_day_after = _first_main(before, d(2))
        old_slot0 = settled_of(before["days"][d(0)])["slots"][0]

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)

        after = app.store()
        fixed = settled_of(after["days"][d(0)])
        assert len(fixed["slots"]) == 2, fixed
        assert fixed["turns"] == 2, fixed
        assert fixed["slots"][0] == old_slot0, fixed          # 原有那节一个字节没变
        assert fixed["slots"][1]["videoId"] == was_tomorrow, fixed
        assert _first_main(after, d(1)) == was_day_after      # 后面的课提前一天


def test_a_recount_keeps_an_overridden_main_on_a_settled_today():
    """spec §7.1-2：改主课视频改的是 `settled["slots"][0]["videoId"]`，日记录上不留痕迹。
    重推一遍不许把那次修正吃掉。"""
    def seed() -> None:
        models.save_store(_store_with_today_done(), models.owner_user_id())
    with Boot(seed=seed) as app:
        app.request("PATCH", f"/api/days/{d(0)}", {
            "overrideVideo": {"id": "yt:b7", "title": "B7", "durationSec": 600},
            "mainOverrideVideoId": "yt:b7",
        })
        assert settled_of(app.store()["days"][d(0)])["slots"][0]["videoId"] == "yt:b7"

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 200, (status, body)
        fixed = settled_of(app.store()["days"][d(0)])
        assert fixed["slots"][0]["videoId"] == "yt:b7", fixed
        assert len(fixed["slots"]) == 2, fixed


def test_a_recount_keeps_an_overridden_main_when_going_back_down():
    """spec §7.1-2b：减的方向同样不许吃掉那次修正。"""
    def seed() -> None:
        models.save_store(_store_with_today_done(courseCount=2), models.owner_user_id())
    with Boot(seed=seed) as app:
        app.request("PATCH", f"/api/days/{d(0)}", {
            "overrideVideo": {"id": "yt:b7", "title": "B7", "durationSec": 600},
            "mainOverrideVideoId": "yt:b7",
        })
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 1})
        assert status == 200, (status, body)
        fixed = settled_of(app.store()["days"][d(0)])
        assert fixed["slots"][0]["videoId"] == "yt:b7", fixed
        assert len(fixed["slots"]) == 1, fixed


def test_a_real_past_day_still_refuses_a_recount():
    """spec §7.1-3：口子只对今天开。昨天照旧 409，store 一个字节不变。"""
    with Boot(seed=_seed_today_done) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(-2)}", {"courseCount": 2})
        assert status == 409, (status, body)
        assert app.store() == before


def test_todays_count_goes_back_down_after_check_in():
    """spec §7.1-4：并错了——在今天的卡片上拆回一节，打卡状态不动。"""
    def seed() -> None:
        models.save_store(_store_with_today_done(courseCount=2), models.owner_user_id())
    with Boot(seed=seed) as app:
        before = app.store()
        old_slot0 = settled_of(before["days"][d(0)])["slots"][0]
        was_second = settled_of(before["days"][d(0)])["slots"][1]["videoId"]

        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 1})
        assert status == 200, (status, body)

        after = app.store()
        fixed = settled_of(after["days"][d(0)])
        assert len(fixed["slots"]) == 1, fixed
        assert fixed["turns"] == 1, fixed
        assert fixed["slots"][0] == old_slot0, fixed
        assert after["days"][d(0)]["completed"] is True       # 打卡状态不动
        assert _first_main(after, d(1)) == was_second          # 那节退回到明天


def test_a_settled_custom_today_still_refuses_a_recount():
    """Review Focus 2：今天固定成「自选视频日」时没有队列位可加减，仍然 409。"""
    def seed() -> None:
        store = two_playlists(start=-5, a=20, b=20)
        rec(store, 0, status="completed", completed=True,
            completedAt=f"{d(0)}T09:00:00", mainOverrideVideoId="yt:b9", takesTurn=True)
        models.save_store(store, models.owner_user_id())
    with Boot(seed=seed) as app:
        before = app.store()
        assert settled_of(before["days"][d(0)])["kind"] == "custom"
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 409, (status, body)
        assert app.store() == before


def test_merging_with_nothing_left_to_pull_refuses():
    """spec §7.1-6 / Review Focus 5：重推出来的记录没变长，就是一节都没挪到。
    这时必须明说，不许把今天的记录悄悄换成一条空的。

    怎么走到这一步：今天已经固定成训练日了，之后用户把所有片单都退出跟练——
    队列里一节课都不剩，重推今天只能得到一条 `kind="empty"` 的空记录。
    （`take()` 平时**排不空**：一遍练完自动开下一遍，见 `app/schedule.py:580-588`。
    所以这条守卫是安全网，不是常走的路。）
    """
    def seed() -> None:
        store = two_playlists(start=-2, a=20, b=20)
        rec(store, 0, status="completed", completed=True, completedAt=f"{d(0)}T09:00:00")
        models.save_store(store, models.owner_user_id())
        # 读一次把今天固定下来，再把片单全部退出跟练。
        s = models.load_store(models.owner_user_id())
        assert settled_of(s["days"][d(0)])["kind"] == "workout", s["days"][d(0)]
        for pid in list(s["library"]["playlists"]):
            s["library"]["playlists"][pid]["following"] = False
        s["settings"]["playlistOrder"] = []
        models.save_store(s, models.owner_user_id())

    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 2})
        assert status == 409, (status, body)
        assert body["error"] == "后面没有课可以挪过来了", body
        assert app.store() == before


def test_recount_together_with_uncheck_does_not_blow_up():
    """Review Focus 1：同一次 PATCH 又改节数又取消打卡。尾部会把 `settled` 摘掉，
    贴回逻辑拿到的是 None——不许抛，今天回到未固定、按新的节数排。"""
    with Boot(seed=_seed_today_done) as app:
        status, body = app.request("PATCH", f"/api/days/{d(0)}",
                                   {"courseCount": 2, "completed": False})
        assert status == 200, (status, body)
        after = app.store()
        assert settled_of(after["days"][d(0)]) is None, after["days"][d(0)]
        assert after["days"][d(0)]["courseCount"] == 2
        row = find_day(build_schedule(after), d(0))
        assert len(row["mains"]) == 2, row


def test_a_recount_over_the_cap_is_still_a_400():
    """spec §7.1-8：`Field(ge=1, le=MAX_COURSE_COUNT)` 那道校验不许回归。"""
    with Boot(seed=_seed_today_done) as app:
        status, _ = app.request("PATCH", f"/api/days/{d(0)}", {"courseCount": 11})
        assert status == 400, status


def test_merging_across_a_rest_day_keeps_the_rest_day():
    """spec §7.1-9 / Review Focus 3：休息日不占队列位，所以跨得过去——
    前一天吃两节，中间那天照样休息，再后面的课提前一天。"""
    store = two_playlists(start=0, a=20, b=20)
    rest(store, d(1))
    before = [_first_main(store, d(n)) for n in range(4)]
    merge(store, d(0), 2)

    rows = {r["date"]: r for r in build_schedule(store)}
    assert len(rows[d(0)]["mains"]) == 2, rows[d(0)]
    assert rows[d(1)]["kind"] == "rest", rows[d(1)]
    assert _first_main(store, d(2)) == before[3], (before, rows[d(2)])
```

- [ ] **Step 2: 跑一遍，确认它们是红的**

Run: `python3 -m tests.run merged_courses`
Expected：

| 这几条应该**红** | 报什么 |
| --- | --- |
| `test_todays_count_goes_up_after_check_in` | `AssertionError: (409, ...)` ——已固定的今天现在还被挡着 |
| `test_todays_count_goes_back_down_after_check_in` | 同上 |
| `test_a_recount_keeps_an_overridden_main_on_a_settled_today` | 同上 |
| `test_a_recount_keeps_an_overridden_main_when_going_back_down` | 同上 |
| `test_recount_together_with_uncheck_does_not_blow_up` | 同上 |
| `test_merging_with_nothing_left_to_pull_refuses` | 状态码对（409），但 `body["error"]` 还是「已经过去了，不能再改成休息或并课」 |

| 这几条应该**已经绿** | 它们钉的是不许回归的老行为 |
| --- | --- |
| `test_a_real_past_day_still_refuses_a_recount` | 真正的过去照旧 409 |
| `test_a_settled_custom_today_still_refuses_a_recount` | 今天不是训练日照旧 409 |
| `test_a_recount_over_the_cap_is_still_a_400` | `Field(le=MAX_COURSE_COUNT)` |
| `test_merging_across_a_rest_day_keeps_the_rest_day` | 引擎跨休息日的行为，本期不改 |

**一条都不许在 Step 6 之后仍然是红的。**

- [ ] **Step 3: 改 `_refuse_planning_a_settled_day`，多收一个 `settled`**

`app/api/days.py:195` 起，整个函数换成：

```python
def _refuse_planning_a_settled_day(date_str: str, settled: dict, data: dict) -> None:
    """已固定的日子上，计划类字段一个都不许碰（P5 spec §6）。

    两个例外：

    1. **改主课视频**：前端把它发成 `{overrideVideo, mainOverrideVideoId}` 两个键
       一起，后一个是这个动作的一部分，不是单独的计划改动。
    2. **今天改「练了几节」**（P8 spec §4.1）：见 `_can_recount`。
    """
    touched = [k for k in PLAN_KEYS if k in data]
    video = data.get("overrideVideo") or {}
    if video.get("id"):
        touched = [k for k in touched
                   if not (k == "mainOverrideVideoId" and data[k] == video.get("id"))]
    if _can_recount(date_str, settled):
        touched = [k for k in touched if k != "courseCount"]
    if touched:
        raise SettledDayError(f"{date_str} 已经过去了，不能再改成休息或并课")


def _can_recount(date_str: str, settled: dict | None) -> bool:
    """这一天已经固定了，还能不能改「练了几节」（P8 spec §4.1）。

    只有**今天**，而且只有**训练日**。今天在明天到来之前都还在发生：下午又练了一节要
    记得进去，说错了也要拿得回来。真正过去的日子一律不行——P5-A 保护的是过去，不是今天。

    休息日和自选视频日（`custom`）没有队列位可加减，和 `_override_settled_day` 里
    「那天没有主课，没有可改的」是同一条判据。
    """
    return (settled is not None
            and settled.get("kind") == "workout"
            and date_str == date.today().isoformat())
```

同时把调用点 `app/api/days.py:120` 改成：

```python
        _refuse_planning_a_settled_day(date_str, settled, data)
```

- [ ] **Step 4: `courseCount` 分支摘掉今天的固定记录**

`app/api/days.py:137-143` 换成（注意 `carried_slots = None` 要在 `if` **外面**，后面尾部还要用）：

```python
    carried_slots: list | None = None
    if "courseCount" in data:
        # 并课: how many courses this date takes. The mirror of 休息, which takes
        # none — raising it moves the rest of the plan earlier.
        # 「是整数」和「1–10」两道检查现在由 `DayPatch.courseCount` 的
        # `Field(ge=1, le=MAX_COURSE_COUNT)` 做，越界照样是 400 + 中文
        # （`app/asgi.py` 的 `RequestValidationError` handler），只是文案换了。
        if _can_recount(date_str, settled):
            # P8 §4.2：摘掉今天的固定记录，让函数尾部那句 `settle_past` 按新的
            # `courseCount` 重推一遍。`settle_past` 只补没固定的日子，不摘它就不会重算。
            carried_slots = list(settled.get("slots") or [])
            day.pop("settled", None)
        day["courseCount"] = data["courseCount"]
```

- [ ] **Step 5: 尾部重推之后，把原来记着的那几节贴回去**

`app/api/days.py:183-187` 那个 `if` **后面**（`save_store` 之前）插入：

```python
    if carried_slots is not None:
        _keep_recorded_slots(day, carried_slots, data["courseCount"])
```

并在 `_can_recount` 下面新增：

```python
def _keep_recorded_slots(day: dict, carried: list, wanted: int) -> None:
    """重推之后，把原来记着的那几节原样贴回去（P8 spec §4.3）。

    **这是本期唯一一处会静默毁数据的地方。**「已固定的日子改主课视频」改的是
    `settled["slots"][0]["videoId"]`，日记录上不留任何痕迹（`_override_settled_day`）。
    重推一遍会把它变回队列里那一节——上午那次修正就无声没了。所以加和减都只吸收
    多出来 / 少掉的那几格，原有的一格不动。

    同一次请求里又取消了打卡的话，尾部已经把 `settled` 摘掉了，这里没得贴，直接回来。
    """
    fresh = day.get("settled")
    if not isinstance(fresh, dict):
        return
    slots = list(fresh.get("slots") or [])
    if wanted > len(carried) and len(slots) <= len(carried):
        # 队列排空了：重推出来的没变长，这一次并课什么都没挪到（P8 spec §4.4）。
        # `raise` 走在 `save_store` 之前，这次请求一个字节都不落库。
        raise SettledDayError("后面没有课可以挪过来了")
    keep = min(len(slots), len(carried))
    slots[:keep] = carried[:keep]
    fresh["slots"] = slots
```

- [ ] **Step 6: 跑测试，确认全绿**

Run: `python3 -m tests.run merged_courses`
Expected: 全部通过，0 failed。

- [ ] **Step 7: 跑「过去不许被改写」那张表和固定相关的全部 suite**

Run: `python3 -m tests.run settled_leak_table settle_past api_routes decoupled_days`
Expected: 全部通过。这几条守的是 P5-A 的老约束，本期只许**加**一个今天的口子，一条都不许变红。

- [ ] **Step 8: 跑全量**

Run: `python3 -m tests.run`
Expected: 0 failed。

- [ ] **Step 9: 提交**

```bash
git add app/api/days.py tests/test_merged_courses.py
git commit -m "$(cat <<'MSG'
今天练了几节，今天自己说了算。

打了卡的今天现在也能改「练了几节」：下午又练一节记得进去，说错了也拿得回来。
P5-A 保护的是过去，今天在明天到来之前都还在发生。

重推今天的固定记录会把「改过的主课视频」吃掉——它只存在 settled.slots[0] 里，
日记录上不留痕迹。所以加和减都只吸收多出来/少掉的那几格，原有的原样贴回。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
MSG
)"
```

---

## Task 2: 前端加「放在前一天训练」

**Files:**
- Modify: `app/static/app.js` —— 在 `dayWords`（`:811`）上方新增三个纯函数；`openDrawer`（`:828`）的 `planActions`；`onDayAction`（`:1014`）的动作分支

**Interfaces:**
- Consumes: Task 1 放开的 HTTP 行为；文件里已有的 `schedule()`（`:364`）、`dayMap()`（`:368`）、`mainsOf()`（`:668`）、`mainsCountLabel()`（`:692`）、`localDateStr()`（`:68`）、`todayDateStr()`（`:75`）、`isSettledDate()`（`:381`）、`actionRow()`（`:822`）、`patchDay()`（`:1005`）、`runBusy()`（`:242`）、`toast()`
- Produces: 三个纯函数 `shiftDateStr(dateStr, days) -> string`、`shortDateCn(dateStr) -> string`、`mergeTargetOf(dateStr) -> row | null`；一个新的 `data-act="merge-into-prev"`

- [ ] **Step 1: 加三个纯函数**

插在 `app/static/app.js:811` 的 `function dayWords(dateStr) {` **正上方**：

```js
  function shiftDateStr(dateStr, days) {
    const d = new Date(dateStr + "T00:00:00");
    d.setDate(d.getDate() + days);
    return localDateStr(d);
  }

  /** `2026-09-25` → `9月25日`。月和日都不补零，不带星期——要塞进按钮里。 */
  function shortDateCn(dateStr) {
    const [, m, day] = String(dateStr).split("-");
    return `${Number(m)}月${Number(day)}日`;
  }

  /**
   * 「放在前一天训练」要挪到哪一天（P8 spec §3.1）。
   *
   * 从这一天往前找，**只跨过休息日**，第一个训练日就是它。休息日不占队列位，跨过去
   * 之后队列怎么走完全不变；自选视频日、加练日占不占位要看别的条件，讲不清楚，不跨。
   * 找不到（前面是自选视频日、或者这天就是日历第一行）返回 `null`，按钮就不渲染。
   */
  function mergeTargetOf(dateStr) {
    const rows = schedule();
    const i = rows.findIndex((r) => r.date === dateStr);
    if (i <= 0) return null;
    for (let j = i - 1; j >= 0; j--) {
      const r = rows[j];
      if (r.kind === "rest" || r.status === "rest") continue;
      if (r.kind !== "workout" || !mainsOf(r).length) return null;
      // 已经过去的日子不能补记，唯一的例外是今天（P8 spec §4.1）。
      if (isSettledDate(r.date) && r.date !== todayDateStr()) return null;
      if (mainsOf(r).length >= 10) return null;   // MAX_COURSE_COUNT
      return r;
    }
    return null;
  }
```

- [ ] **Step 2: 在抽屉里渲染这一行**

把 `app/static/app.js:841` 那行 `const canMerge = ...` 换成：

```js
    // P8：这天的课能不能挪到上一个训练日一起练（spec §3.1、§5.3）。
    const mergeTarget =
      !settled && !isRest && row.kind === "workout" && mains.length > 0
        ? mergeTargetOf(dateStr)
        : null;
```

然后把 `:862-867` 那个 `canMerge ? actionRow(... merge-next ...) : ""` 整块换成：

```js
          mergeTarget
            ? actionRow(
                `<button class="btn" type="button" data-act="merge-into-prev">${
                  mergeTarget.date === shiftDateStr(dateStr, -1)
                    ? "放在前一天训练"
                    : `放在 ${shortDateCn(mergeTarget.date)} 训练`
                }</button>`,
                mergeTarget.date === shiftDateStr(dateStr, -1)
                  ? `这节课挪到前一天一起练，后面的课都提前一天。`
                  : `这节课挪到 ${shortDateCn(mergeTarget.date)} 一起练，后面的课都提前一天。`
              )
            : "",
```

最后把 `:868` 那行 `canMerge && mains.length > 1` 换成 `mains.length > 1`（这一支本来就只在未固定的日子里跑；Task 3 才会让它对今天也出现）。

- [ ] **Step 3: 换掉点击分支**

把 `app/static/app.js:1029-1046` 的 `if (act === "merge-next" || act === "split-last") {...}` 整块换成：

```js
      if (act === "merge-into-prev") {
        const target = mergeTargetOf(dateStr);
        if (!target) {
          toast("前一天不是训练日，挪不过去");
          return;
        }
        const n = mainsOf(target).length || 1;
        await runBusy("保存中…", async () => {
          await patchDay(target.date, { courseCount: n + 1 });
          toast(`已挪到 ${shortDateCn(target.date)} · 当天 ${mainsCountLabel(n + 1)}`);
        });
        return;
      }
      if (act === "split-last") {
        const count = (mainsOf(row).length || 1) - 1;
        if (count < 1) {
          toast("当天只有一节，拆不了");
          return;
        }
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { courseCount: count });
          toast(`已拆开 · 当天 ${mainsCountLabel(count)}`);
        });
        return;
      }
```

- [ ] **Step 4: 起服务，手动过三条**

Run: `python3 -m app`，浏览器开 `http://127.0.0.1:8765` 的「计划」页。

1. 点开一个**未来**的训练日（它前一天也是训练日）→ 卡片上有「放在前一天训练」，说明句是「这节课挪到前一天一起练，后面的课都提前一天。」
2. 点它 → 前一天变成两节，这一天显示的课变成原来后一天的
3. 点开**今天**的卡片 → **没有**「放在前一天训练」（前一天是过去，挡住了）

- [ ] **Step 5: 提交**

```bash
git add app/static/app.js
git commit -m "$(cat <<'MSG'
按钮搬到课现在所在的那一天：放在前一天训练。

用户原话：「我是想后一天的卡片显示『放在前一天训练』，而不是前一天的卡片显示
『并入下一节』，因为这样用户理解起来会非常有难度，一开始我都看不懂。」

目标日按「往前跨过休息日、第一个训练日」算，跨了的话文案把日期写出来。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
MSG
)"
```

---

## Task 3: 「拆开」对已打卡的今天开放，收尾文档与文案锁

**Files:**
- Modify: `app/static/app.js`（`openDrawer` 的 `settled` 那一支）
- Modify: `README.md`（功能表「并课」那一行）
- Modify: `tests/test_follow_playlists.py:232`（docstring）
- Test: `tests/test_plan_editing.py`（新增一条读 `app.js` 原文的文案锁）

**Interfaces:**
- Consumes: Task 2 的 `mergeTargetOf`、`data-act="merge-into-prev"`；Task 1 放开的「今天可以降低 `courseCount`」
- Produces: 无（终点任务）

> **⚠️ 开工前先读这段（Task 2 验收后修订）**
>
> 计划原先把「删掉旧按钮」排在 Task 3，这是**写计划时的错**：Task 2 Step 2 / Step 3 是
> **整块替换** `merge-next` 那两段，所以旧按钮在 Task 2 做完时就已经没了。`app.js` 里
> 现在搜不到 `并入下一节`，也搜不到 `merge-next`。**不要再去删一遍。**
>
> 同样是那次的错：计划原以为只有 `tests/test_follow_playlists.py` 引了旧文案。实际上
> `tests/test_plan_editing.py` 的 `test_every_button_that_moves_the_plan_says_what_it_does`
> 也钉着它，Task 2 已经顺手改好了——那条测试里**新按钮的三条断言已经在**
> （`data-act="merge-into-prev"` / `"放在前一天训练"` / 说明句），**不要重复加**。
>
> 所以 Task 3 真正剩下的功能改动只有一条：**让「拆开」对已打卡的今天也渲染。**

- [ ] **Step 1: 写下失败的文案锁测试**

在 `tests/test_plan_editing.py` **文件末尾**追加。`ROOT`（`:15` 的 `Path` + 文件里已有的定义）
和 `_js()`（`tests/test_plan_editing.py:71`）都已经存在，**不要重新定义**：

```python
def test_the_old_merge_next_button_is_gone_everywhere():
    """P8：并课只剩一个入口——站在课现在所在的那天，说「放在前一天训练」。

    旧的「＋ 并入下一节」站在课要去的那天，说的是一节还没出现在这张卡片上的课。
    用户：「因为这样用户理解起来会非常有难度，一开始我都看不懂。」同一件事留两个入口，
    正是那种看不懂，所以旧的那个连同它的 `data-act` 一起绝迹——**文档里也不许再提**。
    """
    js = _js()
    assert "并入下一节" not in js
    assert "merge-next" not in js

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "并入下一节" not in readme


def test_a_checked_in_today_can_still_be_split_back():
    """P8 spec §5.1：并错了要能一键退回来，不必先取消打卡再重新打。

    已固定的日子那一支本来只渲染「改主课视频」，现在今天多一个「拆开」。
    """
    drawer = _js().split("function openDrawer(")[1].split("\n  function closeDrawer")[0]
    assert "const isToday = dateStr === todayDateStr();" in drawer
    assert "(!settled || isToday)" in drawer
    # 已固定那一支也要接上 splitRow，否则今天的卡片上根本不会出现
    assert "+ splitRow" in drawer
```

`_js()` 读的就是 `app/static/app.js` 原文，
`test_every_button_that_moves_the_plan_says_what_it_does` 用的是同一个。

- [ ] **Step 2: 跑一遍，确认两条都是红的**

Run: `python3 -m tests.run plan_editing`
Expected：

| 测试 | 报什么 |
| --- | --- |
| `test_the_old_merge_next_button_is_gone_everywhere` | `assert "并入下一节" not in readme` —— `app.js` 那两条 Task 2 已经满足了，**红的是 README**（它有三处还在说旧按钮：第 68、100、107 行） |
| `test_a_checked_in_today_can_still_be_split_back` | `assert "const isToday = ..." in drawer` —— 还没写 |

- [ ] **Step 3: 让「拆开」对今天开放**

Task 2 已经动过 `openDrawer`，所以这一步**按内容定位，不用行号**。旧按钮不用管，它已经没了。

**① 把那段注释改准**（原来写着「休息 / 并课 / 拆课一律不渲染」，现在拆课是例外）。
找到 `// 已经过去的日子（服务端固定下来的，P5-A）是记录，不是计划` 那三行注释，换成：

```js
    // 已经过去的日子（服务端固定下来的，P5-A）是记录，不是计划：休息 / 并课 / 交换一律
    // 不渲染——服务端对它们回 409，界面上先邀请再惩罚更糟（P5 spec §6）。
    // 打卡、加练、改主课视频照旧可以做：「那天实际练的是这个」只改那一天。
    //
    // P8：「拆开」是个例外。今天在明天到来之前都还在发生，它练了几节今天自己说了算
    // （P8 spec §4.1、§5.1）——并错了要能一键退回来，不必先取消打卡再重新打。
```

**② 在 `const w = dayWords(dateStr);` 那一行下面**插入（`splitRow` 用到 `w`，必须排在它后面）：

```js
    const isToday = dateStr === todayDateStr();
    const canSplit =
      (!settled || isToday) && !isRest && row.kind === "workout" && mains.length > 1;
    const splitRow = canSplit
      ? actionRow(
          `<button class="btn" type="button" data-act="split-last">拆开</button>`,
          `${w.day}只练一节，多出来的那节挪到${w.next}。`
        )
      : "";
```

**③ `planActions` 的 `settled` 那一支**（`const planActions = settled` 之后那三行三元）换成：

```js
    const planActions = settled
      ? (canOverride
          ? `<div class="action-grid"><button class="btn" type="button" data-act="override">改主课视频</button></div>`
          : "") + splitRow
      : isRest
```

`.action-list` 是 `display:flex; flex-direction:column; gap:8px`（`app/static/styles.css:1121`），
一个 `.action-grid` 后面跟一个 `.action-row` 本来就是现有排版（已固定的日子后面本来就跟着
「＋ 加练」那一行），不会错位。

**④ 未固定那一支**里，把原来那个 `mains.length > 1 ? actionRow(... split-last ...) : ""` 整项
换成一个 `splitRow,`，数组末尾变成：

```js
          splitRow,
        ].join("");
```

（Task 2 加的 `mergeTarget` 那一项留在原位不动。）

- [ ] **Step 4: 更新 README 里说旧按钮的三处**

`README.md` 有**三处**在说「并入下一节」（计划原先只写了一处，是写计划时漏的）。
`grep -n "并入下一节" README.md` 一遍，三处都要换。

第 68 行（功能表）：

```
| 并课 | 短课可「并入下一节」，一天上两节以上，后面计划整体提前 |
```

换成：

```
| 并课 | 在**后一天**的卡片上点「放在前一天训练」，这节课挪到上一个训练日一起练，后面计划整体提前。并错了在那天点「拆开」退回来——**今天打了卡也能并、也能拆** |
```

第 100 行（那张「一天消费几节」的表）：

```
| 并入下一节 | 这天消费 **2 节以上**，后面整体提前（`days[D].courseCount`，不设上限） |
```

换成：

```
| 放在前一天训练 | 上一个训练日消费 **2 节以上**，后面整体提前（`days[D].courseCount`，上限 10） |
```

第 107 行（正文那段）里这半句：

```
短课（15 分钟的腹肌或拉伸）想和下一节一起练时，在抽屉里点「＋ 并入下一节」，这天显示两节，后面所有课提前一天；「拆开」还原。
```

换成：

```
短课（15 分钟的腹肌或拉伸）想和前一节一起练时，在**这节课那一天**的抽屉里点「放在前一天训练」，上一个训练日显示两节，后面所有课提前一天；在那天点「拆开」还原。
```

（第 107 行「不设上限」那句如果和第 100 行一样写了上限，一并对齐成 10。改完再 `grep -n "并入下一节" README.md`，应该一条都搜不到。）

- [ ] **Step 5: 更新旧测试里引的那句文案**

`tests/test_follow_playlists.py:232` 的 docstring：

```python
    """「＋ 并入下一节：今天多练一节，后面的课都提前一天。」轮到的下一个片单的一节。"""
```

换成：

```python
    """「放在前一天训练：这节课挪到前一天一起练，后面的课都提前一天。」
    引擎这一侧没变：前一天多吃一节队列，轮到的下一个片单的那一节。"""
```

- [ ] **Step 6: 跑测试，确认全绿**

Run: `python3 -m tests.run plan_editing follow_playlists merged_courses`
Expected: 全部通过。

- [ ] **Step 7: 跑全量**

Run: `python3 -m tests.run`
Expected: 0 failed。

- [ ] **Step 8: 手动验收（spec §7.2 那张清单，逐条过）**

Run: `python3 -m app`，浏览器开 `http://127.0.0.1:8765` 的「计划」页。

1. 未来某天（前一天也是未来的训练日）→ 按钮在，写「放在前一天训练」→ 点 → 课挪到前一天，后面整体提前一天
2. 明天（前一天是**没打卡的今天**）→ 按钮在 → 点 → 今天变两节
3. 明天（前一天是**打了卡的今天**）→ 按钮在 → 点 → 今天变两节，日历上今天仍是「已完成」
4. 中间夹一个休息日 → 按钮写「放在 9月25日 训练」→ 点 → 休息日原样，课挪到那天
5. 往前第一个非休息日是自选视频日（改过主课视频的那种）→ 按钮不在
6. **今天的卡片 → 按钮不在**
7. 日历翻到很远的月份（`schedule()` 覆盖不到）→ 按钮不在，页面不报错（开控制台看）
8. 这天是休息日 / 加练日 → 按钮不在
9. 目标日已经并到 10 节 → 按钮不在
10. 并到已打卡的今天之后 → 今天的卡片上有「拆开」→ 点 → 退回一节，今天**仍是「已完成」**
11. 今天只有一节时 → 卡片上没有「拆开」
12. **全站搜不到「并入下一节」**

- [ ] **Step 9: 提交**

```bash
git add app/static/app.js README.md tests/test_follow_playlists.py tests/test_plan_editing.py
git commit -m "$(cat <<'MSG'
「拆开」对已打卡的今天开放，旧按钮的痕迹清干净。

并错了在那天点一下「拆开」就退回来，不必先取消打卡再重新打。

旧的「＋ 并入下一节」在上一步已经随入口一起换掉了，这里补上两条锁：app.js 和
README 里都不许再出现它，已固定那一支必须接上 splitRow。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
MSG
)"
```
