"""P3-C：GitHub 登录。

**全部离线**——GitHub 的三个端点（token / `/user` / `/user/emails`）一律
monkeypatch，一个真实网络请求都不发；`GITHUB_OAUTH_*` 一律用假值，本机 `.env`
里的真凭据既不读也不碰。

这套测试守五件事，按重要性排：

1. **邮箱只认 `/user/emails` 里 `verified: true` 的那些**，`/user` 那个没有验证
   状态的 `email` 字段**永远不参与认亲**（`test_*_never_*` 那几条）——
   用它认亲就是把 P3-B 花一整期堵住的账号接管洞原样重开一个；
2. **`state` 是 GitHub 这条路径唯一的 CSRF 防护**（没有 PKCE 兜底），
   必须有、一次性、**按 provider 隔离**；
3. `provider_user_id` 存的是**数字 id**，用户改了 `login` 也认得出来；
4. 同一个已验证邮箱，Google 和 GitHub **落到同一个账号**（两种顺序各一条）；
5. 没配 = 这个功能不存在（按钮不渲染、路由 404）；配了却漏回调地址 = 拒绝启动
   （那一条在 `tests/test_entrypoint.py`，因为它要起真进程验「端口一个都没开」）。
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import auth, db, models, oauth, oauth_github
from tests.boot import Boot, patched, seed_two_videos

# Google 那边的假凭据和 id_token 工厂**复用 P3-B 的那一份**，不另造一套：
# 第 4 节要验的正是「两个 provider 落到同一个账号」，两边的夹具一旦漂移，
# 那几条测试验的就不再是同一件事了。下划线开头的名字不会被 `tests/run.py` 收集。
from tests.test_google_oauth import (  # noqa: E402
    FAKE_CLIENT_ID as GOOGLE_CLIENT_ID,
    FAKE_CLIENT_SECRET as GOOGLE_CLIENT_SECRET,
    FAKE_REDIRECT as GOOGLE_REDIRECT,
    _fake_token as _google_fake_token,
)

ROOT = Path(__file__).resolve().parent.parent

# 假凭据。**故意长得完全不像真的**：任何一次把它们打进日志或断言，都必须一眼
# 看出来这不是本机 `.env` 里那份。
FAKE_CLIENT_ID = "Iv1.testonlynotreal"
FAKE_CLIENT_SECRET = "test-not-a-real-github-secret"
FAKE_REDIRECT = "http://localhost:8765/api/auth/callback/github"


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


def _github_env(**extra: str | None):
    """只配 GitHub。**Google 三个变量显式清空**——不清的话，开发机上恰好
    export 了它们，`providers` 那几条断言的结论就由跑测试的机器决定。"""
    return _env(
        GITHUB_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
        GITHUB_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
        GITHUB_OAUTH_REDIRECT_URI=FAKE_REDIRECT,
        GOOGLE_OAUTH_CLIENT_ID=None,
        GOOGLE_OAUTH_CLIENT_SECRET=None,
        GOOGLE_OAUTH_REDIRECT_URI=None,
        **extra,
    )


def _both_env(**extra: str | None):
    """两个 provider 都配上（第 4 节「落到同一个账号」要用）。"""
    return _env(
        GITHUB_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
        GITHUB_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
        GITHUB_OAUTH_REDIRECT_URI=FAKE_REDIRECT,
        GOOGLE_OAUTH_CLIENT_ID=GOOGLE_CLIENT_ID,
        GOOGLE_OAUTH_CLIENT_SECRET=GOOGLE_CLIENT_SECRET,
        GOOGLE_OAUTH_REDIRECT_URI=GOOGLE_REDIRECT,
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


def _no_network(*_a, **_kw):
    raise AssertionError("测试里不许真的联网")


def _emails(*items: tuple[str, bool, bool]) -> list[dict]:
    """`(邮箱, primary, verified)` → `/user/emails` 那个数组的形状。"""
    return [{"email": e, "primary": p, "verified": v} for e, p, v in items]


def _fake_github(uid, login: str = "octocat", name: str | None = "Octo Cat",
                 profile_email: str | None = None, emails=None):
    """替掉 GitHub 那三个端点。返回三个函数，按 `patched` 挨个装上去。

    `profile_email` 是 `/user` 里那个**没有验证状态**的字段。夹具里给它一个值
    正是为了钉住「它绝不被用来认亲」——生产里它经常有值。
    """

    def fetch_token(code: str) -> dict:
        assert code, "回调没把 code 传下来"
        return {"access_token": "fake-gh-access-token", "token_type": "bearer",
                "scope": "read:user,user:email"}

    def fetch_user(access_token: str) -> dict:
        assert access_token == "fake-gh-access-token", access_token
        return {"id": uid, "login": login, "name": name, "email": profile_email}

    def fetch_emails(access_token: str):
        assert access_token == "fake-gh-access-token", access_token
        return [] if emails is None else emails

    return fetch_token, fetch_user, fetch_emails


def _start(srv) -> str:
    """GET GitHub 授权入口，返回它发的那个 `state`。"""
    status, headers, _ = srv.raw("GET", "/api/auth/oauth/github")
    head = {k.lower(): v for k, v in headers.items()}
    assert status == 302, (status, head)
    return parse_qs(urlparse(head["location"]).query)["state"][0]


def _callback(srv, state: str, uid, code: str = "fake-auth-code", **kw):
    """走一次 GitHub 回调，返回 (status, 小写头字典)。"""
    token, user, emails = _fake_github(uid, **kw)
    with patched(oauth_github, "fetch_token", token), \
            patched(oauth_github, "fetch_user", user), \
            patched(oauth_github, "fetch_emails", emails):
        status, headers, _ = srv.raw(
            "GET", f"/api/auth/callback/github?code={code}&state={state}")
    return status, {k.lower(): v for k, v in headers.items()}


def _login(srv, uid, **kw):
    """完整走一遍 GitHub 登录，返回 Cookie 头（登录失败就 AssertionError）。"""
    state = _start(srv)
    status, head = _callback(srv, state, uid, **kw)
    assert status == 302, (status, head)
    cookie = head["set-cookie"].split(";")[0]
    assert cookie.startswith(auth.COOKIE_NAME + "="), cookie
    return {"Cookie": cookie}


def _google_login(srv, sub: str, email: str | None, verified: bool,
                  name: str | None = None):
    """完整走一遍 Google 登录（夹具复用 `tests/test_google_oauth.py`）。"""
    status, headers, _ = srv.raw("GET", "/api/auth/oauth/google")
    head = {k.lower(): v for k, v in headers.items()}
    assert status == 302, (status, head)
    state = parse_qs(urlparse(head["location"]).query)["state"][0]

    with patched(oauth, "fetch_token", _google_fake_token(sub, email, verified, name)), \
            patched(oauth, "fetch_userinfo", _no_network):
        status, headers, _ = srv.raw(
            "GET", f"/api/auth/callback/google?code=fake-code&state={state}")
    head = {k.lower(): v for k, v in headers.items()}
    assert status == 302, (status, head)
    return {"Cookie": head["set-cookie"].split(";")[0]}


def _identity(provider: str, provider_user_id: str) -> str | None:
    conn = _conn()
    try:
        return db.identity_user(conn, provider, provider_user_id)
    finally:
        conn.close()


def _counts() -> tuple[int, int]:
    """(users 行数, identities 行数)。"""
    conn = _conn()
    try:
        users = conn.execute("SELECT count(*) FROM users").fetchone()[0]
        idents = conn.execute("SELECT count(*) FROM identities").fetchone()[0]
        return users, idents
    finally:
        conn.close()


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
# 1. ⚠️ 邮箱只认 `/user/emails` 里已验证的那些 —— 本期最重要的一节
# ===========================================================================


def test_a_github_account_without_any_verified_email_never_merges():
    """**本期最重要的一条。**

    攻击者在 GitHub 上把一个邮箱地址填成受害者的，但**没有点验证邮件**。
    `/user/emails` 里那一项 `verified: false`。他来本站登录——

    * 必须落进一个**全新的空账号**，不是受害者的账号；
    * 受害者的 store 一个字节都不许变；
    * 他拿到的会话去 `GET /api/state`，看到的必须是空片库。

    把 `app/oauth_github.py:pick_verified_email` 里那句
    `if item.get("verified") is not True: continue` 删掉（或改成真值判断），
    这条会立刻红：攻击者的 user_id 变成 owner 的 id，`/api/state` 里会出现
    受害者的 `yt:a1`。**而且页面完全正常、日志干净**——这正是它必须存在的理由。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        victim = _owner_with("victim@example.com")
        before = copy.deepcopy(models.load_store(victim))
        assert before["library"]["videos"], "夹具没造出受害者的数据"

        head = _login(srv, uid=4242, login="attacker",
                      profile_email="victim@example.com",
                      emails=_emails(("victim@example.com", True, False)))

        attacker = _identity("github", "4242")
        assert attacker is not None, "登录没建出任何账号"
        assert attacker != victim, "❌ 未验证的邮箱把攻击者合并进了受害者的账号"
        assert models.load_store(victim) == before, "受害者的 store 被动了"

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert body["store"]["library"]["videos"] == {}, \
            f"❌ 攻击者看见了受害者的片库：{sorted(body['store']['library']['videos'])}"
        assert body["store"]["days"] == {}, body["store"]["days"]


