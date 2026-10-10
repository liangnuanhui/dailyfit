# P8-B · 让「放在前一天训练」认得钉死的日子

> P8 上线后按钮在真实数据上一个都不出现。根因不是 bug，是 spec §5.3 把「自选视频日」
> 整个排除掉了，而那条规则建立在「它们少见」这个假设上——**假设是错的**。
>
> 这一期**只补按钮**，不动引擎。底下那笔债记在
> `docs/plans/2026-09-25-debt-dates-and-videos.md`，用户已裁定后面再还。
>
> 本文同时是 spec（§1–§5）和实现计划（§6）。这一期小，不拆两份。

---

## 1. 为什么按钮不出现

线上真实数据（2026-09-25 读的）：

| 日期 | `kind` | `turns` | 日记录 |
| --- | --- | --- | --- |
| 09-25 ~ 09-29 | **custom** | 1 | `mainOverrideVideoId` + `takesTurn: true` |
| 09-30 起 | workout | 1 | 没有特殊字段 |

写 `mainOverrideVideoId` + `takesTurn` 的只有一处：**`app/days_ops.py` 的 `swap_days`**，
也就是用户在日历上拖拽 / 点「交换」。交换在引擎里就是「给两天各钉一个自选视频，
并保住它们的轮转位」。

于是：

- 09-26 ~ 09-29：这天自己是 `custom` → P8 spec §5.3 第一条（`kind === "workout"`）挡掉
- 09-30：这天是 workout，但目标日 09-29 是 `custom` → §3.1「只跨休息日」挡掉

**五天一个按钮都没有，全部解释得通。**

## 2. 裁定（用户已拍板）

> 目前先补上能用的，简单的来，然后后面我们再还这笔债吧。

- **只补按钮**，引擎不动，`turn` / `takesTurn` / `courseCount` 那套照旧
- 钉死的日子（`kind === "custom"`）要能用这个按钮
- 一个本期**不做**的口子见 §4.3

## 3. 按钮做什么

承诺一个字不改：**「这节课挪到前一天一起练，后面的课都提前一天。」**
底下按这天是哪种日子走两条路。

### 3.1 这天是普通训练日（`kind === "workout"`）

**现状不变**：目标日 `courseCount + 1`。

### 3.2 这天是钉死的日子（`kind === "custom"`）

两步：

1. **这天钉着的视频 → 目标日的加练**。从片库补标题 / 时长，**不联网**
   （`hydrate_extra` 只查片库，`fetch_and_fill_extra` 会上网，**不许用后者**）。
2. **钉死块整体前移一天**：从这天起，连续的钉死日子每一天接过后一天钉着的视频
   （`takesTurn` 跟着过去）；块尾那天的 `mainOverrideVideoId` 清掉，回到自动排课。

在真实数据上跑过（点 09-26）：

```
之前：  09-25 FLAMING Glutes │ 09-26 Day14 │ 09-27 Day15 │ 09-28 Day16 │ 09-29 Day17 │ 09-30 PERFECT PUSH
之后：  09-25 FLAMING Glutes+加练Day14 │ 09-26 Day15 │ 09-27 Day16 │ 09-28 Day17 │ 09-29 Day18(自动) │ 09-30 PERFECT PUSH
```

**轮转账不变**：块尾那天从「钉死且占 1 位」变成「自动排课占 1 位」，块内每天仍占 1 位，
所以 09-30 之后一天都不动。`takesTurn` 为假的块（改主课视频留下的，占 0 位）
块尾会多吃一位，效果正是「后面的课都提前一天」——两种都对。

### 3.3 一个副作用，必须让用户知道

挪过去的视频在目标日显示成**加练**，不是第二节主课。
数据结构里一天只能钉一个自选视频，第二节主课只能从队列取——**钉死的视频挪过去只能落在
加练位上**。时长、练过次数照常计入，只是卡片上的位置不同。

这正是 §0 那笔债的表现之一，本期不修。

## 4. 按钮什么时候出现

### 4.1 这天（点开的那天）

| 条件 | 变化 |
| --- | --- |
| 没固定 | 不变 |
| 不是休息日、不是加练日 | 不变 |
| `kind` 是 `workout` **或 `custom`**，且有主课 | **放宽**（原来只允许 `workout`） |

