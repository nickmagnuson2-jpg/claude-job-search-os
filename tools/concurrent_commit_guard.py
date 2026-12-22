#!/usr/bin/env python3
"""Refuse a commit that carries a path the committing Claude Code session never named.

WHY
---
More than one Claude Code session works in this tree at once. Another session's
uncommitted edits look like ordinary dirty files, and its staged files sit in the same
index. `git add -A`, `git add .`, `git commit -a`, or a plain `git commit` after a
path-scoped `git add`, all commit work this session did not write, under a message
that does not describe it. On this PUBLIC repo that work has carried a PII leak.

WHAT IT CHECKS
--------------
Run from tools/hooks/pre-commit. It takes the staged path list from git (the index git
hands the hook, so `git commit -- <paths>` shows only those paths) and compares it with
what this session's own transcript shows the session naming:

  * the file_path of every Edit / Write / MultiEdit / NotebookEdit call, and
  * every path spelled out in a Bash command (repo-relative or absolute), and
  * every path spelled out in an owner `!` command (added 2026-11-30, owner ruling 3).
    Claude Code records one as a user record whose whole text, or one text block's
    whole text, is <bash-input>CMD</bash-input>; CMD is judged exactly like a Bash
    call. The tags quoted inside other text (a peer's cross-session message, a prompt,
    a summary), inside a tool_result, in assistant text, or in a copy of an API request
    do not count. Before this, a path the owner named in an own `!` command was "never
    named".

The session is identified by CLAUDE_CODE_SESSION_ID. Its transcripts are
<config>/projects/*/<id>.jsonl plus every .jsonl under <config>/projects/*/<id>/
(subagents and workflow agents), so a subagent's edits count as the session's own.

A staged path that appears in neither list is refused. Naming the path in a command is
what attributes it, so `git commit -m "..." -- <paths>` passes by construction, and so
does a deliberate `git add <their file>` when a peer's work is being landed on purpose.

The PATHSPECS of the `git commit` that started this hook count as named (added
2026-10-13). The transcript is not written promptly: on that day a session's file on
disk held nothing from its last several hours of tool calls, so the explicit-pathspec
form was refused twice for paths the session had created minutes earlier. Two things
must both hold, and neither comes from the transcript:
  * git built a pathspec-only index for this commit. It exports that index to the hook
    as `next-index-<pid>.lock`; a plain commit, `-a` and `-i` get `index` or
    `index.lock`. This is what proves the commit HAS pathspecs.
  * the path is spelled after the last `--` on the commit's command line, read from the
    process table. The words before `--` are options and the message, and are ignored:
    a message that mentions a file does not attribute it.
`git add -A` and `git commit -a` have no pathspec index, so they still depend on the
transcript and are refused when it is behind. So is a pathspec given without `--`.

A merge's incoming files count as named (added 2026-11-02), on three conditions:
MERGE_HEAD exists; this session's own commands include a `git merge` or `git pull`;
and, for some merged commit, the staged entry (mode and blob) equals that commit's entry
while this branch's entry still equals the merge base's. That is exactly the file git
takes from the other side unchanged, so it carries no one's edit. Before this, every
merge of main was refused for main's own files. Still refused, and still needing names:
a conflicted path or one both sides changed (even when git auto-merged it cleanly), a
merged file edited afterwards, a mode change, a deletion arriving in the merge, and a
file staged at the other side's version on a path this branch changed (that would revert
this branch's change), or the target of a rename on their side. It also depends on the
transcript showing this session's `git merge`, so a transcript that lags can still
refuse. Not covered: after `git merge -s ours` or after this session unstages an
incoming file, a peer staging the other side's version would pass. No exemption when the histories have several best common
ancestors (criss-cross), or for `git merge --squash`, which writes no MERGE_HEAD. The
exemption fails closed on any git or OS error.

A cherry-pick's or rebase's replayed files count as named (added 2026-11-30, owner
rulings 1 and 2, after `git cherry-pick --continue` was refused for the picked commit's
own files). The replayed commit is read from CHERRY_PICK_HEAD, and from REBASE_HEAD and
rebase-merge/stopped-sha only while a rebase-merge or rebase-apply directory exists (git
leaves REBASE_HEAD behind after a rebase that stopped on a conflict finishes); if they
name different commits there is no exemption. It must
have exactly one parent, so a merge commit picked with -m, or a root commit, gives none.
The replay must be this committer's, by one of two bindings (ORG ruling 15:09, after a
review found that "the session ran some cherry-pick or rebase, ever" let any session
commit a peer's stopped pick whole):
  (A) this session's own commands (Bash or owner `!`) include a `git cherry-pick` whose
      commit argument is an object name (7+ hex, not a ref) for the replayed commit, or a
      range with two object-name ends containing it; a ref names what it points at now,
      not what was picked then (ORG ruling 15:25); or
  (B) the commit was started by `git cherry-pick --continue` or `git rebase --continue`,
      read from the process table above this hook while the replay is live: a
      deliberate --continue chooses to finish the stopped replay, as `git add` does.
A plain `git commit` or `commit -a` gets the exemption only through (A). Then a staged
path counts when the staged entry (mode and blob) equals the replayed commit's; HEAD's entry
equals the replayed commit's PARENT's; the pick changed no mode; and the path existed at
the parent or git sees the pick ADD it (not a rename target, -M -l0). A deletion never
counts. Still refused, and still needing names: a conflicted path, and any path where
HEAD differs from the parent even when git applied the pick cleanly, because taking the
picked version there would overwrite this branch's edit (ruling 2). Measured on git
2.53: `git cherry-pick --continue` runs this hook (from a child `git commit`); `git rebase
--continue` does not, and (A) reads cherry-pick commands only, so a `git commit` made
while a rebase is stopped gets no exemption and its paths must be named.
Any git or OS error gives no exemption.
STALE-REVIEW NOTE (added 2026-11-29, S12; exit code unchanged)
------------------------------------------------------------------
After the guard passes, it prints a NOTE on stderr when this commit takes away
cross-model review coverage that HEAD had (memory:
feedback_a_commit_stales_every_review_on_the_push_range, 13 fires). The push gate
(tools/cross_model_gate.py) covers a path by a ledger row of the exact tree, or of
another tree whose blob of that path is unchanged (blob_coverage, eaf4da0d). A commit
that changes a reviewed file's content therefore voids that review, correctly, and the
writer found out only at push time, then re-reviewed the paths one round at a time. The
note names every path the commit staled and every other path the gate still needs, and
prints one re-review command for all of them, at commit time.

  * The push range is merge-base(origin/main, or main) to the tree this commit writes
    (`git write-tree` of the index git hands the hook). During a merge the base is
    the newest merge-base over HEAD and every merge head, so a merge of main does not
    count main's own files.
  * Coverage before is at HEAD; after, at the new tree. Only paths the gate requires
    for this range are judged (cross_model_gate.qualifies), with the gate's own
    families_cover.
  * Not a block: about 1 commit in 5 on a branch stales a review (replay of 590 branch
    commits, 2026-11-20..29: 126), and nearly all are the fix a review asked for. The
    note is what makes the next re-review one round.
  * Silent when this checkout has no tools/cross_model_gate.py or the repo has neither
    origin/main nor main; one line naming the error on any other failure. None of these
    changes the exit code.
  * The exact-tree half repeats check()'s loop (cross_model_gate.py, the `"tree" in row`
    branch). tests/scripts/test_concurrent_commit_guard.py holds a parity test against
    check(); source fix filed: a coverage_at() in cross_model_gate that both call.

OPEN-BRANCH OVERLAP NOTE (added 2026-12-11, D4; exit code unchanged)
------------------------------------------------------------------
After the guard passes, it prints a NOTE on stderr when another open branch already changes
a file this branch commits for the first time (tools/prior_art.py commit_note). The caller
is the commit because the branch that repeated p26-install-1203's work was cut by a
hand-typed `git worktree add`, which no script sees, and the files are known only here.
Silence means no overlap, a merge in progress, or nothing new in this commit. A check that
could not run, or that passed OVERLAP_SECONDS, prints one line saying so.

WHAT IT CANNOT DETECT (read before trusting a pass)
---------------------------------------------------
  * A path this session named in ANY Bash command counts, including `cat <path>` or
    `git diff <path>`. Only the Read / Grep / Glob tools are excluded. A file this
    session inspected by shell and another session edited is attributed to this one.
  * Two sessions editing the SAME file: the path is attributed, the other session's
    hunks ride along. The guard compares paths, never content.
  * Sibling subagents of one session are one session here. It cannot separate them.
  * The merge exemption trusts that a session whose commands include `git merge` or
    `git pull` owns the merge in progress. That check has no repo or time bound: a merge
    run in another repo (`-C`), a `pull --rebase`, or one finished hours ago all count,
    so such a session can complete a peer's stopped merge in this worktree.
  * The replay bindings trust intent, not identity. (B): any session, or the owner,
    that runs `git cherry-pick --continue` here finishes whatever pick is stopped here,
    a peer's included, and the files it takes unchanged pass. (A): a `git cherry-pick`
    of the same commit run in another repo or worktree sharing these objects, at any
    time, counts. Neither lets a file pass that is not byte-for-byte the replayed
    commit's on a path this branch never changed.
  * An owner `!` command reaches the transcript on Claude Code's schedule, like every
    other record, so one typed moments before the commit may not be read yet. A main
    transcript record that is exactly <bash-input>...</bash-input> counts even if the
    owner typed the tags in a prompt rather than running `!`; subagent (sidechain)
    records never count.
  * Files a script generated without their path appearing in a command (a tool that
    writes its own output file, `git mv` into a directory, a `cd` followed by a
    relative name, a directory pathspec such as `git add tools/`) are NOT attributed
    and are refused. Those are false positives, cleared with the override.
  * A commit made outside Claude Code (no CLAUDE_CODE_SESSION_ID) is not judged.
  * `git commit --no-verify` skips every pre-commit hook, this one included.
  * It guards commits only. Overwriting a gitignored file another session is writing,
    or the clipboard, is outside what a git hook can see.
  * If the session's transcript cannot be found, attribution is impossible and the
    guard falls back to the narrower check: refuse when another live `claude` process
    has its working directory inside this repo, pass when none does.

Override, recorded in <git dir>/concurrent-commit-waivers.jsonl:
    CONCURRENT_COMMIT_WAIVE="why" git commit ...

Usage:  PYTHONIOENCODING=utf-8 python3 tools/concurrent_commit_guard.py --repo-root <root>
Exit:   0 pass or waived, 1 refused.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

SESSION_ENV = "CLAUDE_CODE_SESSION_ID"
WAIVE_ENV = "CONCURRENT_COMMIT_WAIVE"
WAIVER_LOG = "concurrent-commit-waivers.jsonl"

# Tools whose input names a file the session WROTE. Read / Grep / Glob are absent on
# purpose: opening a file does not make its uncommitted changes yours.
_EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
               "NotebookEdit": "notebook_path"}
_CLAUDE_NAMES = {"claude", "claude.exe"}


@dataclass
class Claims:
    """What one session's transcripts show it naming."""
    edited: set[str] = field(default_factory=set)      # raw file_path values
    commands: list[str] = field(default_factory=list)  # raw Bash command strings