def test_an_unverified_github_email_is_never_written_to_the_identity_key():
    """规则的**另一半**：未验证的邮箱也不许落进 `users.email`。

    只做第一半的话，攻击者拿到的确实是个新账号——但那个新账号顶着受害者的邮箱。
    等真正的邮箱主人拿**已验证**的身份第一次登录，就会按邮箱认到攻击者那一行。
    接管只是晚一步发生。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        _login(srv, uid=51, login="attacker", profile_email="target@example.com",
               emails=_emails(("target@example.com", True, False)))

        attacker = _identity("github", "51")
        conn = _conn()
        try:
            assert db.user_email(conn, attacker) is None, \
                "❌ 未验证的邮箱被写进了认亲键 users.email"
            assert db.user_by_email(conn, "target@example.com") is None, \
                "❌ 未验证的邮箱已经可以被按邮箱认亲查到了"
        finally:
            conn.close()

        # 真正的邮箱主人带着**已验证**的身份来了：绝不能落进攻击者那一行。
        _login(srv, uid=52, login="realowner",
               emails=_emails(("target@example.com", True, True)))
        real = _identity("github", "52")
        assert real != attacker, "❌ 真正的邮箱主人被认进了攻击者的账号"
        conn = _conn()
        try:
            assert db.user_email(conn, real) == "target@example.com"
        finally:
            conn.close()


def test_the_user_endpoint_email_is_never_used_for_matching():
    """**`/user` 那个 `email` 字段绝不参与认亲，哪怕它有值。**

    它是用户在 profile 里填的一行字，**没有任何验证状态**——GitHub 从不保证
    它属于登录者。这条夹具把它设成一个**确实存在于本站**的已验证邮箱，
    同时让 `/user/emails` 一个已验证的都没有（空数组，模拟用户把邮箱设为私密
    且未验证）。正确的行为是：当作这个人没有邮箱，建独立新账号。

    把 `app/oauth_github.py:identity_from_token` 改成
    「`pick_verified_email()` 挑不到时退回 `user.get("email")`」——一个看起来
    非常合理的「兜底」——这条会立刻红。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        victim = _owner_with("victim@example.com")

        head = _login(srv, uid=77, login="impostor",
                      profile_email="victim@example.com", emails=[])

        impostor = _identity("github", "77")
        assert impostor is not None
        assert impostor != victim, "❌ `/user` 的 email 被拿去认亲了"

        conn = _conn()
        try:
            assert db.user_email(conn, impostor) is None, \
                "❌ `/user` 的 email 被写进了认亲键"
            assert db.user_by_email(conn, "victim@example.com") == victim, \
                "受害者那一行被动了"
            # identities.email 是审计列，这里同样不该记一个我们没验证过的地址
            row = conn.execute(
                "SELECT email FROM identities WHERE provider='github' "
                "AND provider_user_id='77'").fetchone()
            assert row[0] is None, f"❌ 未验证的 profile 邮箱被记进了 identities：{row[0]}"
        finally:
            conn.close()

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert body["store"]["library"]["videos"] == {}, body["store"]["library"]