### 4.2 目标日（往前跨过休息日，第一个非休息日）

| 条件 | 变化 |
| --- | --- |
| `kind` 是 `workout` **或 `custom`** | **放宽** |
| 没固定，或固定了但正好是今天 | 不变 |
| 目标日是 `workout` 时，节数 < 10 | 不变（`custom` 日不吃 `courseCount`，不用查） |

### 4.3 本期不做：这天是普通训练日、目标日是钉死的

> **已补上（2026-10-10，分支 `fix/train-prev-day`）**：线上 18 号挪不动，用户要彻底能用。
> 现在这节队列课变成目标日的加练，加练上带 `takesTurn: true`，引擎把它记进目标日的
> `turns`——带走这天的轮转位，后面的课整体提前一天（轮流来、一个练完再练下一个都对）。
> 目标日是已打卡的今天时 `settled.turns` +1；删掉这条加练就撤销，已固定的今天上同样 -1。
> **真正过去的日子上删它，`settled.turns` 不动**（P5「过去不许改写」）：删的是「那天练了
> 什么」的记录，轮转位是历史。
>
> 已知不直观（复核第 4 条，这次不修）：同一天先后挪进两条占位加练，**先删先挪进来的那条**，
> 结果不是「把那节课放回原处」——两条加练各占一位、各占住一个视频，删掉一条只还回一个位置
> 和一个视频，后面那一天排到的是按练过记录重推出来的课。按**后进先出**的顺序删，每删一条
> 正好撤销一次挪动。
>
> 下面是当时的原文。

这天的课来自队列，目标日钉死了——`courseCount` 对钉死的日子无效，没有机制把一节队列课
塞进去。**按钮不显示。**

不做的另一个理由：**它会自己消失。** 用户在钉死块里点一次，块尾就回到自动排课；
真实数据里点一次 09-26，09-29 就变成普通训练日，09-30 的按钮随即出现。

## 5. 顺手做掉的两件事

1. **README 第 71 行那句错话**：「交换改的是队列顺序，不往日期上钉视频」——
   `swap_days` 做的恰恰相反。改成实话。
2. **`swap_days` 的 docstring** 加一句指回债的文档。

---

## 6. 实现计划

**Global Constraints**（和 P8 同一套）

- 跑测试：`.venv/bin/python -m tests.run <关键字>`，**必须走 `.venv/bin/python`**；
  不带参数跑全量，基线 **693 passed, 0 failed**，只许增不许减
- 前端跑 `node --check app/static/app.js`
- 没有 pytest，测试是普通函数用 `assert`
- **不许联网**：补加练元数据只用 `hydrate_extra` / `ensure_extra_duration`
- `app/schedule.py`、`app/settle.py`、`app/migrations.py` **一个字都不改**
- 每个任务末尾提交一次，中文提交信息，结尾带
  `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`

**Review Focus**（spec 蕴含、正向用例碰不到的四种输入）

1. **钉死块只有一天** → `zip(block, block[1:])` 是空的，块尾就是这天本身；
   期望不抛、这天回到自动排课。→ Task 1 `test_a_lone_pinned_day_falls_back_to_the_queue`
2. **钉死块里夹着休息日** → 块在休息日处断开，休息日不动。
   → Task 1 `test_a_rest_day_ends_the_pinned_block`
3. **目标日已经加练过同一个视频** → 期望 409，不许同一天重复加练
   （`DuplicateExtra` 的既有规矩）。→ Task 1 `test_moving_a_video_already_added_there_refuses`
4. **目标日是已打卡的今天** → 加练在已固定的日子上本来就允许；
   期望 200，且今天的 `settled` 一格不变。→ Task 1 `test_moving_into_a_checked_in_today_only_adds_an_extra`

---

### Task 1: 后端 —— 一个动作，两条路

**Files:**
- Modify: `app/days_ops.py`（新增 `train_with_previous_day` 及两个私有函数）
- Modify: `app/api/schemas.py`（`DayPatch` 加一个布尔字段）
- Modify: `app/api/days.py`（新分支）
- Test: `tests/test_merged_courses.py`（末尾追加一节 P8-B）

**Interfaces:**
- Produces：`PATCH /api/days/{D}` 带 `{"trainWithPreviousDay": true}`。
  **注意打的是这一天，不是目标日**——目标日由服务端算，前端不再自己算 `courseCount`。

