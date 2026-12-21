#!/usr/bin/env python3
"""prior_art.py -- which other open branches already change the files this work changes.

WHY. Several sessions work in parallel worktrees, so a change can be built a second time
while the first one sits on an unlanded branch. On 2026-12-07 guard-q78-1207 was cut by hand
to add one entry to a hook's list; p26-install-1203 had carried the same entry for 4 days.

    PYTHONIOENCODING=utf-8 python3 tools/prior_art.py overlap --branch BRANCH \\
        [--paths FILE_OR_DIR ...] [--json] [--repo-root .]

Without --paths the files are the ones BRANCH changes against main. With --paths, BRANCH need
not exist yet. The report writes no file.

WHAT COUNTS. A local branch is compared when its tip is in neither main nor BRANCH, so landed
work and the branches BRANCH is built on are left out. It overlaps when its own commits since
it left main (`git diff main...<b>`, renames shown as a deletion and an addition) change one of
the files. A branch whose every commit is already on main as an equal patch (`git cherry`) is
left out too. Newest commit first.

NOT COMPARED, unless --paths names the file itself. The files in SHARED_FILES, where each branch
adds its own row. On 2026-12-11, of the 325 pairs of the 26 unmerged branches, 107 shared a
file, 69 without tools/mutation-allow.json and 59 without the two docs indexes as well; the 10
pairs the indexes account for had each added a row for a different tool or hook. So two
branches that rewrite the same prose in an index, and share nothing else, are not named.

CANNOT SEE. Work that is not committed, branches only on a remote, and the same change made in
a different file.

EXIT CODES. 0 no overlap; 2 overlap; 1 could not check, in full or for some branch. 1 outranks
2, and a usage error is 1, so 2 always means an overlap.

CALLER. tools/concurrent_commit_guard.py prints commit_note() at the first commit of each file.
"""
from __future__ import annotations

import argparse
import json
import os
import posixpath
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import count_report  # noqa: E402
try:
    from outside_text import render_command as _rc  # noqa: E402
except ImportError:  # a copied hook with no sibling modules: the same quoting
    import shlex as _shlex
    _rc = lambda parts: " ".join(_shlex.quote(str(x)) for x in parts)  # noqa: E731
from vault_paths import main_checkout  # noqa: E402

MAIN = "main"
HEADS = "refs/heads/"      # full names, so a tag of the same name is never read instead
SHARED_FILES = frozenset({"tools/mutation-allow.json", "docs/tools-reference.md",
                          "docs/hooks.md"})
CLI_SECONDS = 60
MAX_BRANCHES = 8           # the commit note's caps; the CLI lists everything
MAX_FILES = 3
MAX_NAME = 100


class CheckError(Exception):
    """The check could not run."""


class TimeLimit(CheckError):
    """The time limit is spent."""


class Repo:
    """git in one checkout, every call under one shared deadline."""

    def __init__(self, root: Path, seconds: float):
        self.root, self.seconds = Path(root), seconds
        self.deadline = time.monotonic() + seconds

    def git(self, *args: str) -> str:
        left = self.deadline - time.monotonic()      # below 0, run() raises TimeoutExpired
        try:
            r = subprocess.run(["git", *args], cwd=str(self.root), capture_output=True,
                               timeout=left)
        except subprocess.TimeoutExpired:
            raise TimeLimit(f"git {args[0]} hit the {self.seconds:g} s time limit") from None
        except OSError as e:
            raise CheckError(f"could not run git: {e}") from None
        if r.returncode != 0:
            raise CheckError(f"git {args[0]} exited {r.returncode}: "
                             f"{r.stderr.decode(errors='replace').strip()}")
        return r.stdout.decode("utf-8", errors="surrogateescape")

    def branches(self, *filters: str) -> list[str]:
        out = self.git("for-each-ref", "--sort=-committerdate", "--format=%(refname)",
                       *filters, HEADS)
        return [ln.removeprefix(HEADS) for ln in out.splitlines()]

    def changed(self, branch: str) -> set[str]:
        """Files the branch's own commits change since it left main."""
        out = self.git("diff", "--name-only", "--no-renames", "-z",
                       f"{HEADS}{MAIN}...{HEADS}{branch}")
        return {p for p in out.split("\0") if p}


def normalize(root: Path, paths: list[str]) -> list[str]:
    """Repo-relative paths spelled as git prints them. An absolute path may be in this
    checkout or in the main one: a session in a worktree is often handed the latter."""
    out = []
    for p in paths:
        rel = p
        if os.path.isabs(p):
            q = Path(p).parent.resolve() / Path(p).name
            for base in (root.resolve(), main_checkout(root).resolve()):
                if q.is_relative_to(base):
                    rel = q.relative_to(base).as_posix()
                    break
        rel = posixpath.normpath(rel) if rel else ".."
        if rel.startswith("/") or rel.split("/")[0] == "..":
            raise CheckError(f"path {p!r} is not in the repository {root}")
        out.append(rel)
    return out


def _is_target(path: str, targets: list[str]) -> bool:
    return any(t in (".", path) or path.startswith(t + "/") for t in targets)


