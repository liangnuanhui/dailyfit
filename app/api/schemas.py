"""所有请求体的 Pydantic 模型，外加 `MAX_COURSE_COUNT` 和 `parse_iso_date`。

spec §7。第一段只建模型，路由在第二段挂。

`MAX_COURSE_COUNT` / `parse_iso_date` 在 `app/server.py:96` / `:99` 还有一份——
和 `app/payloads.py` 同样的道理，第一段纯增量，去重在第二段删旧壳时做。

--------------------------------------------------------------------------
## 用这些模型的两条规矩（handler 在第二段写，先把规矩钉在这里）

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


class ExportMdIn(BaseModel):
    """`/api/export/md` 一个字段都不读。留着是为了「每条路由都有模型」这条规矩。"""

    model_config = ConfigDict(extra="forbid")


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


class StoreImportIn(BaseModel):
    """`app/server.py:392-394`：必须是 dict 且带 `tracks`，否则 400 「无效的 store JSON」。"""

    model_config = ConfigDict(extra="forbid")
    store: dict[str, Any]

    @field_validator("store")
    @classmethod
    def _has_tracks(cls, v: dict[str, Any]) -> dict[str, Any]:
        if "tracks" not in v:
            raise ValueError("无效的 store JSON")
        return v


class SyncPushIn(BaseModel):
    """`app/server.py:407`：`data.get("message")`。

    spec §7.2 的模型清单漏了这一条（它只列到 `StoreImportIn`），但
    `/api/sync/push` 确实读了一个字段，不建模就没法挂 body。
    """

    model_config = ConfigDict(extra="forbid")
    message: str | None = None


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