- [ ] **Step 1: 写失败测试**

在 `tests/test_merged_courses.py` 末尾追加。顶部 import 补 `from tests.playlist_store import courses`（其余 P8 那一节已经引好）。

```python
# ---------------------------------------------------------------------------
# P8-B · 钉死的日子也能「放在前一天训练」
#   docs/plans/2026-09-25-p8b-pinned-days.md
# ---------------------------------------------------------------------------


def _pinned(store: dict, n: int, vid: str, takes_turn: bool = True) -> None:
    """交换留下的那种日子：钉死一个视频，但还占着轮转位。"""
    fields = {"mainOverrideVideoId": vid, "status": "planned"}
    if takes_turn:
        fields["takesTurn"] = True
    rec(store, n, **fields)


def _seed(store: dict) -> None:
    models.save_store(store, models.owner_user_id())


def test_a_pinned_day_moves_its_video_and_pulls_the_block_forward():
    """spec §3.2：视频挪到前一天当加练，钉死块整体前移一天，块尾回到自动排课。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 0, "yt:a9")      # 今天：目标日，也是钉死的
        _pinned(s, 1, "yt:a10")     # 点它
        _pinned(s, 2, "yt:a11")
        _pinned(s, 3, "yt:a12")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        auto_at_4 = _first_main(before, d(4))

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        # 视频挪到了前一天的加练
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a10"]
        # 块整体前移一天
        assert after["days"][d(1)]["mainOverrideVideoId"] == "yt:a11"
        assert after["days"][d(2)]["mainOverrideVideoId"] == "yt:a12"
        # 块尾回到自动排课
        assert after["days"][d(3)].get("mainOverrideVideoId") is None
        assert after["days"][d(3)].get("takesTurn") is None
        # 块之后一天都不动（轮转账没变）
        assert _first_main(after, d(4)) == auto_at_4


def test_a_lone_pinned_day_falls_back_to_the_queue():
    """Review Focus 1：块只有一天，块尾就是它自己。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 1, "yt:a10")
        _seed(s)
    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a10"]
        assert after["days"][d(1)].get("mainOverrideVideoId") is None


def test_a_rest_day_ends_the_pinned_block():
    """Review Focus 2：块在休息日处断开，休息日本身不动。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 1, "yt:a10")
        rec(s, 2, status="rest", restReason="休息")
        _pinned(s, 3, "yt:a12")
        _seed(s)
    with Boot(seed=seed) as app:
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert after["days"][d(1)].get("mainOverrideVideoId") is None
        assert after["days"][d(2)]["status"] == "rest"
        assert after["days"][d(3)]["mainOverrideVideoId"] == "yt:a12"   # 块外，没动


def test_moving_a_video_already_added_there_refuses():
    """Review Focus 3：同一天不许重复加练同一个视频。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        rec(s, 0, extras=[{"videoId": "yt:a10", "id": "yt:a10", "title": "A10",
                           "durationSec": 600}])
        _pinned(s, 1, "yt:a10")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 409, (status, body)
        assert app.store() == before


def test_moving_into_a_checked_in_today_only_adds_an_extra():
    """Review Focus 4：目标日是已打卡的今天。加练在已固定的日子上本来就允许，
    但今天的固定记录一格都不许变。"""
    def seed() -> None:
        s = two_playlists(start=-5, a=20, b=20)
        for n in range(-5, 0):
            rec(s, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
        rec(s, 0, status="completed", completed=True, completedAt=f"{d(0)}T09:00:00")
        _pinned(s, 1, "yt:a10")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        fixed_before = settled_of(before["days"][d(0)])

        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)

        after = app.store()
        assert [e["videoId"] for e in after["days"][d(0)]["extras"]] == ["yt:a10"]
        assert settled_of(after["days"][d(0)]) == fixed_before


def test_a_queue_day_still_goes_through_course_count():
    """spec §3.1：普通训练日那条路不变——目标日 courseCount + 1。"""
    def seed() -> None:
        _seed(two_playlists(start=-1, a=20, b=20))
    with Boot(seed=seed) as app:
        before = app.store()
        was_at_2 = _first_main(before, d(2))
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 200, (status, body)
        after = app.store()
        assert after["days"][d(0)]["courseCount"] == 2
        assert _first_main(after, d(1)) == was_at_2


def test_a_queue_day_whose_previous_day_is_pinned_refuses():
    """spec §4.3：本期不做这一种，服务端也要挡住（界面已经不渲染按钮）。"""
    def seed() -> None:
        s = two_playlists(start=-1, a=20, b=20)
        _pinned(s, 0, "yt:a9")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(1)}",
                                   {"trainWithPreviousDay": True})
        assert status == 409, (status, body)
        assert app.store() == before


def test_a_settled_day_cannot_be_moved():
    """已经过去的日子是记录，不是计划。"""
    def seed() -> None:
        s = two_playlists(start=-5, a=20, b=20)
        for n in range(-5, 0):
            rec(s, n, status="completed", completed=True, completedAt=f"{d(n)}T09:00:00")
        _seed(s)
    with Boot(seed=seed) as app:
        before = app.store()
        status, body = app.request("PATCH", f"/api/days/{d(-2)}",
                                   {"trainWithPreviousDay": True})
        assert status == 409, (status, body)
        assert app.store() == before
```

