"""Run every tests/test_*.py. Plain functions named test_*, no framework.

    python3 -m tests.run          # all suites
    python3 -m tests.run swap     # only suites whose name contains "swap"

Exit code 1 on the first failure count > 0, so CI can gate a deploy on it.
"""

from __future__ import annotations

import importlib
import sys
import traceback
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent


def suites(filters: list[str]) -> list[str]:
    names = sorted(p.stem for p in TESTS_DIR.glob("test_*.py"))
    if not filters:
        return names
    return [n for n in names if any(f in n for f in filters)]


def main(argv: list[str]) -> int:
    passed = 0
    failures: list[tuple[str, str]] = []

    for suite in suites(argv):
        module = importlib.import_module(f"tests.{suite}")
        for name in sorted(dir(module)):
            if not name.startswith("test_"):
                continue
            fn = getattr(module, name)
            if not callable(fn):
                continue
            label = f"{suite}.{name}"
            try:
                fn()
            except Exception:
                failures.append((label, traceback.format_exc()))
                print(f"FAIL {label}")
            else:
                passed += 1
                print(f"ok   {label}")

    print(f"\n{passed} passed, {len(failures)} failed")
    for label, tb in failures:
        print(f"\n--- {label} ---\n{tb}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