def test_only_verified_addresses_are_ever_picked():
    """数组里混着未验证的邮箱：一个都不许被选中。

    未验证的那个排在**前面**、而且是 `primary` —— 挑选顺序写成「先看 primary
    再看 verified」的话，这条就红。verified 必须是**先决条件**，不是加分项。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        _login(srv, uid=90, emails=_emails(
            ("unverified@example.com", True, False),
            ("noise@example.com", False, False),
            ("real@example.com", False, True),
        ))
        user_id = _identity("github", "90")
        conn = _conn()
        try:
            assert db.user_email(conn, user_id) == "real@example.com", \
                f"挑错了邮箱：{db.user_email(conn, user_id)}"
            assert db.user_by_email(conn, "unverified@example.com") is None
        finally:
            conn.close()


def test_a_verified_primary_wins_over_a_verified_secondary():
    """已验证的有好几个时，`primary: true` 那个优先——而且和数组顺序无关。"""
    assert oauth_github.pick_verified_email(_emails(
        ("second@example.com", False, True),
        ("primary@example.com", True, True),
    )) == "primary@example.com"


def test_without_a_primary_any_verified_address_is_used():
    """一个 primary 都没有时，取任一已验证的（这里是数组里第一个已验证的）。"""
    assert oauth_github.pick_verified_email(_emails(
        ("nope@example.com", False, False),
        ("first@example.com", False, True),
        ("second@example.com", False, True),
    )) == "first@example.com"


def test_no_verified_address_at_all_means_no_email():
    """一条都挑不出来 → None。空数组、全未验证、形状不对，结论都一样。"""
    assert oauth_github.pick_verified_email([]) is None
    assert oauth_github.pick_verified_email(None) is None
    assert oauth_github.pick_verified_email({"email": "x@example.com"}) is None
    assert oauth_github.pick_verified_email(
        _emails(("a@example.com", True, False))) is None
    # ⚠️ 字符串 "true" 不算已验证：`bool("false")` 是 True，真值判断在这里
    #    正好会把唯一要防的那件事放行，所以只认真正的 `True`。
    assert oauth_github.pick_verified_email(
        [{"email": "a@example.com", "primary": True, "verified": "true"}]) is None
    assert oauth_github.pick_verified_email(
        [{"email": "a@example.com", "primary": True, "verified": 1}]) is None


def test_the_identity_never_reports_an_unverified_email():
    """`identity_from_token()` 的不变量：**`email` 有值 ⇒ `email_verified` 为真。**

    这条流程里根本不存在「有邮箱但没验证」的状态。
    """
    with _github_env():
        token, user, emails = _fake_github(
            5, profile_email="profile@example.com",
            emails=_emails(("nope@example.com", True, False)))
        with patched(oauth_github, "fetch_user", user), \
                patched(oauth_github, "fetch_emails", emails):
            ident = oauth_github.identity_from_token(token("c"))
        assert ident["email"] is None, ident
        assert ident["email_verified"] is False, ident

        token, user, emails = _fake_github(
            5, emails=_emails(("yes@example.com", True, True)))
        with patched(oauth_github, "fetch_user", user), \
                patched(oauth_github, "fetch_emails", emails):
            ident = oauth_github.identity_from_token(token("c"))
        assert ident["email"] == "yes@example.com"
        assert ident["email_verified"] is True


def test_a_token_response_without_an_access_token_is_refused():
    """GitHub 换 token 失败时**照样返回 200**，body 是 `{"error": ...}`。

    不查 `access_token` 的话，下一句就拿 None 去发请求，用户看到的是一个 500。
    错误文案里不许带 GitHub 的原文——那可能包含 token 片段。
    """
    with _github_env():
        for bad in ({"error": "bad_verification_code"}, {}, {"access_token": ""},
                    {"access_token": None}, "not-a-dict"):
            try:
                oauth_github.identity_from_token(bad)
            except oauth.OAuthError as e:
                assert "bad_verification_code" not in str(e), e
            else:
                raise AssertionError(f"这个 token 响应不该被接受：{bad!r}")


# ===========================================================================
# 2. 稳定标识是数字 id，不是 login
# ===========================================================================


def test_the_identity_is_keyed_on_the_numeric_id_not_the_login():
    """`identities.provider_user_id` 存数字 `id`。**改了 `login` 仍认到同一个账号。**

    存 `login` 的话，用户在 GitHub 改个用户名，下次登录就成了陌生人、看不见自己
    的记录；更糟的是那个旧用户名会被别人注册走，然后**登进他的账号**。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        _login(srv, uid=13579, login="oldname",
               emails=_emails(("who@example.com", True, True)))

        conn = _conn()
        try:
            rows = conn.execute(
                "SELECT provider_user_id FROM identities WHERE provider='github'"
            ).fetchall()
        finally:
            conn.close()
        assert [r[0] for r in rows] == ["13579"], \
            f"❌ provider_user_id 存的不是数字 id：{[r[0] for r in rows]}"

        first = _identity("github", "13579")
        users_before, idents_before = _counts()

        # 用户在 GitHub 改了用户名，顺便换了主邮箱。数字 id 没变。
        _login(srv, uid=13579, login="brandnewname",
               emails=_emails(("moved@example.com", True, True)))
        assert _identity("github", "13579") == first, "❌ 改了 login 之后认不出同一个人"
        assert _counts() == (users_before, idents_before), \
            f"❌ 同一个数字 id 又建了一份：{_counts()} vs {(users_before, idents_before)}"


