"""所有请求体的 Pydantic 模型，外加 `MAX_COURSE_COUNT` 和 `parse_iso_date`。

spec §7。第一段只建模型，第二段上半段挂到路由上。

`MAX_COURSE_COUNT` / `parse_iso_date` 曾在 `app/server.py:96` / `:99` 各有一份，
第二段（下）删掉老壳之后，**这里是唯一的一份**。

--------------------------------------------------------------------------
## 用这些模型的两条规矩

1. **`model_dump(exclude_unset=True)`，永远。** 现有 handler 全靠
   `if "x" in data:` 区分「没传」和「传了 null」，而 `null` 是有意义的值。
   直接读 `patch.consumeTrack` 会把「没传」也读成 `None`，一次只改备注的 PATCH
   会顺手清空当天的 `extras`、把手动排的课清掉（`mainOverrideVideoId: null`）。见 `DayPatch` 的 docstring。
2. **能装下未知字段的模型必须 `extra="allow"`**（`VideoIn` / `ExtraIn` / `PlaylistIn`）。
   这三种东西现在是被整个 dict 展开合并进 store 的
   （`app/server.py:478-482` 的 `**v`、`app/days_ops.py:31` 的 `fetch_and_fill_extra`），
   用固定字段建模等于**悄悄丢字段**。只有 `DayPatch` 是 `extra="forbid"`：
   它的字段名是前端硬编码的一张短表，写错名字应该 400，不该被静默忽略。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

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
from app.metrics import validate_modules_patch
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
    # 官方序号。`_Open` 本来就放行未知字段，写出来是因为 P7-A 起 `_import_write`
    # **确实读它**（spec §3.3）——一个被读的字段不该只活在 `extra="allow"` 里。
    playlistIndex: int | None = None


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


class SmsSendIn(BaseModel):
    """`POST /api/auth/sms/send`：发送短信验证码（登录/注册或已登录绑定）。"""

    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=32)
    purpose: Literal["login", "bind"] = "login"


class SmsVerifyIn(BaseModel):
    """`POST /api/auth/sms/verify`：核验短信验证码并建立会话或绑定手机号。"""

    model_config = ConfigDict(extra="forbid")
    challengeId: str = Field(min_length=1, max_length=128)
    phone: str = Field(min_length=1, max_length=32)
    code: str = Field(min_length=4, max_length=8)
    purpose: Literal["login", "bind"] = "login"


class XhsStartIn(BaseModel):
    """`POST /api/auth/oauth/xiaohongshu/start`：发起小红书 Web 扫码设备授权。"""

    model_config = ConfigDict(extra="forbid")
    purpose: Literal["login", "bind"] = "login"


class ParseIn(BaseModel):
    """`app/server.py:333-336`。`enrichDurations` 缺省 True（「除非显式 false」）。"""

    model_config = ConfigDict(extra="forbid")
    url: str = ""
    intent: Literal["library"] | None = None
    enrichDurations: bool = True


class ManualBiliVideo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=4096)
    title: str = Field(min_length=1, max_length=500)
    durationSec: int | None = Field(default=None, strict=True, ge=0)


class BiliImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["single", "full", "subset", "manual"]
    previewToken: str | None = Field(default=None, max_length=128)
    videoIds: list[str] | None = None
    videos: list[ManualBiliVideo] | None = Field(default=None, max_length=1000)
    destinationId: str | None = None
    title: str | None = Field(default=None, max_length=200)


class ImportIn(BaseModel):
    """`app/server.py:514-519`。

    P6 起导入**只做一件事：放进片库**（P6 spec §6.4）。以前的 `action`
    （`append_track` / `replace_track_remaining`）和 `trackId` 随轨道一起删了；
    `extra="forbid"`，还带着它们的旧页面会拿到 400，而不是被悄悄当成「只入库」。
    """

    model_config = ConfigDict(extra="forbid")
    videos: list[VideoIn] = Field(default_factory=list)
    playlist: PlaylistIn | None = Field(default_factory=PlaylistIn)
    enrichDurations: bool = True


class EnrichIn(BaseModel):
    """`app/server.py:349`：`videoIds` 是可选子集，None = 全库。"""

    model_config = ConfigDict(extra="forbid")
    videoIds: list[str] | None = None


class SyncIn(BaseModel):
    """`POST /api/library/sync`（P7-A，spec §3.2 / §3.5 ②）：同步一个片单。

    `dryRun` 缺省 **True**，而且这个缺省值是承重的：这条路由是整个仓库里唯一会从
    `videoIds` 里**删东西**的写路径，默认行为必须是「只报告」。页面先用它拿一份
    「这次会改什么」给用户看，用户点头之后再发一次 `dryRun: false`
    （spec §6.1：手动同步按下去之前界面要说清楚会改什么）。

    `allowBulkRemovals`：一次移除超过 `sync_playlists.bulk_removal_limit()` 节时
    才需要，缺省 False。dry-run 里不看它——只报告的那一趟没有需要放行的东西。
    """

    model_config = ConfigDict(extra="forbid")
    playlistId: str = ""
    dryRun: bool = True
    allowBulkRemovals: bool = False


class SwapIn(BaseModel):
    """`app/server.py:371-372` 两种写法都收，所以这里用 AliasChoices 兜。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    dateA: str = Field(validation_alias=AliasChoices("dateA", "date_a"))
    dateB: str = Field(validation_alias=AliasChoices("dateB", "date_b"))

    @field_validator("dateA", "dateB")
    @classmethod
    def _iso(cls, v: Any) -> str:
        return parse_iso_date(v)