- [ ] **Step 2: 跑一遍，确认它们红**

Run: `.venv/bin/python -m tests.run merged_courses`
Expected：八条全红，而且**全都报 `(400, ...)`**。`DayPatch` 是
`extra="forbid"`（`app/api/schemas.py:101`，已核实），未知字段会被
`app/asgi.py` 的 `RequestValidationError` handler 变成 400。
**如果报的是 200，说明测试没发对字段名**，停下来查。

- [ ] **Step 3: `DayPatch` 加字段**

`app/api/schemas.py` 的 `DayPatch` 里，挨着 `courseCount` 加：

```python
    trainWithPreviousDay: bool | None = Field(default=None)
```

- [ ] **Step 4: 写引擎侧的动作**

`app/days_ops.py` 末尾追加。**用 `hydrate_extra`，不许用 `fetch_and_fill_extra`**
（后者会上网，这个视频本来就在片库里）：

```python
def train_with_previous_day(store: dict[str, Any], date_str: str) -> str:
    """把这一天的课挪到上一个训练日一起练，后面的课提前一天。

    P8-B spec §3。两条路：这天是队列排出来的 → 目标日 `courseCount + 1`；
    这天钉死了一个视频（改主课视频、或者交换留下的）→ 视频变成目标日的加练，
    钉死块整体前移一天。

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

    if row["kind"] == "workout":
        if target["kind"] != "workout":
            # spec §4.3：队列课塞不进钉死的日子。界面不渲染按钮，这里是第二道。
            raise ValueError("前一天是交换过的日子，先把它挪开")
        n = len(target.get("mains") or [])
        if n >= MAX_COURSE_COUNT:
            raise ValueError("前一天已经排满了")
        ensure_day(store, tdate)["courseCount"] = n + 1
        return tdate

    vid = (store.get("days") or {}).get(date_str, {}).get("mainOverrideVideoId")
    if not vid:
        raise ValueError("这天没有课可以挪")
    _add_library_extra(store, tdate, vid)
    _shift_pinned_block(store, date_str)
    return tdate


def _previous_training_day(rows: list[dict[str, Any]], date_str: str) -> dict[str, Any] | None:
    """往前找，只跨过休息日，第一个有课的日子（P8 spec §3.1，P8-B §4.2 放宽了 kind）。"""
    i = next((n for n, r in enumerate(rows) if r["date"] == date_str), -1)
    for j in range(i - 1, -1, -1):
        r = rows[j]
        if r.get("kind") == "rest":
            continue
        if r.get("kind") in ("workout", "custom") and (r.get("mains") or []):
            return r
        return None
    return None


def _add_library_extra(store: dict[str, Any], date_str: str, vid: str) -> None:
    """把片库里的一个视频记成这一天的加练。**只查片库，不联网。**"""
    day = ensure_day(store, date_str)
    for existing in day.get("extras") or []:
        if extra_video_id(existing) == vid:
            raise DuplicateExtra("那一天已经加练过这个视频了")
    day.setdefault("extras", []).append(
        ensure_extra_duration(hydrate_extra(store, {"videoId": vid, "id": vid})))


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
```

