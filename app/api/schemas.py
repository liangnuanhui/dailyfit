"""所有请求体的 Pydantic 模型，外加 `MAX_COURSE_COUNT` 和 `parse_iso_date`。

spec §7。第一段只建模型，第二段上半段挂到路由上。

`MAX_COURSE_COUNT` / `parse_iso_date` 曾在 `app/server.py:96` / `:99` 各有一份，
第二段（下）删掉老壳之后，**这里是唯一的一份**。

--------------------------------------------------------------------------
## 用这些模型的两条规矩

1. **`model_dump(exclude_unset=True)`，永远。** 现有 handler 全靠
   `if "x" in data:` 区分「没传」和「传了 null」，而 `null` 是有意义的值。
   直接读 `patch.consumeTrack` 会把「没传」也读成 `None`，一次只改备注的 PATCH
   会顺手清空当天的 `extras`、抹掉 `status`。见 `DayPatch` 的 docstring。
2. **能装下未知字段的模型必须 `extra="allow"`**（`VideoIn` / `ExtraIn` / `PlaylistIn`）。
   这三种东西现在是被整个 dict 展开合并进 store 的
   （`app/server.py:478-482` 的 `**v`、`app/days_ops.py:31` 的 `fetch_and_fill_extra`），
   用固定字段建模等于**悄悄丢字段**。只有 `DayPatch` 是 `extra="forbid"`：
   它的字段名是前端硬编码的一张短表，写错名字应该 400，不该被静默忽略。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

# 排课模式的那张短表只有一份，在引擎里（`SettingsPatch.scheduleMode` 的校验和
# `build_forward_schedule` 的取课规则必须认同一组值）。`app.schedule` 只往下
# 依赖 `app.providers` / `app.keywords`，不认识 `app.api`，所以没有环。
from app.schedule import SCHEDULE_MODES

# 并课 pulls this many courses onto one date. An unbounded value is always a
# typo or a probe — the real ceiling is a handful of short sessions.
MAX_COURSE_COUNT = 10


def parse_iso_date(value: Any) -> str:
    """Return a normalized YYYY-MM-DD string, or raise ValueError."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("需要日期 YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError as e:
        raise ValueError(f"日期格式不对: {value!r}，需要 YYYY-MM-DD") from e


class _Open(BaseModel):
    """自由字段的基类：整个 dict 会被展开进 store，不许丢未知字段。"""

    model_config = ConfigDict(extra="allow")


class VideoIn(_Open):
    """一个视频。`/api/library/import` 的元素，也是 `DayPatch.overrideVideo`。

    `app/server.py:478` 是 `{**prev, **v, "id": vid}` —— 整份展开，
    所以未知字段必须留着，且 handler 必须 `model_dump(exclude_unset=True)`。
    """

    id: str | None = None
    title: str | None = None
    url: str | None = None
    durationSec: int | None = None
    keywords: list[str] | None = None
    dayLabel: int | None = None
    sourceName: str | None = None
    playlistId: str | None = None


class ExtraIn(_Open):
    """一条加练。`hydrate_extra` 只认 videoId/id/url/title，其余原样带着走。"""

    videoId: str | None = None
    id: str | None = None
    title: str | None = None
    url: str | None = None
    durationSec: int | None = None
    keywords: list[str] | None = None


class PlaylistIn(_Open):
    id: str | None = None
    title: str | None = None
    url: str | None = None


class LoginIn(BaseModel):
    """`app/server.py:295`：`data.get("password") or ""`。缺字段不是 400。"""

    model_config = ConfigDict(extra="forbid")
    password: str = ""


class ParseIn(BaseModel):
    """`app/server.py:333-336`。`enrichDurations` 缺省 True（「除非显式 false」）。"""

    model_config = ConfigDict(extra="forbid")
    url: str = ""
    enrichDurations: bool = True


class ImportIn(BaseModel):
    """`app/server.py:514-519`。"""

    model_config = ConfigDict(extra="forbid")
    videos: list[VideoIn] = Field(default_factory=list)
    action: str = "library_only"
    trackId: str | None = None
    playlist: PlaylistIn = Field(default_factory=PlaylistIn)
    enrichDurations: bool = True


class EnrichIn(BaseModel):
    """`app/server.py:349`：`videoIds` 是可选子集，None = 全库。"""

    model_config = ConfigDict(extra="forbid")
    videoIds: list[str] | None = None


