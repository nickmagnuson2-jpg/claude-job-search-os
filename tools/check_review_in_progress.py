#!/usr/bin/env python3
"""check_review_in_progress.py -- PreToolUse hook for Write, Edit, MultiEdit and NotebookEdit.
BLOCKS an edit to a file in a checkout that a running review is reading.

WHY (owner-approved 2026-11-29, swarm 112926b S8; a recurring lesson with no rule): a
worktree was edited while a review of it was running, twice on 2026-11-28 (S16-ladder L4:
edits while the Grok and Fable reviews read it; S26-decision-blind item 1: edits while a
review ran, and its ledger row came back `tree: null`). The review then describes a tree
that never existed as a commit, and the round is wasted. The existing rule
(feedback_no_edits_in_a_worktree_with_a_live_mutation_run) covers mutation runs only.

HOW IT KNOWS A REVIEW IS RUNNING: the process table. Every review in this repo runs through
tools/codex_verify.py (Codex, Grok and Fable alike, chosen by --model). For each live
process whose command line runs codex_verify.py, the checkout it reads is its `--repo-root`
argument when given, else its working directory (read with lsof). codex_verify.py itself is
not changed (it is S1's file this run), so no lock file is needed.

WHAT IS BLOCKED: a write whose target sits in the same checkout (git top level) as a running
review, unless git ignores the target there. Gitignored files (output/, data/, ledgers) are
not part of the reviewed tree, so staging folders and workstream logs stay writable while a
review runs from the main checkout.

Not covered (named, not hidden): a Bash write (`>`, sed -i, cp) into the checkout, a review
not run through codex_verify.py, and a process whose working directory lsof cannot read.

BLOCK tier (exit 2). Fails open (exit 0) on an unreadable payload, on a target that is not
in a git checkout, and when the process table cannot be read.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_command_lint import PYTHON, python_calls  # noqa: E402
from hook_runtime import read_payload  # noqa: E402

REVIEWER = "codex_verify.py"
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
TIMEOUT_S = 5


def _run(args: list[str], cwd: str | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT_S, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return r.returncode, r.stdout


def toplevel(path: str | Path) -> Path | None:
    d = Path(path)
    if not d.is_dir():
        d = d.parent
    for _ in range(64):                  # bounded: walk up to an existing directory
        if d.is_dir() or d == d.parent:
            break
        d = d.parent
    rc, out = _run(["git", "-C", str(d), "rev-parse", "--show-toplevel"])
    return Path(out.strip()).resolve() if rc == 0 and out.strip() else None


def review_processes() -> list[tuple[int, list[str]]] | None:
    """(pid, argv) of every live process running codex_verify.py; None if ps fails."""
    rc, out = _run(["ps", "-axww", "-o", "pid=,command="])
    if rc != 0:
        return None
    found = []
    for line in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(.*)$", line)
        if not m or REVIEWER not in m.group(2):
            continue
        try:
            argv = shlex.split(m.group(2))
        except ValueError:
            argv = m.group(2).split()
        # The reviewer itself: a Python process whose SCRIPT is codex_verify.py. The name as an
        # argument (`mutation_check.py tools/codex_verify.py`, grep, a shell) is not a review.
        # A review started by a shell, env, timeout or caffeinate, or by its own shebang, is
        # in this table as a Python process too; macOS names it `.../MacOS/Python`.
        program = os.path.basename(argv[0]).lower()
        if not PYTHON.fullmatch(program):
            continue
        script = next(python_calls([program, *argv[1:]])).script
        if script is None or os.path.basename(script) != REVIEWER:
            continue
        found.append((int(m.group(1)), argv))
    return found


def process_cwd(pid: int) -> str | None:
    rc, out = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    if rc != 0:
        return None
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:]
    return None


def review_checkout(pid: int, argv: list[str]) -> Path | None:
    for i, a in enumerate(argv):
        if a == "--repo-root" and i + 1 < len(argv):
            root = argv[i + 1]
            base = process_cwd(pid) or "/"
            return toplevel(root if os.path.isabs(root) else os.path.join(base, root))
        if a.startswith("--repo-root="):
            root = a.split("=", 1)[1]
            base = process_cwd(pid) or "/"
            return toplevel(root if os.path.isabs(root) else os.path.join(base, root))
    cwd = process_cwd(pid)
    return toplevel(cwd) if cwd else None


def ignored(top: Path, target: Path) -> bool:
    rc, _ = _run(["git", "-C", str(top), "check-ignore", "-q", "--no-index", str(target)])
    return rc == 0


def blocking_review(target: str) -> tuple[int, Path] | None:
    """(pid, checkout) of a running review reading the checkout `target` sits in."""
    top = toplevel(target)
    if top is None:
        return None
    procs = review_processes()
    if not procs:
        return None
    if ignored(top, Path(target)):
        return None
    for pid, argv in procs:
        if review_checkout(pid, argv) == top:
            return pid, top
    return None


def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)             # policy: fail open on an unreadable payload
    if p.tool_name not in WRITE_TOOLS:
        sys.exit(0)
    target = p.file_path or p.tool_input.get("notebook_path") or ""
    if not target:
        sys.exit(0)
    if not os.path.isabs(target):
        target = os.path.join(p.cwd or os.getcwd(), target)
    hit = blocking_review(target)
    if hit is None:
        sys.exit(0)
    pid, top = hit
    print(
        f"BLOCKED: a review is reading {top} right now (codex_verify.py, pid {pid}), and this "
        f"edits {target} inside it.\n\n"
        "An edit while a review reads the checkout makes the review describe a tree that "
        "never existed as a commit, and its ledger row can come back `tree: null` "
        "(owner-approved 2026-11-29; recurring swarm failure).\n\n"
        "Instead: wait for the review to finish (its background task notifies you), or make "
        "the edit in another worktree. Gitignored files (output/, data/) are not blocked. "
        "Do not edit the file another way to get past this hook.\n",
        file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
