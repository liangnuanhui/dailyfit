"""FastAPI 实例：异常处理器、响应头、静态文件、router 装配点。

spec §8（错误映射）、§9（静态文件）、§11（不加 CORS）。

五个 router 在下面装配。第二段（下）删掉 `app/server.py` 之后，**这里是唯一的
HTTP 外壳**——下文引用的 `app/server.py:NNN` 全是搬过来时的出处，不是活代码。

--------------------------------------------------------------------------
## handler 一律写普通 `def`，不写 `async def`

底下全是阻塞调用：yt-dlp 子进程（最长 120s）、`urllib` 往返、`sqlite3`。
普通 `def` 走 anyio 线程池，语义和现在的 `ThreadingHTTPServer` 一致；
写成 `async def` 会把整个事件循环卡死，一次导入让全站转圈。
**这条不是风格偏好。** 见 spec §10。

## wire contract 一个字节都不许变

`app/static/app.js:222` 对所有非 2xx 读的是 `data.error`；`:217` 靠
`data.authRequired` 决定弹不弹登录框。所以每个错误响应都必须是
`{"error": "..."}`，401 还必须带 `authRequired: true`。
FastAPI 的默认行为**两条都不满足**（`{"detail": ...}` / 422），
所以下面每个 handler 都是必须的，不是可选的。
"""

from __future__ import annotations

import hashlib

import mimetypes
import traceback
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import avatars, i18n
from app.api.deps import unlocked
from app.days_ops import DuplicateExtra
from app.agent_service import TrainingError
from app.models import UnknownUserError
from app.providers import ParseError
from app.settle import SettledDayError

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Dev: avoid sticky cached JS/CSS while iterating（照搬 `app/server.py:637`）
NO_STORE_SUFFIXES = {".js", ".css", ".html", ".json"}


# ---------------------------------------------------------------------------
# 响应工具
# ---------------------------------------------------------------------------


def json_error(code: int, payload: dict[str, Any]) -> JSONResponse:
    """错误响应。`Cache-Control` 在这里显式写死，不指望中间件——

    `Exception` 的处理器跑在 `ServerErrorMiddleware` 里，那是中间件栈的**最外层**，
    在用户中间件**外面**，所以 500 的响应根本不经过下面那个中间件。
    """
    return JSONResponse(payload, status_code=code, headers={"Cache-Control": "no-store"})