def test_a_login_shaped_identifier_is_refused():
    """`/user` 没给数字 `id`（或给了个字符串用户名）→ 当场抛，不许存进库里。

    `provider_user_id` 一旦存错，用户改个用户名就丢账号——那种错必须在第一次
    登录时就炸出来，而不是安静地写进去。
    """
    with _github_env():
        for bad in ({"login": "octocat"}, {"id": "octocat"}, {"id": None},
                    {"id": True}, {"id": ""}, {"id": "12a"}):
            try:
                oauth_github._stable_id(bad)
            except oauth.OAuthError:
                pass
            else:
                raise AssertionError(f"这个 /user 响应不该被接受：{bad!r}")
        # 数字给成字符串是可以的（JSON 里两种都见过），存进去一律是字符串
        assert oauth_github._stable_id({"id": 42}) == "42"
        assert oauth_github._stable_id({"id": "42"}) == "42"


# ===========================================================================
# 3. state：GitHub 没有 PKCE，这是**唯一**的一道 CSRF 防护
# ===========================================================================


def test_a_missing_or_unknown_state_is_refused_and_creates_no_session():
    """缺 `state` / 伪造 `state` → 400，**不建会话、不建 identity、不发 cookie**。"""
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        for path in ("/api/auth/callback/github?code=x",
                     "/api/auth/callback/github?code=x&state=",
                     "/api/auth/callback/github?code=x&state=forged-state",
                     "/api/auth/callback/github"):
            with patched(oauth_github, "fetch_token", _no_network), \
                    patched(oauth_github, "fetch_user", _no_network), \
                    patched(oauth_github, "fetch_emails", _no_network):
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


