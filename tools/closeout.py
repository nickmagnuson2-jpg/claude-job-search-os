#!/usr/bin/env python3
"""closeout.py - the only way a finished worktree is removed.

WHY. `git worktree remove` deletes gitignored files without a word, and a worktree's records are
gitignored: its review and audit ledgers and its reports under output/. The owner's ruling of
2026-12-20: a removal records why the work did not land and what we can learn.

COMMANDS
  closeout.py                      dry run: one verdict per linked worktree, writes nothing
  closeout.py remove PATH --lesson SWARM:LINE [--why REASON --evidence TEXT]
        --lesson    a row of output/lessons-SWARM/lessons.jsonl, written with
                    swarm_lessons_write.py; a row of kind none is the explicit "no lesson"
        --why       for work that is not on main: one of REASONS
        --evidence  with --why: a sha, a ruling id or the place of a finding

A removal takes two runs. The first archives the gitignored files and record.json under
_archive/worktrees/ in the main checkout and refuses, because the archive is not in the
private backup yet. A run after the next pushed backup finds it there and removes the worktree.
The branch is never deleted. Right before the removal everything is looked at again, and a
worktree that changed since its archive or that a live process uses is refused.

LIMITS. The second look does not see a file written in the moment between it and git's delete, a
process of another user, or a session that has no process, folder or file open in the worktree.
"No swarm window is open" is read from the swarm launch records. It does not cover a
session outside a swarm's section list (a lane), or one that works on after its swarm's ends_at.

Exit 0 removed, or a dry run; 1 refused; 2 usage error. Output is one JSON object; the dry run's
counts go to stderr.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import count_report  # noqa: E402
import swarm_events  # noqa: E402
import swarm_lessons_write as lessons  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

REASONS = ("superseded", "abandoned at round cap", "owner ruling", "blocked on dependency",
           "scratch only", "other")
# In the private backup, and not under output/, where other tools would read a copy as a live file.
ARCHIVE = Path("_archive") / "worktrees"
CACHES = {"__pycache__", ".pytest_cache", ".mutation-cache"}
# Name prefixes, never opened, copied or hashed. The OAuth stems are .gitignore's: a temp file or
# a copy of a token holds the token too.
SECRETS = (".env", ".secrets", "gmail_token", "gmail_credentials", "calendar_token",
           "calendar_write_token", "linkedin-scanner", "session_cookie", "settings.local")
MAIN_REF = "refs/remotes/origin/main"
BACKUP_REF = "refs/remotes/origin/master"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd, capture_output=True)
    r.stdout, r.stderr = os.fsdecode(r.stdout), os.fsdecode(r.stderr)
    return r


def linked(main: Path) -> list[dict]:
    """Every linked worktree; git lists the main checkout first."""
    out = []
    for block in _git(main, "worktree", "list", "--porcelain", "-z").stdout.split("\0\0"):
        d = dict(line.partition(" ")[::2] for line in block.split("\0") if line)
        if d:
            out.append({"path": d["worktree"], "tip": d["HEAD"],
                        "branch": d.get("branch", "").removeprefix("refs/heads/") or None})
    return out[1:]


def landing_sha(main: Path, tip: str) -> str:
    """The commit on main's first-parent line that brought `tip` in: a merge, or `tip` itself."""
    after = _git(main, "rev-list", "--ancestry-path", f"{tip}..{MAIN_REF}").stdout.split()
    line = _git(main, "rev-list", "--first-parent", MAIN_REF).stdout.split()
    if tip in line:
        return tip
    return [c for c in line if c in set(after)][-1]


def open_windows(main: Path) -> list[str]:
    """Swarms whose newest recorded end has not passed. An end nobody can read counts as open."""
    ends = {r.get("stem"): r["ends_at"] for r in swarm_events.read(main, "launch")
            if r.get("ends_at") is not None}
    out = []
    for stem, value in ends.items():
        try:
            if swarm_events.parse_end(value) <= datetime.now(timezone.utc):
                continue
        except swarm_events.EventError:
            pass
        out.append(f"the window of swarm {stem} is open until {value}")
    return out


