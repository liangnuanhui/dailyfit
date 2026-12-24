"""编排归用户：开练日、片单排列、界面上各自挂在哪一页（P4-C 起）。

P4-C 到 P5-A3 这个 suite 守的是「任何编排动作都只许改还没发出去的那截」，从冻结前缀、
`consumed_total`、轨道归档 / 删除、开新一遍、跳到下一遍五个方向钉。P6 删了轨道
（`docs/plans/2026-09-17-p6-follow-playlists.md`），那几道闸和它们的对象一起没了：
过去是固定记录，改排列够不着它们（`tests/test_settled_leak_table.py`），排课没有课表。

剩下的是：开练日什么时候能改、排列只收跟练中的片单（`tests/test_follow_playlists.py`
第五节）、以及两块编排界面各自挂在哪一页。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from app import models
from tests.boot import Boot
from tests.playlist_store import rec, two_playlists

ROOT = Path(__file__).resolve().parents[1]


def _days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _seed_with_a_completed_day() -> None:
    store = two_playlists(start=-19)
    rec(store, -18, status="completed", completed=True, completedAt=f"{_days_ago(18)}T09:00:00")
    models.save_store(store, models.owner_user_id())


def _seed_fresh() -> None:
    """全新账号：今天开练，一天都没练过。开练日随便改。"""
    models.save_store(models.empty_store(), models.owner_user_id())


def test_a_brand_new_account_can_still_move_its_start_date():
    with Boot(seed=_seed_fresh) as app:
        status, body = app.request("PATCH", "/api/settings", {"startDate": "2026-01-02"})
        assert status == 200, body
        assert app.store()["settings"]["startDate"] == "2026-01-02"


def test_the_start_date_locks_once_the_past_holds_anything():
    """挪开练日 = 过去的记录和推算的起点对不上。过去有东西之后**锁死**，并给出理由。
    P6 不动这把锁（P6 spec §12：那是 P5-B 的事）。"""
    with Boot(seed=_seed_with_a_completed_day) as app:
        before = app.store()["settings"]["startDate"]
        status, body = app.request("PATCH", "/api/settings", {"startDate": "2026-01-02"})
        assert status == 409, (status, body)
        assert body["error"] == "已经过去的日子不会再变了，挪开练日会把它们打乱，所以现在改不了。"
        assert app.store()["settings"]["startDate"] == before


def test_the_order_is_not_blocked_by_the_start_date_lock():
    """锁的是开练日这一个字段，不是整条路由。"""
    with Boot(seed=_seed_with_a_completed_day) as app:
        status, body = app.request("PATCH", "/api/settings",
                                   {"playlistOrder": ["yt:PLB", "yt:PLA"]})
        assert status == 200, body
        assert app.store()["settings"]["playlistOrder"] == ["yt:PLB", "yt:PLA"]


# ---------------------------------------------------------------------------
# 界面：排课在「计划」页，跟练开关在「片库」页，不新开页签
# ---------------------------------------------------------------------------


def _js() -> str:
    return (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")


def test_the_plan_page_arranges_and_the_library_page_switches_following():
    js = _js()
    plan = js.split('$("#view-plan").innerHTML')[1].split("bindCalInteractions();")[0]
    library = js.split('$("#view-library").innerHTML')[1].split('$("#parse-btn")')[0]
    assert "arrangeCardHtml()" in plan, "排课卡没挂在计划页上"
    assert "libraryPlaylistsHtml()" in library, "片单卡没挂在片库页上"

    arrange = js.split("function arrangeCardHtml()")[1].split("function bindArrangeCard()")[0]
    for needle in ("plan-start-date", "order-chip"):
        assert needle in arrange, f"排课卡少了：{needle}"
    cards = js.split("function libraryPlaylistsHtml()")[1].split("\n  function ")[0]
    assert "data-follow" in cards, "片单卡上没有跟练开关"

    nav = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert nav.count('class="view') == 7
    assert nav.count('data-view="') == 7
    assert '<button data-view="analytics" id="stats-nav" type="button" hidden>' in nav
    assert '$("#stats-nav").hidden = !canViewStats()' in js


def test_the_track_ui_is_gone():
    """P6 spec §3、§6.3、§6.4：轨道卡、课表编辑器、从头再排、补回错过的课、导入时选轨道，
    连同它们调的路由，一个都不留。"""
    js = _js()
    for gone in ("/api/tracks", "/api/days/restore", "tracksCardHtml", "queueEditorHtml",
                 "restoreCardHtml", "roundBlockHtml", "append_track",
                 "replace_track_remaining", "trackOrder", "consumeTrack", "shiftSchedule",
                 "state.data.progress", "data-round-act"):
        assert gone not in js, gone


def test_the_start_date_control_is_not_offered_when_it_cannot_be_used():
    """锁住的时候**不渲染输入框和保存按钮**，只出一行只读事实 + 一个「为什么」。

    用户原话：「既然不能改，为什么还放在这里？！！！不能改还放着是会增加使用者的
    成本的吧？」**先邀请操作，再惩罚操作**，是最差的组合。
    """
    body = _js().split("function startDateStepHtml(")[1].split("\n  function ")[0]
    marker = "/* 没锁：真能改的时候才给控件 */"
    assert marker in body, "两支没有分界标记，这条测试没法判"
    locked, open_ = body.split(marker)
    assert "<input" not in locked, "锁住时还在渲染输入框"
    assert "plan-start-save" not in locked, "锁住时还在渲染保存按钮"
    assert "plan-start-date" not in locked
    import re
    zh_map = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', (ROOT / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")))
    assert 't("plan.startFixed"' in locked and "已固定" in zh_map["plan.startFixed"]
    assert 't("plan.startWhy")' in locked and "为什么" in zh_map["plan.startWhy"]
    assert "plan-start-date" in open_
    assert "plan-start-save" in open_


def test_binding_the_arrange_card_does_not_depend_on_the_start_date_input():
    """锁住时 `#plan-start-date` 根本不存在，绑定不能因此整张卡都不绑。"""
    bind = _js().split("function bindArrangeCard()")[1].split("\n  function ")[0]
    guard = bind.split("\n")[1]
    assert "plan-start-date" not in guard, guard
    assert "const startSave = $(\"#plan-start-save\", root);" in bind
    assert "if (startSave)" in bind, "锁住时它是 null，直接 .onclick 会抛"


def _code_lines(text: str) -> list[str]:
    from tests.test_playlist_progress import _js_code_lines

    return [line for _no, line in _js_code_lines(text)]


def test_the_page_no_longer_says_the_words_that_went_with_tracks():
    """P6-A 验收 §11 第 7 条：界面上不再出现「轨道」「课表」「错过」「补回」「从头再排」「跳过」。

    只查代码行（注释里讲历史可以提）和 index.html。已经固定的过去日子里，如果当年存的
    休息理由就是「跳过」，那是用户的记录，照原样显示（P6 spec §4.4），不归这条管。"""
    js = _js()
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    for word in ("轨道", "课表", "错过", "补回", "从头再排", "跳过", "Track"):
        offenders = [line.strip() for line in _code_lines(js) if word in line]
        assert offenders == [], (word, offenders)
        assert word not in html, word


def test_every_button_that_moves_the_plan_says_what_it_does():
    """P6 spec §4.5（用户要求）：每个会影响排课的按钮，旁边一句话说明点下去的结果。
    文案和 spec 建议不同的地方（今天 / 这天、加练那句）见交接文档与 spec 的修订框。"""
    import re
    zh_map = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', (ROOT / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")))
    drawer = _js().split("function openDrawer(")[1].split("\n  function closeDrawer")[0]
    for btn_key, button, hint_key, hint in (
        ("common.rest", "休息", "drawer.restHint", "不练，这节课挪到{next}。"),
        ("drawer.cancelRest", "取消休息", "drawer.cancelRestHint", "照常练，后面的课都提前一天。"),
        ("drawer.override", "改主课视频", "drawer.overrideHint", "换个视频练，原来这节课挪到{next}。"),
        ("drawer.split", "拆开", "drawer.splitHint", "只练一节，多出来的那节挪到{next}。"),
        ("drawer.addExtra", "＋ 加练", "drawer.addExtraHint", "的课照常，另外多练一节；练过的课之后不再重复排。"),
        ("drawer.restoreAuto", "恢复自动排课", "drawer.restoreAutoHint", "改回按片单自动排的课，后面的课可能跟着挪。"),
    ):
        assert f't("{btn_key}")' in drawer, btn_key
        assert zh_map[btn_key] == button, (btn_key, zh_map[btn_key])
        assert f't("{hint_key}"' in drawer, hint_key
        assert hint in zh_map[hint_key], (hint_key, zh_map[hint_key])
    assert 'data-act="merge-into-prev"' in drawer
    assert 't("drawer.mergePrev")' in drawer and zh_map["drawer.mergePrev"] == "放在前一天训练"
    assert 't("drawer.mergePrevHint")' in drawer and "这节课挪到前一天一起练，后面的课都提前一天。" in zh_map["drawer.mergePrevHint"]
    assert 't("drawer.subDrag"' in drawer and "拖到另一天：交换或插入" in zh_map["drawer.subDrag"]
    assert "跳过今日课" not in drawer and "rest-skip" not in drawer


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


def test_the_button_also_shows_when_the_previous_day_is_pinned():
    """前一天是钉死的日子（交换 / 改主课视频留下的），普通训练日上的按钮也要在：
    服务端现在把这节课挪过去当加练、带走这天的轮转位，后面的课整体提前一天。
    原来 `mergeTargetOf` 里那条拦截让 18 号挪不动。"""
    js = _js()
    merge = js.split("function mergeTargetOf(")[1].split("\n  }\n")[0]
    assert 'r.kind !== "workout"' not in merge
    assert "队列课塞不进钉死的日子" not in js


def test_the_button_crosses_a_rest_day_that_holds_a_turn():
    """P9-C（P9 spec §3.5、P9 裁定 D5）：交换换出来、占着轮转位的休息日（行上 `turns` > 0）
    也跨过去——目标日接过的是这天的课和它占的位置，休息日那一位原地不动。前端和服务端
    （`days_ops._previous_training_day`）同一条判据，原 N3 那条「遇到它就停」删掉。"""
    merge = _js().split("function mergeTargetOf(")[1].split("\n  }\n")[0]
    assert "r.turns" not in merge
    assert 'if (r.kind === "rest") continue;' in merge


def test_the_button_hides_when_the_two_days_would_pass_ten_courses():
    """服务端两种目标日都按「两天加起来不超过 10 节」拒绝（`train_with_previous_day`，
    「前一天已经排满了」）；前端同一条，不再只看普通训练日（P9 起手动行也吃节数）。"""
    merge = _js().split("function mergeTargetOf(")[1].split("\n  }\n")[0]
    assert "mainsOf(r).length + moving > 10" in merge
    assert 'r.kind === "workout" && mainsOf(r).length >= 10' not in merge


# ---------------------------------------------------------------------------
# P9-C：放下之后选「和这天交换」/「插到这天」，手动行上「恢复自动排课」
# ---------------------------------------------------------------------------


def test_dropping_or_picking_a_second_day_asks_swap_or_insert():
    """P9 spec §6 第 1 条（用户裁定）：放下之后弹出两个按钮，手机上的「交换」模式点完两天
    之后也弹出同样两个按钮——两条路都先 `askMove`，不再直接交换。"""
    import re
    zh_map = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', (ROOT / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")))
    js = _js()
    ask = js.split("function askMove(")[1].split("\n  function ")[0]
    assert 'data-move="swap"' in ask and 't("move.swapBtn")' in ask and zh_map["move.swapBtn"] == "和这天交换"
    assert 'data-move="insert"' in ask and 't("move.insertBtn")' in ask and zh_map["move.insertBtn"] == "插到这天"
    assert 't("move.swapHint")' in ask and "两天的课互换，别的日子不变。" in zh_map["move.swapHint"]
    assert "insertHint(from, to)" in ask
    # 放下之后补发的 click 没有按下，不能把弹窗当成「点了遮罩」关掉。
    assert "pressedOnWrap = e.target === wrap" in ask
    assert "e.target === wrap && pressedOnWrap" in ask
    bind = js.split("function bindCalInteractions()")[1].split("\n  function ")[0]
    assert bind.count("await askMove(") == 2, "拖动和交换模式都要先问"
    assert bind.count("moveDay(how, ") == 2
    # 放下的不是 YYYY-MM-DD（随手拖来的文字）就什么都不做，不弹「NaN月NaN日」的窗。
    assert r'/^\d{4}-\d{2}-\d{2}$/.test(from || "")' in bind
    assert "swapDates" not in js and "askConfirm" not in js


def test_insert_goes_to_the_insert_route_with_from_and_to():
    """`POST /api/days/insert` 的请求体是 `{from, to}`（P9 spec §3.2，P9-B）；交换照旧
    `{dateA, dateB}`。"""
    move = _js().split("async function moveDay(")[1].split("\n  function ")[0]
    assert '"/api/days/insert"' in move and '"/api/days/swap"' in move
    assert "{ from, to }" in move and "{ dateA: from, dateB: to }" in move


def test_the_insert_hint_says_which_way_the_days_between_move():
    """「只写结果」：往前插，中间的课往后挪；往后插，往前挪；相邻两天和交换一样。"""
    import re
    zh_map = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]*)"', (ROOT / "app" / "static" / "locales" / "zh.js").read_text(encoding="utf-8")))
    hint = _js().split("function insertHint(")[1].split("\n  function ")[0]
    assert 't("move.insertBack"' in hint and "的课各往后挪一天。" in zh_map["move.insertBack"]
    assert 't("move.insertForward"' in hint and "的课各往前挪一天。" in zh_map["move.insertForward"]
    assert "from > to" in hint


def test_restore_auto_shows_only_on_a_manual_day_that_has_not_passed():
    """P9 spec §6 第 3 条：放在那一天的详情卡片上。只有手动行有东西可恢复；过去的日子那一支
    （`settled`）和休息日那一支（「取消休息」就是恢复）都不渲染它。"""
    js = _js()
    manual = js.split("function isManualDate(")[1].split("\n  }\n")[0]
    assert "plan?.manual" in manual and "!plan.settled" in manual
    drawer = js.split("function openDrawer(")[1].split("\n  function closeDrawer")[0]
    actions = drawer.split("const planActions = settled")[1].split(".join(\"\")")[0]
    settled_branch, rest_branch, open_branch = (
        actions.split(": isRest")[0], actions.split(": isRest")[1].split(": [")[0],
        actions.split(": [")[1])
    assert "restore-auto" not in settled_branch and "restore-auto" not in rest_branch
    assert "isManualDate(dateStr)" in open_branch and 'data-act="restore-auto"' in open_branch
    action = js.split("async function onDayAction(")[1].split("\n  function ")[0]
    assert "restoreAuto: true" in action