@dataclass
class Verdict:
    blocked: bool
    paths: list[str] = field(default_factory=list)
    mode: str = ""   # "attribution" | "no-transcript" | "not-a-session" | "nothing-staged"


# ------------------------------------------------------------------ transcript reading

def config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def transcript_files(cfg: Path, session_id: str) -> list[Path]:
    """The session's main transcript plus every agent transcript beneath it."""
    out: list[Path] = []
    projects = Path(cfg) / "projects"
    if not session_id or not projects.is_dir():
        return out
    for proj in projects.iterdir():
        main = proj / f"{session_id}.jsonl"
        if main.is_file():
            out.append(main)
        # rglob on a directory that does not exist yields nothing.
        out.extend(sorted((proj / session_id).rglob("*.jsonl")))
    return out


# An owner `!` command as Claude Code records it: the WHOLE text of a user record (or
# of one text block in it) is <bash-input>CMD</bash-input>. Anchored on purpose: a peer's
# cross-session message, a launch prompt and a compaction summary are user records that
# QUOTE the tags mid-text (5 such records in this project's transcripts, 2026-11-30),
# and a quotation is not the owner running a command.
_OWNER_INPUT = re.compile(r"\s*<bash-input>((?:(?!</bash-input>).)*)</bash-input>\s*",
                          re.DOTALL)