def ignored_files(wt: Path) -> tuple[list[str], list[str]]:
    """(gitignored files to archive, reasons they cannot be archived), from names alone."""
    r = _git(wt, "ls-files", "-z", "--others", "--ignored", "--exclude-standard")
    if r.returncode or r.stderr.strip():
        return [], [f"git could not list every ignored file: {r.stderr.strip()}"]
    files = [f for f in r.stdout.split("\0") if f]
    bad = []
    for f in files:
        if any(p.lower().startswith(SECRETS) for p in Path(f).parts):
            bad.append(f"it holds a secrets file, which is never copied: {f}")
        elif f.endswith("/") or ".git" in Path(f).parts:
            bad.append(f"it holds a nested git repo, which cannot be archived: {f}")
    # The caches go last: they are not archived, but a removal deletes what is in them.
    return [f for f in files if not CACHES & set(Path(f).parts)], bad


def open_paths() -> set[str] | None:
    """Every path a live process has open or as its working folder, in one lsof for the whole Mac;
    None when the answer is not whole. Casefolded: git keeps a path as typed, lsof as on disk."""
    try:
        r = subprocess.run(["lsof", "-n", "-P", "-w", "-F", "pn"], capture_output=True)
    except OSError:
        return None
    lines = os.fsdecode(r.stdout).splitlines()
    if r.returncode or f"p{os.getpid()}" not in lines:
        return None
    return {line[1:].casefold() for line in lines if line.startswith("n/")}


def check(main: Path, w: dict, windows: list[str], opened: set[str] | None) -> dict:
    """The verdict on one worktree: everything that does not depend on the caller's arguments."""
    wt, files = Path(w["path"]), []
    refused = list(windows)
    if not _git(main, "for-each-ref", "--count=1", "--contains", w["tip"],
                "refs/remotes/origin").stdout:
        refused.append(f"its tip {w['tip'][:8]} is not on GitHub, neither on main nor on a branch")
    if not wt.is_dir():
        refused.append("its folder is missing; `git worktree prune` clears the entry")
    else:
        status = _git(wt, "status", "--porcelain", "--untracked-files=all")
        if status.returncode or status.stdout:
            refused.append(f"it has uncommitted files: {(status.stdout or status.stderr)[:300]}")
        files, bad = ignored_files(wt)
        refused += bad
        root = os.path.realpath(wt)
        inside = root.casefold()
        if opened is None:
            refused.append("lsof gave no whole answer, so a live process may be using it")
        elif any(p == inside or p.startswith(inside + "/") for p in opened):
            refused.append(f"a live process uses it: {root}")
    landed = _git(main, "merge-base", "--is-ancestor", w["tip"], MAIN_REF).returncode == 0
    return {**w, "landed": landed, "refused": refused, "files": files}


def lesson_problem(main: Path, ref: str | None) -> str | None:
    swarm, _, line = (ref or "").partition(":")
    row = dict(lessons.read_rows(lessons.path_for(main, swarm))).get(
        int(line) if line.isdecimal() else None)
    if row is None or lessons.is_event(row) or lessons.validate(row):
        return f"--lesson {ref!r} names no valid lesson row (SWARM:LINE)"
    return None


def digest(path: Path) -> str | None:
    """What the record says of one file: a link's target, else its sha256; None if unreadable."""
    try:
        if path.is_symlink():
            return f"link to {os.readlink(path)}"
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def archive(main: Path, v: dict, a: argparse.Namespace) -> Path:
    """Copy the ignored files, links as links, and write record.json. Returns its path. The
    folder is built new each time and renamed at the end, so a stopped run leaves no record."""
    wt = Path(v["path"])
    key = hashlib.sha256(v["path"].encode("utf-8", "surrogateescape")).hexdigest()[:8]
    dest = main / ARCHIVE / f"{wt.name}-{key}-{v['tip'][:8]}"
    new = dest.with_name(dest.name + ".partial")
    if os.path.lexists(new):
        shutil.rmtree(new)          # raises on a link, so nothing is written through one
    hashes = {}
    for f in v["files"]:
        copy = new / "files" / f
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(wt / f, copy, follow_symlinks=False)
        hashes[f] = digest(copy)
        if hashes[f] != digest(wt / f):
            raise OSError(f"the archived copy differs from its source: {f}")
    new.mkdir(parents=True, exist_ok=True)
    # No time in the record: a second run must write the same bytes, or it never matches the backup.
    (new / "record.json").write_text(json.dumps({
        "path": v["path"], "branch": v["branch"], "tip": v["tip"], "landed": v["landed"],
        "landing_sha": landing_sha(main, v["tip"]) if v["landed"] else None,
        "why": a.why, "evidence": a.evidence, "lesson": a.lesson, "files": hashes,
    }, indent=1) + "\n", encoding="utf-8")
    if os.path.lexists(dest):
        shutil.rmtree(dest)
    new.rename(dest)
    return dest / "record.json"


