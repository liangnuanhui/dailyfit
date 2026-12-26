"""真实 HTTP + 临时 SQLite。外部授权、短信调用均在本地模拟。"""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from unittest.mock import patch
from urllib.parse import urlencode

from app import accounts, auth, db, models, oauth, oauth_xiaohongshu, sms_auth
from tests.boot import Boot
from tests.test_google_oauth import _google_env, _fake_token
from tests.test_mcp_oauth import _pkce_pair

PASSWORD = "慢慢跑步_123"
NEW = "another_good_password"


@contextmanager
def server():
    with _google_env(FORGEBOARD_PASSWORD_LOGIN_ENABLED="1", FORGEBOARD_REGISTRATION_MODE="open"), Boot() as srv:
        yield srv


def post(srv, path, data, cookie="", expected=200):
    code, h, raw = srv.raw("POST", "/api/auth/" + path, data, {"Cookie": cookie})
    assert code == expected, (path, code, raw.decode())
    return json.loads(raw), {k.lower(): v for k, v in h.items()}.get("set-cookie", "").split(";")[0]


def password(srv, action, name="暖暖", pw=PASSWORD, expected=200):
    return post(srv, "password/" + action, {"username": name, "password": pw}, expected=expected)[1]


def status(srv, cookie):
    return srv.request("GET", "/api/auth/status", headers={"Cookie": cookie})[1]


def uid(cookie):
    return auth.session_user(cookie.split("=", 1)[1])


def google(srv, sub="user", cookie="", email="test@example.org", conflict=False):
    code, h, _ = srv.raw("GET", "/api/auth/oauth/google" + ("?bind=1" if cookie else ""),
                         headers={"Cookie": cookie})
    assert code == 302
    nonce = {k.lower(): v for k, v in h.items()}["set-cookie"].split(";")[0]
    state = nonce.split("=", 1)[1]
    url = "/api/auth/callback/google?code=fake&state=" + state
    with patch.object(oauth, "fetch_token", _fake_token(sub, email, True)):
        assert srv.request("GET", url)[0] == 400  # 缺少发起浏览器的 cookie
        code, h, raw = srv.raw("GET", url, headers={"Cookie": nonce + "; " + cookie})
    assert code == 302, raw
    h = {k.lower(): v for k, v in h.items()}
    if cookie:
        assert h["location"] == ("/#bind-conflict" if conflict else "/#account")
    return h.get("set-cookie", "").split(";")[0]


def test_switch_account_returns_to_muse_consent():
    with server() as srv:
        password(srv, "register", "SecondUser")
        first = password(srv, "register", "FirstUser")
        callback = "https://agent.meta.ai/api/hatch/oauth/callback"
        status_code, client = srv.post("/oauth/register", {
            "client_name": "Muse", "redirect_uris": [callback],
        })
        assert status_code == 201
        _, challenge = _pkce_pair()
        path = "/oauth/authorize?" + urlencode({
            "client_id": client["client_id"], "redirect_uri": callback,
            "response_type": "code", "state": "browser.example",
            "code_challenge": challenge, "code_challenge_method": "S256",
            "scope": "dailyfit:read dailyfit:write",
        })
        code, _, consent = srv.raw("GET", path, headers={"Cookie": first})
        assert code == 200 and b"FirstUser" in consent and b"switch-account-btn" in consent
        assert srv.raw("POST", "/api/auth/logout", headers={"Cookie": first})[0] == 200
        code, headers, _ = srv.raw("GET", path, headers={"Cookie": first, "Accept-Language": "zh"})
        headers = {k.lower(): v for k, v in headers.items()}
        assert code == 303 and headers["location"] == "/zh/"
        assert path in headers["set-cookie"] and "HttpOnly" in headers["set-cookie"]
        next_cookie = headers["set-cookie"].split(";", 1)[0]
        code, _, login = srv.raw("GET", headers["location"])
        assert code == 200 and b'id="login-gate"' in login
        assert "authorizationNext" not in status(srv, next_cookie)
        second = password(srv, "login", "SecondUser")
        cookie = f"{second}; {next_cookie}"
        assert status(srv, cookie)["authorizationNext"] == path
        assert "authorizationNext" not in status(srv, f"{second}; fb_post_login_next=//example.org/")
        code, _, consent = srv.raw("GET", path, headers={"Cookie": cookie})
        assert code == 200 and b"SecondUser" in consent and b"FirstUser" not in consent
        assert b'name="state" value="browser.example"' in consent