def owner_commands(rec, msg, content) -> list[str]:
    """The command of an owner `!` input record, judged like a Bash call; [] otherwise.
    Only a `type: user` record with role user that is not a sidechain: a tool_result
    block, assistant text, a copy of an API request, and a subagent transcript's records
    (isSidechain true; its first user record is the prompt the assistant wrote) are never
    the owner's input."""
    if not (isinstance(rec, dict) and rec.get("type") == "user"
            and rec.get("isSidechain") is not True
            and isinstance(msg, dict) and msg.get("role") == "user"):
        return []
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list):
        texts = [b.get("text") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
    else:
        return []
    out = []
    for t in texts:
        m = _OWNER_INPUT.fullmatch(t) if isinstance(t, str) else None
        if m and m.group(1).strip():
            out.append(m.group(1))
    return out


def session_claims(files: list[Path]) -> Claims:
    claims = Claims()
    for f in files:
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue          # a blank or half-written line
                msg = rec.get("message") if isinstance(rec, dict) else None
                content = msg.get("content") if isinstance(msg, dict) else None
                claims.commands.extend(owner_commands(rec, msg, content))
                if not isinstance(content, list):
                    continue
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    inp = block.get("input")
                    if not isinstance(inp, dict):
                        continue
                    name = block.get("name")
                    if name in _EDIT_TOOLS:
                        p = inp.get(_EDIT_TOOLS[name])
                        if isinstance(p, str) and p:
                            claims.edited.add(p)
                    elif name == "Bash":
                        c = inp.get("command")
                        if isinstance(c, str) and c:
                            claims.commands.append(c)
    return claims


# ------------------------------------------------------------------------ attribution

def _roots(root: Path) -> list[str]:
    """Both spellings of the repo root (macOS: /tmp and /private/tmp), longest first."""
    seen = {str(root), os.path.realpath(root)}
    return sorted((r.rstrip("/") for r in seen), key=len, reverse=True)


def _to_rel(path: str, roots: list[str]) -> str | None:
    """Repo-relative form of an edited path, or None when it lies outside the repo."""
    if os.path.isabs(path):
        for cand in (path, os.path.realpath(path)):
            for r in roots:
                if cand.startswith(r + "/"):
                    return os.path.normpath(cand[len(r) + 1:])
        return None
    return os.path.normpath(path)


def unattributed(staged: list[str], claims: Claims, root: Path) -> list[str]:
    """Staged paths the session named nowhere. Order of `staged` is preserved."""
    roots = _roots(Path(root))
    edited = {r for r in (_to_rel(p, roots) for p in claims.edited) if r}
    text = "\n".join(claims.commands)
    for r in roots:
        text = text.replace(r + "/", "")
    text = re.sub(r"(?<![\w.])\./", "", text)          # ./tools/a.py -> tools/a.py
    missing = []
    for path in staged:
        if path in edited:
            continue
        # The path as a whole token: not the tail of a longer path, not the head of
        # one, and not followed by a further extension (a.py is not a.py.bak).
        pat = r"(?<![\w./~-])" + re.escape(path) + r"(?![\w/-]|\.\w)"
        if text and re.search(pat, text):
            continue
        missing.append(path)
    return missing


# --------------------------------------------------------------------- peer detection

def _ancestry(pid: int, parent: dict[int, int]) -> list[int]:
    """pid, then its parent, then its grandparent, as far as the table goes.

    Bounded by the table size, because the table can hold a loop: macOS lists pid 0
    as its own parent.
    """
    chain: list[int] = []
    for _ in range(len(parent)):
        if pid not in parent:
            break
        chain.append(pid)
        pid = parent[pid]
    return chain


def peer_sessions(rows, own_pid: int, root: Path) -> list[int]:
    """PIDs of `claude` processes working in this repo that are not this session.

    rows: iterable of (pid, ppid, command name, cwd). Excluded: every ancestor of
    own_pid, and every descendant of the nearest `claude` ancestor (processes this
    session itself spawned).
    """
    rows = list(rows)
    parent = {pid: ppid for pid, ppid, _c, _d in rows}
    name = {pid: os.path.basename(c) for pid, _p, c, _d in rows}

    chain = _ancestry(own_pid, parent)
    session = next((x for x in chain if name.get(x) in _CLAUDE_NAMES), None)

    roots = _roots(Path(root))
    peers = []
    for pid, _ppid, comm, cwd in rows:
        if os.path.basename(comm) not in _CLAUDE_NAMES or pid in chain:
            continue
        if session in _ancestry(pid, parent):      # never true when session is None
            continue
        cands = {cwd, os.path.realpath(cwd)} if cwd else set()
        if any(c == r or c.startswith(r + "/") for c in cands for r in roots):
            peers.append(pid)
    return sorted(peers)


def live_process_rows():
    """(pid, ppid, command name, cwd) for every process; cwd filled for claude only."""
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True,
                            text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in ps.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        pid, ppid, comm = int(parts[0]), int(parts[1]), parts[2].strip()
        cwd = ""
        if os.path.basename(comm) in _CLAUDE_NAMES:
            try:
                out = subprocess.run(["lsof", "-a", "-d", "cwd", "-p", str(pid), "-Fn"],
                                     capture_output=True, text=True, timeout=10).stdout
                cwd = next((x[1:] for x in out.splitlines() if x.startswith("n")), "")
            except (OSError, subprocess.SubprocessError):
                cwd = ""
        rows.append((pid, ppid, comm, cwd))
    return rows


PATHSPEC_INDEX_PREFIX = "next-index-"


def commit_pathspecs(command: str, index_file: str) -> str:
    """The pathspec words of a `git commit ... -- <paths>` command line, or ''.

    '' unless git built a pathspec-only index for this commit (see the module docstring)
    and the command has a `--`. Only the words after the LAST `--` are returned: `ps`
    has lost the quoting, so nothing before it can be told apart from the message.
    Residual: a message that itself contains ` -- <path>`, on a commit whose pathspec
    was given WITHOUT `--`, would be read as that pathspec.
    """
    if not os.path.basename(index_file or "").startswith(PATHSPEC_INDEX_PREFIX):
        return ""
    words = command.split()
    if "--" not in words:
        return ""
    last = len(words) - 1 - words[::-1].index("--")
    return " ".join(words[last + 1:])


def invoking_commit_command(pid: int, run=subprocess.run) -> str:
    """The command line of the `git commit` that started this hook, or ''.

    Walks up from pid: the hook script, then git. `ps` prints the arguments joined by
    spaces, so quoting is lost; commit_pathspecs keeps only the part that survives that.
    """
    for _ in range(8):
        try:
            out = run(["ps", "-o", "ppid=,args=", "-p", str(pid)], capture_output=True,
                      text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
        parts = out.strip().split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            return ""
        words = parts[1].split()
        if os.path.basename(words[0]) == "git" and "commit" in words[1:]:
            return parts[1]
        pid = int(parts[0])
    return ""


# --------------------------------------------------------------------------- decision

def decide(staged: list[str], *, session_id: str, transcripts: list[Path],
           peers: list[int], root: Path, commit_command: str = "",
           merged: frozenset[str] | set[str] = frozenset(),
           replayed: frozenset[str] | set[str] = frozenset(),
           replay_continue: bool = False, picked: str = "") -> Verdict:
    if not staged:
        return Verdict(False, mode="nothing-staged")
    if not session_id:
        return Verdict(False, mode="not-a-session")
    claims = session_claims(transcripts)
    claims.commands.append(commit_command)      # '' when there is none: names nothing
    if not ran_merge(claims.commands):
        merged = frozenset()          # a merge another session started is not ours
    if replayed and not (replay_continue or named_pick(claims.commands, root, picked)):
        replayed = frozenset()        # nor is a replay this session did not take on
    missing = [p for p in unattributed(staged, claims, root)
               if p not in merged and p not in replayed]
    if not missing:
        return Verdict(False, mode="attribution")
    if not transcripts:
        # Attribution of the rest is impossible. The narrower check that is still reliable.
        return Verdict(bool(peers), list(staged) if peers else [], "no-transcript")
    return Verdict(True, missing, "attribution")


# -------------------------------------------------------------------------------- git

def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=str(root), capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode(errors='replace')}")
    return r.stdout.decode("utf-8", errors="surrogateescape")


def staged_paths(root: Path) -> list[str]:
    """Paths in the index git handed this hook. --no-renames lists both sides."""
    out = _git(root, "diff", "--cached", "--name-only", "--no-renames", "-z")
    return [p for p in out.split("\0") if p]


def _entries(out: str, blob_field: int) -> dict[str, tuple[str, str]]:
    """{path: (mode, blob)} from -z output. The blob is field 1 of `ls-files -s`
    ("<mode> <blob> <stage>") and field 2 of `ls-tree` ("<mode> <type> <blob>").
    For ls-files only stage 0 counts: an unmerged path has no resolved entry."""
    got = {}
    for rec in out.split("\0"):
        if "\t" in rec:
            meta, path = rec.split("\t", 1)
            parts = meta.split()
            if blob_field == 1 and parts[2] != "0":
                continue
            got[path] = (parts[0], parts[blob_field])
    return got


def merge_heads(root: Path) -> list[str]:
    """Every commit being merged (an octopus merge lists several); [] when no merge
    is in progress."""
    path = Path(root) / _git(root, "rev-parse", "--git-path", "MERGE_HEAD").strip()
    try:
        return path.read_text(encoding="utf-8").split()
    except OSError:
        return []


def _tree(root: Path, commit: str, paths: list[str]) -> dict[str, tuple[str, str]]:
    return _entries(_git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", commit,
                         "--", *paths), 2)


