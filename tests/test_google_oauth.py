"""P3-B：Google 登录。

**全部离线**——Google 的 token 端点和 userinfo 端点一律 monkeypatch，
一个真实网络请求都不发；`GOOGLE_OAUTH_*` 一律用假值，本机 `.env` 里的真凭据
既不读也不碰。

这套测试守四件事，按重要性排：

1. **未验证邮箱绝不合并**（`test_an_unverified_email_*` 两条）——本期唯一一个
   「看起来完全像正常功能」的漏洞，见 `app/oauth.py` 的模块 docstring；
2. **`state` 必须有、一次性、验完即弃**——少了就是 CSRF；
3. 会话落库、存哈希不存 token、口令登录照常可用且共用同一套会话；
4. 迁移幂等 / 整体回滚 / 现有数据一个字节不变，隔离没被破坏。
"""

from __future__ import annotations

import base64
import copy
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import auth, db, models, oauth
from tests.boot import Boot, patched, seed_two_videos

ROOT = Path(__file__).resolve().parent.parent

# 假凭据。**故意长得完全不像真的**：任何一次把它们打进日志或断言，都必须一眼
# 看出来这不是本机 `.env` 里那份。
FAKE_CLIENT_ID = "test-client-id.apps.googleusercontent.example"
FAKE_CLIENT_SECRET = "test-not-a-real-secret"
FAKE_REDIRECT = "http://localhost:8765/api/auth/callback/google"


# ---------------------------------------------------------------------------
# 脚手架
# ---------------------------------------------------------------------------


@contextmanager
def _env(**values: str | None):
    """临时改环境变量，退出时**逐个还原**（None = 删掉这个变量）。"""
    old = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _google_env(**extra: str | None):
    """只配 Google。**GitHub 那两个显式清空**（P3-C 起）：本文件里
    `providers` 那几条断言比的是**整张清单**，开发机上恰好 export 了
    `GITHUB_OAUTH_*` 的话，清单里就会多出一项，结论由跑测试的机器决定。"""
    return _env(
        GOOGLE_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
        GOOGLE_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
        GOOGLE_OAUTH_REDIRECT_URI=FAKE_REDIRECT,
        GITHUB_OAUTH_CLIENT_ID=None,
        GITHUB_OAUTH_CLIENT_SECRET=None,
        **extra,
    )


