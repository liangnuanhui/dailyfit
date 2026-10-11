"""P9-D：v9 之前的日记录字段只许迁移碰（P9 spec §7 P9-D 行，`docs/plans/2026-10-11-p9d-plan.md`）。

`app/plan.LEGACY_DAY_KEYS`（`status` / `restReason` / `courseCount` / `mainOverrideVideoId` /
`takesTurn` / `settled`）和加练上的 `takesTurn` 是 v9 之前的形状。读它们的只许是冻结的旧引擎
（`app/legacy_schedule.py`、`app/legacy_tracks.py`）和迁移（`app/migrations.py`）。别处同名的键
只有三种合法来源，按变量名认：

* `data`：`PATCH /api/days/{date}` 的请求体（字段名沿用旧名，handler 把它翻译成 `plan`）；
* `plan` / `settled` / `plan_of(...)`：v9 的 `plan`（`plan.settled`、休息日的 `plan.restReason`）；
* `row`：API 输出的日历行（行上的 `status` / `restReason` / `settled`）。

加练上的 `takesTurn` 只许被摘掉（`pop("takesTurn", None)`，P9 裁定 D5）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from app.plan import LEGACY_DAY_KEYS

ROOT = Path(__file__).resolve().parents[1]
MIGRATION_ONLY = {"legacy_schedule.py", "legacy_tracks.py", "migrations.py"}
ALLOWED_RECEIVERS = {"data", "plan", "settled", "row"}


def _key_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in LEGACY_DAY_KEYS:
        return node.value
    return None


def _receiver_ok(node: ast.AST) -> bool:
    if isinstance(node, ast.BoolOp) and node.values:  # `(plan_of(day) or {})`
        node = node.values[0]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id == "plan_of"
    return isinstance(node, ast.Name) and node.id in ALLOWED_RECEIVERS


def test_no_app_module_outside_the_migration_reads_a_legacy_day_key():
    offenders = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path.name in MIGRATION_ONLY:
            continue
        rel = str(path.relative_to(ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript):
                key = _key_of(node.slice)
                if key and not _receiver_ok(node.value):
                    offenders.append(f"{rel}:{node.lineno} [{key!r}]")
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in ("get", "pop", "setdefault") and node.args):
                key = _key_of(node.args[0])
                if not key:
                    continue
                if key == "takesTurn" and node.func.attr == "pop":
                    continue  # 摘掉客户端发回来的旧字段（P9 裁定 D5）
                if not _receiver_ok(node.func.value):
                    offenders.append(f"{rel}:{node.lineno} .{node.func.attr}({key!r})")
    assert offenders == [], offenders


def test_takes_turn_appears_in_app_code_only_to_be_stripped():
    offenders = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path.name in MIGRATION_ONLY or path.name == "plan.py":
            continue
        rel = str(path.relative_to(ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        stripped = set()
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "pop" and node.args):
                stripped.add(id(node.args[0]))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and node.value == "takesTurn"
                    and id(node) not in stripped):
                offenders.append(f"{rel}:{node.lineno}")
    assert offenders == [], offenders


def test_the_frontend_reads_no_legacy_day_field():
    """前端只认 v9 的行（`kind`）和 `plan`。`courseCount` / `mainOverrideVideoId` 只作为 PATCH 请求体
    的键发出去（`{ courseCount: n }`），不从任何对象上读；休息日只看 `kind`，不再拿行的
    `status` 当后备。"""
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "takesTurn" not in js
    assert re.findall(r"\.(?:courseCount|mainOverrideVideoId)\b", js) == []
    assert re.findall(r"\.status\s*===\s*\"rest\"", js) == []