def merged_unchanged(root: Path, staged: list[str]) -> set[str]:
    """Staged paths that are a merged commit's version of a file this branch never
    changed since the merge base: the index entry equals that commit's, and HEAD's
    equals the base's (both absent counts as equal, so a new file qualifies). Empty
    when no merge is in progress, and on any git error: a failure here can only
    refuse more, never pass more."""
    out: set[str] = set()
    try:
        heads = merge_heads(root)
        for i in range(0, len(staged) if heads else 0, 500):
            chunk = staged[i:i + 500]
            index = _entries(_git(root, "--literal-pathspecs", "ls-files", "-s", "-z",
                                  "--", *chunk), 1)
            ours = _tree(root, "HEAD", chunk)
            for head in heads:
                bases = _git(root, "merge-base", "--all", "HEAD", head).split()
                if len(bases) != 1:
                    continue        # criss-cross history: no single base to compare with
                theirs, at_base = _tree(root, head, chunk), _tree(root, bases[0], chunk)
                # A path new on their side counts only if git sees it ADDED, not as the
                # target of a rename: a renamed file can carry this branch's edit.
                # -l0: no rename limit. Under diff.renameLimit's default a large diff
                # skips rename detection and lists a target as A, while the merge
                # (merge.renameLimit, higher) still saw the rename.
                added = set(_git(root, "diff", "--name-only", "--diff-filter=A", "-M",
                                 "-l0", "-z", bases[0], head).split("\0"))
                out.update(p for p in chunk if p in index and index[p] == theirs.get(p)
                           and ours.get(p) == at_base.get(p)
                           and (p in at_base or p in added))
    except (RuntimeError, OSError):
        return set()
    return out


