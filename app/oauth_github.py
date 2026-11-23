"""GitHub OAuth 登录（P3-C）。**往 P3-B 那套机制里插一个 provider，不是另起一套。**

公共的四样全部来自 `app/oauth.py`，这里一个字都不重写：`OAuthError`、
一次性 `state` 表（`new_state` / `take_state`）、认亲规则 `resolve_identity()`、
以及登录方式清单的并集 `enabled_providers()`。本模块只负责 GitHub 和 Google
**实质不同**的那三处。

===========================================================================
# ① ⚠️ 邮箱必须另外去 `/user/emails` 取，而且只收 `verified: true` 的

**这是本模块最重要的一节。**

Google 在 OIDC 里把 `email` 和 `email_verified` 成对给出来。GitHub 不给：

* `GET /user` 里那个 `email` 字段，用户把邮箱设为私密时是 `null`，
  **而且任何时候都不带验证状态**——它就是用户在 profile 里填的一行字；
* 验证状态只在 `GET /user/emails`（需要 `user:email` 范围）里，
  每一项是 `{email, primary, verified}`。

所以规则是：

1. **只接受 `verified is True` 的邮箱**；
2. 其中优先取 `primary is True` 的那个，没有 primary 就取任一已验证的；
3. **一个已验证的都没有 → 当作这个人没有邮箱**，走 `resolve_identity()` 的
   「建新账号」那条路，不认亲、也不把任何邮箱写进 `users.email`。

**绝不能拿 `/user` 的 `email` 去认亲。** 那个字段可以填成任何人的地址、
没有任何人证明过它属于登录者——用它按 `users.email` 找账号，就是把 P3-B
花了一整期堵住的账号接管洞原样重新开一个：攻击者在 GitHub 建个号，profile
邮箱那栏填受害者的地址，来本站一登，直接落进受害者的账号。不报错、不异常、
日志干净，只有受害者某天发现日历被人改了。

所以这个模块里**根本没有任何一处读 `user["email"]`**，
`tests/test_github_oauth.py` 有一条测试专门钉住这件事（`/user` 给一个有值的
`email`、`/user/emails` 里一个已验证的都没有 → 必须建独立新账号）。

`verified` 一律用 `is True` 收窄，比 Google 那边还严一格（那边为兼容还收字符串
`"true"`）：GitHub 的 API 给的是真布尔，放宽只会让「真值化」有机会把
`"false"` 当成真——而 `bool("false")` 正是 `True`。

===========================================================================
# ② 稳定标识是数字 `id`，不是 `login`

`identities.provider_user_id` 存的是 `/user` 返回的 `id`（数字，转成字符串存，
和 Google 的 `sub` 一致）。**`login` 会变**——用户在 GitHub 改个用户名，
下次登录就成了陌生人，看不见自己的记录；更糟的是那个旧用户名会被别人注册走。
数字 id 是 GitHub 保证不变的那一个。

`_stable_id()` 因此要求它**全是数字**：这不是洁癖，是让「不小心存成 `login`」
这件事在第一次登录时就当场炸掉，而不是安静地存进库里。

===========================================================================
# ③ 没有 PKCE，所以 `state` 是唯一的 CSRF 防护

GitHub 的 OAuth App 流程不支持 PKCE。Google 那边少一道 `state` 还有 PKCE 兜着，
这边**没有兜底**：`state` 服务端生成、服务端存、一次性、在碰 `code` 之前校验，
一条都不能省。而且它必须是**按 provider 隔离**的——一个 Google 入口发出去的
`state` 不许过 GitHub 的回调，否则攻击者只要能让受害者打开我们的 Google 入口
（一个 `<img src>` 就够）就拿到了一个有效 `state`。隔离做在
`app/oauth.py:take_state(state, provider)` 里。

另外换 token 时**必须显式** `Accept: application/json`：不给这个头，GitHub 的
token 端点返回的是 `application/x-www-form-urlencoded`，`json.loads` 会当场炸，
用户看到的是一个莫名其妙的 500。

===========================================================================
# 密钥与回调地址

`GITHUB_OAUTH_CLIENT_SECRET` **只在 `fetch_token()` 那次 POST 的表单体里出现**，
绝不进 HTML、JS、日志或任何重定向 URL。`redirect_uri` 是整条写死的环境变量，
不拼接任何用户可控的部分（尤其不读 `Host` 头）。

`GITHUB_OAUTH_REDIRECT_URI` **没有缺省值，也不许加**——理由和
`app/oauth.py` 里 `GOOGLE_OAUTH_REDIRECT_URI` 那一节逐字相同：一个对本地正确、
对生产静默错误的默认值，是这个项目一路在防的那类 bug。拦截点同样是两个：
`app/boot.py:guard_oauth_config()` 在**开端口之前** `exit 1`，
`redirect_uri()` 自己缺了就抛 `OAuthError`（400，说人话）。
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import db, oauth
from app.oauth import HTTP_TIMEOUT, OAuthError

PROVIDER = "github"

AUTH_ENDPOINT = "https://github.com/login/oauth/authorize"
TOKEN_ENDPOINT = "https://github.com/login/oauth/access_token"
USER_ENDPOINT = "https://api.github.com/user"
EMAILS_ENDPOINT = "https://api.github.com/user/emails"

# `user:email` **不是可选的**：没有它 `/user/emails` 返回 403，我们就再也拿不到
# 任何带验证状态的邮箱，认亲整条路径失效。见模块 docstring ①。
SCOPE = "read:user user:email"

CLIENT_ID_ENV = "GITHUB_OAUTH_CLIENT_ID"
CLIENT_SECRET_ENV = "GITHUB_OAUTH_CLIENT_SECRET"
REDIRECT_URI_ENV = "GITHUB_OAUTH_REDIRECT_URI"

# ⚠️ 这里**没有** DEFAULT_REDIRECT_URI，而且不许再加回来。见模块 docstring 末节。

# 每个 GitHub API 请求都带这三个头。`X-GitHub-Api-Version` 是把版本钉死：
# 不带的话 GitHub 用「当前默认版本」，某天它一变，`/user/emails` 的返回形状
# 就跟着变，而我们这边不会有任何提示。
API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "ForgeBoard/1.0",
}


# ---------------------------------------------------------------------------
# 配置（配了才存在）
# ---------------------------------------------------------------------------


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def client_id() -> str:
    return _env(CLIENT_ID_ENV)


def _client_secret() -> str:
    """**只在 `fetch_token()` 里被调用一次。** 私有是签字，不是装饰。"""
    return _env(CLIENT_SECRET_ENV)


def redirect_uri_configured() -> bool:
    """这个变量给了没有。**只回答给没给，不判断值对不对。**"""
    return bool(_env(REDIRECT_URI_ENV))


def redirect_uri() -> str:
    """回调地址。**没有缺省值**，缺了就当场抛。

    正常情况下这句永远不会抛：`app/boot.py:guard_oauth_config()` 在启动时就把
    这种配置拦下来了。它是给「绕过 `python3 -m app` 直接起 uvicorn」那条不许走
    的路径兜底的。
    """
    value = _env(REDIRECT_URI_ENV)
    if not value:
        raise OAuthError(
            f"本站的 GitHub 登录没配好：缺少 {REDIRECT_URI_ENV}。请联系管理员。")
    return value


def github_configured() -> bool:
    """两个变量都配了才算配了。语义与 `oauth.google_configured()` 逐字相同。

    没配就当这条路径不存在——登录页不显示按钮，两条路由一律 404。
    半配（只给了 client_id）当作没配。

    ⚠️ `GITHUB_OAUTH_REDIRECT_URI` **故意不算在这里面**：漏配它要**响亮地拦住
    启动**，不是悄悄把登录按钮藏起来。理由见 `app/oauth.py:google_configured()`。
    """
    return bool(client_id() and _client_secret())


ENTRY = {
    "id": PROVIDER,
    "label": "使用 GitHub 登录",
    "href": "/api/auth/oauth/github",
}


def enabled_providers() -> list[dict[str, str]]:
    """本 provider 在登录页上的那一项（没配就是空列表）。

    汇总成整张清单是 `app/oauth.py:enabled_providers()` 的活，这里只报自己。
    """
    return [dict(ENTRY)] if github_configured() else []


# ---------------------------------------------------------------------------
# state（表在 `app/oauth.py`，这里只是带上自己的 provider 名）
# ---------------------------------------------------------------------------


def authorize_url(*, bind_user_id: str | None = None, session_hash: str | None = None) -> str:
    """授权页地址（含新鲜的、**打了 github 标**的 `state`）。

    **不含 client secret**，只有 client_id —— 后者本来就是公开的。
    没有 `code_challenge`：GitHub 的 OAuth App 流程不支持 PKCE，
    发一个它不看的参数只会让人以为这条流程有 PKCE 保护。
    """
    state, _ = oauth.new_state(
        PROVIDER, pkce=False, bind_user_id=bind_user_id, session_hash=session_hash
    )
    params = {
        "client_id": client_id(),
        "redirect_uri": redirect_uri(),
        "scope": SCOPE,
        "state": state,
        # 未注册 GitHub 的访客点进来时，授权页仍给他一条注册入口。
        "allow_signup": "true",
    }
    return f"{AUTH_ENDPOINT}?{urlencode(params)}"


def take_state(state: str | None) -> bool:
    """校验并**立刻作废**这个 state。True = 这次回调可以往下走。

    转成布尔是因为这条流程没有 PKCE verifier 可返回；判空一律交给
    `app/oauth.py:take_state()` 的 `is None`，**这里不许写 `if not verifier`**
    ——那条流程返回的成功值正是空字符串 `oauth.NO_PKCE`。
    """
    return oauth.take_state(state, PROVIDER) is not None


# ---------------------------------------------------------------------------
# 和 GitHub 的三次网络往返（测试一律 monkeypatch 这三个函数）
# ---------------------------------------------------------------------------


def _get_json(url: str, access_token: str) -> Any:
    req = Request(url, headers={**API_HEADERS,
                                "Authorization": f"Bearer {access_token}"})
    with urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_token(code: str) -> dict[str, Any]:
    """拿授权码换 token。**client secret 只在这里出现，只进 POST 的表单体。**

    ⚠️ `Accept: application/json` 不是可选的：不给它，GitHub 这个端点返回的是
    `application/x-www-form-urlencoded`（`access_token=...&scope=...`），
    下面那句 `json.loads` 会当场炸，用户拿到的是一个莫名其妙的 500。
    """
    body = urlencode({
        "code": code,
        "client_id": client_id(),
        "client_secret": _client_secret(),
        "redirect_uri": redirect_uri(),
    }).encode("ascii")
    req = Request(
        TOKEN_ENDPOINT, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json",   # ⚠️ 见上
                 "User-Agent": "ForgeBoard/1.0"},
    )
    with urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_user(access_token: str) -> dict[str, Any]:
    """`GET /user`。**这里拿的是 `id` 和 `name`/`login`，绝不是 `email`。**

    那个 `email` 字段没有验证状态，用它认亲就是账号接管，见模块 docstring ①。
    """
    return _get_json(USER_ENDPOINT, access_token)


def fetch_emails(access_token: str) -> Any:
    """`GET /user/emails`（需要 `user:email` 范围）。带验证状态的邮箱只在这里。"""
    return _get_json(EMAILS_ENDPOINT, access_token)


# ---------------------------------------------------------------------------
# 三次往返 → 身份
# ---------------------------------------------------------------------------


def pick_verified_email(emails: Any) -> str | None:
    """从 `/user/emails` 的返回里挑一个**已验证**的邮箱。挑不到就 None。

    * `verified is True` 才算数（`is True`，不是真值判断：`bool("false")` 是
      `True`，而放行一个未验证邮箱正是这一期唯一要防的事）；
    * 已验证的里面 `primary is True` 优先；
    * 一个已验证的都没有 → None，调用方据此当作「这个人没有邮箱」。

    **这个函数是这条登录路径上唯一的邮箱来源。** 它返回 None 的时候，
    `identity_from_token()` 就不许从别处（尤其是 `/user` 的 `email`）补一个。
    """
    if not isinstance(emails, list):
        return None

    verified: list[dict[str, Any]] = []
    for item in emails:
        if not isinstance(item, dict):
            continue
        if item.get("verified") is not True:
            continue                       # ⚠️ 这一行是本模块的心脏
        address = item.get("email")
        if isinstance(address, str) and address.strip():
            verified.append(item)

    for item in verified:
        if item.get("primary") is True:
            return item["email"]
    return verified[0]["email"] if verified else None


def _stable_id(user: dict[str, Any]) -> str:
    """`/user` 的数字 `id` → 字符串。**不是 `login`**，见模块 docstring ②。

    要求全是数字：`login` 或者别的什么东西混进来时当场炸，而不是安静地存进
    `identities.provider_user_id`——那一列一旦存错，用户改个用户名就丢账号。
    """
    raw = user.get("id") if isinstance(user, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise OAuthError("GitHub 没有返回账号标识")
    sub = str(raw).strip()
    if not sub.isdigit():
        raise OAuthError("GitHub 返回的账号标识不是数字 id")
    return sub


def identity_from_token(token: dict[str, Any]) -> dict[str, Any]:
    """token 响应 → `{sub, email, email_verified, name}`。

    三次往返里的后两次在这里发生：`/user` 取数字 id 和显示名，
    `/user/emails` 取**唯一**允许用来认亲的那个邮箱。

    返回值有一条不变量：**`email` 有值 ⇒ `email_verified` 是 True**。
    这条流程里根本不存在「有邮箱但没验证」的状态——`/user/emails` 里挑不到
    已验证的，我们就当他没有邮箱，`email` 和 `email_verified` 一起是空/假。
    """
    if not isinstance(token, dict):
        raise OAuthError("GitHub 没有返回可用的令牌")
    access_token = token.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        # 文案里**不带**任何 GitHub 返回的原文：那可能包含 token 片段。
        raise OAuthError("GitHub 没有换出可用的令牌，请重试")

    user = fetch_user(access_token)
    if not isinstance(user, dict):
        raise OAuthError("GitHub 没有返回账号信息")
    sub = _stable_id(user)

    # ⚠️ 邮箱**只**来自这一句。`user.get("email")` 在本模块里一次都没有出现，
    #    也不许出现——它没有验证状态。见模块 docstring ①。
    email = pick_verified_email(fetch_emails(access_token))

    name = user.get("name") or user.get("login")
    return {
        "sub": sub,
        "email": db.normalize_email(email),
        "email_verified": email is not None,
        "name": name if isinstance(name, str) and name.strip() else None,
    }