class SwapIn(BaseModel):
    """`app/server.py:371-372` 两种写法都收，所以这里用 AliasChoices 兜。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    dateA: str = Field(validation_alias=AliasChoices("dateA", "date_a"))
    dateB: str = Field(validation_alias=AliasChoices("dateB", "date_b"))

    @field_validator("dateA", "dateB")
    @classmethod
    def _iso(cls, v: Any) -> str:
        return parse_iso_date(v)


class CompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str

    @field_validator("date")
    @classmethod
    def _iso(cls, v: Any) -> str:
        return parse_iso_date(v)


class SettingsPatch(BaseModel):
    """`PATCH /api/settings`：开练日、轨道顺序、排课模式。**部分更新文档**，规矩同 `DayPatch`。

    handler 必须 `model_dump(exclude_unset=True)`：「没传 trackOrder」和「传了空
    数组」是两件事，后者的意思是「把所有轨道都撤出排期」。`scheduleMode` 同理，
    只是那边「没传」和「传了 rotate」的**行为**恰好相同——但存下来的东西不同，
    所以照样不许拿默认值糊过去（`schedule.schedule_mode()` 的 docstring）。
    """

    model_config = ConfigDict(extra="forbid")

    startDate: str | None = None
    trackOrder: list[str] | None = None
    scheduleMode: str | None = None

    @field_validator("startDate")
    @classmethod
    def _iso(cls, v: Any) -> Any:
        return parse_iso_date(v) if v is not None else v

    @field_validator("scheduleMode")
    @classmethod
    def _mode(cls, v: Any) -> Any:
        """在入口就把不认识的模式挡掉，别让它躺进 store 里装死。

        `schedule.schedule_mode()` 读的时候会把认不出来的值当 `"rotate"`——那是
        给**已经存在**的坏数据兜底的（手改过的库、旧备份）。写入口不该借那条
        兜底：存进去一个 `"zigzag"`，页面会显示「轮流来」而用户明明点的是别的，
        两边永远对不上，还没有任何一处会报错。
        """
        if v is None:
            return v
        if v not in SCHEDULE_MODES:
            raise ValueError(
                f"没有这种排课模式：{v}（只有 {' / '.join(SCHEDULE_MODES)}）")
        return v


class TrackIn(BaseModel):
    """`POST /api/tracks`：新建一条空轨道。队列由导入或「开新一遍」来填。"""

    model_config = ConfigDict(extra="forbid")
    name: str = ""


class TrackPatch(BaseModel):
    """`PATCH /api/tracks/{tid}`：改名、归档 / 取消归档。"""

    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    archived: bool | None = None


class RoundIn(BaseModel):
    """`POST /api/tracks/{tid}/rounds`：把这条轨道往前推一步。

    三种形态，互斥（handler 按 `skipRemaining` → `skipCourses` → 开新一遍 判）：

    * `{}` / `{"playlistId": …}` —— **开新一遍**：封存当前这一遍，开下一遍，
      可选从片单拉模板。
    * `{"skipCourses": n}` —— **标记为已练**：把接下来 n 节从队列里去掉。
    * `{"skipRemaining": true}` —— **跳到下一遍**：把当前这一遍剩下的全去掉。

    后两种是 spec §5.3 挪到本期的那个动作。它们**只删 `>= consumed_total` 的格子**，
    所以过去逐字节不动；迁移当初拒绝替用户做这个决定，正是因为它该由用户点。
    """

    model_config = ConfigDict(extra="forbid")
    playlistId: str | None = None
    skipCourses: int | None = Field(default=None, ge=1)
    skipRemaining: bool = False


class RoundQueuePatch(BaseModel):
    """`PATCH /api/tracks/{tid}/rounds/current`：改当前这一遍的队列（P4-D）。

    `queue` 是**整遍**的新内容，不是「未来那截」。已经发出去的那截必须原样带
    回来，一格都不许差，否则 409。

    为什么要求带上只读的那截，而不是让服务端自己拼？因为服务端拼出来的结果，
    **客户端没见过**。页面上那个列表是用户按下保存那一刻看到的东西；只发后半截
    的话，一个拿着旧数据的页面（另一台设备刚删过一节课、或者今天刚好又发出去
    一格）会以为自己改的是 3 号位，实际改在 4 号位上，没有任何痕迹。带上全量
    就能在入口比对，把「你看到的已经不是现在这份」变成一次 409。
    """

    model_config = ConfigDict(extra="forbid")
    queue: list[str] | None = None


class DayPatch(BaseModel):
    """`PATCH /api/days/<date>` 的部分更新文档。**不是**判别联合。

    前端一次会发多个字段（`app/static/app.js:868` 发
    `{status, restReason, shiftSchedule, completed}`，`:954` 发
    `{overrideVideo, mainOverrideVideoId, consumeTrack}`），服务端**有序**处理：
    `status` 先落、`completed` 可以再覆盖它、`overrideVideo` 分支还会回头重设
    `consumeTrack`。所以它是一份文档，不是一个选择题。

    ## `exclude_unset` 是这个模型的生命线

    handler 里**必须**先

        data = patch.model_dump(exclude_unset=True)

    再走原有的 `if "x" in data:` 链。**不许**直接读 `patch.consumeTrack`。

    理由：现有代码靠 `"consumeTrack" in data` 区分「没传」和「传了 null」，
    而 `null` 是有意义的值（`app/server.py:444-446`：
    `if "consumeTrack" in data:` → `day["consumeTrack"] = None if ct is None else bool(ct)`；
    `addExtra` 分支里还有一份同样的判断，`:486-490`）。少了 `exclude_unset`，
    每个没传的字段都会变成 `None`，一次只改备注的 PATCH 会把当天的 `extras`
    清空、把 `status` 抹掉——**不报错、不冲突、没有任何痕迹**。
    这是本次迁移最容易静默毁数据的一处（spec §7.1、§15）。

    `extra="forbid"`：前端发错字段名要 400，不许被静默忽略。
    """

    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    restReason: str | None = None
    shiftSchedule: bool | None = None
    mainOverrideVideoId: str | None = None
    consumeTrack: bool | None = None
    courseCount: int | None = Field(default=None, ge=1, le=MAX_COURSE_COUNT)
    note: str | None = None
    extras: list[ExtraIn] | None = None
    completed: bool | None = None
    overrideVideo: VideoIn | None = None
    addExtra: ExtraIn | None = None


class RestoreIn(BaseModel):
    """`POST /api/days/restore`：补回哪几天错过的课（P5 spec §6.1）。

    清单默认全选、可以取消勾选，所以要的是**日期列表**，不是「全部补回」一个开关：
    「没打卡」不等于「没练」，那几天由用户自己剔掉。
    """

    model_config = ConfigDict(extra="forbid")
    dates: list[str] = Field(default_factory=list)

    @field_validator("dates")
    @classmethod
    def _iso(cls, v: Any) -> list[str]:
        return [parse_iso_date(x) for x in v or []]