# Where git records the commit a stopped cherry-pick or rebase is replaying. git removes
# CHERRY_PICK_HEAD when the pick ends, but LEAVES REBASE_HEAD after a rebase that stopped
# on a conflict finishes (3 worktrees on this machine held one, 2026-11-30), so the
# rebase records are read only while a rebase-merge or rebase-apply directory exists.
# rebase-apply also exists during a stopped `git am`, so a leftover REBASE_HEAD can be
# read then; it still gives nothing unless a binding holds (see decide): `git am
# --continue` is not a replay command, and named_pick reads cherry-pick commands only.
_PICK_RECORDS = ("CHERRY_PICK_HEAD",)
_REBASE_RECORDS = ("REBASE_HEAD", "rebase-merge/stopped-sha")
_REBASE_DIRS = ("rebase-merge", "rebase-apply")


def _git_path(root: Path, name: str) -> Path:
    return Path(root) / _git(root, "rev-parse", "--git-path", name).strip()


def replay_head(root: Path) -> str:
    """The commit a stopped cherry-pick or rebase is replaying, or ''. Every place git
    records one is read; when they name different commits there is no single answer and
    the result is '' (no exemption). Raises RuntimeError on a git error."""
    names = list(_PICK_RECORDS)
    if any(_git_path(root, d).is_dir() for d in _REBASE_DIRS):
        names.extend(_REBASE_RECORDS)
    found: set[str] = set()
    for name in names:
        path = _git_path(root, name)
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            found.add(_git(root, "rev-parse", "--verify", "-q", text + "^{commit}").strip())
    return found.pop() if len(found) == 1 else ""


def replay_unchanged(root: Path, staged: list[str]) -> set[str]:
    """Staged paths a cherry-pick or rebase took from the replayed commit unchanged, on
    a path this branch never changed: the index entry (mode and blob) equals the picked
    commit's, HEAD's entry equals the picked commit's parent's, the pick changed no
    mode, and the path existed at the parent or git sees the pick ADD it (not a rename
    target). Deletions never qualify. Empty when no replay is in progress, when the
    picked commit has no single parent (a merge commit picked with -m, a root commit),
    and on any git or OS error: a failure here can only refuse more."""
    out: set[str] = set()
    try:
        picked = replay_head(root)
        if not picked:
            return out
        parents = _git(root, "rev-list", "--parents", "-n", "1", picked).split()[1:]
        if len(parents) != 1:
            return out
        parent = parents[0]
        # -l0: no rename limit (see merged_unchanged).
        added = set(_git(root, "diff", "--name-only", "--diff-filter=A", "-M", "-l0",
                         "-z", parent, picked).split("\0"))
        for i in range(0, len(staged), 500):
            chunk = staged[i:i + 500]
            index = _entries(_git(root, "--literal-pathspecs", "ls-files", "-s", "-z",
                                  "--", *chunk), 1)
            ours = _tree(root, "HEAD", chunk)
            theirs, before = _tree(root, picked, chunk), _tree(root, parent, chunk)
            for p in chunk:
                if p not in index or index[p] != theirs.get(p):
                    continue            # a deletion, or not the picked version
                if ours.get(p) != before.get(p):
                    continue            # this branch changed it: ruling 2
                if p in before:
                    if before[p][0] != theirs[p][0]:
                        continue        # the pick changes its mode
                elif p not in added:
                    continue            # new only as a rename target
                out.add(p)
    except (RuntimeError, OSError):
        return set()
    return out


