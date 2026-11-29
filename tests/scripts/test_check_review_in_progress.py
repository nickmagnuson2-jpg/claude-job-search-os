#!/usr/bin/env python3
"""tools/check_review_in_progress.py (staged by swarm 112926b S8): no Write/Edit inside a
checkout while a codex_verify.py review of it is running.

The tests start a real dummy `codex_verify.py` process, so the hook reads the real process
table and lsof, the same wiring it uses live. Install path:
tests/scripts/test_check_review_in_progress.py. Before install, set STAGED_HOOKS_DIR=<staging
dir> and S8_TOOLS=<worktree>/tools.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S8_TOOLS", ROOT / "tools"))
HOOK = Path(os.environ.get("STAGED_HOOKS_DIR", TOOLS)) / "check_review_in_progress.py"


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")
    (main / ".gitignore").write_text("output/\n")
    (main / "tools").mkdir()
    (main / "tools" / "x.py").write_text("x = 1\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "c")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "b", str(wt))
    fake = tmp_path / "bin" / "tools" / "codex_verify.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("import time\ntime.sleep(60)\n")
    return {"main": main.resolve(), "wt": wt.resolve(), "fake": fake}


@pytest.fixture
def review(repo):
    """Start a dummy review: review(cwd, *args) -> Popen; all are killed at teardown."""
    procs = []

    def start(cwd, *args):
        p = subprocess.Popen([sys.executable, str(repo["fake"]), "--target", "t", *args],
                             cwd=str(cwd))
        procs.append(p)
        for _ in range(50):                      # bounded wait for ps to list it
            out = subprocess.run(["ps", "-p", str(p.pid), "-o", "command="],
                                 capture_output=True, text=True).stdout
            if "codex_verify.py" in out:
                break
            time.sleep(0.05)
        return p

    yield start
    for p in procs:
        p.kill()
        p.wait()


def hook(path, tool="Write", raw=None, cwd="/"):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    payload = raw if raw is not None else json.dumps(
        {"tool_name": tool, "tool_input": {key: str(path), "content": "y"}, "cwd": str(cwd)})
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True,
                       text=True, env=env, timeout=60)
    return p.returncode, p.stderr


# ------------------------------------------------------------------ blocks (the control)

@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_blocks_an_edit_in_the_checkout_a_review_is_reading(repo, review, tool):
    p = review(repo["wt"])
    code, err = hook(repo["wt"] / "tools" / "x.py", tool=tool)
    assert code == 2, err
    assert str(p.pid) in err and str(repo["wt"]) in err


def test_blocks_a_new_file_in_a_new_directory_of_that_checkout(repo, review):
    review(repo["wt"])
    assert hook(repo["wt"] / "tools" / "new" / "deep" / "y.py")[0] == 2


def test_a_relative_path_is_resolved_against_the_session_cwd(repo, review):
    review(repo["wt"])
    assert hook("tools/x.py", cwd=repo["wt"])[0] == 2


def test_repo_root_argument_names_the_checkout(repo, review):
    review(repo["main"], "--repo-root", str(repo["wt"]))
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 2
    assert hook(repo["main"] / "tools" / "x.py")[0] == 0


# ------------------------------------------------------------------ passes (restraint)

def test_no_review_running_passes(repo):
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_a_review_of_another_checkout_does_not_block(repo, review):
    review(repo["main"])
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_gitignored_files_in_the_reviewed_checkout_pass(repo, review):
    review(repo["main"])
    assert hook(repo["main"] / "output" / "staging" / "notes.md")[0] == 0


def test_the_review_ending_lifts_the_block(repo, review):
    p = review(repo["wt"])
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 2
    p.kill()
    p.wait()
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_a_process_that_only_mentions_the_name_is_not_a_review(repo, tmp_path):
    p = subprocess.Popen(["sleep", "30", "codex_verify.py"], cwd=str(repo["wt"]))
    try:
        assert hook(repo["wt"] / "tools" / "x.py")[0] == 0
    finally:
        p.kill()
        p.wait()


def test_outside_a_checkout_other_tools_and_bad_payloads_pass(repo, review, tmp_path):
    review(repo["wt"])
    assert hook(tmp_path / "loose.txt")[0] == 0
    assert hook(repo["wt"] / "tools" / "x.py", tool="Bash")[0] == 0
    assert hook("", raw="not json")[0] == 0