def test_invalid_usernames():
    with server() as srv:
        assert srv.request("GET", "/api/state")[0] == 401
        for name in ("a", "张", "abc", "_abcd", "123456", "admin", "站主", "a bcd", "x@xx", "跑" * 25):
            password(srv, "register", name, expected=400)


def test_password_policy():
    with server() as srv:
        for value in ("短密码", "１２３４５６７８", "12345678", " " * 10, "a" * 129):
            password(srv, "register", pw=value, expected=400)
        password(srv, "register", pw="abcdefgh")


def test_names_passwords_and_store_isolation():
    with server() as srv:
        a = password(srv, "register", " 暖暖Ａ ")
        b = password(srv, "register", "小鱼")
        assert status(srv, a)["username"] == "暖暖A"
        assert uid(a) == uid(password(srv, "login", "暖暖a")) != uid(b)
        post(srv, "password/register", {"username": "暖暖a", "password": PASSWORD}, expected=400)
        assert not post(srv, "password/check-username", {"username": "暖暖a"})[0]["available"]
        assert uid(a) != models.owner_user_id()
        store = models.load_store(uid(a))
        store["settings"]["testMarker"] = "only-a"
        models.save_store(store, uid(a))
        for session in (a, b):
            data = srv.request("GET", "/api/store/export", headers={"Cookie": session})[1]
            assert ("only-a" in str(data)) == (session == a)
            assert "password" not in str(data) and "$argon2" not in str(data)
        with closing(db.connect(models.DB_PATH)) as conn:
            assert accounts.profile(conn, uid(a))[1].startswith("$argon2id$")
            assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3


def test_simultaneous_registration_is_atomic():
    with server() as srv, ThreadPoolExecutor(2) as pool:
        def register(name):
            return srv.post("/api/auth/password/register", {"username": name, "password": PASSWORD})[0]
        assert sorted(pool.map(register, ["晨光Ａ", "晨光a"])) == [200, 400]
        with closing(db.connect(models.DB_PATH)) as conn:
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 2


def test_rename_limit_case_changes_noops_and_month_rollover():
    with server() as srv, patch.object(accounts, "month", return_value="2026-12"):
        a = password(srv, "register")
        password(srv, "register", "小鱼")
        post(srv, "username", {"username": "小鱼"}, a, 400)
        for name, left in [("暖暖", 3), ("夏天A", 2), ("夏天a", 1), ("小雨", 0), ("小雨", 0)]:
            assert post(srv, "username", {"username": name}, a)[0]["remaining"] == left
        post(srv, "username", {"username": "暖暖"}, a, 400)
        password(srv, "login", expected=401)
        assert uid(a) == uid(password(srv, "login", "小雨"))
        with patch.object(accounts, "month", return_value="2027-01"):
            assert status(srv, a)["changesLeft"] == 3
            assert post(srv, "username", {"username": "暖暖"}, a)[0]["remaining"] == 2


def test_password_change_reset_and_session_revocation():
    with server() as srv:
        a = password(srv, "register")
        b = password(srv, "login")
        post(srv, "password/reset", {"password": NEW}, a, 400)
        post(srv, "password/change", {"currentPassword": NEW, "password": NEW}, a, 400)
        post(srv, "password/change", {"currentPassword": PASSWORD, "password": NEW}, a)
        assert uid(b) is None and uid(a)
        password(srv, "login", expected=401)
        assert uid(password(srv, "login", pw=NEW)) == uid(a)
        google(srv, cookie=a)
        c = google(srv)
        assert uid(c) == uid(a) and status(srv, c)["canReset"]
        post(srv, "password/reset", {"password": PASSWORD}, c)
        assert uid(a) is None and uid(c) == uid(password(srv, "login"))
        post(srv, "password/reset", {"password": NEW}, c, 400)