# git's global options that take their value as a separate word. An option missing
# here makes its value read as the subcommand: no merge counted, so more refusals.
_GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
# Global options after which git runs no subcommand at all.
_GIT_STOP_OPTS = {"--exec-path", "--version", "--help", "-h", "--html-path",
                  "--man-path", "--info-path"}


def _git_subcommand(words: list[str]) -> str:
    """The subcommand of a `git ...` simple command (after global options), or ''."""
    return _git_invocation(words)[0]


def _git_invocation(words: list[str]) -> tuple[str, list[str]]:
    """(subcommand, the words after it) of a `git ...` simple command, or ('', [])."""
    i = 0
    while i < len(words) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[i]):
        i += 1                                     # leading VAR=value assignments
    if i >= len(words) or os.path.basename(words[i]) != "git":
        return "", []
    i += 1
    while i < len(words):
        w = words[i]
        if w in _GIT_STOP_OPTS:
            return "", []                          # git prints something and exits
        if w in _GIT_OPTS_WITH_VALUE:
            i += 2
        elif w.startswith("-"):
            i += 1
        else:
            return w, words[i + 1:]
    return "", []


def ran_merge(commands: list[str]) -> bool:
    """Whether any of this session's Bash commands ran `git merge` or `git pull`, read
    as the shell would: the git SUBCOMMAND must be merge or pull, so `git log --merges`,
    `git config pull.rebase`, `git commit -m "merge: x"` and `git merge-base` do not
    count. False if the shell tokenizer cannot be loaded: no exemption, more refusals."""
    try:
        # tools/ is on sys.path: the hook runs this file as a script from tools/.
        from shell_tokens import simple_commands
    except ImportError:
        return False
    pending = list(commands)
    while pending:
        for cmd in simple_commands(pending.pop()):
            if _git_subcommand(cmd.words) in ("merge", "pull"):
                return True
            pending.extend(cmd.subs)
    return False


# cherry-pick options that take their value as the next word: that word is not a commit.
# (`-s` is --signoff for cherry-pick and takes none.)
_PICK_OPTS_WITH_VALUE = {"-m", "--mainline", "-X", "--strategy-option", "--strategy",
                         "--cleanup"}
# A commit argument (A) accepts: an object name, never a ref. A ref names whatever it
# points at NOW, so `git cherry-pick feat` run when feat was W would bind to a peer's
# later pick of feat's new tip (Fable round 2, F1).
_HEX_ARG = re.compile(r"[0-9a-fA-F]{7,40}")


def _object_name(root: Path, word: str) -> str:
    """The full sha `word` names as an object (7+ hex, resolving to a commit whose sha
    starts with it, so a hex-looking ref name does not count), or ''. Raises
    RuntimeError on a git error."""
    if not _HEX_ARG.fullmatch(word):
        return ""
    sha = _git(root, "rev-parse", "--verify", "-q", word + "^{commit}").strip()
    return sha if sha.startswith(word.lower()) else ""


def named_pick(commands: list[str], root: Path, picked: str) -> bool:
    """Binding (A): whether one of this session's commands (Bash calls and owner `!`
    commands) is a `git cherry-pick` whose commit argument is an object name (7+ hex)
    for the picked commit, or a range `a..b` with both ends object names that contains
    it. A ref (`feat`, `HEAD~1`, `-`) never binds. `--continue`, `--abort` and the like
    name no commit. False when nothing is picked, on any git error for an argument (that
    argument is skipped), and when the tokenizer cannot be loaded."""
    if not picked:
        return False
    try:
        from shell_tokens import simple_commands
    except ImportError:
        return False
    pending = list(commands)
    while pending:
        for cmd in simple_commands(pending.pop()):
            pending.extend(cmd.subs)
            sub, rest = _git_invocation(cmd.words)
            if sub != "cherry-pick":
                continue
            skip = False
            for w in rest:
                if skip:
                    skip = False
                    continue
                if w in _PICK_OPTS_WITH_VALUE:
                    skip = True
                    continue
                if w.startswith("-"):
                    continue
                try:
                    if ".." in w:
                        a, _sep, b = w.partition("..")
                        a, b = _object_name(root, a), _object_name(root, b)
                        if a and b and picked in _git(root, "rev-list", f"{a}..{b}",
                                                      "--").split():
                            return True
                    elif _object_name(root, w) == picked:
                        return True
                except (RuntimeError, OSError):
                    continue
    return False


_REPLAY_SUBCOMMANDS = ("cherry-pick", "rebase")