def test_a_github_state_cannot_be_replayed():
    """一次性：同一个 `state` 第二次回来必须被拒。"""
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        state = _start(srv)
        status, head = _callback(srv, state, 100,
                                 emails=_emails(("a@example.com", True, True)))
        assert status == 302, (status, head)

        status, head = _callback(srv, state, 200,
                                 emails=_emails(("b@example.com", True, True)))
        assert status == 400, (status, head)
        assert "set-cookie" not in head, head
        assert _identity("github", "200") is None, "重放建出了账号"

        conn = _conn()
        try:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        finally:
            conn.close()


def test_an_expired_github_state_is_refused():
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        with patched(oauth, "STATE_TTL_SEC", -1):
            state = _start(srv)
        status, head = _callback(srv, state, 300,
                                 emails=_emails(("late@example.com", True, True)))
        assert status == 400, (status, head)
        assert "set-cookie" not in head, head


def test_a_state_from_one_provider_cannot_pass_the_other_callback():
    """**一个 provider 的 `state` 不许过另一个 provider 的回调。**

    两个 provider 共用一张 `_STATES` 表却不打 provider 标的话，攻击者只要能让
    受害者打开我们的 Google 入口（一个 `<img src>` 就够）就拿到一个对 GitHub
    回调有效的 `state`——而 GitHub 没有 PKCE，`state` 是它**唯一**的一道。

    把 `app/oauth.py:take_state` 里那句 `if owner != provider: return None`
    删掉，这条会立刻红，而两条正常的登录流程一个都不会红。
    """
    with _sandbox(), _both_env(), Boot(password=None, seed=seed_two_videos) as srv:
        # Google 发的 state → GitHub 的回调
        status, headers, _ = srv.raw("GET", "/api/auth/oauth/google")
        google_state = parse_qs(
            urlparse({k.lower(): v for k, v in headers.items()}["location"]).query
        )["state"][0]
        status, head = _callback(srv, google_state, 999,
                                 emails=_emails(("x@example.com", True, True)))
        assert status == 400, f"❌ Google 的 state 过了 GitHub 的回调：{status}"
        assert "set-cookie" not in head, head

        # GitHub 发的 state → Google 的回调
        github_state = _start(srv)
        with patched(oauth, "fetch_token",
                     _google_fake_token("s-x", "x@example.com", True)), \
                patched(oauth, "fetch_userinfo", _no_network):
            status, headers, _ = srv.raw(
                "GET", f"/api/auth/callback/google?code=c&state={github_state}")
        head = {k.lower(): v for k, v in headers.items()}
        assert status == 400, f"❌ GitHub 的 state 过了 Google 的回调：{status}"
        assert "set-cookie" not in head, head

        conn = _conn()
        try:
            assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM identities").fetchone()[0] == 0
        finally:
            conn.close()