def test_oauth_confirmation_retry_cancel_replay_and_unlink():
    with server() as srv:
        a = password(srv, "register")
        ticket = google(srv)
        assert ticket.startswith("fb_signup=") and status(srv, ticket)["pendingProvider"] == "google"
        with closing(db.connect(models.DB_PATH)) as conn:
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 2
        post(srv, "signup/cancel", {}, ticket)
        post(srv, "signup/confirm", {"username": "晨光"}, ticket, 400)
        ticket = google(srv)
        post(srv, "signup/confirm", {"username": "暖暖"}, ticket, 400)
        _, b = post(srv, "signup/confirm", {"username": "晨光"}, ticket)
        post(srv, "signup/confirm", {"username": "晨光"}, ticket, 400)
        google(srv, cookie=a, conflict=True)
        assert uid(a) != uid(b) == uid(google(srv))
        post(srv, "unlink", {"provider": "google"}, b, 400)
        post(srv, "password/bind", {"username": "晨光", "password": PASSWORD}, b)
        post(srv, "password/bind", {"username": "晨光", "password": NEW}, b, 400)
        c = password(srv, "login", "晨光")
        assert uid(c) == uid(b)
        post(srv, "unlink", {"provider": "google"}, c)
        assert not uid(b) and google(srv).startswith("fb_signup=")
        post(srv, "unlink", {"provider": "password"}, c, 400)
        google(srv, cookie=c)
        d = google(srv)
        post(srv, "username", {"username": "小雨"}, d)
        post(srv, "unlink", {"provider": "password"}, d)
        assert not status(srv, d)["hasPassword"] and status(srv, d)["changesLeft"] == 2
        password(srv, "login", "小雨", expected=401)
        post(srv, "password/bind", {"username": "小雨", "password": PASSWORD}, d)
        assert post(srv, "unlink", {"provider": "google"}, d)[0]["signedOut"]
        assert uid(d) is None and status(srv, password(srv, "login", "小雨"))["changesLeft"] == 2


def test_closed_signup_old_users_and_expired_proof():
    with server() as srv:
        a = password(srv, "register")
        ticket = google(srv)
        with patch.dict("os.environ", FORGEBOARD_REGISTRATION_MODE="closed"):
            password(srv, "register", "晨光", expected=403)
            post(srv, "signup/confirm", {"username": "晨光"}, ticket, 403)
            assert uid(a) == uid(password(srv, "login"))
            google(srv, cookie=a)
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            conn.execute("UPDATE sessions SET verified_at=0")
        assert uid(a) and not status(srv, a)["recentLogin"]
        post(srv, "username", {"username": "晨光"}, a, 400)
        post(srv, "unlink", {"provider": "google"}, a, 400)
        assert srv.request("GET", "/api/auth/oauth/google?bind=1", headers={"Cookie": a})[0] == 400


def test_sms_login_confirmation_binding_and_paused_fallback():
    with server() as srv, patch.object(sms_auth, "sms_configured", return_value=True), patch.object(
        sms_auth, "_call_pnvs", return_value={"Code": "OK", "Model": {"VerifyResult": "PASS"}}
    ):
        def sms(phone, cookie=""):
            data = {"phone": phone, "purpose": "bind" if cookie else "login"}
            send, _ = post(srv, "sms/send", data, cookie)
            data.update(challengeId=send["challengeId"], code="000000")
            _, session = post(srv, "sms/verify", data, cookie)
            post(srv, "sms/verify", data, cookie, 400)
            return session
        ticket = sms("13900000001")
        _, a = post(srv, "signup/confirm", {"username": "手机用户"}, ticket)
        assert status(srv, a)["identities"][0]["label"] == "139****0001"
        b = password(srv, "register")
        sms("13900000002", b)
        with patch.object(sms_auth, "sms_paused", return_value=True):
            post(srv, "unlink", {"provider": "password"}, b, 400)
        post(srv, "unlink", {"provider": "phone"}, b)
        assert not status(srv, b)["identities"]


def test_login_attempts_throttled_and_legacy_user_first_name_is_free():
    with server() as srv:
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            user = db.create_user(conn, db.new_user_id(), "someone@example.org")
            db.bind_identity(conn, "google", "user", user)
        a = google(srv)
        assert status(srv, a)["autoName"] and "@" not in status(srv, a)["username"]
        post(srv, "password/bind", {"username": "老用户", "password": NEW}, a)
        assert uid(a) == user and status(srv, a)["changesLeft"] == 3
        for i in range(12):
            password(srv, "login", "老用户", expected=401)
        password(srv, "login", "老用户", expected=429)



