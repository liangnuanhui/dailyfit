"""OAuth 登录的**公共内核 + Google 这一个 provider**（P3-B 建，P3-C 扩）。

口令登录（`FORGEBOARD_PASSWORD`）**原样保留**：这里是**新增**登录路径，
不是替换。所有路径共用 `app/auth.py` 的同一套会话。

===========================================================================
# P3-C：这个模块里哪些东西是 provider 无关的

GitHub 在 `app/oauth_github.py`，它**复用**下面这四样，不另起一套：

* `OAuthError` —— 已注册的 400 处理器认的就是它；
* `_STATES` / `new_state()` / `take_state()` —— 唯一的一次性 `state` 表，
  **按 provider 打标**（见下面「`state` 按 provider 隔离」一节）；
* `resolve_identity()` —— 「只认已验证邮箱」的认亲规则，本来就带 `provider` 参数；
* `enabled_providers()` —— 下发给前端的登录方式清单，是**两个 provider 的并集**。

**没有搬走的东西是故意的**：授权 URL 的参数、换 token 的请求体、
「token 响应 → 身份」这三段，两个 provider 长得根本不一样（Google 是 OIDC
`id_token` + PKCE，GitHub 是两次 REST + 没有 PKCE）。硬抽成一个带
`if provider == ...` 的通用函数，只会把两条流程的差异藏进分支里——只有两个
provider 的时候，重复比那种抽象便宜得多。

Google 的代码留在这个文件里（而不是对称地搬进 `app/oauth_google.py`）也是故意的：
`tests/test_google_oauth.py` 用 `patched(oauth, "fetch_token", ...)` 这种
**模块属性替换**打桩，名字一搬，那些补丁会**静默失效**——测试照样绿，但打桩
没生效，真去联网。为了对称去动一千行已经在生产验证过的测试，风险远大于收益。

===========================================================================
# ⚠️ 本模块最重要的一条规则：只认**已验证**邮箱

`resolve_identity()` 里那个 `if not email_verified` 是这一期最关键的判断。

Google 返回的 `email_verified` 为假时，这个邮箱**没有被任何人证明属于登录者**。
拿它去 `users.email` 认亲就等于把账号送人：攻击者在某个 provider 注册一个号、
邮箱那栏填受害者的地址，然后来本站登录，直接落进受害者的账号，拿到全部训练记录。

**这是 OAuth 最经典的账号接管路径，而且它看起来完全像正常功能**——不报错、
不异常、日志里没有痕迹，只有受害者某天发现自己的日历被人改了。

规则因此有**两半**，少一半都不算数：

1. 未验证 → **不按邮箱认亲**，当作全新账号；
2. 未验证 → **也不把这个邮箱写进 `users.email`**。
   只做第一半的话，攻击者拿到的是一个新账号，但那个新账号顶着受害者的邮箱；
   等真正的邮箱主人用**已验证**身份第一次登录，就会认到攻击者那一行——
   接管只是晚了一步发生。

`tests/test_google_oauth.py` 有两条测试分别钉住这两半。

===========================================================================
# 认亲顺序：先 sub，后邮箱

同一个 `(provider, provider_user_id)` 再次登录 → 直接用 `identities` 里的
`user_id`，**不重新按邮箱认一次**。邮箱是会变的（用户在 Google 那边改掉），
provider 的 `sub` 不变；反过来做会在他改邮箱的那天把他变成陌生人。

===========================================================================
# `state`：不是可选项

`state` 少了就是 CSRF：攻击者把**自己的**授权码塞进受害者的浏览器，受害者的会话
被登成攻击者的账号，之后受害者记的每一条训练都写进攻击者的库里。

这里的 `state` 是**服务端存、一次性、验完即弃**的：
`new_state()` 生成并存进 `_STATES`，`take_state()` 用 `dict.pop` 取——
取到就没了，第二次拿同一个 `state` 回来必然是 `None`（重放当场失败）。

存在**进程内**而不是库里，是故意的：`state` 只活 10 分钟，而且
`app/__main__.py` 把 uvicorn 的 `workers` 写死成 1（有测试钉住），进程内就是全局。
代价只有一个——正好在授权页上停留时赶上一次部署，回来会被要求重登一次。
换成落库则要在一条**未登录**的 GET 路由上写库，那是白送的写放大。
`_MAX_STATES` 是同一个理由：不封顶的话，反复打开授权入口就能把内存撑爆。

## `state` 按 provider 隔离（P3-C 加的）

表里存的是 `state -> (provider, verifier, 过期时间)`，`take_state()` **必须**
带上自己是哪个 provider，对不上就当没这个 state。

两个 provider 共用一张表却不打标的话，`/api/auth/callback/github` 会接受一个
从 Google 入口发出去的 `state`——攻击者只要能让受害者打开我们的 Google 入口
（一个 `<img src>` 就够），就能拿到一个对 GitHub 回调有效的 `state`，
`state` 这道 CSRF 防护当场作废。**GitHub 不支持 PKCE，`state` 是它唯一的一道**，
所以这条隔离在 GitHub 这边不是纵深，是地基。

===========================================================================
# 密钥

`GOOGLE_OAUTH_CLIENT_SECRET` **只在服务端出现**：只出现在 `fetch_token()` 那次
POST 的表单体里，绝不进 HTML、JS、日志或任何重定向 URL。
`redirect_uri` 是**整条写死的环境变量**，不拼接任何用户可控的部分（尤其不读
`Host` 头）——它必须和 Google 控制台里登记的那条逐字符相同。

===========================================================================
# `GOOGLE_OAUTH_REDIRECT_URI` 没有缺省值，这是故意的

这里曾经有一个 `DEFAULT_REDIRECT_URI = "http://localhost:8765/..."`。
**它对本地正确，对生产静默错误**，而后者不会以任何方式报出来：

线上 `.env` 里忘了写这个变量 → 缺省值生效 → 我们把
`redirect_uri=http://localhost:8765/...` 发给 Google。用户在控制台里**两条 URI
都登记过**（本地一条、线上一条），所以 Google **照单全收**，然后把用户的浏览器
重定向到 `localhost:8765`——手机上打不开，电脑上撞进本地开发服。

**没有 4xx、没有异常、日志干净**，只有用户说「点了登录没反应」。这正是这个项目
一路在防的那类 bug：一个对某个环境正确的默认值，在另一个环境静默错误。

所以规则是：**配了 Google（`google_configured()`）就必须显式给出这个变量。**
拦截点有两个，缺一不可：

1. `app/boot.py:guard_oauth_config()` —— **启动时**就 `exit 1`，配置错误应该在
   部署那一刻暴露，而不是等某个用户点了登录按钮才暴露；
2. `redirect_uri()` 本身缺了就抛 `OAuthError` —— 兜底给绕过 `python3 -m app`
   直接起 uvicorn 的情况（那条路径本来就不许走，见 `app/__main__.py`），
   此时是一个说人话的 400，而不是一次静默错误的跳转。

**没配 Google 的实例完全不受影响**：不检查、不报错，本地开发照常。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import time
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import db

PROVIDER = "google"

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"

SCOPE = "openid email profile"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")

CLIENT_ID_ENV = "GOOGLE_OAUTH_CLIENT_ID"
CLIENT_SECRET_ENV = "GOOGLE_OAUTH_CLIENT_SECRET"
REDIRECT_URI_ENV = "GOOGLE_OAUTH_REDIRECT_URI"

# ⚠️ 这里**没有** DEFAULT_REDIRECT_URI，而且不许再加回来。理由见模块 docstring
# 「`GOOGLE_OAUTH_REDIRECT_URI` 没有缺省值，这是故意的」那一节。

STATE_TTL_SEC = 600          # 10 分钟：够走完授权页，短到重放窗口没有意义
_MAX_STATES = 512

HTTP_TIMEOUT = 15


class OAuthError(ValueError):
    """OAuth 流程里可以直接给用户看的错误。

    是 `ValueError` 的子类，所以 `app/asgi.py` 已经注册的那个处理器会把它变成
    **400 `{"error": ...}`**，不需要新的处理器。文案一律**不带**任何 provider
    返回的原始内容——那可能包含 token 片段。
    """


class RegistrationClosedError(OAuthError):
    """注册开关处于 closed 状态时拒绝新建账号。"""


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
    """这个变量给了没有。**只回答给没给，不判断值对不对**——值对不对只有 Google
    知道（它和控制台里登记的那条必须逐字符相同），我们能守住的是「不许缺省」。
    """
    return bool(_env(REDIRECT_URI_ENV))


def redirect_uri() -> str:
    """回调地址。**没有缺省值**，缺了就当场抛。

    正常情况下这句永远不会抛：`app/boot.py:guard_oauth_config()` 在启动时就把
    这种配置拦下来了。它是给「绕过 `python3 -m app` 直接起 uvicorn」那条不许走
    的路径兜底的——宁可给一个说人话的 400，也不要把一条 localhost 发给 Google
    然后静默把用户的浏览器扔到别处去。
    """
    value = _env(REDIRECT_URI_ENV)
    if not value:
        raise OAuthError(
            f"本站的 Google 登录没配好：缺少 {REDIRECT_URI_ENV}。请联系管理员。")
    return value


def google_configured() -> bool:
    """两个变量都配了才算配了。

    和 `YOUTUBE_API_KEY` 决定走 Data API 还是 yt-dlp 是同一个套路：**没有单独的
    功能开关**，配了就有，没配就当这条路径不存在——登录页不显示按钮，两条路由
    一律 404。半配（只给了 client_id）当作没配：那种状态下走进流程只会在
    token 端点上拿到一个看不懂的报错。

    ⚠️ `GOOGLE_OAUTH_REDIRECT_URI` **故意不算在这里面**。把它并进来的话，线上漏配
    这一个变量就变成「登录按钮安静地消失」——又一个不报错的现象，和缺省值那个坑
    是同一类。它的地位是**配了 Google 就必须给**，缺了要**响亮地拦住启动**
    （`app/boot.py:guard_oauth_config()`），不是悄悄把功能关掉。
    """
    return bool(client_id() and _client_secret())


GOOGLE_ENTRY = {
    "id": PROVIDER,
    "label": "使用 Google 登录",
    "href": "/api/auth/oauth/google",
}


# ---------------------------------------------------------------------------
# provider 名册（P3-C）：**唯一**一处知道「本站一共有哪几种第三方登录」的地方
# ---------------------------------------------------------------------------
#
# `from app import oauth_github` 一律写在**函数体里**，不写在文件顶上：
# `app/oauth_github.py` 顶上 `from app import oauth`（它要用这里的 state 表和
# `resolve_identity`），写成模块级 import 就是一个循环。放在调用时才 import，
# 两个方向都只会拿到一个已经装完的模块。`app/boot.py` 和 `app/auth.py` 里
# 那几处局部 import 是同一个套路。


def enabled_providers() -> list[dict[str, str]]:
    """下发给前端的跳转式 OAuth 登录方式清单，按固定顺序聚合全部已配置 provider。"""
    from app import oauth_github, oauth_wechat

    entries: list[dict[str, str]] = []
    if google_configured():
        entries.append(dict(GOOGLE_ENTRY))
    entries.extend(oauth_github.enabled_providers())
    entries.extend(oauth_wechat.enabled_providers())
    return entries


def any_provider_configured() -> bool:
    """有没有**任何**一种外部登录方式（OAuth 或短信）被配上了。"""
    from app import oauth_github, oauth_wechat, oauth_xiaohongshu, sms_auth

    return (
        google_configured()
        or oauth_github.github_configured()
        or oauth_wechat.wechat_configured()
        or oauth_xiaohongshu.xhs_configured()
        or sms_auth.sms_configured()
    )


# ---------------------------------------------------------------------------
# state + PKCE（**provider 无关**：GitHub 用的就是这一张表）
# ---------------------------------------------------------------------------

# state -> (provider, code_verifier, 过期时间)
#
# ⚠️ `provider` 这一格不是记账，是隔离：`take_state()` 会拿它跟调用方自报的
# provider 比对，对不上就当没这个 state。理由见模块 docstring
# 「`state` 按 provider 隔离」——GitHub 没有 PKCE，`state` 是它唯一的 CSRF 防护。
# state -> (provider, code_verifier, expires_at, bind_user_id, session_hash)
_STATES: dict[str, tuple[str, str, float, str | None, str | None]] = {}

NO_PKCE = ""


def _purge_states(now: float | None = None) -> None:
    now = time.time() if now is None else now
    for key in [k for k, entry in _STATES.items() if entry[2] < now]:
        _STATES.pop(key, None)


def new_state(
    provider: str,
    *,
    pkce: bool = True,
    bind_user_id: str | None = None,
    session_hash: str | None = None,
) -> tuple[str, str]:
    """(state, code_verifier)。一次性随机数；可选携带已登录用户的绑定意图。"""
    _purge_states()
    while len(_STATES) >= _MAX_STATES:
        oldest = min(_STATES, key=lambda k: _STATES[k][2])
        _STATES.pop(oldest, None)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64) if pkce else NO_PKCE
    _STATES[state] = (
        provider, verifier, time.time() + STATE_TTL_SEC, bind_user_id, session_hash,
    )
    return state, verifier


def take_state_detail(
    state: str | None, provider: str = PROVIDER,
) -> tuple[str, str | None, str | None] | None:
    """校验并一次性作废 state，返回 ``(verifier, bind_user_id, session_hash)``。"""
    if not state or not isinstance(state, str):
        return None
    entry = _STATES.pop(state, None)
    if entry is None:
        return None
    owner, verifier, exp, bind_user_id, session_hash = entry
    if owner != provider or time.time() > exp:
        return None
    return verifier, bind_user_id, session_hash


def take_state(state: str | None, provider: str = PROVIDER) -> str | None:
    """校验并立刻作废 state，仅返回 `code_verifier`（兼容既有调用）。"""
    detail = take_state_detail(state, provider=provider)
    return None if detail is None else detail[0]


def _challenge(verifier: str) -> str:
    """PKCE S256：`base64url(sha256(verifier))`，不带 `=` 填充。"""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def authorize_url(*, bind_user_id: str | None = None, session_hash: str | None = None) -> str:
    """授权页地址（含新鲜的 `state` 与 PKCE challenge）。

    **不含 client secret**，只有 client_id —— 后者本来就是公开的。
    """
    state, verifier = new_state(PROVIDER, bind_user_id=bind_user_id, session_hash=session_hash)
    params = {
        "client_id": client_id(),
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"{AUTH_ENDPOINT}?{urlencode(params)}"


# ---------------------------------------------------------------------------
# 和 Google 的两次网络往返（测试一律 monkeypatch 这两个函数）
# ---------------------------------------------------------------------------


def fetch_token(code: str, verifier: str) -> dict[str, Any]:
    """拿授权码换 token。**client secret 只在这里出现，只进 POST 的表单体。**"""
    body = urlencode({
        "code": code,
        "client_id": client_id(),
        "client_secret": _client_secret(),
        "redirect_uri": redirect_uri(),
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }).encode("ascii")
    req = Request(
        TOKEN_ENDPOINT, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json",
                 "User-Agent": "ForgeBoard/1.0"},
    )
    with urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_userinfo(access_token: str) -> dict[str, Any]:
    """OIDC userinfo。只在 `id_token` 里没有邮箱时才会被用到。"""
    req = Request(
        USERINFO_ENDPOINT,
        headers={"Authorization": f"Bearer {access_token}",
                 "Accept": "application/json",
                 "User-Agent": "ForgeBoard/1.0"},
    )
    with urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# id_token → 身份
# ---------------------------------------------------------------------------


def _b64url_json(segment: str) -> dict[str, Any]:
    pad = "=" * (-len(segment) % 4)
    return json.loads(base64.urlsafe_b64decode(segment + pad).decode("utf-8"))


def decode_id_token(id_token: str) -> dict[str, Any]:
    """读 `id_token` 的 claims，并检查 `iss` / `aud` / `exp`。

    **这里不验签名，是有意的，也是够的**：这个 JWT 不是从浏览器捡来的，是我们
    自己刚刚**直连 Google 的 token 端点、经 TLS** 换回来的（授权码流程）。
    OIDC Core §3.1.3.7 明确说这种情况下可以不验签名。要验 RS256 得引入 JWT 库
    并缓存 Google 的公钥集——多一个依赖、多一条会过期的缓存，换不到额外的安全。

    `iss`/`aud`/`exp` 仍然逐条检查：纵深防御，而且这三项检查是纯本地的、零成本。
    """
    parts = id_token.split(".")
    if len(parts) != 3:
        raise OAuthError("Google 返回的身份令牌格式不对")
    try:
        claims = _b64url_json(parts[1])
    except Exception:  # noqa: BLE001 - 任何解码失败都只有一个结论
        raise OAuthError("Google 返回的身份令牌读不出来") from None
    if claims.get("iss") not in ISSUERS:
        raise OAuthError("身份令牌的签发方不对")
    aud = claims.get("aud")
    if aud != client_id():
        raise OAuthError("身份令牌不是发给本站的")
    exp = claims.get("exp")
    if isinstance(exp, (int, float)) and time.time() > float(exp) + 60:
        raise OAuthError("身份令牌已过期，请重新登录")
    return claims


def identity_from_token(token: dict[str, Any]) -> dict[str, Any]:
    """token 响应 → `{sub, email, email_verified, name}`。

    `email_verified` 一律用 `is True` 收窄：Google 在 userinfo 里给的是 JSON
    布尔，但**别的来源可能给字符串 `"false"`**，而 `bool("false")` 是 `True`。
    这种「真值化」正好会把这一期唯一要防的那件事悄悄放行，所以只认真正的 `True`
    （字符串 `"true"` 单独列出来收）。
    """
    if not isinstance(token, dict):
        raise OAuthError("Google 没有返回可用的令牌")

    claims: dict[str, Any] = {}
    id_token = token.get("id_token")
    if isinstance(id_token, str) and id_token:
        claims = decode_id_token(id_token)

    if not claims.get("email"):
        access_token = token.get("access_token")
        if isinstance(access_token, str) and access_token:
            info = fetch_userinfo(access_token)
            if isinstance(info, dict):
                # ⚠️ 邮箱和它的验证位**必须成对取自同一个来源**。从 A 拿邮箱、
                # 从 B 拿验证位，等于自己造出一个「已验证的、别人的邮箱」——
                # 那正是本模块要防的那件事，只不过是自己动手做的。
                claims = {
                    **claims,
                    "email": info.get("email"),
                    "email_verified": info.get("email_verified"),
                    "sub": claims.get("sub") or info.get("sub"),
                    "name": claims.get("name") or info.get("name"),
                }

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise OAuthError("Google 没有返回账号标识")

    raw_verified = claims.get("email_verified")
    verified = raw_verified is True or raw_verified == "true"

    return {
        "sub": sub.strip(),
        "email": db.normalize_email(claims.get("email")),
        "email_verified": verified,
        "name": claims.get("name") or claims.get("given_name"),
    }


# ---------------------------------------------------------------------------
# 认亲：本模块的心脏
# ---------------------------------------------------------------------------


def match_email(conn, email, verified):
    uid = db.user_by_email(conn, email) if verified else None
    if not uid:
        return None
    blocked = conn.execute("SELECT provider FROM unlinked_providers WHERE user_id=?", (uid,)).fetchall()
    # 主动解绑后只接受明确绑定，不再按旧邮箱自动增加入口。
    return None if blocked else uid


def resolve_identity(conn: sqlite3.Connection, sub: str, email: str | None,
                     email_verified: bool, name: str | None = None,
                     provider: str = PROVIDER,
                     allow_create: bool | None = None,
                     utm_source: str | None = None) -> str:
    """把一个 provider 身份落到本站的某个 `user_id` 上。返回那个 id。

    三步，顺序不能换：

    1. **`(provider, sub)` 绑过了** → 就是那个人。邮箱变没变都不重新认亲。
    2. **没绑过、且邮箱已验证** → 按 `users.email` 找现有账号；找到就绑上去。
    3. 其余情况（找不到，**或者邮箱没验证**）→ 仅在注册开放时建一个**全新的**账号，
       `closed` 模式下抛 `RegistrationClosedError`。

    调用方负责事务（`with conn:`）。
    """
    from app import auth

    key = db.normalize_email(email)

    existing = db.identity_user(conn, provider, sub)
    if existing is not None and db.user_exists(conn, existing):
        db.link_identity(conn, provider, sub, existing, key)
        return existing

    user_id = match_email(conn, key, email_verified)

    if user_id is None:
        can_create = (auth.registration_mode() == "open") if allow_create is None else allow_create
        if not can_create:
            raise RegistrationClosedError("当前暂未开放新用户注册")
        user_id = db.new_user_id()
        db.create_user(conn, user_id, name or key or provider, signup_method=provider, utm_source=utm_source)
        if email_verified and key is not None and db.user_by_email(conn, key) is None:
            db.set_user_email(conn, user_id, key)

    db.link_identity(conn, provider, sub, user_id, key)
    return user_id