def test_take_state_is_provider_scoped_at_the_unit_level():
    """`take_state()` 这一层就把 provider 比对做掉了，而且**串了也照样作废**。"""
    with _sandbox():
        state, verifier = oauth.new_state("github", pkce=False)
        assert verifier == oauth.NO_PKCE
        assert oauth.take_state(state, "google") is None, "串 provider 竟然过了"
        assert oauth.take_state(state, "github") is None, \
            "串 provider 试过一次之后，这个 state 还留在表里"

        # 正常路径：同一个 provider 拿得到，而且拿到的是空字符串不是 None
        state, _ = oauth.new_state("github", pkce=False)
        assert oauth.take_state(state, "github") == oauth.NO_PKCE


def test_the_github_authorize_url_carries_state_but_no_pkce_and_no_secret():
    """授权 URL 必须有 `state` 和 `user:email` 范围，**绝不能有 secret**。

    也钉住「不发 PKCE 参数」：GitHub 的 OAuth App 流程不支持 PKCE，发一个它不看
    的 `code_challenge` 只会让人以为这条流程有 PKCE 保护，从而觉得 `state` 可以
    松一点——而这里 `state` 是唯一的一道。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        status, headers, _ = srv.raw("GET", "/api/auth/oauth/github")
        head = {k.lower(): v for k, v in headers.items()}
        assert status == 302, (status, head)
        location = head["location"]
        assert location.startswith(oauth_github.AUTH_ENDPOINT + "?"), location

        query = parse_qs(urlparse(location).query)
        assert query["client_id"] == [FAKE_CLIENT_ID]
        assert query["redirect_uri"] == [FAKE_REDIRECT], query["redirect_uri"]
        assert set(query["scope"][0].split()) == {"read:user", "user:email"}, \
            "user:email 是必需的：没有它 /user/emails 返回 403，认亲整条路径失效"
        assert len(query["state"][0]) >= 32, query["state"]
        assert "code_challenge" not in query, "GitHub 不支持 PKCE，别发这个参数"
        assert "code_challenge_method" not in query

        # client secret 绝不出现在任何下行内容里
        assert FAKE_CLIENT_SECRET not in location
        _, _, index = srv.raw("GET", "/")
        assert FAKE_CLIENT_SECRET.encode() not in index
        _, _, appjs = srv.raw("GET", "/static/app.js")
        assert FAKE_CLIENT_SECRET.encode() not in appjs
        _, body = srv.request("GET", "/api/auth/status")
        assert FAKE_CLIENT_SECRET not in json.dumps(body)


# ===========================================================================
# 4. ⚠️ 同一个人用 Google 和 GitHub 登录 → **同一个账号**（用户明确定的策略）
# ===========================================================================
#
# 机制不是新的：两边都走 `app/oauth.py:resolve_identity`，都按 `users.email`
# 认亲，前提是**两边的邮箱都已验证**。这两条是那件事的端到端证据，两种顺序各一条。


def test_google_first_then_github_land_on_one_account():
    """先 Google 建账号，再用**同一个已验证邮箱**的 GitHub 登录。

    结果必须是：`users` 只多了一行（那个新账号），`identities` 两行，
    两行指向**同一个** user_id；而且第二次登录看得见第一次的数据。
    """
    with _sandbox(), _both_env(), Boot(password=None, seed=seed_two_videos) as srv:
        users_before, idents_before = _counts()

        _google_login(srv, sub="g-sub-1", email="same@example.com", verified=True)
        google_user = _identity("google", "g-sub-1")
        assert google_user is not None
        assert _counts() == (users_before + 1, idents_before + 1), _counts()

        _login(srv, uid=8080, login="sameperson",
               emails=_emails(("same@example.com", True, True)))
        github_user = _identity("github", "8080")

        assert github_user == google_user, \
            "❌ 同一个已验证邮箱的 Google / GitHub 身份落到了两个账号"
        assert _counts() == (users_before + 1, idents_before + 2), \
            f"❌ 应该是「一个 user、两个 identity」，实际 {_counts()}"

        conn = _conn()
        try:
            assert db.user_email(conn, github_user) == "same@example.com"
        finally:
            conn.close()


def test_github_first_then_google_land_on_one_account():
    """反过来的顺序：先 GitHub 建账号，再 Google。结论必须一模一样。

    顺序敏感是这类认亲逻辑最容易出的错（比如「新账号才盖 `users.email`」写成了
    「只有第一个 provider 盖」），所以两个方向各钉一条。
    """
    with _sandbox(), _both_env(), Boot(password=None, seed=seed_two_videos) as srv:
        users_before, idents_before = _counts()

        _login(srv, uid=9090, login="sameperson",
               emails=_emails(("both@example.com", True, True)))
        github_user = _identity("github", "9090")
        assert github_user is not None
        assert _counts() == (users_before + 1, idents_before + 1), _counts()

        _google_login(srv, sub="g-sub-2", email="both@example.com", verified=True)
        google_user = _identity("google", "g-sub-2")

        assert google_user == github_user, \
            "❌ 同一个已验证邮箱的 GitHub / Google 身份落到了两个账号"
        assert _counts() == (users_before + 1, idents_before + 2), \
            f"❌ 应该是「一个 user、两个 identity」，实际 {_counts()}"


def test_two_providers_with_different_emails_stay_two_accounts():
    """反面：邮箱不同就是两个人，绝不能因为「都是第三方登录」就并到一起。"""
    with _sandbox(), _both_env(), Boot(password=None, seed=seed_two_videos) as srv:
        _google_login(srv, sub="g-sub-3", email="alice@example.com", verified=True)
        _login(srv, uid=7070, emails=_emails(("bob@example.com", True, True)))
        assert _identity("google", "g-sub-3") != _identity("github", "7070")


def test_github_shares_the_store_of_the_account_it_matched_into():
    """端到端：GitHub 认进 owner 那一行之后，`/api/state` 里看得见 owner 的数据。

    上面几条比的是 `user_id` 相等；这一条比的是**用户真正在页面上看到什么**——
    认亲对了但作用域没跟着走的话，前者绿、后者红。
    """
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        owner = _owner_with("owner@example.com")
        head = _login(srv, uid=6060,
                      emails=_emails(("owner@example.com", True, True)))
        assert _identity("github", "6060") == owner

        status, body = srv.request("GET", "/api/state", headers=head)
        assert status == 200, body
        assert sorted(body["store"]["library"]["videos"]) == ["yt:a1", "yt:a2"], \
            body["store"]["library"]["videos"]


# ===========================================================================
# 5. 没配 GitHub 环境变量 = 这个功能不存在
# ===========================================================================


def test_without_the_github_env_vars_the_routes_are_404_and_no_provider_is_offered():
    """和 `YOUTUBE_API_KEY` 一个套路：没配就当没有，不是「配置错误」。"""
    with _sandbox(), _env(GITHUB_OAUTH_CLIENT_ID=None, GITHUB_OAUTH_CLIENT_SECRET=None,
                          GOOGLE_OAUTH_CLIENT_ID=None, GOOGLE_OAUTH_CLIENT_SECRET=None), \
            Boot(password="hunter2", seed=seed_two_videos) as srv:
        for path in ("/api/auth/oauth/github", "/api/auth/callback/github?code=x&state=y"):
            status, body = srv.request("GET", path)
            assert status == 404, (path, status, body)
            assert body == {"error": "not found"}, (path, body)

        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200, body
        assert not any(p.get("id") == "github" for p in body["providers"]), body


def test_half_configured_github_counts_as_not_configured():
    """只给了 client_id 没给 secret：当作没配。"""
    with _env(GITHUB_OAUTH_CLIENT_ID=FAKE_CLIENT_ID, GITHUB_OAUTH_CLIENT_SECRET=None):
        assert oauth_github.github_configured() is False
        assert oauth_github.enabled_providers() == []
    with _env(GITHUB_OAUTH_CLIENT_ID=None, GITHUB_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET):
        assert oauth_github.github_configured() is False


def test_the_provider_list_carries_both_providers_in_a_fixed_order():
    """配了几个就下发几个，顺序固定（Google 在前）——按钮不该每次刷新换位置。"""
    with _sandbox(), _github_env(), Boot(password=None, seed=seed_two_videos) as srv:
        status, body = srv.request("GET", "/api/auth/status")
        assert status == 200, body
        assert body["providers"] == [{
            "id": "github",
            "label": "使用 GitHub 登录",
            "href": "/api/auth/oauth/github",
        }], body

    with _sandbox(), _both_env(), Boot(password=None, seed=seed_two_videos) as srv:
        status, body = srv.request("GET", "/api/auth/status")
        assert [p["id"] for p in body["providers"]] == ["google", "github"], body

    # 前端必须照这份清单渲染，不许把按钮写死在 HTML 里
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "/api/auth/oauth/github" not in html, \
        "登录按钮被写死在 HTML 里了：没配 GitHub 的实例会显示一个必然 404 的按钮"


def test_configuring_github_alone_still_puts_up_the_wall():
    """只配了 GitHub、没配口令 → **仍然要登录**。

    `auth_required()` 只看 Google 的话会留下一个安静的洞：登录按钮照常显示、
    点了也能登，但**不登也照样进得去**，整个库对公网敞开。
    """
    with _sandbox(), _env(FORGEBOARD_PASSWORD=None,
                          GOOGLE_OAUTH_CLIENT_ID=None, GOOGLE_OAUTH_CLIENT_SECRET=None,
                          GITHUB_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
                          GITHUB_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET):
        assert auth.auth_required() is True
        assert auth.session_user(None) is None
        assert auth.auth_status(None) == {"authRequired": True, "authenticated": False}
        # 口令登录在这种配置下不存在：不能发一个不落库的 token 骗前端
        assert auth.login("") is None
        assert auth.login("anything") is None


def test_the_github_redirect_uri_has_no_default():
    """`GITHUB_OAUTH_REDIRECT_URI` 缺了就抛，**绝不缺省成 localhost**。

    缺省值对本地正确、对生产**静默错误**：线上漏配这一个变量，我们就把一条
    localhost 发给 GitHub，用户的浏览器被扔到 `localhost:8765`。没有 4xx、
    没有异常、日志干净。启动自检那一半在 `tests/test_entrypoint.py`。
    """
    with _env(GITHUB_OAUTH_CLIENT_ID=FAKE_CLIENT_ID,
              GITHUB_OAUTH_CLIENT_SECRET=FAKE_CLIENT_SECRET,
              GITHUB_OAUTH_REDIRECT_URI=None):
        assert oauth_github.github_configured() is True, \
            "回调地址不算在 configured 里：漏配它要拦住启动，不是把按钮藏起来"
        assert oauth_github.redirect_uri_configured() is False
        try:
            oauth_github.redirect_uri()
        except oauth.OAuthError as e:
            assert "GITHUB_OAUTH_REDIRECT_URI" in str(e), e
        else:
            raise AssertionError("缺了回调地址却没抛——这里没有缺省值，也不许有")
    assert "localhost" not in Path(
        ROOT / "app" / "oauth_github.py").read_text(encoding="utf-8").split(
            '"""', 2)[2], "模块正文里出现了 localhost，缺省值不许回来"