class InsertIn(BaseModel):
    """`POST /api/days/insert`（P9-B，spec §3.2）：把 `from` 那天的课插到 `to`。

    `from` 是 Python 关键字，字段叫 `from_`，请求体里照 spec 写 `from`。
    """

    model_config = ConfigDict(extra="forbid")
    from_: str = Field(alias="from")
    to: str

    @field_validator("from_", "to")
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
    """`PATCH /api/settings`：开练日、片单排列、排课模式。**部分更新文档**，规矩同 `DayPatch`。

    handler 必须 `model_dump(exclude_unset=True)`：「没传 playlistOrder」和「传了空
    数组」是两件事。`playlistOrder` 允许重复：`[A, A, B]` = 两天 A 一天 B（P6 spec §4.3）。
    """

    model_config = ConfigDict(extra="forbid")

    startDate: str | None = None
    playlistOrder: list[str] | None = None
    scheduleMode: str | None = None
    # 「怎么轮着来」在排课页主动展开过一次了（P6-B，spec §6.1）。页面自己发过来一次
    # 就不再发；存在 settings 里，因为它是这个人的一次性状态，不是片单的属性。
    rotationHintSeen: bool | None = None
    # 模块开关（Phase 4）：增量合并，白名单校验
    modules: dict[str, bool] | None = None

    @field_validator("modules")
    @classmethod
    def _modules(cls, v: Any) -> Any:
        return validate_modules_patch(v) if v is not None else v

    @field_validator("startDate")
    @classmethod
    def _iso(cls, v: Any) -> Any:
        return parse_iso_date(v) if v is not None else v

    @field_validator("scheduleMode")
    @classmethod
    def _mode(cls, v: Any) -> Any:
        """在入口就把不认识的模式挡掉，别让它躺进 store 里装死。

        `schedule.schedule_mode()` 读的时候会把认不出来的值当 `"rotate"`——那是
        给**已经存在**的坏数据兜底的。写入口不该借那条兜底：存进去一个 `"zigzag"`，
        页面会显示「轮流来」而用户明明点的是别的。
        """
        if v is None:
            return v
        if v not in SCHEDULE_MODES:
            raise ValueError(
                f"没有这种排课模式：{v}（只有 {' / '.join(SCHEDULE_MODES)}）")
        return v


class PlaylistPatch(BaseModel):
    """`PATCH /api/playlists/{pid}`：跟练开关、取消勾选的节、短名字、手动顺序。

    `excluded` 是**整份**新的取消勾选列表，不是增量；里面的 id 必须是这个片单的节。
    `displayName` 是用户起的短名字，空串 = 不起名（显示回退到 YouTube 全名的截断）。
    `order` 是**整份**手动顺序（P7 spec §3.3），空数组 = 撤掉手动顺序、回到按 Day
    数字排。
    """

    model_config = ConfigDict(extra="forbid")
    following: bool | None = None
    excluded: list[str] | None = None
    displayName: str | None = None
    order: list[str] | None = None


class DayPatch(BaseModel):
    """`PATCH /api/days/<date>` 的部分更新文档。**不是**判别联合。

    前端一次会发多个字段（休息发 `{status, restReason, completed}`，改主课视频发
    `{overrideVideo, mainOverrideVideoId}`），服务端**有序**处理：`status` 先落、
    `completed` 可以再覆盖它。所以它是一份文档，不是一个选择题。

    ## `exclude_unset` 是这个模型的生命线

    handler 里**必须**先

        data = patch.model_dump(exclude_unset=True)

    再走原有的 `if "x" in data:` 链。**不许**直接读 `patch.mainOverrideVideoId`。

    理由：代码靠 `"mainOverrideVideoId" in data` 区分「没传」和「传了 null」，而
    `null` 是有意义的值（清掉改主课视频）。少了 `exclude_unset`，每个没传的字段都会
    变成 `None`，一次只改备注的 PATCH 会把当天的 `extras` 清空、把改主课视频清掉——
    **不报错、不冲突、没有任何痕迹**。这是本次迁移最容易静默毁数据的一处（spec §7.1、§15）。

    `extra="forbid"`：前端发错字段名要 400，不许被静默忽略。P6 删掉的 `shiftSchedule`
    和 `consumeTrack` 也因此是 400。
    """

    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    restReason: str | None = None
    mainOverrideVideoId: str | None = None
    courseCount: int | None = Field(default=None, ge=1, le=MAX_COURSE_COUNT)
    trainWithPreviousDay: bool | None = Field(default=None)
    restoreAuto: bool | None = Field(default=None)
    note: str | None = None
    extras: list[ExtraIn] | None = None
    completed: bool | None = None
    rpe: int | None = Field(default=None, ge=1, le=5)
    overrideVideo: VideoIn | None = None
    addExtra: ExtraIn | None = None
    removeExtra: ExtraIn | None = None


class AccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UsernameIn(AccountInput):
    username: str = Field(max_length=128)


class CredentialsIn(UsernameIn):
    password: str = Field(max_length=128, repr=False)


class PasswordIn(AccountInput):
    password: str = Field(max_length=128, repr=False)


class ChangePasswordIn(PasswordIn):
    currentPassword: str = Field(max_length=128, repr=False)


class UnlinkIn(AccountInput):
    bindingId: str | None = Field(default=None, max_length=64)
    provider: Literal["password", "google", "github", "phone", "wechat", "xiaohongshu"]
