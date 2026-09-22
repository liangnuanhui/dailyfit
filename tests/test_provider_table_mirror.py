"""前端 `PROVIDERS` 与服务端来源表的镜像关系，钉死在今天这一份上。

交接文档 §8 有一笔债叫「前端 provider 表重复」，还法写的是「加一条
`GET /api/providers`，前端改成读它」。**P7 裁定今天仍然不还**，理由写在 §8 那一行里。
这个文件是那次裁定的另一半：不还债，但**不许再让两张表默默漂开**。

漂开这件事**已经发生了**，而且是这个文件第一次把它抓住的（见
`test_bilibili_host_drift_is_exactly_the_known_gap`）：服务端
`app/providers/bilibili.py:66` 的 `_HOSTS` 有三个域名，前端只有两个。
**这里只登记，不修**——把 `bili2233.cn` 补进 `app/static/app.js` 会让一条今天
落不到 provider 的链接开始解析成视频 id，那是用户看得见的行为变化，
不属于「行为逐字节不变」的这一批。

为什么用正则啃 `app.js` 而不是引一个 JS 引擎：这一批的硬约束是
「不加任何依赖、页面行为一个字不变」。要比的只有名字、域名、播放链接模板三样，
它们在 `app.js` 里都是字面量。**真正比不了的那一样恰好是重点**：
`nativeIdFromUrl` 是一段带正则的函数，`GET /api/providers` 也送不过去它——
这正是「还了债，加新来源还是要改两处」的原因。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.providers import DEFAULT_PROVIDER, PROVIDERS, bilibili, youtube

APP_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"


def _providers_block() -> str:
    """`const PROVIDERS = { … };` 那一段的字面量，按大括号配平切出来。"""
    src = APP_JS.read_text(encoding="utf-8")
    start = src.index("const PROVIDERS = {")
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i : j + 1]
    raise AssertionError("app.js 里的 PROVIDERS 大括号没配平")


def _frontend_table() -> dict[str, dict]:
    """从 `app.js` 读出 `{id: {"name":…, "hosts":[…], "watch":…}}`。"""
    block = _providers_block()
    # 每个来源都是 `  <id>: {` 起头，缩进两格——嵌套的 `{` 都比它深
    starts = [(m.group(1), m.end()) for m in re.finditer(r"\n    (\w+): \{", block)]
    assert starts, "app.js 的 PROVIDERS 里一条来源都没认出来"

    out: dict[str, dict] = {}
    for idx, (pid, pos) in enumerate(starts):
        end = starts[idx + 1][1] if idx + 1 < len(starts) else len(block)
        body = block[pos:end]
        name = re.search(r'name:\s*"([^"]*)"', body)
        hosts = re.search(r"hosts:\s*\[([^\]]*)\]", body)
        watch = re.search(r"watchUrl:\s*\(native\)\s*=>\s*`([^`]*)`", body)
        assert name and hosts and watch, f"{pid} 少了 name / hosts / watchUrl"
        out[pid] = {
            "name": name.group(1),
            "hosts": re.findall(r'"([^"]+)"', hosts.group(1)),
            # `${native}` → `{native}`，好和服务端的 f-string 对齐
            "watch": watch.group(1).replace("${native}", "{native}"),
        }
    return out


def test_frontend_knows_exactly_the_same_source_ids():
    """多一个、少一个都算漂开。前端的键就是命名空间前缀，写错 = 播放链接全断。"""
    assert sorted(_frontend_table()) == sorted(PROVIDERS), {
        "app.js": sorted(_frontend_table()),
        "app/providers": sorted(PROVIDERS),
    }


def test_frontend_source_names_are_byte_identical():
    """名字是页面上印出来的字，服务端 `provider_name()` 也回同一份。"""
    front = _frontend_table()
    for pid, mod in PROVIDERS.items():
        assert front[pid]["name"] == mod.PROVIDER_NAME, (pid, front[pid]["name"])


def test_frontend_watch_url_templates_match_the_server():
    """同一个 native id，两边拼出的播放链接必须逐字节相同。"""
    front = _frontend_table()
    for pid, mod in PROVIDERS.items():
        native = "NATIVE1234"
        assert front[pid]["watch"].format(native=native) == mod.watch_url(native), pid


def test_frontend_default_provider_matches():
    src = APP_JS.read_text(encoding="utf-8")
    m = re.search(r'const DEFAULT_PROVIDER = "([^"]+)"', src)
    assert m, "app.js 里找不到 DEFAULT_PROVIDER"
    assert m.group(1) == DEFAULT_PROVIDER


def test_youtube_host_list_matches():
    assert _frontend_table()["yt"]["hosts"] == list(youtube._HOSTS)


def test_bilibili_host_drift_is_exactly_the_known_gap():
    """**两张表今天是漂开的，就漂这一个域名。**

    服务端 `bilibili._HOSTS` 有 `bili2233.cn`（另一个 B 站短链域名），前端没有。
    于是 `https://bili2233.cn/xxx` 在服务端 `/api/parse` 认得，在浏览器里
    `videoIdFromUrl()` 返回 `null`——加练输入框拿不到 id，只能退回原始 URL。

    **这条断言钉的是「差集恰好是这一个」，不是「两边相等」。**
    补齐它是一次行为变化（那个域名会开始解析），要单独立项；
    而任何**新的**漂开都会让这条红——那才是这个文件存在的目的。
    """
    front = set(_frontend_table()["bili"]["hosts"])
    server = set(bilibili._HOSTS)
    assert front < server, (sorted(front), sorted(server))
    assert server - front == {"bili2233.cn"}, sorted(server - front)


def test_the_expensive_half_of_the_mirror_is_a_function_not_data():
    """`nativeIdFromUrl` 是**代码**，所以 `GET /api/providers` 送不过去它。

    这是 §8 那条「今天仍然不还」的核心证据，钉在这里免得下一个人重新判断一遍：
    两个来源各有一段自己的 URL 解析（YouTube 三种形状、B 站还要把 `p=1` 归一），
    它们只能是手写的 JS 函数。下发配置只能消掉 name / hosts / watchUrl 这三样
    **数据**，「加新来源要改两处」这句话一个字都不会变。
    """
    front = _providers_block()
    assert front.count("nativeIdFromUrl(u) {") == len(PROVIDERS)
    # 服务端对应的那一半也是函数，不是表
    for mod in PROVIDERS.values():
        assert callable(mod.native_id_from_url)