def invoking_replay_continue(pid: int, run=subprocess.run) -> bool:
    """Binding (B): whether this commit was started by `git cherry-pick --continue` or
    `git rebase --continue`, read from the process table by walking up from pid (the
    sequencer runs `git commit` as a child, which runs this hook). A deliberate
    --continue is the caller choosing to finish the replay stopped in this worktree,
    as a deliberate `git add` is. A plain `git commit` or `commit -a` is not. False on
    any process-table error."""
    for _ in range(8):
        try:
            out = run(["ps", "-o", "ppid=,args=", "-p", str(pid)], capture_output=True,
                      text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        parts = out.strip().split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            return False
        sub, rest = _git_invocation(parts[1].split())
        if sub in _REPLAY_SUBCOMMANDS and "--continue" in rest:
            return True
        pid = int(parts[0])
    return False


def _picked_or_empty(root: Path) -> str:
    try:
        return replay_head(root)
    except (RuntimeError, OSError):
        return ""


def record_waiver(root: Path, paths: list[str], reason: str, mode: str) -> Path:
    # git prints the path relative to the repo root in an ordinary checkout and absolute
    # in a linked worktree. Joining an absolute path onto root leaves it unchanged.
    log = Path(root) / _git(root, "rev-parse", "--git-path", WAIVER_LOG).strip()
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "reason": reason, "mode": mode,
           "session": os.environ.get(SESSION_ENV, ""), "paths": paths}
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return log


def _message(v: Verdict, peers: list[int]) -> str:
    listing = "\n".join(f"    {p}" for p in v.paths)
    if peers:
        peer_line = (f"{len(peers)} other live claude process(es) have this repo as "
                     f"working directory (pid {', '.join(map(str, peers))}).")
    else:
        peer_line = ("No other live claude process has this repo as working directory "
                     "right now; the paths may be left over from an ended session.")
    if v.mode == "no-transcript":
        why = ("This session's transcript was not found, so no staged path can be "
               "attributed to it, and another session is live in this tree.")
    else:
        why = (f"{len(v.paths)} staged path(s) were never named by this session: no "
               "Edit/Write call on them, no Bash or owner `!` command spelling them "
               "out, and not "
               "after `--` on this commit's own command line. (The session transcript "
               "can be hours behind; naming the paths after `--` does not depend on it.)")
    return (
        "\nBLOCKED: concurrent-session commit guard\n\n"
        f"{why}\n{peer_line}\n\n{listing}\n\n"
        "If they are another session's work, leave them out. This form commits only\n"
        "the paths you name and ignores the rest of the index:\n"
        "    git commit -F MESSAGE_FILE -- <your paths>   (MESSAGE_FILE: write the message there first)\n"
        "To unstage one instead:  git restore --staged <path>\n"
        "    (not `git rm --cached`, which stages a deletion of a tracked file)\n\n"
        "If they ARE yours (a script generated them, or you are landing a peer's\n"
        "finished work on purpose), override with a reason. It is recorded:\n"
        f"    {WAIVE_ENV}='<why>' git commit ...\n")


# ------------------------------------------------------------------ stale-review note

def _load_gate():
    """tools/cross_model_gate.py beside this file, or None when this checkout has none."""
    here = os.path.dirname(os.path.abspath(__file__))
    if not os.path.isfile(os.path.join(here, "cross_model_gate.py")):
        return None
    if here not in sys.path:
        sys.path.insert(0, here)
    import cross_model_gate
    return cross_model_gate


def _numstat(root: Path, a: str, b: str) -> list[tuple[str, int, int]]:
    rows = []
    for line in _git(root, "diff", "--numstat", "--no-renames", a, b).splitlines():
        added, removed, path = line.split("\t", 2)
        rows.append((path, int(added) if added.isdigit() else 0,
                     int(removed) if removed.isdigit() else 0))
    return rows


def _push_base(root: Path) -> str | None:
    """merge-base of main and this commit's parents: origin/main when it resolves, else
    main. During a merge, the newest base over HEAD and every merge head. None when
    neither ref resolves: such a repo has no push range to judge."""
    main_ref = None
    for ref in ("origin/main", "main"):
        r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                           cwd=str(root), capture_output=True, text=True)
        if r.returncode == 0:
            main_ref = ref
            break
    if main_ref is None:
        return None
    bases = [_git(root, "merge-base", main_ref, h).strip()
             for h in ["HEAD", *merge_heads(root)]]
    for b in bases:
        if all(subprocess.run(["git", "merge-base", "--is-ancestor", o, b],
                              cwd=str(root)).returncode == 0 for o in bases):
            return b
    return bases[0]


def coverage_at(gate, root: Path, rows: list[dict], rev: str, required: set[str]) -> dict:
    """{path: {family}} at `rev` (a commit or a tree): rows of its exact tree cover every
    path they name; rows of another tree cover a path whose blob is unchanged. The first
    half is check()'s `"tree" in row` branch, repeated (parity test in the guard's tests;
    source fix filed for a shared coverage_at in cross_model_gate)."""
    tree = gate.tip_tree(root, rev)
    cov: dict[str, set[str]] = {}
    for row in rows:
        if tree and gate.row_is_usable(row) and row.get("tree") == tree:
            for pth in row.get("paths") or []:
                if pth in required:
                    cov.setdefault(pth, set()).add(gate.row_model(row))
    for pth, fams in gate.blob_coverage(root, rows, rev, tree, required)[0].items():
        cov.setdefault(pth, set()).update(fams)
    return cov