def backed_up(main: Path, record: Path) -> bool:
    """The pushed private backup holds this record, byte for byte."""
    conf = main / "tools" / ".private-backup.conf"
    folder = subprocess.run(["bash", "-c", '. "$1" && printf %s "$PRIVATE_GIT_DIR"', "-", str(conf)],
                            capture_output=True, text=True).stdout
    r = _git(main, f"--git-dir={folder}", "cat-file", "blob",
             f"{BACKUP_REF}:{record.relative_to(main).as_posix()}")
    return r.returncode == 0 and r.stdout == record.read_text(encoding="utf-8")


def changed_since(main: Path, v: dict, record: Path) -> list[str]:
    """The second look: why the worktree `v` is no longer the one the record describes."""
    wt = Path(v["path"])
    kept = json.loads(record.read_text(encoding="utf-8"))["files"]
    changed = [f for f, h in kept.items() if digest(wt / f) != h]
    w = next((w for w in linked(main) if w["path"] == v["path"]), None)
    if w is None:
        return ["it is no longer a linked worktree of this repo"]
    # After the hashes, so that what is written while they are made is still seen.
    again = check(main, w, open_windows(main), open_paths())
    if again["refused"]:
        return again["refused"]
    changed += sorted(set(again["files"]) - set(kept))
    if (w["tip"], w["branch"]) != (v["tip"], v["branch"]):
        changed.append("its tip or branch")
    return [f"it changed after it was archived: {', '.join(changed[:5])}"] if changed else []


def remove(main: Path, a: argparse.Namespace) -> dict:
    path = str(Path(a.path).resolve())
    w = next((w for w in linked(main) if str(Path(w["path"]).resolve()) == path), None)
    if w is None:
        return {"path": path, "removed": False, "refused": ["not a linked worktree of this repo"]}
    v = check(main, w, open_windows(main), open_paths())
    refused = v["refused"]
    if problem := lesson_problem(main, a.lesson):
        refused.append(problem)
    if not v["landed"]:
        if not a.why:
            refused.append("it is not on main: --why says why it did not land")
        elif not (a.evidence or "").strip():
            refused.append("--why needs --evidence: a sha, a ruling id or the place of a finding")
    out = {"path": path, "removed": False, "refused": refused}
    if refused:
        return out
    record = archive(main, v, a)
    out["record"] = str(record)
    if not backed_up(main, record):
        refused.append(f"archived, but the archive is not in the pushed backup ({BACKUP_REF} of the "
                       "backup's git folder); run this again after the next backup")
        return out
    if again := changed_since(main, v, record):
        refused += again
        return out
    r = _git(main, "worktree", "remove", w["path"])
    if r.returncode:
        refused.append(f"git worktree remove: {r.stderr.strip()}")
    out["removed"] = r.returncode == 0
    return out


def dry_run(main: Path) -> dict:
    windows, opened = open_windows(main), open_paths()
    rows = [check(main, w, [], opened) for w in linked(main)]
    for v in rows:
        v["files"] = len(v["files"])
    refused = sum(bool(v["refused"]) for v in rows)
    count_report.report("linked worktrees git lists, included = nothing of their own refuses them",
                        len(rows), len(rows) - refused, {"refused": refused}, file=sys.stderr)
    return {"refused_for_all": windows, "worktrees": rows}


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    r = p.add_subparsers(dest="cmd").add_parser("remove")
    r.add_argument("path")
    r.add_argument("--lesson")
    r.add_argument("--why", choices=REASONS)
    r.add_argument("--evidence")
    a = p.parse_args(argv)
    repo = main_checkout(root or Path(__file__).resolve().parents[1])
    out = remove(repo, a) if a.cmd else dry_run(repo)
    print(json.dumps(out, indent=1))
    return 1 if a.cmd and not out["removed"] else 0


if __name__ == "__main__":
    sys.exit(main())
