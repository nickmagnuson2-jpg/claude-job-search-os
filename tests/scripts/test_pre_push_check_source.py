"""The real tools/hooks/pre-push takes its checks from the commit origin/main.

Until 2026-12-24 it ran the files of the checkout the push started in, so a checkout that had
weakened a check was judged by its own weakened check. Each test builds a throwaway repo with
this checkout's tools and a linked worktree, and feeds the hook the stdin git hands it.

Fixture names are invented placeholders: this file is a public artifact.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SRC / "tools"))
import suite_record as sr  # noqa: E402

PUBLIC_URL = "git@github.com:example/claude-job-search-os.git"
ALWAYS_PASSES = "import sys\nsys.exit(0)\n"
CHECKS = ("prepush_pii_guard.py", "cross_model_gate.py", "suite_record.py")


def git(cwd: Path, *a: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *a],
                          cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def commit(cwd: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (cwd / rel).write_text(text, encoding="utf-8")
    git(cwd, "add", "-A")
    git(cwd, "commit", "-qm", "work")
    return git(cwd, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    """(main checkout, linked worktree on branch `work`, base sha); origin/main = base."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / "tools" / "hooks").mkdir(parents=True)
    for f in (SRC / "tools").glob("*.py"):
        shutil.copy2(f, main / "tools" / f.name)
    (main / ".gitignore").write_text("tools/.*\n__pycache__/\n")
    (main / "notes.md").write_text("start\n")
    git(main, "init", "-q", "-b", "main")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "base")
    base = git(main, "rev-parse", "HEAD")
    git(main, "update-ref", "refs/remotes/origin/main", base)
    (main / "tools" / ".pii-denylist.txt").write_text("# fixture\nZorptech\n")
    git(main, "worktree", "add", "-q", "-b", "work", str(wt), base)
    return main, wt, base


def records(main: Path, base: str, tip: str) -> None:
    """The three records of a tip that went through every step: audit, review, suite."""
    tree = git(main, "rev-parse", f"{tip}^{{tree}}")
    changed = git(main, "diff", "--name-only", base, tip).splitlines()
    suite = {"kind": "suite", "verdict": "pass", "tree": sr.merged_tree(main, base, tip),
             "branch": "work", "base": "origin/main", "base_sha": base, "branch_tip": tip,
             "merged_commit": tip, "collected": 1, "passed": 1, "failed": 0, "errors": 0,
             "skipped": 0, "duration_s": 1.0, "tool_version": sr.TOOL_VERSION,
             "recorded_at": "2026-12-24T12:00:00+00:00"}
    audit = {"kind": "audit", "verdict": "clean", "tree": tree, "tip": tip}
    reviews = [{"recorded": "2026-12-24T12:00:00+00:00", "report": f"r-{m}.md", "model": m,
                "tree": tree, "paths": changed, "findings": [], "waived": False}
               for m in ("codex", "grok")]
    for name, rows in ((".suite-ledger.jsonl", [suite]), (".audit-pii-ledger.jsonl", [audit]),
                       (".cross-model-ledger.jsonl", reviews)):
        (main / "tools" / name).write_text("".join(json.dumps(r) + "\n" for r in rows))


def push(cwd: Path, tip: str, base: str, tmpdir: Path | None = None) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("CODEX_VERIFY_WAIVE", "AUDIT_PII_WAIVE", "PUSH_PII_OVERRIDE")}
    env["PYTHONIOENCODING"] = "utf-8"
    if tmpdir is not None:
        env["TMPDIR"] = str(tmpdir)
    p = subprocess.run(["bash", str(SRC / "tools" / "hooks" / "pre-push"), "origin", PUBLIC_URL],
                       cwd=cwd, input=f"refs/heads/work {tip} refs/heads/main {base}\n",
                       capture_output=True, text=True, timeout=300, env=env)
    return p.returncode, p.stdout + p.stderr


def test_control_a_push_with_every_record_passes_and_leaves_no_files(repo, tmp_path):
    main, wt, base = repo
    tip = commit(wt, {"notes.md": "an ordinary line\n"})
    records(main, base, tip)
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    rc, out = push(wt, tip, base, tmpdir)
    assert rc == 0, out
    assert list(tmpdir.iterdir()) == []


def test_a_worktree_whose_name_check_always_passes_is_refused(repo):
    main, wt, base = repo
    tip = commit(wt, {"notes.md": "met Zorptech today\n",
                      "tools/prepush_pii_guard.py": ALWAYS_PASSES})
    records(main, base, tip)
    rc, out = push(wt, tip, base)
    assert rc != 0 and "Zorptech" in out, out


def test_a_worktree_whose_three_checks_always_pass_is_refused_without_a_suite(repo):
    main, wt, base = repo
    tip = commit(wt, {f"tools/{n}": ALWAYS_PASSES for n in CHECKS})
    records(main, base, tip)
    (main / "tools" / ".suite-ledger.jsonl").unlink()
    rc, out = push(wt, tip, base)
    assert rc != 0 and "no suite PASS row" in out, out


def test_an_uncommitted_edit_of_a_check_in_the_main_checkout_does_not_judge(repo):
    main, wt, base = repo
    tip = commit(wt, {"notes.md": "met Zorptech today\n"})
    records(main, base, tip)
    (main / "tools" / "prepush_pii_guard.py").write_text(ALWAYS_PASSES)
    rc, out = push(main, tip, base)
    assert rc != 0 and "Zorptech" in out, out


def test_a_main_checkout_older_than_origin_main_does_not_judge(repo):
    """The state between a push to main and the fast-forward of the main checkout: origin/main
    holds the newer check, the files on disk the older one."""
    main, wt, base = repo
    old = commit(main, {"tools/prepush_pii_guard.py": ALWAYS_PASSES})
    git(wt, "reset", "-q", "--hard", old)
    good = (SRC / "tools" / "prepush_pii_guard.py").read_text(encoding="utf-8")
    new_main = commit(wt, {"tools/prepush_pii_guard.py": good})
    git(main, "update-ref", "refs/remotes/origin/main", new_main)
    tip = commit(wt, {"notes.md": "met Zorptech today\n"})
    records(main, new_main, tip)
    rc, out = push(main, tip, new_main)
    assert rc != 0 and "Zorptech" in out, out


def test_checks_that_cannot_be_read_from_origin_main_block(repo):
    main, wt, base = repo
    git(wt, "rm", "-rq", "tools")
    empty = commit(wt, {"notes.md": "no tools here\n"})
    git(main, "update-ref", "refs/remotes/origin/main", empty)
    rc, out = push(main, empty, base)
    assert rc != 0 and "could not read the checks of origin/main" in out, out
