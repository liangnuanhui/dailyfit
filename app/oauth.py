"""Google OAuth 登录（P3-B）。**这一期只做 Google**，GitHub 留给下一期。

口令登录（`FORGEBOARD_PASSWORD`）**原样保留**：这里是**新增**一条登录路径，
不是替换。两条路径共用 `app/auth.py` 的同一套会话。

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
`_new_state()` 生成并存进 `_STATES`，`take_state()` 用 `dict.pop` 取——
取到就没了，第二次拿同一个 `state` 回来必然是 `None`（重放当场失败）。

存在**进程内**而不是库里，是故意的：`state` 只活 10 分钟，而且
`app/__main__.py` 把 uvicorn 的 `workers` 写死成 1（有测试钉住），进程内就是全局。
代价只有一个——正好在授权页上停留时赶上一次部署，回来会被要求重登一次。
换成落库则要在一条**未登录**的 GET 路由上写库，那是白送的写放大。
`_MAX_STATES` 是同一个理由：不封顶的话，反复打开授权入口就能把内存撑爆。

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


def enabled_providers() -> list[dict[str, str]]:
    """下发给前端的登录方式清单。没配就是空列表——**前端照着渲染，不许写死**。"""
    if not google_configured():
        return []
    return [{
        "id": PROVIDER,
        "label": "使用 Google 登录",
        "href": "/api/auth/oauth/google",
    }]


# ---------------------------------------------------------------------------
# state + PKCE
# ---------------------------------------------------------------------------

# state -> (code_verifier, 过期时间)
_STATES: dict[str, tuple[str, float]] = {}


def _purge_states(now: float | None = None) -> None:
    now = time.time() if now is None else now
    for key in [k for k, (_v, exp) in _STATES.items() if exp < now]:
        _STATES.pop(key, None)


def _new_state() -> tuple[str, str]:
    """(state, code_verifier)。两个都是新鲜随机数，一次性。"""
    _purge_states()
    while len(_STATES) >= _MAX_STATES:
        # 满了就丢最老的那条：宁可让一次陈旧的登录重来，也不让内存无限涨。
        oldest = min(_STATES, key=lambda k: _STATES[k][1])
        _STATES.pop(oldest, None)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    _STATES[state] = (verifier, time.time() + STATE_TTL_SEC)
    return state, verifier


def take_state(state: str | None) -> str | None:
    """校验并**立刻作废**这个 state，返回它配的 `code_verifier`。

    缺失 / 不认识 / 过期 / 第二次拿同一个 → 一律 None。`pop` 是「一次性」这三个
    字的全部实现：取出来的同时它就从表里没了，重放拿到的只能是 None。
    """
    if not state or not isinstance(state, str):
        return None
    entry = _STATES.pop(state, None)
    if entry is None:
        return None
    verifier, exp = entry
    if time.time() > exp:
        return None
    return verifier


def _challenge(verifier: str) -> str:
    """PKCE S256：`base64url(sha256(verifier))`，不带 `=` 填充。"""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def authorize_url() -> str:
    """授权页地址（含新鲜的 `state` 与 PKCE challenge）。

    **不含 client secret**，只有 client_id —— 后者本来就是公开的。
    """
    state, verifier = _new_state()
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


def resolve_identity(conn: sqlite3.Connection, sub: str, email: str | None,
                     email_verified: bool, name: str | None = None,
                     provider: str = PROVIDER) -> str:
    """把一个 provider 身份落到本站的某个 `user_id` 上。返回那个 id。

    三步，顺序不能换：

    1. **`(provider, sub)` 绑过了** → 就是那个人。邮箱变没变都不重新认亲。
    2. **没绑过、且邮箱已验证** → 按 `users.email` 找现有账号；找到就绑上去。
    3. 其余情况（找不到，**或者邮箱没验证**）→ 建一个**全新的**账号。

    ⚠️ 第 2 步那个 `email_verified` 是这一期最关键的一行：去掉它，任何人只要在
    某个 provider 上把邮箱那栏填成受害者的地址，就能直接登进受害者的账号。
    见模块 docstring。

    ⚠️ 第 3 步里 `users.email` **只有已验证时才写**（`claim`）。未验证的邮箱只
    记进 `identities.email`（审计用），绝不进认亲键——否则接管只是晚一步发生。

    调用方负责事务（`with conn:`）。
    """
    key = db.normalize_email(email)

    existing = db.identity_user(conn, provider, sub)
    if existing is not None and db.user_exists(conn, existing):
        db.link_identity(conn, provider, sub, existing, key)
        return existing

    user_id: str | None = None
    if email_verified and key is not None:
        # ⬆⬆ `email_verified` 为假时**根本不查这一句**：查不到就不会误认，
        #    查到了才是灾难。条件写在这里，不写在下面的 if 里。
        user_id = db.user_by_email(conn, key)

    if user_id is None:
        user_id = db.new_user_id()
        db.create_user(conn, user_id, name or key or PROVIDER)
        if email_verified and key is not None and db.user_by_email(conn, key) is None:
            db.set_user_email(conn, user_id, key)

    db.link_identity(conn, provider, sub, user_id, key)
    return user_id