def _compare(repo: Repo, branch: str, has_tip: bool, targets: list[str],
             skip: frozenset) -> dict:
    """The branches that overlap `targets`, how many were compared, and what failed."""
    not_in = [f"--no-merged={HEADS}{b}" for b in [MAIN] + [branch] * has_tip]
    others = [b for b in repo.branches(*not_in) if b != branch]
    overlap, errors = [], []
    for b in others:
        try:
            files = sorted(f for f in repo.changed(b) - skip if _is_target(f, targets))
            if not files:
                continue
            marks = [ln[0] for ln in
                     repo.git("cherry", HEADS + MAIN, HEADS + b).splitlines()]
        except TimeLimit:
            raise
        except CheckError as e:
            errors.append(f"could not compare {b}: {e}")
            continue
        if marks and "+" not in marks:
            continue
        overlap.append({"branch": b, "files": files, "commits": marks.count("+")})
    return {"branches_checked": len(others), "overlap": overlap, "errors": errors}


def overlap(root: Path, branch: str, paths: list[str] | None = None,
            seconds: float = CLI_SECONDS) -> dict:
    """The report. Raises CheckError when nothing could be checked."""
    repo = Repo(root, seconds)
    repo.root = Path(repo.git("rev-parse", "--show-toplevel").rstrip("\n"))
    names = repo.branches()
    if MAIN not in names:
        raise CheckError(f"no local branch {MAIN!r} to compare against")
    if paths is None:
        if branch not in names:
            raise CheckError(f"no branch {branch!r}; give --paths for one not cut yet")
        targets, skip = sorted(repo.changed(branch)), SHARED_FILES
    else:
        targets = normalize(repo.root, paths)
        skip = SHARED_FILES - set(targets)
    return {"branch": branch, "paths": targets,
            "not_compared": sorted(f for f in skip if _is_target(f, targets)),
            "other_branches": len(set(names) - {MAIN, branch}),
            **_compare(repo, branch, branch in names, targets, skip)}


def exit_code(report: dict) -> int:
    return 1 if report["errors"] else 2 if report["overlap"] else 0


def _show(text: str) -> str:
    """A name on one line: control characters and undecodable bytes become '?'."""
    text = "".join(c if c.isprintable() else "?" for c in text)
    return text if len(text) <= MAX_NAME else text[:MAX_NAME - 3] + "..."


def commit_note(root: Path, staged: list[str], seconds: float) -> str:
    """What the pre-commit guard prints: the other open branches that change a file this
    branch commits for the first time, or ''. Raises CheckError when it could not check."""
    repo = Repo(root, seconds)
    names = repo.branches()
    if not staged or not names:
        return ""
    try:
        own = repo.git("symbolic-ref", "-q", "HEAD").strip().removeprefix(HEADS)
    except TimeLimit:
        raise
    except CheckError:
        raise CheckError("detached HEAD, so this branch is not known") from None
    if names == [own]:
        return ""
    new = sorted(set(staged) - repo.changed(own))
    if not new:
        return ""
    report = _compare(repo, own, True, new, SHARED_FILES)
    found, lines = report["overlap"], []
    if found:
        lines.append(f"NOTE (commit proceeds): {len(found)} other open branch(es) already "
                     f"change a file {_show(own)} is committing for the first time. Read "
                     f"their version before building on yours:")
        for o in found[:MAX_BRANCHES]:
            more = len(o["files"]) - MAX_FILES
            lines.append(f"    {_show(o['branch'])}: "
                         + ", ".join(_show(f) for f in o["files"][:MAX_FILES])
                         + (f" (+{more} more)" if more > 0 else ""))
        if len(found) > MAX_BRANCHES:
            lines.append(f"    and {len(found) - MAX_BRANCHES} more branch(es). After the "
                         f"commit: " + _rc(["PYTHONIOENCODING=utf-8", "python3", "tools/prior_art.py",
                                         "overlap", "--branch", own]))
    if report["errors"]:
        lines.append(f"(open-branch overlap: {len(report['errors'])} branch(es) could not be "
                     f"compared; first: {_show(report['errors'][0])})")
    return "\n" + "\n".join(lines) + "\n" if lines else ""


def render(report: dict) -> str:
    others, checked = report["other_branches"], report["branches_checked"]
    out = [f"{report['branch']}: {len(report['paths'])} path(s)",
           count_report.format_line("other local branches", others, checked,
                                    {f"already in {MAIN} or in this branch": others - checked})]
    out += [f"not compared: {f} (branches add rows to it; name it in --paths to compare it)" for f in report["not_compared"]]
    out += [f"  {o['branch']}: {', '.join(o['files'])} ({o['commits']} commit(s) not in "
            f"{MAIN})" for o in report["overlap"]]
    out += report["errors"]
    if exit_code(report) == 0:
        out.append("no other open branch changes these files")
    return "\n".join(out)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse exits 2 on a usage error, which here would read as an overlap."""
        self.exit(1, f"prior_art: could not check: {message}\n")


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("overlap", help="open branches that change the same files")
    p.add_argument("--branch", required=True, help="the branch the work is on, or will be")
    p.add_argument("--paths", nargs="+", help="files or directories; default: BRANCH's own")
    p.add_argument("--json", action="store_true")
    p.add_argument("--repo-root", type=Path, default=Path("."))
    args = ap.parse_args(argv)
    try:
        report = overlap(args.repo_root, args.branch, args.paths)
    except CheckError as e:
        print(f"prior_art: could not check: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({**report, "exit_code": exit_code(report)}, indent=2))
    else:
        print(render(report).encode("utf-8", "backslashreplace").decode("utf-8"))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
