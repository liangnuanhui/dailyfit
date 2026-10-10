"""老测试用旧字段（`status: rest`、`courseCount`、`mainOverrideVideoId`……）写场景。

P9 之后引擎不读旧字段了。这些测试想说的仍然是「用户做了这件事之后，日历长什么样」，
所以让它们先过一遍 v9 迁移，场景原样保留——顺带每一条都在验「迁移不改日历」。

`today`：迁移先按旧规则把 `today` 之前的日子固定下来（`migrate_days_to_plan`）。老测试的
场景大多写在开练日前后、要的是「这些日子还没过去」的日历，所以默认取开练日——什么都不
固定。fixture 里带着旧的 `settled` 记录、或者用 `tests.playlist_store` 按真实今天排日期的，
传 `today=date.today()`（和 P9 之前 `load_store` 读出来的一样）。
"""

from datetime import date

from app.migrations import migrate_days_to_plan


def as_v9(store, today=None):
    if today is None:
        today = date.fromisoformat((store.get("settings") or {}).get("startDate")
                                   or date.today().isoformat())
    migrate_days_to_plan(store, today=today)
    return store
