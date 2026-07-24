"""Dev auto-reloader (stdlib only). Watches .py under app/ and restarts the server."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent

# Child runs the real server without nesting reloaders
CHILD_ENV_FLAG = "FORGEBOARD_RELOAD_CHILD"
POLL_SEC = 0.4


def _iter_watch_files(roots: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            files.append(root)
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            # Python sources + static frontend for full-stack dev refresh signal
            if p.suffix in {".py", ".js", ".css", ".html"}:
                # skip bytecode / caches
                if "__pycache__" in p.parts or p.suffix == ".pyc":
                    continue
                files.append(p)
    return files


def snapshot(files: list[Path]) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in files:
        try:
            out[str(p)] = p.stat().st_mtime_ns
        except OSError:
            continue
    return out


def wait_for_change(files: list[Path], baseline: dict[str, float]) -> str | None:
    """Block until a watched file changes. Returns changed path or None on interrupt."""
    while True:
        time.sleep(POLL_SEC)
        current = snapshot(files)
        # new / deleted / mtime
        if set(current) != set(baseline):
            added = set(current) - set(baseline)
            removed = set(baseline) - set(current)
            if added:
                return next(iter(added))
            if removed:
                return next(iter(removed))
        for path, mtime in current.items():
            if baseline.get(path) != mtime:
                return path


def reload_enabled(argv: list[str] | None = None) -> bool:
    argv = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get(CHILD_ENV_FLAG) == "1":
        return False
    if "--no-reload" in argv:
        return False
    if "--reload" in argv:
        return True
    env = os.environ.get("FORGEBOARD_RELOAD", "1").strip().lower()
    return env not in {"0", "false", "no", "off"}


def _child_command() -> list[str]:
    # Run server module as child; strip reloader flags
    return [sys.executable, "-m", "app.server", "--no-reload"]


def run_with_reloader() -> None:
    """Parent: spawn server, watch files, restart on change."""
    watch_roots = [APP_DIR, ROOT / "scripts"]
    print(f"[reload] watching {APP_DIR.relative_to(ROOT)}/**/*.py (+ static js/css/html)")
    print("[reload] auto-restart ON  ·  disable: FORGEBOARD_RELOAD=0  or  --no-reload")

    proc: subprocess.Popen[bytes] | None = None

    def stop_child() -> None:
        nonlocal proc
        if proc is None:
            return
        if proc.poll() is not None:
            proc = None
            return
        try:
            # terminate process group if started in new session
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
            proc.wait(timeout=2)
        proc = None

    def handle_signal(signum: int, _frame: object) -> None:
        stop_child()
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        while True:
            files = _iter_watch_files(watch_roots)
            baseline = snapshot(files)
            env = os.environ.copy()
            env[CHILD_ENV_FLAG] = "1"
            env["FORGEBOARD_RELOAD"] = "0"
            print("[reload] starting server …")
            proc = subprocess.Popen(
                _child_command(),
                cwd=str(ROOT),
                env=env,
                start_new_session=True,
            )
            # Wait for file change OR child crash
            changed: str | None = None
            while True:
                if proc.poll() is not None:
                    code = proc.returncode
                    proc = None
                    print(f"[reload] server exited ({code}); restarting in 0.8s …")
                    time.sleep(0.8)
                    break
                # short poll so we notice child death quickly
                time.sleep(POLL_SEC)
                current = snapshot(files)
                if set(current) != set(baseline):
                    added = set(current) - set(baseline)
                    removed = set(baseline) - set(current)
                    changed = next(iter(added or removed), "files")
                    break
                for path, mtime in current.items():
                    if baseline.get(path) != mtime:
                        changed = path
                        break
                if changed:
                    break
                # refresh file list occasionally (new files)
                files = _iter_watch_files(watch_roots)

            if changed:
                rel = changed
                try:
                    rel = str(Path(changed).relative_to(ROOT))
                except Exception:
                    pass
                print(f"[reload] change detected: {rel}")
                stop_child()
                time.sleep(0.15)
    finally:
        stop_child()