class NoStoreAPI:
    """所有 `/api/*` 响应带 `Cache-Control: no-store`。

    今天 `json_response`（`app/server.py:121`）是无条件加的，前端拿到的每份
    state 都必须是新的。写成裸 ASGI 中间件而不是 `BaseHTTPMiddleware`：后者会把
    响应体拆成流再拼回去，对这里想要的「只改一个响应头」是纯粹的额外风险。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return

        # 原始图片请求在 FastAPI 缓冲请求体前校验长度，拒绝未知大小的分块上传。
        if scope["path"].rstrip("/") == "/api/auth/avatar" and scope["method"] == "POST":
            size = dict(scope["headers"]).get(b"content-length", b"")
            if not size.isdigit() or len(size) > 8 or int(size) > avatars.MAX_BYTES:
                await json_error(413, {"error": "头像文件不能超过 5 MB"})(scope, receive, send)
                return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).setdefault("cache-control", "no-store")
            await send(message)

        await self.app(scope, receive, send_wrapper)


app = FastAPI(
    title="ForgeBoard",
    # §11：不加 CORSMiddleware。现在的 do_OPTIONS 回的是
    # `Allow-Origin: *` + `Allow-Credentials: true`，这个组合浏览器本来就拒收；
    # 应用在 Caddy 后面是同源的，前端 fetch 用 `credentials: "same-origin"`
    # （app/static/app.js:212）。那段是死代码，直接删。
)
app.add_middleware(NoStoreAPI)


# ---------------------------------------------------------------------------
# 异常处理器（spec §8）
# ---------------------------------------------------------------------------


@app.exception_handler(UnknownUserError)
async def _unknown_user(request: Request, exc: UnknownUserError) -> Response:
    """作用域指向一个库里没有的用户 → **404，不是 403**。

    403 会告诉对方「这东西确实存在，只是不归你」——那本身就是一次泄露。404 让
    「不归我」和「压根没有」从外面看完全一样。文案也和别处的 404 逐字相同
    （`app/server.py:287`、`:621` 的 `not found`），不透露多一个字。

    `UnknownUserError` 是 `LookupError` 的子类，不是 `ValueError`，所以不会被
    下面那条 400 抢走。
    """
    return json_error(404, {"error": "not found"})


@app.exception_handler(TrainingError)
async def _training_error(request: Request, exc: TrainingError) -> Response:
    return json_error(exc.status, {"error": str(exc)})


@app.exception_handler(ParseError)
async def _parse_error(request: Request, exc: ParseError) -> Response:
    return json_error(400, {"error": str(exc)})


@app.exception_handler(DuplicateExtra)
async def _duplicate_extra(request: Request, exc: DuplicateExtra) -> Response:
    # `DuplicateExtra` 是 `ValueError` 的子类，所以这条**必须**单独注册：
    # starlette 按 `type(exc).__mro__` 找处理器，注册了才轮得到 409。
    return json_error(409, {"error": str(exc)})


@app.exception_handler(SettledDayError)
async def _settled_day(request: Request, exc: SettledDayError) -> Response:
    """已经过去（固定下来）的日子上做计划类操作 → 409（P5 spec §6）。

    界面对已固定的日子根本不渲染这些按钮，走到这里的是绕过界面的调用。
    """
    return json_error(409, {"error": str(exc)})


@app.exception_handler(ValueError)
async def _value_error(request: Request, exc: ValueError) -> Response:
    return json_error(400, {"error": str(exc)})


@app.exception_handler(StarletteHTTPException)
async def _http_exception(request: Request, exc: StarletteHTTPException) -> Response:
    """dict 型 detail **原样铺平**，不包进 `{"detail": ...}`。

    401 必须出来是 `{"error": "未登录", "authRequired": true}` —— 前端
    `app/static/app.js:217` 读的就是这两个键。
    """
    detail = exc.detail
    if isinstance(detail, dict):
        return json_error(exc.status_code, detail)
    text = str(detail)
    if exc.status_code == 404 and text == "Not Found":
        # starlette 的默认文案；现有 wire 上是小写的 "not found"
        # （`app/server.py:287`、`:621`）。
        text = "not found"
    return json_error(exc.status_code, {"error": text})


# pydantic 的错误类型 → 中文。不追求和现有文案逐字相同，但必须是中文、
# 必须在 `error` 键里、必须是 400（spec §8 最后一行）。
_VALIDATION_TEXT = {
    "missing": "缺少必填字段",
    "extra_forbidden": "不认识的字段",
    "json_invalid": "请求体不是合法 JSON",
    "int_parsing": "需要是整数",
    "int_type": "需要是整数",
    "float_parsing": "需要是数字",
    "string_type": "需要是字符串",
    "bool_parsing": "需要是 true 或 false",
    "bool_type": "需要是 true 或 false",
    "list_type": "需要是数组",
    "dict_type": "需要是对象",
    "model_attributes_type": "需要是对象",
}


def _validation_message(err: dict[str, Any]) -> str:
    """一条 pydantic 错误 → 一句人话。"""
    loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path")]
    field = ".".join(loc)
    kind = err.get("type", "")
    ctx = err.get("ctx") or {}

    if kind == "value_error":
        # 我们自己抛的 ValueError（比如 parse_iso_date 的「日期格式不对」）。
        # pydantic 会加一个 "Value error, " 前缀，剥掉它就是原来的中文。
        text = str(err.get("msg", "")).removeprefix("Value error, ")
    elif kind in ("greater_than_equal", "greater_than"):
        text = f"不能小于 {ctx.get('ge', ctx.get('gt'))}"
    elif kind in ("less_than_equal", "less_than"):
        text = f"不能大于 {ctx.get('le', ctx.get('lt'))}"
    else:
        text = _VALIDATION_TEXT.get(kind) or str(err.get("msg", "请求内容不合法"))

    return f"{field} {text}".strip() if field else text


@app.exception_handler(RequestValidationError)
async def _request_validation(request: Request, exc: RequestValidationError) -> Response:
    """**400，不是 422；`error`，不是 `detail`。**

    FastAPI 默认回 `422 {"detail": [...]}`，前端 `data.error` 是 undefined，
    用户看到的会是 `"Unprocessable Content"` 而不是中文提示。
    """
    errors = exc.errors()
    message = _validation_message(errors[0]) if errors else "请求内容不合法"
    return json_error(400, {"error": message})


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception) -> Response:
    """500 + 照样打 traceback（`app/server.py:216`、`:230`、`:240`）。

    用 `print_exception` 而不是 `print_exc()`：后者读的是**当前线程**的
    `sys.exc_info()`，而 starlette 的 sync 处理器会被丢进线程池执行，
    在那种情况下 `print_exc()` 只会打出 `NoneType: None`。
    """
    traceback.print_exception(type(exc), exc, exc.__traceback__)
    return json_error(500, {"error": str(exc)})


# ---------------------------------------------------------------------------
# router 装配（spec §4）
# ---------------------------------------------------------------------------
#
# **必须挂在下面那条裸路径兜底之前。** `@app.get("/{rel:path}")` 会吃掉一切，
# 包括所有 `/api/*` 的 404 —— 注册晚了，`GET /api/state` 会去 static 目录里找
# 一个叫 `api/state` 的文件，而不是进 router。spec §5 第 4 行、§15。

from app.api import auth as auth_routes  # noqa: E402
from app.api import accounts, days, exercises, integrations, library, mcp, metrics, plan, starters, state  # noqa: E402

app.include_router(auth_routes.router)
app.include_router(accounts.router)
app.include_router(state.router)
app.include_router(days.router)
app.include_router(library.router)
app.include_router(plan.router)
app.include_router(metrics.router)
app.include_router(starters.public_router)
app.include_router(starters.authed_router)
app.include_router(exercises.router)
app.include_router(integrations.router)
app.include_router(mcp.router)


# ---------------------------------------------------------------------------
# 静态文件（spec §9）
# ---------------------------------------------------------------------------


def _static_headers(path: Path, response: Response) -> None:
    """MIME 覆盖 + no-store，照搬 `app/server.py:624-639`。"""
    if path.suffix == ".js":
        response.headers["Content-Type"] = "application/javascript; charset=utf-8"
    elif path.suffix == ".css":
        response.headers["Content-Type"] = "text/css; charset=utf-8"
    elif path.suffix == ".html":
        response.headers["Content-Type"] = "text/html; charset=utf-8"
    if path.suffix in NO_STORE_SUFFIXES:
        response.headers["Cache-Control"] = "no-store"


class ForgeBoardStatic(StaticFiles):
    """`StaticFiles` + 我们原来的 MIME 覆盖和 no-store。"""

    def file_response(self, full_path, stat_result, scope, status_code=200):  # type: ignore[override]
        response = super().file_response(full_path, stat_result, scope, status_code)
        _static_headers(Path(full_path), response)
        return response


def serve_html_page(
    page: str,
    request: Request | None = None,
    path_locale: str | None = None,
) -> Response:
    """Serve a public HTML page with hreflang tags and optional URL-prefix localization."""
    root = STATIC_DIR.resolve()
    target = (root / page).resolve()
    if not target.is_relative_to(root):
        return json_error(403, {"error": "forbidden"})
    if not target.is_file():
        return json_error(404, {"error": "not found"})

    raw_html = target.read_text(encoding="utf-8")
    detected = (
        i18n.extract_headers_locale(request.headers, request.cookies)
        if request is not None
        else i18n.DEFAULT_LOCALE
    )
    active = path_locale if path_locale in i18n.SUPPORTED_LOCALES else detected
    html = i18n.localize_html(
        raw_html,
        page=page,
        locale=active,
        detected_locale=detected,
        explicit_prefix=path_locale in i18n.SUPPORTED_LOCALES,
    )
    etag = f'"{hashlib.md5(html.encode("utf-8")).hexdigest()}"'
    response = HTMLResponse(
        html,
        headers={"Cache-Control": "no-store", "Vary": "Accept-Language", "ETag": etag},
    )
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    return response


def serve_static(rel: str, request: Request | None = None) -> Response:
    """Serve `rel` from STATIC_DIR. `..` never escapes it.

    A prefix string compare would also accept a sibling like `static-evil/`,
    so containment is checked on the resolved path itself.
    （照搬 `app/server.py:609-622`：逃逸 → 403，不是文件 → 404。）
    """
    rel = rel or "index.html"
    clean_rel = rel.lstrip("/")
    if clean_rel in i18n.HTML_PAGES:
        return serve_html_page(clean_rel, request=request, path_locale=None)
    root = STATIC_DIR.resolve()
    target = (root / clean_rel).resolve()
    if not target.is_relative_to(root):
        return json_error(403, {"error": "forbidden"})
    if not target.is_file():
        return json_error(404, {"error": "not found"})
    ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    response = FileResponse(target, media_type=ctype)
    _static_headers(target, response)
    return response


STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", ForgeBoardStatic(directory=STATIC_DIR), name="static")


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def index(request: Request) -> Response:
    """spec §5 第 1/2 行：**无锁**。

    `@unlocked` 在这里是**签字**，不是装饰：静态文件必须留在锁外，否则一次长导入
    能让页面本身都打不开（`app/server.py:198-199`）。打上标记，§13.3 那条「遍历
    所有路由、每条都要有锁形态」的断言才盖得住这两行。
    """
    return serve_html_page("index.html", request=request, path_locale=None)


@app.api_route("/en", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/en/", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def index_en(request: Request) -> Response:
    """English home route (/en/)."""
    return serve_html_page("index.html", request=request, path_locale="en")


@app.api_route("/zh", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/zh/", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def index_zh(request: Request) -> Response:
    """Chinese home route (/zh/)."""
    return serve_html_page("index.html", request=request, path_locale="zh")


@app.api_route("/demo", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/demo/", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def demo_index(request: Request) -> Response:
    """Direct interactive demo route (/demo)."""
    locale = i18n.extract_headers_locale(request.headers, request.cookies)
    return serve_html_page("index.html", request=request, path_locale=locale)


@app.api_route("/en/demo", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/en/demo/", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def demo_en(request: Request) -> Response:
    """Localized English interactive demo route (/en/demo)."""
    return serve_html_page("index.html", request=request, path_locale="en")


@app.api_route("/zh/demo", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/zh/demo/", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def demo_zh(request: Request) -> Response:
    """Localized Chinese interactive demo route (/zh/demo)."""
    return serve_html_page("index.html", request=request, path_locale="zh")


@app.api_route("/en/{page}", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def page_en(page: str, request: Request) -> Response:
    """Localized English public pages (/en/about.html, /en/week.html, etc.)."""
    if page not in i18n.HTML_PAGES:
        return json_error(404, {"error": "not found"})
    return serve_html_page(page, request=request, path_locale="en")


@app.api_route("/zh/{page}", methods=["GET", "HEAD"], include_in_schema=False)
@unlocked
def page_zh(page: str, request: Request) -> Response:
    """Localized Chinese public pages (/zh/about.html, /zh/week.html, etc.)."""
    if page not in i18n.HTML_PAGES:
        return json_error(404, {"error": "not found"})
    return serve_html_page(page, request=request, path_locale="zh")


@app.get("/{rel:path}", include_in_schema=False)
@app.head("/{rel}", include_in_schema=False)
@unlocked
def bare_asset(rel: str, request: Request) -> Response:
    """裸路径兜底（`/favicon.svg`、`/app.js`）—— **必须是最后注册的路由**。

    它匹配一切。任何注册在它后面的路由都永远收不到请求，而所有 `/api/*` 的 404
    也会变成「static 目录里找不到这个文件」。位置就是行为，别挪。
    """
    return serve_static(rel, request=request)
