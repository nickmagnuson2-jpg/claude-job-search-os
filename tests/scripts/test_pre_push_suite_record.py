"""The real tools/hooks/pre-push refuses a push whose tip has no suite PASS row.

Nick, 2026-12-02 14:33, ruling 1: suite record required at push. land_branch --merge-push
already records a suite run; this gate catches a push made any other way. Each test builds
a throwaway git repo carrying this checkout's tools, and feeds the hook the stdin git hands
it. The change pushed is a small doc edit, so the cross-model gate has nothing to judge and
only the suite gate decides.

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

OTHER_URL = "file:///elsewhere"


class Repo:
    def __init__(self, root: Path):
        self.root = root

    def git(self, *a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                               *a], cwd=self.root, capture_output=True, text=True,
                              check=True).stdout.strip()

    def commit(self, start: str, name: str, text: str) -> str:
        self.git("checkout", "-q", "-b", name, start)
        (self.root / "notes.md").write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", name)
        tip = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        return tip

    def merged(self, base: str, tip: str) -> str:
        return sr.merged_tree(self.root, base, tip)

    def suite_row(self, base: str, tip: str, **over) -> None:
        """A row shaped as `suite_record.py run` writes it (cmd_run's `row`)."""
        row = {"kind": "suite", "verdict": "pass", "tree": self.merged(base, tip),
               "branch": "work", "base": "origin/main", "base_sha": base,
               "branch_tip": tip, "merged_commit": tip, "collected": 10, "passed": 10,
               "failed": 0, "errors": 0, "skipped": 0, "skips_by_reason": [],
               "duration_s": 1.0, "recorded_at": "2026-12-02T12:00:00+00:00",
               "tool_version": sr.TOOL_VERSION, **over}
        ledger = sr.ledger_path(self.root)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def push(self, lines: list[str]) -> tuple[int, str]:
        env = {k: v for k, v in os.environ.items()
               if k not in ("CODEX_VERIFY_WAIVE", "AUDIT_PII_WAIVE", "PUSH_PII_OVERRIDE")}
        env["PYTHONIOENCODING"] = "utf-8"
        p = subprocess.run(["bash", str(self.root / "tools" / "hooks" / "pre-push"),
                            "origin", OTHER_URL], cwd=self.root, input="".join(lines),
                           capture_output=True, text=True, timeout=300, env=env)
        return p.returncode, p.stdout + p.stderr


def line(tip: str, base: str, ref: str = "main") -> str:
    return f"refs/heads/{ref} {tip} refs/heads/{ref} {base}\n"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "main"
    (root / "tools" / "hooks").mkdir(parents=True)
    for f in (SRC / "tools").glob("*.py"):
        shutil.copy2(f, root / "tools" / f.name)
    shutil.copy2(SRC / "tools" / "hooks" / "pre-push", root / "tools" / "hooks" / "pre-push")
    (root / ".gitignore").write_text("tools/.*\n__pycache__/\n")
    (root / "notes.md").write_text("start\n")
    r = Repo(root)
    r.git("init", "-q", "-b", "main")
    r.git("add", "-A")
    r.git("commit", "-qm", "base")
    return r


def test_control_a_tip_with_a_pass_row_passes(repo):
    base = repo.git("rev-parse", "HEAD")
    tip = repo.commit(base, "work", "one line\n")
    repo.suite_row(base, tip)
    rc, out = repo.push([line(tip, base)])
    assert rc == 0, out


def test_a_tip_with_no_pass_row_is_refused(repo):
    base = repo.git("rev-parse", "HEAD")
    tip = repo.commit(base, "work", "one line\n")
    rc, out = repo.push([line(tip, base)])
    assert rc != 0, out
    assert "no suite PASS row" in out
    assert "suite_record.py run --branch" in out


def test_a_failing_row_does_not_count(repo):
    base = repo.git("rev-parse", "HEAD")
    tip = repo.commit(base, "work", "one line\n")
    repo.suite_row(base, tip, verdict="fail")
    rc, out = repo.push([line(tip, base)])
    assert rc != 0 and "no suite PASS row" in out, out


def test_a_pass_row_for_another_tree_does_not_count(repo):
    base = repo.git("rev-parse", "HEAD")
    tip = repo.commit(base, "work", "one line\n")
    other = repo.commit(base, "other", "a different line\n")
    repo.suite_row(base, other)
    rc, out = repo.push([line(tip, base)])
    assert rc != 0 and "no suite PASS row" in out, out


def test_every_pushed_ref_is_checked_not_only_the_last(repo):
    base = repo.git("rev-parse", "HEAD")
    bare = repo.commit(base, "bare", "no suite here\n")
    tip = repo.commit(base, "work", "one line\n")
    repo.suite_row(base, tip)
    rc, out = repo.push([line(bare, base, "bare"), line(tip, base)])
    assert rc != 0 and bare in out, out


def test_a_missing_suite_record_tool_fails_closed(repo):
    base = repo.git("rev-parse", "HEAD")
    tip = repo.commit(base, "work", "one line\n")
    repo.suite_row(base, tip)
    (repo.root / "tools" / "suite_record.py").unlink()
    rc, out = repo.push([line(tip, base)])
    assert rc != 0 and "no suite PASS row" in out, out


def test_a_new_ref_is_checked_against_its_merge_base(repo):
    base = repo.git("rev-parse", "HEAD")
    repo.git("update-ref", "refs/remotes/origin/main", base)
    tip = repo.commit(base, "work", "one line\n")
    new = f"refs/heads/work {tip} refs/heads/work {'0' * 40}\n"
    rc, out = repo.push([new])
    assert rc != 0 and "no suite PASS row" in out, out
    repo.suite_row(base, tip)
    rc, out = repo.push([new])
    assert rc == 0, out


def test_deleting_a_ref_needs_no_suite(repo):
    base = repo.git("rev-parse", "HEAD")
    rc, out = repo.push([f"refs/heads/gone {'0' * 40} refs/heads/gone {base}\n"])
    assert rc == 0, out


def test_the_installed_hook_text_names_the_gate():
    text = (SRC / "tools" / "hooks" / "pre-push").read_text(encoding="utf-8")
    assert "suite_record.py" in text and " check " in text


def test_a_branch_behind_origin_main_passes_on_the_row_suite_record_writes(repo):
    """Fable 6db8acf2 F3: suite_record run keys its row to the tip merged onto origin/main
    (DEFAULT_BASE), and land_branch prints per-branch push commands. When origin/main has
    moved past the branch's fork point, the hook must check that same merged tree, not the
    tip merged onto the remote branch's old tip."""
    fork = repo.git("rev-parse", "HEAD")
    tip = repo.commit(fork, "work", "one line\n")
    (repo.root / "other.md").write_text("main moved on\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "main moves")
    moved = repo.git("rev-parse", "HEAD")
    repo.git("update-ref", "refs/remotes/origin/main", moved)
    assert repo.merged(moved, tip) != repo.merged(fork, tip)
    repo.suite_row(moved, tip)                     # what `suite_record.py run` records
    rc, out = repo.push([line(tip, fork, "work")])  # the remote branch's old tip is the fork
    assert rc == 0, out


def test_with_origin_main_a_row_for_the_old_base_does_not_count(repo):
    fork = repo.git("rev-parse", "HEAD")
    tip = repo.commit(fork, "work", "one line\n")
    (repo.root / "other.md").write_text("main moved on\n")
    repo.git("add", "-A")
    repo.git("commit", "-qm", "main moves")
    repo.git("update-ref", "refs/remotes/origin/main", repo.git("rev-parse", "HEAD"))
    repo.suite_row(fork, tip)
    rc, out = repo.push([line(tip, fork, "work")])
    assert rc != 0 and "no suite PASS row" in out, out
