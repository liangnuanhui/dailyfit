"""Optional cloud sync of data/store.json via GitHub Contents API."""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from typing import Any


class SyncError(Exception):
    pass


def sync_configured() -> bool:
    return bool(
        os.environ.get("GITHUB_TOKEN", "").strip()
        and os.environ.get("GITHUB_REPO", "").strip()
    )


def _cfg() -> dict[str, str]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPO", "").strip()  # owner/name
    path = os.environ.get("GITHUB_STORE_PATH", "data/store.json").strip()
    branch = os.environ.get("GITHUB_BRANCH", "main").strip()
    if not token or not repo:
        raise SyncError("未配置 GITHUB_TOKEN / GITHUB_REPO")
    return {"token": token, "repo": repo, "path": path, "branch": branch}


def status() -> dict[str, Any]:
    return {
        "configured": sync_configured(),
        "repo": os.environ.get("GITHUB_REPO", "") or None,
        "path": os.environ.get("GITHUB_STORE_PATH", "data/store.json"),
        "branch": os.environ.get("GITHUB_BRANCH", "main"),
    }


def _request(method: str, url: str, token: str, body: dict | None = None) -> dict[str, Any]:
    data = None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ForgeBoard-Sync",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise SyncError(f"GitHub API {e.code}: {err_body[:400]}") from e
    except urllib.error.URLError as e:
        raise SyncError(f"网络错误: {e}") from e


def pull_store() -> dict[str, Any]:
    """Download store JSON from GitHub. Returns parsed store dict."""
    c = _cfg()
    url = (
        f"https://api.github.com/repos/{c['repo']}/contents/{c['path']}"
        f"?ref={c['branch']}"
    )
    meta = _request("GET", url, c["token"])
    content_b64 = meta.get("content") or ""
    content_b64 = content_b64.replace("\n", "")
    try:
        text = base64.b64decode(content_b64).decode("utf-8")
        store = json.loads(text)
    except (ValueError, json.JSONDecodeError) as e:
        raise SyncError(f"远端 store 不是合法 JSON: {e}") from e
    if not isinstance(store, dict) or "tracks" not in store:
        raise SyncError("远端 JSON 缺少 tracks，拒绝覆盖")
    return store


def push_store(store: dict[str, Any], message: str | None = None) -> dict[str, Any]:
    """Upload store JSON to GitHub. Returns API response summary."""
    c = _cfg()
    url = f"https://api.github.com/repos/{c['repo']}/contents/{c['path']}"
    sha = None
    try:
        meta = _request("GET", url + f"?ref={c['branch']}", c["token"])
        sha = meta.get("sha")
    except SyncError as e:
        if "404" not in str(e):
            raise

    # 这一行复制了镜像的序列化格式（ensure_ascii=False, indent=2, 尾部 "\n"）——
    # 和 models._mirror_bytes 必须保持一致，否则 push 上去的 JSON 与 data/store.json
    # 会静默分叉（同样的 store 却是不同的字节，diff 全是噪音）。改那边记得改这边。
    raw = json.dumps(store, ensure_ascii=False, indent=2) + "\n"
    b64 = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    body: dict[str, Any] = {
        "message": message or "chore: sync ForgeBoard store.json",
        "content": b64,
        "branch": c["branch"],
    }
    if sha:
        body["sha"] = sha
    result = _request("PUT", url, c["token"], body)
    return {
        "ok": True,
        "commit": (result.get("commit") or {}).get("sha"),
        "path": c["path"],
        "repo": c["repo"],
    }