@contextmanager
def _sandbox():
    """tempdir + monkeypatch 两个路径全局。**绝不碰真实的 data/**。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        old_db, old_store = models.DB_PATH, models.STORE_PATH
        models.DB_PATH = tmpdir / "forgeboard.db"
        models.STORE_PATH = tmpdir / "store.json"
        oauth._STATES.clear()
        try:
            yield tmpdir
        finally:
            models.DB_PATH, models.STORE_PATH = old_db, old_store
            oauth._STATES.clear()


def _conn():
    return db.connect(models.DB_PATH)


def _b64(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _id_token(sub: str, email: str | None, verified: bool,
              name: str | None = None, aud: str = FAKE_CLIENT_ID,
              iss: str = "https://accounts.google.com",
              exp: float | None = None) -> str:
    """造一个形状正确的 id_token。

    签名段是垃圾字符串——`app/oauth.py:decode_id_token` 有意不验签名（授权码流程
    下这个 JWT 是我们自己直连 Google 的 token 端点用 TLS 换回来的，OIDC Core
    §3.1.3.7 允许），它验的是 `iss` / `aud` / `exp`，这里三样都给全。
    """
    claims: dict = {
        "iss": iss,
        "aud": aud,
        "exp": exp if exp is not None else time.time() + 3600,
        "sub": sub,
        "email_verified": verified,
    }
    if email is not None:
        claims["email"] = email
    if name is not None:
        claims["name"] = name
    return f"{_b64({'alg': 'RS256'})}.{_b64(claims)}.not-a-real-signature"


def _fake_token(sub: str, email: str | None, verified: bool,
                name: str | None = None, **kw):
    """替掉 `oauth.fetch_token`。顺带钉住 PKCE：verifier 必须真的传下来了。"""

    def fetch_token(code: str, verifier: str) -> dict:
        assert code, "回调没把 code 传下来"
        assert verifier and len(verifier) >= 43, f"PKCE verifier 不对：{verifier!r}"
        return {"access_token": "fake-access-token",
                "id_token": _id_token(sub, email, verified, name, **kw)}

    return fetch_token


def _no_network(*_a, **_kw):
    raise AssertionError("测试里不许真的联网")


def _start(srv) -> str:
    """GET 授权入口，返回它发的那个 `state`。"""
    status, headers, _ = srv.raw("GET", "/api/auth/oauth/google")
    head = {k.lower(): v for k, v in headers.items()}
    assert status == 302, (status, head)
    query = parse_qs(urlparse(head["location"]).query)
    return query["state"][0]


def _callback(srv, state: str, sub: str, email: str | None, verified: bool,
              name: str | None = None, code: str = "fake-auth-code", **kw):
    """走一次回调，返回 (status, 小写头字典)。"""
    with patched(oauth, "fetch_token", _fake_token(sub, email, verified, name, **kw)), \
            patched(oauth, "fetch_userinfo", _no_network):
        status, headers, _ = srv.raw(
            "GET", f"/api/auth/callback/google?code={code}&state={state}")
    return status, {k.lower(): v for k, v in headers.items()}


def _login(srv, sub: str, email: str | None, verified: bool,
           name: str | None = None):
    """完整走一遍 Google 登录，返回 Cookie 头（登录失败就 AssertionError）。"""
    state = _start(srv)
    status, head = _callback(srv, state, sub, email, verified, name)
    assert status == 302, (status, head)
    cookie = head["set-cookie"].split(";")[0]
    assert cookie.startswith(auth.COOKIE_NAME + "="), cookie
    return {"Cookie": cookie}


def _owner_with(email: str | None):
    """给 owner 盖上邮箱（直接改库，绕开认领逻辑）。返回 owner_id。"""
    owner = models.owner_user_id()
    if email is not None:
        conn = _conn()
        try:
            with conn:
                db.set_user_email(conn, owner, email)
        finally:
            conn.close()
    return owner


# ===========================================================================
# 1. ⚠️ 只认已验证邮箱 —— 本期最重要的两条
# ===========================================================================


def test_an_unverified_email_never_merges_into_an_existing_account():
    """**本期最重要的一条。**

    攻击者在 Google（或以后任何 provider）那边把邮箱那栏填成受害者的地址，但那个
    邮箱**没有被验证过**。他来本站登录——

    * 必须落进一个**全新的空账号**，不是受害者的账号；
    * 受害者的 store 一个字节都不许变；
    * 他拿到的会话去 `GET /api/state`，看到的必须是空片库，**不是受害者的视频**。

    去掉 `app/oauth.py:resolve_identity` 里那个 `email_verified and` ——
    也就是把它写成「有邮箱就按邮箱认亲」——这条会立刻红：攻击者的 user_id 变成
    owner 的 id，`/api/state` 里会出现受害者的 `yt:a1`。**而且除了这条测试之外，
    整套 299 个用例一个都不会红**，页面也完全正常。这正是它必须存在的理由。
    """
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        victim = _owner_with("victim@example.com")
        before = copy.deepcopy(models.load_store(victim))
        assert before["library"]["videos"], "夹具没造出受害者的数据"

        head = _login(srv, sub="attacker-sub-1",
                      email="victim@example.com", verified=False)

        conn = _conn()
        try:
            attacker = db.identity_user(conn, "google", "attacker-sub-1")
        finally:
            conn.close()

        assert attacker is not None, "登录没建出任何账号"
        assert attacker != victim, "❌ 未验证的邮箱把攻击者合并进了受害者的账号"
        assert models.load_store(victim) == before, "受害者的 store 被动了"

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert body["store"]["library"]["videos"] == {}, \
            f"❌ 攻击者看见了受害者的片库：{sorted(body['store']['library']['videos'])}"
        assert body["store"]["days"] == {}, body["store"]["days"]


def test_an_unverified_email_is_never_written_to_the_identity_key():
    """规则的**另一半**：未验证的邮箱也不许落进 `users.email`。

    只做第一半的话，攻击者拿到的确实是个新账号——但那个新账号顶着受害者的邮箱。
    等真正的邮箱主人拿**已验证**的 Google 身份第一次登录，就会按邮箱认到**攻击者
    那一行**，把自己的训练记录一条条写进攻击者的账号里。接管只是晚一步发生。
    """
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        _login(srv, sub="attacker-sub-2", email="target@example.com", verified=False)

        conn = _conn()
        try:
            attacker = db.identity_user(conn, "google", "attacker-sub-2")
            assert db.user_email(conn, attacker) is None, \
                "❌ 未验证的邮箱被写进了认亲键 users.email"
            assert db.user_by_email(conn, "target@example.com") is None, \
                "❌ 未验证的邮箱已经可以被按邮箱认亲查到了"
        finally:
            conn.close()

        # 真正的邮箱主人带着**已验证**的身份来了：绝不能落进攻击者那一行。
        _login(srv, sub="real-owner-sub", email="target@example.com", verified=True)
        conn = _conn()
        try:
            real = db.identity_user(conn, "google", "real-owner-sub")
            assert real != attacker, "❌ 真正的邮箱主人被认进了攻击者的账号"
            assert db.user_email(conn, real) == "target@example.com"
        finally:
            conn.close()


def test_the_rule_holds_at_the_resolve_layer_too():
    """同一条规则在 `resolve_identity` 这一层单独钉一次。

    HTTP 那两条是端到端的；这条直接打在做决定的那个函数上，任何人把它挪进
    别的模块、或者顺手改成「有邮箱就认」，这里都会红。
    """
    with _sandbox(), _google_env():
        owner = _owner_with("someone@example.com")
        conn = _conn()
        try:
            with conn:
                unverified = oauth.resolve_identity(
                    conn, "sub-unverified", "someone@example.com", False)
            assert unverified != owner, "❌ 未验证邮箱在 resolve 层就合并了"

            with conn:
                verified = oauth.resolve_identity(
                    conn, "sub-verified", "someone@example.com", True)
            assert verified == owner, "已验证邮箱应当认到 owner 那一行"
        finally:
            conn.close()


def test_email_verified_as_a_string_is_not_truthy():
    """`"false"` 是个非空字符串，`bool("false")` 是 `True`。

    真值化恰好会把这一期唯一要防的那件事悄悄放行，所以 `identity_from_token`
    用的是 `is True`（外加显式收 `"true"`），不是 `if claims["email_verified"]`。
    """
    with _google_env():
        for raw, expected in ((False, False), ("false", False), ("", False),
                              (0, False), (None, False),
                              (True, True), ("true", True)):
            token = {"id_token": _id_token("s", "a@example.com", raw)}
            got = oauth.identity_from_token(token)["email_verified"]
            assert got is expected, (raw, got)


def test_the_userinfo_fallback_takes_the_email_and_its_verified_flag_together():
    """`id_token` 里没有邮箱时才去问 userinfo —— 而且**成对地**取。

    从 id_token 拿邮箱、从 userinfo 拿验证位（或者反过来）等于自己造出一个
    「已验证的、别人的邮箱」：本模块要防的那件事，自己动手做了一遍。
    """
    with _google_env():
        # id_token 没有 email → 落到 userinfo，验证位也必须跟着 userinfo 走
        token = {"id_token": _id_token("sub-x", None, True),
                 "access_token": "fake-access-token"}
        with patched(oauth, "fetch_userinfo",
                     lambda _t: {"sub": "sub-x", "email": "u@example.com",
                                 "email_verified": False}):
            ident = oauth.identity_from_token(token)
        assert ident == {"sub": "sub-x", "email": "u@example.com",
                         "email_verified": False, "name": None}, ident

        # id_token 里有邮箱 → 根本不去问 userinfo（少一次网络往返）
        token = {"id_token": _id_token("sub-y", "y@example.com", True),
                 "access_token": "fake-access-token"}
        with patched(oauth, "fetch_userinfo", _no_network):
            ident = oauth.identity_from_token(token)
        assert ident["email"] == "y@example.com" and ident["email_verified"] is True


def test_a_token_without_a_sub_is_refused():
    """没有 `sub` 就没有认亲键——不能拿邮箱凑合，那正好绕开 sub 优先那条规则。"""
    with _google_env():
        try:
            oauth.identity_from_token({"id_token": _id_token("", "a@example.com", True)})
        except oauth.OAuthError:
            pass
        else:
            raise AssertionError("没有 sub 的令牌不该被接受")


# ===========================================================================
# 2. 已验证邮箱：认亲 + 复用
# ===========================================================================


def test_a_verified_email_finds_the_existing_account_and_binds_the_identity():
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        owner = _owner_with("me@example.com")
        head = _login(srv, sub="google-sub-me", email="Me@Example.com",
                      verified=True, name="我")

        conn = _conn()
        try:
            assert db.identity_user(conn, "google", "google-sub-me") == owner
            row = conn.execute(
                "SELECT user_id, email FROM identities "
                "WHERE provider='google' AND provider_user_id='google-sub-me'"
            ).fetchone()
            assert row == (owner, "me@example.com"), row
            # 大小写规范化：认亲键必须还是原来那一个
            assert db.user_email(conn, owner) == "me@example.com"
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1, \
                "已验证邮箱应当认到现有账号，不该再建一个"
        finally:
            conn.close()

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert "yt:a1" in body["store"]["library"]["videos"], "认亲成功却看不到自己的数据"


def test_the_same_sub_reuses_the_account_even_after_the_email_changes():
    """第二次登录走的是 `(provider, sub)`，**不重新按邮箱认亲**。

    邮箱是会变的（用户在 Google 那边改掉），`sub` 不变。反过来做的话，他改邮箱
    的那天就会被当成陌生人，拿到一个空日历。
    """
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        _owner_with("first@example.com")
        _login(srv, sub="stable-sub", email="first@example.com", verified=True)
        conn = _conn()
        try:
            first = db.identity_user(conn, "google", "stable-sub")
            count = conn.execute("SELECT count(*) FROM users").fetchone()[0]
        finally:
            conn.close()

        # 同一个 sub、换了邮箱、甚至邮箱这次没验证：还是同一个人
        _login(srv, sub="stable-sub", email="renamed@example.com", verified=False)
        conn = _conn()
        try:
            assert db.identity_user(conn, "google", "stable-sub") == first
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == count, \
                "同一个 sub 第二次登录又建了一个账号"
            # identities.email 跟着刷新（审计用），users.email 是认亲键，不许被
            # 一个未验证的邮箱改掉
            row = conn.execute(
                "SELECT email FROM identities WHERE provider_user_id='stable-sub'"
            ).fetchone()
            assert row[0] == "renamed@example.com", row
            assert db.user_email(conn, first) == "first@example.com", \
                "认亲键被一个未验证的邮箱改掉了"
        finally:
            conn.close()


def test_a_brand_new_google_user_gets_an_empty_store_of_their_own():
    """陌生人登录 → 新账号 + 空 store，**看不见 owner 的任何东西**（P3-A 的隔离）。"""
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        owner = _owner_with("owner@example.com")
        before = copy.deepcopy(models.load_store(owner))

        head = _login(srv, sub="stranger", email="stranger@example.com", verified=True)
        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert body["store"]["library"]["videos"] == {}
        assert body["store"]["days"] == {}
        assert models.load_store(owner) == before, "新用户的登录动了 owner 的 store"

        # 反过来也一样：owner 看不到新人的东西
        status, body = srv.request("PATCH", "/api/days/2026-09-02",
                                   {"note": "陌生人的记录"}, headers=head)
        assert status == 200, body
        assert models.load_store(owner) == before


# ===========================================================================
# 3. state：服务端存、一次性、验完即弃
# ===========================================================================


def test_a_missing_or_unknown_state_is_refused_and_creates_no_session():
    """缺 `state` / 伪造 `state` → 400，**不建会话、不发 cookie**。

    少了这一步就是 CSRF：攻击者把自己的授权码塞进受害者的浏览器，受害者的会话
    被登成攻击者的账号，之后他记的每一条训练都写进攻击者的库里。
    """
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        for path in ("/api/auth/callback/google?code=x",
                     "/api/auth/callback/google?code=x&state=",
                     "/api/auth/callback/google?code=x&state=forged-state",
                     "/api/auth/callback/google"):
            with patched(oauth, "fetch_token", _no_network), \
                    patched(oauth, "fetch_userinfo", _no_network):
                status, headers, payload = srv.raw("GET", path)
            head = {k.lower(): v for k, v in headers.items()}
            assert status == 400, (path, status, payload)
            assert "set-cookie" not in head, (path, head)

        conn = _conn()
        try:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM identities").fetchone()[0] == 0
        finally:
            conn.close()


def test_a_state_cannot_be_replayed():
    """一次性：同一个 `state` 第二次回来必须被拒。

    `take_state` 用的是 `dict.pop` —— 取出来的同时它就没了。改成 `dict.get`
    这条会红，而第一次登录仍然完全正常。
    """
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        state = _start(srv)
        status, head = _callback(srv, state, "sub-1", "a@example.com", True)
        assert status == 302, (status, head)

        status, head = _callback(srv, state, "sub-2", "b@example.com", True)
        assert status == 400, (status, head)
        assert "set-cookie" not in head, head

        conn = _conn()
        try:
            assert db.identity_user(conn, "google", "sub-2") is None, "重放建出了账号"
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        finally:
            conn.close()


def test_an_expired_state_is_refused():
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        with patched(oauth, "STATE_TTL_SEC", -1):
            state = _start(srv)
        status, head = _callback(srv, state, "sub-late", "late@example.com", True)
        assert status == 400, (status, head)
        assert "set-cookie" not in head, head


def test_the_authorize_url_carries_state_and_pkce_but_never_the_secret():
    """授权 URL 里必须有 `state` 和 S256 的 PKCE challenge，**绝不能有 secret**。"""
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        status, headers, _ = srv.raw("GET", "/api/auth/oauth/google")
        head = {k.lower(): v for k, v in headers.items()}
        assert status == 302, (status, head)
        location = head["location"]
        assert location.startswith(oauth.AUTH_ENDPOINT + "?"), location

        query = parse_qs(urlparse(location).query)
        assert query["client_id"] == [FAKE_CLIENT_ID]
        assert query["redirect_uri"] == [FAKE_REDIRECT], query["redirect_uri"]
        assert query["response_type"] == ["code"]
        assert set(query["scope"][0].split()) == {"openid", "email", "profile"}
        assert len(query["state"][0]) >= 32, query["state"]
        assert query["code_challenge_method"] == ["S256"]
        assert query["code_challenge"][0] and "=" not in query["code_challenge"][0]

        # client secret 绝不出现在任何下行内容里
        assert FAKE_CLIENT_SECRET not in location
        _, _, index = srv.raw("GET", "/")
        assert FAKE_CLIENT_SECRET.encode() not in index
        _, _, appjs = srv.raw("GET", "/static/app.js")
        assert FAKE_CLIENT_SECRET.encode() not in appjs
        _, body = srv.request("GET", "/api/auth/status")
        assert FAKE_CLIENT_SECRET not in json.dumps(body)


def test_the_challenge_really_is_sha256_of_the_verifier():
    """PKCE 不是摆设：challenge 必须真的是 verifier 的 S256。"""
    with _sandbox(), _google_env():
        url = oauth.authorize_url()
        state = parse_qs(urlparse(url).query)["state"][0]
        challenge = parse_qs(urlparse(url).query)["code_challenge"][0]
        verifier = oauth.take_state(state)
        assert verifier is not None
        assert oauth._challenge(verifier) == challenge


def test_a_forged_id_token_from_another_client_is_refused():
    """`aud` / `iss` / `exp` 逐条查。纵深防御，成本为零。"""
    with _google_env():
        for kw in ({"aud": "someone-elses-client-id"},
                   {"iss": "https://evil.example"},
                   {"exp": time.time() - 3600}):
            token = {"id_token": _id_token("s", "a@example.com", True, **kw)}
            try:
                oauth.identity_from_token(token)
            except oauth.OAuthError:
                pass
            else:
                raise AssertionError(f"这个 id_token 不该被接受：{kw}")


# ===========================================================================
# 4. 没配 Google 环境变量 = 这个功能不存在
# ===========================================================================


def test_without_the_google_env_vars_the_routes_are_404_and_no_provider_is_offered():
    """和 `YOUTUBE_API_KEY` 一个套路：没配就当没有，不是「配置错误」。"""
    with _sandbox(), _env(GOOGLE_OAUTH_CLIENT_ID=None, GOOGLE_OAUTH_CLIENT_SECRET=None,
                          GITHUB_OAUTH_CLIENT_ID=None,
                          GITHUB_OAUTH_CLIENT_SECRET=None), \
            Boot(password="hunter2", seed=seed_two_videos) as srv:
        for path in ("/api/auth/oauth/google", "/api/auth/callback/google?code=x&state=y"):
            status, body = srv.request("GET", path)
            assert status == 404, (path, status, body)
            assert body == {"error": "not found"}, (path, body)

        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200, body
        assert body["providers"] == [], body
        assert not any(p.get("id") == "google" for p in body["providers"])


def test_half_configured_counts_as_not_configured():
    """只给了 client_id 没给 secret：当作没配。

    半配状态下走进流程，只会在 token 端点上拿到一个用户看不懂的报错。
    """
    with _env(GOOGLE_OAUTH_CLIENT_ID=FAKE_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET=None):
        assert oauth.google_configured() is False
        assert oauth.enabled_providers() == []
    with _env(GOOGLE_OAUTH_CLIENT_ID=None, GOOGLE_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET):
        assert oauth.google_configured() is False


def test_the_provider_list_is_what_the_front_end_renders():
    """配了就出现在 `providers` 里，`href` 就是那条路由的**逐字符**路径。"""
    with _sandbox(), _google_env(), Boot(password=None, seed=seed_two_videos) as srv:
        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200, body
        assert body["providers"] == [{
            "id": "google",
            "label": "使用 Google 登录",
            "href": "/api/auth/oauth/google",
        }], body

        # 前端必须照这份清单渲染，不许把按钮写死在 HTML 里
        html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
        assert "/api/auth/oauth/google" not in html, \
            "登录按钮被写死在 HTML 里了：没配 Google 的实例会显示一个必然 404 的按钮"
        js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
        assert "renderLoginProviders" in js


def test_configuring_google_alone_still_puts_up_the_wall():
    """只配了 Google、没配口令 → **仍然要登录**。

    只看 `FORGEBOARD_PASSWORD` 的话会留下一个安静的洞：登录按钮照常显示、点了
    也能登，但**不登也照样进得去**，整个库对公网敞开，页面上看不出任何异常。
    """
    with _sandbox(), _env(FORGEBOARD_PASSWORD=None), _google_env():
        assert auth.auth_required() is True
        assert auth.session_user(None) is None
        assert auth.auth_status(None) == {"authRequired": True, "authenticated": False}
        # 口令登录在这种配置下不存在：不能发一个不落库的 token 骗前端
        assert auth.login("") is None
        assert auth.login("anything") is None

    with _sandbox(), _env(FORGEBOARD_PASSWORD=None, GOOGLE_OAUTH_CLIENT_ID=None,
                          GOOGLE_OAUTH_CLIENT_SECRET=None,
                          GITHUB_OAUTH_CLIENT_ID=None,
                          GITHUB_OAUTH_CLIENT_SECRET=None):
        # 口令和第三方登录都没配 = 开放模式，和今天逐字一致
        assert auth.auth_required() is False
        assert auth.session_user(None) == models.owner_user_id()


# ===========================================================================
# 5. owner 认领（一次性，三种情况）
# ===========================================================================


def test_owner_email_is_claimed_only_when_the_owner_has_none():
    """`FORGEBOARD_OWNER_EMAIL` 的三种情况。

    线上那个 owner 账号没有邮箱，却挂着用户全部 81 个视频 / 48 天记录。不认领的
    话他用 Google 登录会被当成陌生人、新建一个空账号，自己的数据反而看不见。
    """
    # ① 设了变量、owner 没有邮箱 → 盖上
    with _sandbox(), _env(FORGEBOARD_OWNER_EMAIL="Owner@Example.com"):
        owner = models.owner_user_id()
        conn = _conn()
        try:
            assert db.user_email(conn, owner) == "owner@example.com", "没盖上"
        finally:
            conn.close()

    # ② owner 已经有邮箱 → 绝不覆盖
    with _sandbox():
        owner = _owner_with("already@example.com")
        with _env(FORGEBOARD_OWNER_EMAIL="hijack@example.com"):
            conn = _conn()
            try:
                assert db.user_email(conn, owner) == "already@example.com", \
                    "已有邮箱被环境变量覆盖了——那等于把账号交给别人"
            finally:
                conn.close()

    # ③ 没设变量 → 什么都不做
    with _sandbox(), _env(FORGEBOARD_OWNER_EMAIL=None):
        owner = models.owner_user_id()
        conn = _conn()
        try:
            assert db.user_email(conn, owner) is None
        finally:
            conn.close()

    # ④ 空字符串也算没设
    with _sandbox(), _env(FORGEBOARD_OWNER_EMAIL="   "):
        owner = models.owner_user_id()
        conn = _conn()
        try:
            assert db.user_email(conn, owner) is None
        finally:
            conn.close()


def test_a_claimed_owner_is_found_by_the_ordinary_email_path():
    """认领之后，owner 走的是**普通的按已验证邮箱认亲**——登录代码里没有特例分支。"""
    with _sandbox(), _env(FORGEBOARD_OWNER_EMAIL="real@example.com"), _google_env(), \
            Boot(password=None, seed=seed_two_videos) as srv:
        owner = models.owner_user_id()
        head = _login(srv, sub="owner-google-sub", email="real@example.com",
                      verified=True)
        conn = _conn()
        try:
            assert db.identity_user(conn, "google", "owner-google-sub") == owner
        finally:
            conn.close()
        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert "yt:a1" in body["store"]["library"]["videos"], \
            "认领过的 owner 用 Google 登录却看不到自己的数据"


def test_the_claim_never_steals_an_email_that_belongs_to_someone_else():
    """那个邮箱已经是别人的认亲键 → 什么都不做（否则撞唯一索引 = 启动即崩）。"""
    with _sandbox():
        models.owner_user_id()
        other = models.create_user("second")
        conn = _conn()
        try:
            with conn:
                db.set_user_email(conn, other, "taken@example.com")
        finally:
            conn.close()

        with _env(FORGEBOARD_OWNER_EMAIL="taken@example.com"):
            conn = _conn()          # 不许抛
            try:
                assert db.user_email(conn, models.owner_user_id()) is None
                assert db.user_email(conn, other) == "taken@example.com"
            finally:
                conn.close()


def test_two_accounts_without_an_email_can_coexist():
    """唯一索引是**部分索引**（`WHERE email IS NOT NULL`）：没邮箱的账号可以有很多。

    少了那个 WHERE，第二个没有邮箱的用户会直接撞唯一约束建不出来。
    """
    with _sandbox():
        models.owner_user_id()
        a = models.create_user("a")
        b = models.create_user("b")
        conn = _conn()
        try:
            assert db.user_email(conn, a) is None and db.user_email(conn, b) is None
            with conn:
                db.set_user_email(conn, a, "x@example.com")
            try:
                with conn:
                    db.set_user_email(conn, b, "x@example.com")
            except sqlite3.IntegrityError:
                pass
            else:
                raise AssertionError("两个账号共用了同一个认亲键")
        finally:
            conn.close()


# ===========================================================================
# 6. 会话：落库、存哈希、跨重启、两条登录路径共用
# ===========================================================================


def test_the_session_table_stores_a_hash_not_the_token():
    """**库里绝不能有明文 token。**

    库泄露——一次备份、一次快照、一次 `.dump`——不该顺带等于所有人的会话被接管。
    """
    import hashlib

    with _sandbox(), _env(FORGEBOARD_PASSWORD="hunter2"):
        owner = models.owner_user_id()
        token = auth.create_session(owner)

        conn = sqlite3.connect(models.DB_PATH)     # 不经过 app/db.py，看原始行
        try:
            rows = list(conn.execute("SELECT * FROM sessions"))
        finally:
            conn.close()
        assert len(rows) == 1, rows
        blob = json.dumps(rows, default=str)
        assert token not in blob, "❌ 明文 token 落进库了"
        assert hashlib.sha256(token.encode()).hexdigest() in blob, \
            "存的既不是明文也不是 sha256，那校验时对得上吗？"

        assert auth.session_user(token) == owner
        assert auth.session_user(token + "x") is None


def test_a_session_survives_a_restart():
    """会话在**另一个进程**里仍然有效——这正是「每次部署把所有人登出」的解药。

    起一个真的子进程（全新的解释器、空的进程内状态），让它拿同一个 token 去问
    `session_user`。进程内 dict 时代这一条必然返回 None。
    """
    with _sandbox() as tmpdir, _env(FORGEBOARD_PASSWORD="hunter2"):
        owner = models.owner_user_id()
        token = auth.create_session(owner)

        env = dict(os.environ)
        env["FORGEBOARD_DATA_DIR"] = str(tmpdir)
        env["FORGEBOARD_PASSWORD"] = "hunter2"
        env.pop("GOOGLE_OAUTH_CLIENT_ID", None)
        env.pop("GOOGLE_OAUTH_CLIENT_SECRET", None)
        probe = ("from app import auth\n"
                 f"print(auth.session_user({token!r}) or '')\n")
        out = subprocess.run([sys.executable, "-c", probe], cwd=str(ROOT), env=env,
                             capture_output=True, text=True, check=True).stdout.strip()
        assert out == owner, f"新进程里会话没了：{out!r}"


def test_an_expired_session_is_rejected_and_swept():
    with _sandbox(), _env(FORGEBOARD_PASSWORD="hunter2"):
        owner = models.owner_user_id()
        token = auth.create_session(owner)
        conn = _conn()
        try:
            with conn:
                db.touch_session(conn, auth._token_hash(token), time.time() - 1)
        finally:
            conn.close()

        assert auth.session_user(token) is None
        conn = _conn()
        try:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        finally:
            conn.close()


def test_password_login_still_works_and_shares_the_session_table():
    """**口令登录必须原样保留**，而且和 Google 用的是同一套会话。"""
    with _sandbox(), _google_env(), Boot(password="hunter2", seed=seed_two_videos) as srv:
        status, body = srv.request("POST", "/api/auth/login", {"password": "nope"})
        assert status == 401 and body == {"error": "密码错误"}, (status, body)

        status, headers, raw = srv.raw("POST", "/api/auth/login", {"password": "hunter2"})
        assert status == 200, raw
        head = {k.lower(): v for k, v in headers.items()}
        pw_cookie = head["set-cookie"].split(";")[0]
        pw_head = {"Cookie": pw_cookie}

        status, body = srv.request("GET", "/api/state", headers=pw_head)
        assert status == 200, body
        assert "yt:a1" in body["store"]["library"]["videos"]

        # Google 也登一个，两条路径的会话在同一张表里，互不干扰
        g_head = _login(srv, sub="also-google", email="g@example.com", verified=True)
        conn = _conn()
        try:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 2
        finally:
            conn.close()

        status, body = srv.request("GET", "/api/state", headers=pw_head)
        assert status == 200 and "yt:a1" in body["store"]["library"]["videos"], body

        # 退出只退自己那一个
        srv.request("POST", "/api/auth/logout", {}, headers=pw_head)
        status, _ = srv.request("GET", "/api/state", headers=pw_head)
        assert status == 401
        status, _ = srv.request("GET", "/api/state", headers=g_head)
        assert status == 200, "退掉口令会话把 Google 会话也带走了"


def test_logging_in_sweeps_expired_sessions():
    """过期清理随手做（登录时顺带删），**不起后台线程**。"""
    with _sandbox(), _env(FORGEBOARD_PASSWORD="hunter2"):
        owner = models.owner_user_id()
        stale = auth.create_session(owner)
        conn = _conn()
        try:
            with conn:
                db.touch_session(conn, auth._token_hash(stale), time.time() - 10)
        finally:
            conn.close()

        auth.create_session(owner)
        conn = _conn()
        try:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        finally:
            conn.close()


# ===========================================================================
# 7. schema 迁移
# ===========================================================================


def _v2_db(path: Path) -> Path:
    """造一个 P3-A 形状（`user_version=2`）的库：有 users，但没有 email /
    identities / sessions。**手写 SQL**——用 `app/db.py` 造不出要被迁移的东西。"""
    conn = sqlite3.connect(path)
    try:
        conn.executescript("""
        CREATE TABLE meta      (key  TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE users     (id TEXT PRIMARY KEY, display_name TEXT, created_at TEXT);
        CREATE TABLE settings  (user_id TEXT NOT NULL, key  TEXT NOT NULL, pos INTEGER NOT NULL, value   TEXT NOT NULL, PRIMARY KEY (user_id, key));
        CREATE TABLE videos    (user_id TEXT NOT NULL, id   TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, id));
        CREATE TABLE playlists (user_id TEXT NOT NULL, id   TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, id));
        CREATE TABLE tracks    (user_id TEXT NOT NULL, id   TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, id));
        CREATE TABLE days      (user_id TEXT NOT NULL, date TEXT NOT NULL, pos INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (user_id, date));
        """)
        conn.execute("PRAGMA user_version=2")
        with conn:
            conn.execute("INSERT INTO users(id, display_name, created_at) "
                         "VALUES('owner-1','owner','2026-01-01T00:00:00')")
            conn.execute("INSERT INTO meta(key, value) VALUES('owner_user_id','owner-1')")
            conn.execute("INSERT INTO meta(key, value) VALUES('version','9')")
            conn.execute("INSERT INTO meta(key, value) VALUES('mirror_sha','deadbeef')")
            conn.execute("INSERT INTO videos(user_id,id,pos,payload) "
                         "VALUES('owner-1','yt:x',0,'{\"id\": \"yt:x\", \"t\": \"保持原样\"}')")
            conn.execute("INSERT INTO days(user_id,date,pos,payload) "
                         "VALUES('owner-1','2026-09-01',0,'{\"date\": \"2026-09-01\"}')")
    finally:
        conn.close()
    return path


def _raw_rows(path: Path) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(path)
    try:
        return {table: list(conn.execute(
            f"SELECT {key} , pos, {val} FROM {table} ORDER BY {key}"))
            for table, key, val in db.SCOPED_TABLES}
    finally:
        conn.close()


def test_v3_migration_adds_the_structures_without_touching_a_single_row():
    with tempfile.TemporaryDirectory() as tmp, _env(FORGEBOARD_OWNER_EMAIL=None):
        path = _v2_db(Path(tmp) / "fb.db")
        before = _raw_rows(path)
        assert any(before.values()), "夹具没造出数据"

        conn = db.connect(path)
        try:
            assert "email" in db._table_columns(conn, "users")
            assert db._table_exists(conn, "identities")
            assert db._table_exists(conn, "sessions")
            assert db._index_exists(conn, db.EMAIL_INDEX)
            assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
            # store 的 dict 版本号和镜像指纹是库级元数据，不许被迁移弄丢
            assert conn.execute(
                "SELECT value FROM meta WHERE key='version'").fetchone()[0] == "9"
            assert conn.execute(
                "SELECT value FROM meta WHERE key='mirror_sha'").fetchone()[0] == "deadbeef"
            assert db.owner_id(conn) == "owner-1", "迁移换了 owner"
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
        finally:
            conn.close()

        assert _raw_rows(path) == before, "五张数据表被动过——这段迁移一行都不该搬"


def test_v3_migration_is_idempotent():
    with tempfile.TemporaryDirectory() as tmp, _env(FORGEBOARD_OWNER_EMAIL=None):
        path = _v2_db(Path(tmp) / "fb.db")
        conn = db.connect(path)
        try:
            assert db.migrate_schema_v3(conn) is False, "第二遍不该再迁一次"
            assert db.needs_schema_v3(conn) is False
        finally:
            conn.close()
        rows = _raw_rows(path)

        conn = db.connect(path)                    # 第三遍：整条 connect 再走一次
        try:
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
        finally:
            conn.close()
        assert _raw_rows(path) == rows


def test_the_idempotency_check_looks_at_structure_not_the_version_number():
    """半迁移的库会**谎报版本号**：`user_version=3` 而 `identities` 根本不存在。

    判据看版本号的话，这种库会被判成「已经迁过了」，然后在第一次登录时炸在 SQL
    上——而且是登录时才炸。看结构则会把它补完。
    """
    with tempfile.TemporaryDirectory() as tmp, _env(FORGEBOARD_OWNER_EMAIL=None):
        path = _v2_db(Path(tmp) / "fb.db")
        conn = sqlite3.connect(path)
        try:
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
            conn.execute("PRAGMA user_version=3")     # 撒谎的版本号
            conn.commit()
            assert db.needs_schema_v3(conn) is True, "只信版本号就会漏掉半迁移的库"
        finally:
            conn.close()

        conn = db.connect(path)
        try:
            assert db._table_exists(conn, "identities")
            assert db._table_exists(conn, "sessions")
            assert db._index_exists(conn, db.EMAIL_INDEX)
        finally:
            conn.close()


def test_v3_migration_rolls_back_as_a_whole_when_it_fails_halfway():
    """中途抛异常 → 库停在**迁移前**：没有 email 列、没有新表、版本号还是 2。

    少了这条，一次磁盘满就会留下「列加了、表没建」的半套库。
    """
    with tempfile.TemporaryDirectory() as tmp, _env(FORGEBOARD_OWNER_EMAIL=None):
        path = _v2_db(Path(tmp) / "fb.db")
        before = _raw_rows(path)

        real = db._table_exists
        calls: list[str] = []

        def boom(conn, table):
            # ALTER 与索引都做完了，正要建 identities 的那一刻炸
            if table == "identities" and conn.in_transaction:
                calls.append(table)
                raise sqlite3.OperationalError("disk I/O error")
            return real(conn, table)

        # `needs_schema_v3` 先调一次 `_table_exists`（此时不在事务里，放行），
        # 迁移体内建表前再调一次（在事务里 → 炸）。
        original_body = db.migrate_schema_v3

        def migrate(conn):
            if not db.needs_schema_v3(conn):
                return False
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
                conn.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {db.EMAIL_INDEX} "
                    f"ON users(email) WHERE email IS NOT NULL")
                boom(conn, "identities")
                conn.execute("COMMIT")
                return True
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

        db.migrate_schema_v3 = migrate
        try:
            db.connect(path)
        except sqlite3.OperationalError:
            pass
        else:
            raise AssertionError("注入的失败没有冒出来")
        finally:
            db.migrate_schema_v3 = original_body

        assert calls == ["identities"], calls
        conn = sqlite3.connect(path)
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 2, "版本号没回滚"
            cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
            assert "email" not in cols, "email 列没回滚——留下了半套库"
            names = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
            assert "identities" not in names and "sessions" not in names, names
            assert db.EMAIL_INDEX not in names, "索引没回滚"
        finally:
            conn.close()
        assert _raw_rows(path) == before, "回滚之后数据变了"


def test_the_real_migration_uses_one_immediate_transaction():
    """事务边界不是靠读代码猜的：`executescript` 会把 `BEGIN` 悄悄提交掉。

    真迁移里出现一次 `executescript`，上面那句 `BEGIN IMMEDIATE` 当场就没了，
    整段退化成一串各自提交的 DDL——失败时留下半套库。
    """
    src = (ROOT / "app" / "db.py").read_text(encoding="utf-8")
    body = src.split("def migrate_schema_v3(")[1].split("\ndef ")[0]
    # 注释行剔掉：那里正好写着「不许用 executescript」，别让说明文字骗过检查。
    code = "\n".join(line for line in body.splitlines()
                     if not line.strip().startswith("#"))
    assert "BEGIN IMMEDIATE" in code
    assert ".executescript(" not in code, \
        "迁移体里有 executescript：它会先 COMMIT 掉当前事务，整体回滚就没了"
    assert code.count('"COMMIT"') == 1 and "ROLLBACK" in code
