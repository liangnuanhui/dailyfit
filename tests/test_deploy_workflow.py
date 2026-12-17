"""`.github/workflows/deploy.yml` 里那几行「改错了就删掉线上数据」的断言。

CD 本身跑不进测试套件，但它有几行是**数据安全线**，而且都只是文本。P7 升 action
版本的时候顺手把它们钉住：升版本的那次 diff 应该只有三行，任何把排除项或那段
健康自检一起动掉的改动都会在这里红。

两类断言：

1. **Node 20 弃用告警**（§8 那笔债）：三个 JS action 各自钉在跑 Node 24 的大版本上。
   这张表就是那笔债的可执行版本——哪天 Node 24 也弃用了，改这里一行，
   §8 不用再记一笔。`appleboy/ssh-action` 不在表里：它是 composite action，
   没有 Node 运行时，从来不打这个告警。
2. **rsync 排除项与健康自检**：`--delete` + 少一条排除 = 线上库被删（§7「部署」）。
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import yaml

DEPLOY_YML = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "deploy.yml"


def _text() -> str:
    return DEPLOY_YML.read_text(encoding="utf-8")


def test_main_deployment_scope():
    workflow = yaml.load(_text(), Loader=yaml.BaseLoader)
    entry = yaml.load(DEPLOY_YML.with_name("main.yml").read_text(), Loader=yaml.BaseLoader)
    assert entry["on"]["push"] == {"branches": ["main"]}
    release = entry["jobs"]["release"]
    assert release["uses"] == "./.github/workflows/deploy.yml"
    assert set(release["secrets"]) == set(workflow["on"]["workflow_call"]["secrets"])
    assert "workflow_dispatch" in workflow["on"]
    jobs = workflow["jobs"]
    script = next(step["run"] for step in jobs["test"]["steps"] if step.get("id") == "changes")
    assert jobs["deploy"]["if"] == "needs.test.outputs.deploy == 'true'"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

        def decision(event, before):
            output = root / ".git" / "output"
            output.write_text("")
            env = dict(os.environ, GITHUB_EVENT_NAME=event, BEFORE=before,
                       GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=os.devnull)
            subprocess.run(["bash", "-e", "-c", script], cwd=root, env=env, check=True)
            return output.read_text().strip()

        git("init", "-q")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.org")
        git("config", "commit.gpgsign", "false")
        git("commit", "--allow-empty", "-qm", "base")
        base = git("rev-parse", "HEAD")
        (root / "docs").mkdir()
        (root / "docs/diagram.svg").touch()
        (root / "README.md").touch()
        git("add", ".")
        git("commit", "-qm", "docs")
        assert decision("push", base) == "deploy=false"
        assert decision("workflow_dispatch", "") == "deploy=true"
        assert decision("push", "0" * 40) == "deploy=true"
        docs = git("rev-parse", "HEAD")
        (root / "index.html").touch()
        git("add", ".")
        git("commit", "-qm", "site")
        assert decision("push", base) == "deploy=true"
        assert decision("push", docs) == "deploy=true"
        git("rm", "index.html")
        git("commit", "-qm", "remove site")
        assert decision("push", "HEAD^") == "deploy=true"


# action → 钉住的大版本。**升版本前先确认新版跑的是 Node 24 且输入参数没变。**
# webfactory/ssh-agent v0.9.1 → v0.10.0 是纯 node20→node24（release note 原话），
# `ssh-private-key` 等六个输入的 `action.yml` 逐字节相同——部署靠它拿私钥，
# 输入名改了就是部署当场挂掉。
NODE24_ACTIONS = {
    "actions/checkout": "v7",
    "actions/setup-python": "v7",
    "webfactory/ssh-agent": "v0.10.0",
}


def test_every_js_action_is_pinned_to_a_node24_major():
    text = _text()
    for action, want in NODE24_ACTIONS.items():
        assert f"uses: {action}@{want}" in text, f"{action} 不在 {want}"
        # 同一个 action 不许在别处还留着旧版本
        others = [
            line.strip()
            for line in text.splitlines()
            if f"{action}@" in line and f"{action}@{want}" not in line
        ]
        assert not others, others


def test_no_action_is_left_on_a_node20_era_pin():
    """把已知会打 Node 20 告警的那几个旧钉子写成黑名单，防止回退。"""
    text = _text()
    for stale in (
        "actions/checkout@v4",
        "actions/setup-python@v5",
        "webfactory/ssh-agent@v0.9.1",
    ):
        assert stale not in text, stale


def test_rsync_still_excludes_every_file_that_lives_only_on_the_vps():
    """少一条，下一次部署的 `--delete` 就把线上数据删了。

    `data/forgeboard.db*` 是事实源（含 `-wal` / `-shm`），`data/store.json` 是镜像，
    `.env` 装着 `FORGEBOARD_PASSWORD` / `YOUTUBE_API_KEY`。
    """
    text = _text()
    assert "--delete" in text, "rsync 不再 --delete 了？那这些排除项的意义要重新想"
    for pattern in (
        "--exclude '.env'",
        "--exclude '.env.*'",
        "--exclude 'data/store.json'",
        "--exclude 'data/forgeboard.db*'",
        "--exclude 'data/*.bak*'",
    ):
        assert pattern in text, pattern


def test_predeploy_snapshot_is_still_a_consistency_snapshot():
    """WAL 模式下 `cp -a` 不是一致性快照（§8 那笔已还的债）。"""
    text = _text()
    assert "sqlite3 data/forgeboard.db \".backup" in text
    assert "::warning::" in text, "失败必须出声，不能被 `|| true` 吞掉"


def test_health_check_still_polls_for_thirty_seconds():
    """固定 sleep 3 秒 + 探测一次曾经误报过一次部署失败（2026-09-17）。"""
    text = _text()
    assert "for i in $(seq 0 29); do" in text
    assert "--max-time 2 http://127.0.0.1:8765/api/auth/status" in text
    assert "healthy after ${i}s" in text