def test_device_grant_binding_and_session_switch():
    with server() as srv, patch.dict("os.environ", XHS_OAUTH_APP_ID="test", XHS_OAUTH_APP_SECRET="test"), patch.object(
        oauth_xiaohongshu, "_post_json", side_effect=lambda path, data: (
            {"device_code": "example", "verification_uri": "https://example.org"}
            if path == "/oauth2/device/authorize" else {"open_id": "test-user"})):
        a = password(srv, "register")
        b = password(srv, "register", "新用户")
        for session, expected in [(b, 400), (a, 200)]:
            start, nonce = post(srv, "oauth/xiaohongshu/start", {"purpose": "bind"}, a)
            path = "/api/auth/oauth/xiaohongshu/poll?pollId=" + start["pollId"]
            headers = {"Cookie": nonce + "; " + session}
            assert srv.request("GET", path, headers=headers)[0] == expected
            assert srv.request("GET", path, headers=headers)[1]["state"] == "expired"
        assert not status(srv, b)["identities"]
        start, nonce = post(srv, "oauth/xiaohongshu/start", {})
        _, h, _ = srv.raw("GET", "/api/auth/oauth/xiaohongshu/poll?pollId=" + start["pollId"],
                          headers={"Cookie": nonce})
        session = {k.lower(): v for k, v in h.items()}["set-cookie"].split(";")[0]
        assert uid(a) == uid(session)


def test_signup_expiry_and_name_race():
    with server() as srv:
        ticket = google(srv)
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            conn.execute("UPDATE pending_signups SET expires=0")
        post(srv, "signup/confirm", {"username": "晨光"}, ticket, 400)
        a = password(srv, "register")
        for name in ("甲甲", "乙乙"):
            post(srv, "username", {"username": name}, a)
        with ThreadPoolExecutor(2) as pool:
            def rename(name):
                return srv.request("POST", "/api/auth/username", {"username": name}, {"Cookie": a})[0]
            assert sorted(pool.map(rename, ["丙丙", "丁丁"])) == [200, 400]
        assert status(srv, a)["changesLeft"] == 0


def test_multiple_legacy_bindings_are_unlinked_individually():
    with server() as srv:
        a = password(srv, "register")
        user = uid(a)
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            db.bind_identity(conn, "google", "first", user, "first@example.org")
            db.bind_identity(conn, "google", "second", user, "second@example.org")
        rows = status(srv, a)["identities"]
        first = next(r for r in rows if r["label"] == "first@example.org")
        post(srv, "unlink", {"provider": "google"}, a, 400)
        request = {"provider": "google", "bindingId": first["bindingId"]}
        post(srv, "unlink", request, a)
        post(srv, "unlink", request, a, 400)
        assert [r["label"] for r in status(srv, a)["identities"]] == ["second@example.org"]


def test_verified_email_matching_stops_after_explicit_unlink():
    with server() as srv:
        ticket = google(srv)
        _, a = post(srv, "signup/confirm", {"username": "晨光"}, ticket)
        user = uid(a)
        with closing(db.connect(models.DB_PATH)) as conn:
            assert oauth.match_email(conn, "test@example.org", True) == user
        post(srv, "password/bind", {"username": "晨光", "password": PASSWORD}, a)
        post(srv, "unlink", {"provider": "google"}, a)
        with closing(db.connect(models.DB_PATH)) as conn:
            assert oauth.match_email(conn, "test@example.org", True) is None


def test_closed_site_rejects_signup_and_keeps_existing_password_binding():
    with server() as srv:
        ticket = google(srv)
        _, a = post(srv, "signup/confirm", {"username": "小雨"}, ticket)
        with patch.dict("os.environ", FORGEBOARD_REGISTRATION_MODE="closed"):
            post(srv, "password/bind", {"username": "小雨", "password": PASSWORD}, a)
            assert uid(a) == uid(password(srv, "login", "小雨"))
            assert status(srv, "")["registrationMode"] == "closed"


def test_random_name_persists_first_customization_free_and_collision_retries():
    with server() as srv:
        password(srv, "register", "坚持运动吧_0001")
        ticket = google(srv)
        with patch.object(accounts.secrets, "choice", return_value="坚持运动吧"), patch.object(
            accounts.secrets, "randbelow", side_effect=[1, 2, 3, 4]):
            _, session = post(srv, "signup/confirm", {"username": ""}, ticket)
        info = status(srv, session)
        assert info["autoName"] and info["username"] == "坚持运动吧_0003"
        assert info["avatarStyle"] == 4
        assert status(srv, google(srv))["username"] == info["username"]
        post(srv, "username", {"username": "小小运动家"}, session)
        saved = status(srv, session)
        assert not saved["autoName"] and saved["changesLeft"] == 3
        assert saved["avatarStyle"] == 4
        post(srv, "username", {"username": "明天来练"}, session)
        assert status(srv, session)["changesLeft"] == 2