文件顶部的 import 补上（按现有分组插进去，别新建 import 块）：

```python
from datetime import date, timedelta

from app.api.schemas import MAX_COURSE_COUNT
from app.schedule import extra_video_id, ensure_extra_duration, parse_date
```

`build_schedule` / `find_day` / `hydrate_extra` / `ensure_day` / `is_settled` /
`SettledDayError` / `DuplicateExtra` 文件里已经有了。

> `from app.api.schemas import MAX_COURSE_COUNT` **不会**循环 import，两个方向都试过了
> （`app.days_ops` 先 import 和 `app.api.schemas` 先 import 都通）。放心写。

- [ ] **Step 5: 接到路由上**

`app/api/days.py`，在 `courseCount` 分支**后面**插入（次序要紧：
`trainWithPreviousDay` 读的是改完之后的日历）：

```python
    if data.get("trainWithPreviousDay"):
        train_with_previous_day(store, date_str)
```

顶部 import 补 `train_with_previous_day`。

`_refuse_planning_a_settled_day` **不用改**：`trainWithPreviousDay` 不在 `PLAN_KEYS` 里，
已固定的日子由 `train_with_previous_day` 自己抛 `SettledDayError`。

- [ ] **Step 6: 跑到绿**

Run: `.venv/bin/python -m tests.run merged_courses`
Expected: 全绿。

- [ ] **Step 7: 跑固定历史那几套 + 全量**

Run: `.venv/bin/python -m tests.run settled_leak_table settle_past api_routes swap decoupled_days`
接着 `.venv/bin/python -m tests.run`
Expected: 全绿，总数 ≥ 693 + 8。

> `tests/test_settled_leak_table.py` 要求**每条注册的路由都登记探针**。本期没加路由
> （沿用 `PATCH /api/days/{date_str}`），那张表不用改。真报错了，按它的提示登记一条
> `Probe("P8-B 放在前一天训练", "PATCH", f"/api/days/{FUTURE}", {"trainWithPreviousDay": True}, check=_future_course_changed(_d(3)))`。

- [ ] **Step 8: 提交**

```bash
git add app/days_ops.py app/api/schemas.py app/api/days.py tests/test_merged_courses.py
git commit -m "$(cat <<'MSG'
钉死的日子也能「放在前一天训练」。

真实数据里未来五天全是交换留下的钉死日子，按钮一个都不出现——spec 把自选视频日
整个排除掉了，而那条规则假设它们少见。交换是常用操作，假设不成立。

钉死的日子走另一条路：视频挪到目标日当加练，钉死块整体前移一天，块尾回到自动排课。
takesTurn 跟着视频走，所以块之后的轮转账不变。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
MSG
)"
```

---

### Task 2: 前端 —— 放宽显示条件，改调用

**Files:**
- Modify: `app/static/app.js`（`mergeTargetOf`、`openDrawer` 的 `mergeTarget`、
  `onDayAction` 的 `merge-into-prev` 分支）
- Modify: `README.md`（第 71 行那句错话）
- Modify: `app/days_ops.py`（`swap_days` docstring 加一句指回债的文档）
- Test: `tests/test_plan_editing.py`

**Interfaces:**
- Consumes: Task 1 的 `PATCH /api/days/{D} {"trainWithPreviousDay": true}`

- [ ] **Step 1: 写失败的文案锁测试**

`tests/test_plan_editing.py` 末尾追加：

```python
def test_the_button_also_shows_on_a_pinned_day():
    """P8-B spec §4：交换 / 改主课视频留下的日子（kind custom）也要能用这个按钮。
    真实数据里未来五天全是这种，原来的 `kind === "workout"` 把它们全挡掉了。"""
    drawer = _js().split("function openDrawer(")[1].split("\n  function closeDrawer")[0]
    assert '(row.kind === "workout" || row.kind === "custom")' in drawer
    assert "trainWithPreviousDay" in _js()


def test_the_readme_no_longer_claims_swap_leaves_dates_alone():
    """交换其实会往日期上钉视频（`swap_days` 写 mainOverrideVideoId），
    README 那句「不往日期上钉视频」是错的。债见
    docs/plans/2026-09-25-debt-dates-and-videos.md。"""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "不往日期上钉视频" not in readme
```