def stale_review_note(root: Path) -> str:
    """The NOTE text when this commit stales review coverage HEAD had, else ''.

    Never raises: '' when this checkout has no gate or the repo has no main, one line
    on any other error."""
    try:
        gate = _load_gate()
        if gate is None:
            return ""
        base = _push_base(root)
        if base is None:
            return ""
        new = _git(root, "write-tree").strip()
        v = gate.qualifies(_numstat(root, base, new))
        if not v.qualified:
            return ""
        required = set(v.triggers)
        rows, _corrupt, _why = gate.read_gate_ledger(root)
        need = max(1, v.need_models)

        def ok(cov, pth):
            return gate.families_cover(cov.get(pth, set()), need, [], pth, [])

        before = coverage_at(gate, root, rows, "HEAD", required)
        after = coverage_at(gate, root, rows, new, required)
        staled = sorted(p for p in required if ok(before, p) and not ok(after, p))
        if not staled:
            return ""
        also = sorted(p for p in required if not ok(after, p) and p not in staled)
        fams = sorted(set().union(*(before.get(p, set()) for p in staled)))
        lines = [f"\nNOTE (commit proceeds): this commit stales the review of "
                 f"{len(staled)} path(s) that HEAD had covered ({', '.join(fams)}), "
                 f"because it changes them:"]
        lines += [f"    {p}" for p in staled]
        if also:
            lines.append(f"The push gate also needs {len(also)} path(s) no review "
                         f"covers yet:")
            lines += [f"    {p}" for p in also]
        lines.append("Re-review all of them in one round before the push:")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from outside_text import Raw, render_command
        # A path starting with "-" would be read as an option; "./" names the same file.
        lines.append("    " + render_command(
            ["PYTHONIOENCODING=utf-8", "python3", "tools/codex_verify.py", Raw("--paths")]
            + [f"./{p}" if p.startswith("-") else p for p in staled + also]) + " ...")
        return "\n".join(lines) + "\n"
    except Exception as exc:  # noqa: BLE001 -- a note must never change the commit
        return f"(stale-review note skipped: {exc})\n"


# ---------------------------------------------------------------- open-branch overlap note

OVERLAP_SECONDS = 10     # total for the note; the replay of the incident took 0.5 s


def overlap_note(root: Path, staged: list[str]) -> str:
    """prior_art.commit_note's text, or one line saying why it could not check. Never
    raises. Nothing during a merge: those staged files are the other side's."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if not os.path.isfile(os.path.join(here, "prior_art.py")):
            raise RuntimeError("this checkout has no tools/prior_art.py")
        sys.path.insert(0, here)
        import prior_art
        if merge_heads(root):
            return ""
        return prior_art.commit_note(root, staged, OVERLAP_SECONDS)
    except Exception as exc:  # noqa: BLE001 -- a note must never change the commit
        why = " ".join(str(exc).split())[:120]
        return f"(open-branch overlap not checked: {why})\n"


def _print_overlap_note(root: Path, staged: list[str]) -> None:
    note = overlap_note(root, staged)
    try:
        print(note, end="", file=sys.stderr)
    except Exception:  # noqa: BLE001 -- main() would turn a failed print into a refusal
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo-root", default=".")
    args = ap.parse_args(argv)
    root = Path(args.repo_root).resolve()
    waive = os.environ.get(WAIVE_ENV, "").strip()

    try:
        staged = staged_paths(root)
        session_id = os.environ.get(SESSION_ENV, "").strip()
        transcripts = transcript_files(config_dir(), session_id) if session_id else []
        need_peers = bool(staged) and bool(session_id) and not transcripts
        peers = (peer_sessions(live_process_rows(), os.getpid(), root)
                 if need_peers else [])
        replayed = replay_unchanged(root, staged)
        v = decide(staged, session_id=session_id, transcripts=transcripts,
                   peers=peers, root=root,
                   commit_command=commit_pathspecs(
                       invoking_commit_command(os.getpid()),
                       os.environ.get("GIT_INDEX_FILE", "")),
                   merged=merged_unchanged(root, staged),
                   replayed=replayed,
                   replay_continue=bool(replayed)
                   and invoking_replay_continue(os.getpid()),
                   picked=_picked_or_empty(root) if replayed else "")
        if not v.blocked:
            print(stale_review_note(root), end="", file=sys.stderr)
            _print_overlap_note(root, staged)
            return 0
        if waive:
            log = record_waiver(root, v.paths, waive, v.mode)
            print(f"concurrent-session commit guard WAIVED: {waive}\n"
                  f"  {len(v.paths)} path(s) recorded in {log}", file=sys.stderr)
            print(stale_review_note(root), end="", file=sys.stderr)
            _print_overlap_note(root, staged)
            return 0
        if not need_peers:
            peers = peer_sessions(live_process_rows(), os.getpid(), root)
        print(_message(v, peers), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 -- a guard that crashes must say so
        if waive:
            print(f"concurrent-session commit guard errored ({exc}); waived: {waive}",
                  file=sys.stderr)
            return 0
        print(f"\nBLOCKED: concurrent-session commit guard could not run: {exc}\n"
              f"  Override with a reason:  {WAIVE_ENV}='<why>' git commit ...\n",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