def test_upload_is_private_resized_and_reset_keeps_style():
    from base64 import b64decode
    from http.client import HTTPConnection
    from io import BytesIO
    from pathlib import Path
    from PIL import Image
    from app import avatars

    with server() as srv:
        a = password(srv, "register")
        b = password(srv, "register", "小鱼")
        initial = status(srv, a)
        def upload(content, cookie):
            client = HTTPConnection("127.0.0.1", srv.port)
            try:
                client.request("POST", "/api/auth/avatar", content, {
                    "Content-Type": "application/octet-stream", "Cookie": cookie})
                response = client.getresponse()
                response.read()
                return response.status
            finally:
                client.close()
        png = (Path(__file__).resolve().parents[1] / "app/static/dailyfit-share.png").read_bytes()
        assert upload(png, "") == 401
        assert upload(b"<svg/>", a) == 400
        with patch.object(avatars, "MAX_BYTES", 128):
            assert upload(b"x" * 129, a) == 413
        assert upload(png, a) == 200
        with Image.open(BytesIO(b64decode(status(srv, a)["avatar"]))) as picture:
            assert picture.format == "JPEG" and picture.size == (256, 256) and not picture.getexif()
        assert status(srv, b)["avatar"] is None
        assert status(srv, password(srv, "login"))["avatar"] == status(srv, a)["avatar"]
        post(srv, "avatar/reset", {}, a)
        saved = status(srv, a)
        assert saved["avatar"] is None and saved["avatarStyle"] == initial["avatarStyle"]
        assert saved["changesLeft"] == 3


def test_wechat_and_github_bind_login_unlink():
    from app import oauth_wechat, oauth_github
    from tests.test_github_oauth import _both_env

    with server() as srv, _both_env(), patch.dict(
        "os.environ", WECHAT_OAUTH_APP_ID="fake", WECHAT_OAUTH_APP_SECRET="test",
        WECHAT_OAUTH_REDIRECT_URI="https://example.org/callback",
    ):
        a = password(srv, "register")
        for channel, module, response in (
            ("wechat", oauth_wechat, {"openid": "example"}),
            ("github", oauth_github, {"access_token": "example"}),
        ):
            for bind in (True, False):
                path = "/api/auth/oauth/" + channel + ("?bind=1" if bind else "")
                code, h, _ = srv.raw("GET", path, headers={"Cookie": a} if bind else {})
                assert code == 302
                nonce = {k.lower(): v for k, v in h.items()}["set-cookie"].split(";")[0]
                callback = f"/api/auth/callback/{channel}?code=example&state={nonce.split('=')[1]}"
                with patch.object(module, "fetch_token", return_value=response), patch.object(
                    oauth_github, "fetch_user", return_value={"id": 9090}
                ), patch.object(oauth_github, "fetch_emails", return_value=[]):
                    code, h, raw = srv.raw("GET", callback, headers={"Cookie": nonce + ("; " + a if bind else "")})
                assert code == 302, raw
                if not bind:
                    cookie = {k.lower(): v for k, v in h.items()}["set-cookie"].split(";")[0]
                    assert uid(a) == uid(cookie)
            post(srv, "unlink", {"provider": channel}, a)
            assert not status(srv, a)["identities"]


def test_v3_upgrade_keeps_legacy_session_and_lazy_profile():
    with server() as srv:
        user = models.owner_user_id()
        session = auth.create_session(user)
        with closing(db.connect(models.DB_PATH)) as conn, conn:
            for table in ("account_names", "unlinked_providers", "auth_attempts", "pending_signups"):
                conn.execute(f"DROP TABLE {table}")
            conn.execute("ALTER TABLE sessions DROP COLUMN method")
            conn.execute("ALTER TABLE sessions DROP COLUMN verified_at")
            conn.execute("PRAGMA user_version=3")
        a = status(srv, "fb_session=" + session)
        b = status(srv, "fb_session=" + session)
        assert a["autoName"] and a["username"] == b["username"]
        assert a["avatarStyle"] == b["avatarStyle"] and not a["recentLogin"]
        assert auth.session_user(session) == user
        assert models.load_store(user)["library"]["videos"]