- [ ] **Step 2: 跑一遍确认红**

Run: `.venv/bin/python -m tests.run plan_editing`
Expected: 两条都红。

- [ ] **Step 3: 放宽 `mergeTargetOf`**

`app/static/app.js` 里，把那两处 `kind` 判断换掉。`mergeTargetOf` 循环体内：

```js
      if (r.kind === "rest" || r.status === "rest") continue;
      if (!(r.kind === "workout" || r.kind === "custom") || !mainsOf(r).length) return null;
      // 已经过去的日子不能补记，唯一的例外是今天（P8 spec §4.1）。
      if (isSettledDate(r.date) && r.date !== todayDateStr()) return null;
      // spec §4.3：队列课塞不进钉死的日子，本期不做。
      if (clickedKind === "workout" && r.kind !== "workout") return null;
      // 目标日是普通训练日时才有节数上限（钉死的日子不吃 courseCount）。
      if (r.kind === "workout" && mainsOf(r).length >= 10) return null;
      return r;
```

签名改成 `function mergeTargetOf(dateStr, clickedKind)`，两个调用点都把 `row.kind` 传进去。

`openDrawer` 里的 `mergeTarget`：

```js
    const mergeTarget =
      !settled && !isRest && (row.kind === "workout" || row.kind === "custom") &&
      mains.length > 0
        ? mergeTargetOf(dateStr, row.kind)
        : null;
```

- [ ] **Step 4: 改调用**

`onDayAction` 的 `merge-into-prev` 分支整块换成（**打的是这一天，不是目标日**）：

```js
      if (act === "merge-into-prev") {
        const target = mergeTargetOf(dateStr, row.kind);
        if (!target) {
          toast("前一天不是训练日，挪不过去");
          return;
        }
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { trainWithPreviousDay: true });
          toast(`已挪到 ${shortDateCn(target.date)}`);
        });
        return;
      }
```

- [ ] **Step 5: 改 README 第 71 行**

```
| 计划日历 | **多月翻页**；点「交换」再点两天，或拖拽交换。交换改的是队列顺序，不往日期上钉视频 |
```

换成：

```
| 计划日历 | **多月翻页**；点「交换」再点两天，或拖拽交换。**交换会把两天各钉成一个「自选视频日」**（还占着原来的轮转位）——这是笔债，见 `docs/plans/2026-09-25-debt-dates-and-videos.md` |
```

- [ ] **Step 6: `swap_days` docstring 加一句**

在 `app/days_ops.py` `swap_days` 的 docstring 末尾加：

```
    **交换借用「改主课视频」来表示，是债不是设计**：它让两天从「算出来的」变成
    「钉死的」，任何「整体前移 / 后移」的功能都得为它多写一份实现。
    见 `docs/plans/2026-09-25-debt-dates-and-videos.md`。
```

- [ ] **Step 7: 跑到绿 + 全量**

Run: `.venv/bin/python -m tests.run plan_editing` → 绿
Run: `node --check app/static/app.js` → 通过
Run: `.venv/bin/python -m tests.run` → 0 failed

- [ ] **Step 8: 手动验收**

`.venv/bin/python -m app`，浏览器开 `http://127.0.0.1:8765`。
本机数据是 9 月 11 日的旧库，**先在计划页拖两天做一次交换**，造出钉死的日子再验：

1. 交换出来的日子 → 按钮在 → 点 → 视频出现在前一天的「加练列表」，这天变成后一天的课
2. 普通训练日、前一天也是普通训练日 → 按钮在，行为和 P8 一样
3. 普通训练日、前一天是交换出来的 → 按钮**不在**（spec §4.3）
4. 今天的卡片 → 按钮不在
5. 休息日 / 加练日 → 按钮不在
6. 前一天是休息日、再前一天是训练日 → 按钮写「放在 X月X日 训练」

- [ ] **Step 9: 提交**

```bash
git add app/static/app.js README.md app/days_ops.py tests/test_plan_editing.py
git commit -m "$(cat <<'MSG'
按钮认得钉死的日子了；README 那句关于交换的错话改掉。

「交换改的是队列顺序，不往日期上钉视频」是错的——swap_days 写的正是
mainOverrideVideoId。改成实话，并在 swap_days 的注释里指回债的文档。

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
MSG
)"
```
