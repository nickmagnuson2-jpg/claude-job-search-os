#!/usr/bin/env python3
"""suite_record.py -- run the FULL test suite on the merged tree of base + branch, and record
a pass a gate can check.

    run   --branch B [--base origin/main] [--timeout S] [--wait 0] [--processes 4]
                                                             build merged tree, run, record
    check --tip T    [--base origin/main]                    exit 0 if that tree has a pass
    status [--branch B]                                      exit 0 free / 1 held (per branch)

WHY (2026-11-09): six PRs merged on per-branch tests only, and no full suite ran on the
merged tree. A hand-run "merged-result check" then collected 0 tests while its output read
like a pass: zsh passed an unquoted $TESTS as one argument, and `| tail` hid pytest's exit 5.
This tool turns "the full suite passed on the merged tree" into a ledger row instead of a
claim, and refuses every way that run can look green without being green:

  - pytest runs from an argv LIST (no shell, no word-splitting) and its returncode is read
    directly (no pipe can hide it);
  - a pass is recorded ONLY IF returncode == 0 AND the report shows no failures and no
    errors AND collected > 0 AND not every collected test skipped. The counts come from
    pytest's own JUnit XML report, not from parsing terminal text;
  - every other outcome (timeout, zero collected, all skipped, exit 5, failures, merge
    conflict, git error, missing report) prints a JSON object naming itself and exits 1.

The merged tree is built with `git merge-tree --write-tree` (no checkout is touched), turned
into a commit with `git commit-tree`, and run in a NEW detached worktree under a fresh
tempfile.mkdtemp() directory. A finally block deletes that directory and git's record of
that one worktree, and touches no other worktree.

Rows are keyed to the merged TREE, so rewording a commit keeps its record while any content
change on either side needs a new run. The ledger is <main checkout>/tools/.suite-ledger.jsonl
(gitignored), resolved through `git rev-parse --git-common-dir` so every linked worktree
shares one ledger:

    {"kind": "suite", "verdict": "pass", "tree", "branch", "base", "base_sha", "branch_tip",
     "merged_commit", "collected", "passed", "failed", "errors", "skipped",
     "skips_by_reason": [{"reason", "count"}], "duration_s", "recorded_at", "tool_version"}

A row since 2026-12-27 also has "processes", "process_s" (seconds of each) and "peak_rss_mb"
(the highest sum of their resident memory, null when ps could not be read). The counts are sums.

SPLIT (2026-12-27, ruling by Nick): the suite runs over PROCESSES pytest processes. (A prototype,
one run of each: 11 min 40 s against 44 min in one, with the same results.) pytest first lists its
tests (--collect-only); the files are divided by their times in the last pass (split_files); and a
pass needs, for every file, as many tests in the reports as pytest listed (split_mismatch), so a
file in no list or in two is refused. One process that dies stops the others; failing tests do
not. --processes 1 tells a collision between two tests that ran at once from a real failure. There
is no fallback.

skips_by_reason (2026-11-24) is also in every failure payload that has a report. Its counts
sum to "skipped" (xfails are filed under <skipped> by JUnit, so they appear here too).

A run that does not pass leaves a row too (2026-12-23; before that only passes did, so the
suite hours of a swarm undercounted): kind "suite", verdict "fail", "timeout", "interrupted"
(TERM) or "refused" (pytest never started), with the code, the message, the counts, "failing"
(test ids; "failing_from" says whether the JUnit report or the log named them) and "log".
is_pass_row alone decides what a pass is, and none of these is one. Two refusals leave no row:
no git repository (there is no ledger to find) and an unreadable ledger.

LOG: each pytest process writes to a file beside the branch locks (live_log_path), named in the holder
record, so `status` reports the percent done, the passed count and the failing ids of a running
suite. A pass deletes it; any other run keeps it, the newest KEEP_LOGS files per ledger. In a
row or a status, "log" is the first log with a failure (else the first), "logs" all of them.

TIME LIMIT: without --timeout, default_timeout: LIMIT_FACTOR times the longest of the newest
RECENT_PASSES PASS rows, never under DEFAULT_TIMEOUT. On 2026-12-22 a passing suite ended 3.4 s
under the fixed 3600 s limit and another was stopped by it.

STOP: TERM to a `run` kills the process group of every pytest, frees the lock and exits 1 with code
"interrupted".

REUSE (suite-reuse-1202, 2026-12-02): `run --reuse` exits 0 with "reused": true and
"recorded": false, writing no row, when a PASS row carries this merge's reuse_key (merged
tree AND base_sha); the stack check, the merge and the gate still run first. land_branch
--merge-push passes it, so a morning landing does not rerun a suite the builder already
passed on the identical merge.

Exit codes: run 0 recorded or reused / 1 not recorded. check 0 pass on record / 1 none (incl. a merge
conflict) / 2 usage error, bad ref, or unreadable ledger. status 0 free / 1 held / 2 the lock
could not be located or opened (no git repository, or an unusable lock directory).

LOCK (C2, 2026-11-23): `run` holds inbox_lock.file_lock on the shared ledger for the whole run,
and pytest inherits the lock fd, so the slot stays held until pytest itself exits. A second
`run` refuses with code suite_locked and names the holder, or queues with --wait SECONDS.
`check` never takes the lock. LIMIT: only copies of this file that carry the lock take it. A
worktree branched before C2 landed runs unlocked until it rebases (Grok 585ac8c5 F2).
PER BRANCH (S11, 2026-11-29): the lock is per branch. Runs on different branches go at once; a
second run on the SAME branch refuses as above. Each run also holds the ledger's lock SHARED,
which a copy from before S11 takes exclusive, so old and new copies still exclude each other.
`status` exits 1 while any suite runs and lists every running branch; `status --branch B` asks
only B's lock. How many suites run at once is the org's decision (its memory gate), not this
lock's.

LIMIT: the suite runs on tracked files only. Gitignored trees (data/, output/) are absent in
the temp worktree. It is a linked worktree, so tests marked live_data skip there
(tests/conftest.py skips them when .git is a file); on a fresh clone they would run.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import re
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

TOOL_VERSION = "1"
LEDGER = Path("tools") / ".suite-ledger.jsonl"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stack_check  # noqa: E402  (codify #3: one rule, shared with land_branch)
from inbox_lock import LockTimeout, file_lock, held_fd, lock_path_for  # noqa: E402

DEFAULT_BASE = "origin/main"
DEFAULT_TIMEOUT = 3600   # the floor of default_timeout
RECENT_PASSES = 20
LIMIT_FACTOR = 1.5
KEEP_LOGS = 80
PROCESSES = 4
MAX_PROCESSES = 8
POLL_S = 0.1             # how often the running processes are looked at
RSS_EVERY_S = 5
_INTERRUPTS = (signal.SIGTERM, signal.SIGINT)
_IDENT = {"GIT_AUTHOR_NAME": "suite_record", "GIT_AUTHOR_EMAIL": "suite_record@localhost",
          "GIT_COMMITTER_NAME": "suite_record", "GIT_COMMITTER_EMAIL": "suite_record@localhost"}


class GitError(Exception):
    pass


class LedgerError(Exception):
    """The ledger exists but cannot be read. Never read as "no record"."""


class SuiteLocked(Exception):
    """Another `run` holds the suite lock. `holder` is what that run recorded about itself."""

    def __init__(self, holder: dict):
        self.holder = holder


class Terminated(BaseException):
    """TERM reached this run. A BaseException, so no `except Exception` swallows it."""


class _Term:
    """Turns TERM into Terminated, which _run_pytest's own interrupt path handles.

    hold(): from here a TERM is only noted. release(): raises if one was noted. Held while the
    temp worktree is made and pytest is started (a raise inside Popen would lose the pid of a
    pytest that already runs), and from pytest's end on, when the run finishes in seconds."""

    def __init__(self):
        self.held = self.noted = False

    def _on_term(self, signum, frame):
        if self.held:
            self.noted = True
            return
        self.held = True     # a second TERM must not interrupt the clean-up of the first
        raise Terminated

    def hold(self) -> None:
        self.held = True

    def release(self) -> None:
        if self.noted:
            raise Terminated
        self.held = False

    @contextmanager
    def installed(self):
        self.held = self.noted = False
        if threading.current_thread() is not threading.main_thread():
            yield            # only the main thread may set a signal handler
            return
        previous = signal.signal(signal.SIGTERM, self._on_term)
        try:
            yield
        finally:
            signal.signal(signal.SIGTERM, previous)


_TERM = _Term()


class Conflict(Exception):
    def __init__(self, paths: list[str]):
        self.paths = paths


# The child pytest gets these from the caller and nothing else (plus LC_*, and
# PYTHONIOENCODING set here). Any other variable can change what runs: PYTEST_ADDOPTS (-k),
# PYTEST_PLUGINS (a plugin that deselects tests), PYTHONPATH, GIT_DIR, or a tool's own
# override switch. A list of variables to remove misses the next one; this is the list kept.
CHILD_ENV_KEEP = frozenset({"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TERM",
                            "TZ", "LANG"})


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k in CHILD_ENV_KEEP or k.startswith("LC_")}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _git(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """git in `root`, with GIT_* dropped: a GIT_DIR exported by a hook would otherwise
    override -C (the same rule as mutation_check._git)."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          env={**base, **(env or {})})


def resolve_commit(root: Path, ref: str) -> str | None:
    r = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return r.stdout.strip() if r.returncode == 0 else None


def merged_tree(root: Path, base_sha: str, tip_sha: str) -> str:
    """The tree of merging tip into base, without touching any checkout."""
    r = _git(root, "merge-tree", "--write-tree", "--name-only", "--no-messages",
             base_sha, tip_sha)
    lines = r.stdout.splitlines()
    if r.returncode == 1:
        paths = list(dict.fromkeys(ln for ln in lines[1:] if ln))
        raise Conflict(paths)
    if r.returncode != 0:
        raise GitError(f"git merge-tree failed: {r.stderr.strip()}")
    return lines[0].strip()


def common_dir(root: Path) -> Path:
    r = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if r.returncode != 0:
        raise GitError(f"not a git repository: {root}")
    return Path(r.stdout.strip()).resolve()


def ledger_path(root: Path) -> Path:
    return common_dir(root).parent / LEDGER


def admin_dir(wt: Path, common: Path) -> Path | None:
    """git's record of the linked worktree at `wt` (<common dir>/worktrees/<name>), read from
    wt/.git. None unless it lies directly under that worktrees directory, so cleanup can never
    delete anything else."""
    try:
        text = (wt / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    admin = Path(text.removeprefix("gitdir: ")).resolve()
    return admin if admin.parent == (common / "worktrees").resolve() else None


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise LedgerError(f"{path} cannot be read ({e})") from None
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise LedgerError(f"{path} line {n} is not JSON ({e.msg})") from None
        if not isinstance(row, dict):
            raise LedgerError(f"{path} line {n} is not an object")
        rows.append(row)
    return rows


# Fields suite_record's own writer puts on every PASS row (run, above). All 180 PASS rows in
# the live ledger on 2026-12-02 carry all of them; skips_by_reason (added 11-24, on 120) is
# not required. A row lacking one was not written by this tool and never counts as a PASS,
# so a hand-written {kind, verdict, tree} row cannot satisfy `check`, `run --reuse`, or the
# pre-push gate that reads has_pass (org ruling for L5, 2026-12-02).
_ROW_STRINGS = ("tree", "branch", "base", "base_sha", "branch_tip", "merged_commit",
                "recorded_at", "tool_version")
_ROW_COUNTS = ("collected", "passed", "failed", "errors", "skipped")


def _count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def is_pass_row(r: dict) -> bool:
    """A PASS row as suite_record writes it: kind suite, verdict pass, every writer string
    field non-empty, every count a non-negative int, at least one test collected, no
    failures or errors, fewer skipped than collected, and a numeric duration."""
    if r.get("kind") != "suite" or r.get("verdict") != "pass":
        return False
    if not all(isinstance(r.get(k), str) and r.get(k) for k in _ROW_STRINGS):
        return False
    if not all(_count(r.get(k)) for k in _ROW_COUNTS):
        return False
    d = r.get("duration_s")
    if not isinstance(d, (int, float)) or isinstance(d, bool):
        return False
    return (r["collected"] > 0 and r["failed"] == 0 and r["errors"] == 0
            and r["skipped"] < r["collected"])


def has_pass(path: Path, tree: str) -> bool:
    return any(is_pass_row(r) and r.get("tree") == tree for r in read_rows(path))


def reuse_key(tree: str | None, base_sha: str | None) -> tuple:
    """THE suite-reuse key (suite-reuse-1202), defined only here: the merged tree AND the
    base commit it was merged against. `run --reuse` compares the key of the merge it is
    about to test with each PASS row's; land_branch never builds a key, it passes --reuse to
    the main checkout's copy of this tool. The base is in the key, not only the tree, so a
    pass recorded against an older main is never reused after main moves (org, 2026-12-02)."""
    return (tree, base_sha)


def find_pass(path: Path, key: tuple) -> dict | None:
    """The newest writer-shaped PASS row (is_pass_row) whose reuse_key equals `key`, else None.
    LedgerError propagates: an unreadable ledger is a refusal, never a miss."""
    hits = [r for r in read_rows(path)
            if is_pass_row(r) and reuse_key(r.get("tree"), r.get("base_sha")) == key]
    return hits[-1] if hits else None


def default_timeout(path: Path) -> int:
    """The time limit of a run started without --timeout, from the newest PASS rows."""
    try:
        rows = read_rows(path)
    except LedgerError:
        return DEFAULT_TIMEOUT
    recent = [r["duration_s"] for r in rows if is_pass_row(r)][-RECENT_PASSES:]
    return max(DEFAULT_TIMEOUT, math.ceil(LIMIT_FACTOR * max(recent, default=0)))


def append_row(ledger: Path, row: dict) -> None:
    """One row, written with one write call: a reader takes no lock and must not meet half of a
    row that lists many failing tests."""
    ledger.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    with file_lock(append_target(ledger), timeout=60), ledger.open("ab", buffering=0) as f:
        f.write(line)


REUSED_FIELDS = ("recorded_at", "merged_commit", "branch", "branch_tip", "collected", "passed",
                 "skipped", "duration_s", "tool_version")


def parse_junit(path: Path) -> dict | None:
    """Counts from pytest's JUnit XML report, or None when it is missing or unreadable."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    c = {k: sum(int(s.get(k, 0)) for s in suites)
         for k in ("tests", "failures", "errors", "skipped")}
    return {"collected": c["tests"],
            "passed": c["tests"] - c["failures"] - c["errors"] - c["skipped"],
            "failed": c["failures"], "errors": c["errors"], "skipped": c["skipped"]}


def _testcases(path: Path) -> list:
    """The <testcase> elements of one JUnit report; none when it is missing or unreadable."""
    try:
        return list(ET.parse(path).getroot().iter("testcase"))
    except (OSError, ET.ParseError):
        return []


def junit_cases(*paths: Path) -> dict:
    """Per-test detail from the same JUnit reports parse_junit counts.

    skips_by_reason: [{"reason", "count"}], most common first, one entry per distinct skip
    message, so "not passed" in a summary names WHY (2026-11-24: 49 skips read as failures).
    The counts sum to the reports' skipped total, xfails included (JUnit files both under
    <skipped>). failing: "classname::name" of every case with a <failure> or <error>.
    A report that is missing or unreadable adds nothing."""
    reasons: dict[str, int] = {}
    failing = []
    for case in (c for path in paths for c in _testcases(path)):
        for sk in case.findall("skipped"):
            msg = (sk.get("message") or "").strip() or "(no reason given)"
            reasons[msg] = reasons.get(msg, 0) + 1
        if case.find("failure") is not None or case.find("error") is not None:
            failing.append(f"{case.get('classname', '?')}::{case.get('name', '?')}")
    ranked = sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"skips_by_reason": [{"reason": r, "count": c} for r, c in ranked],
            "failing": failing}


# ---------------------------------------------------------------- one suite, several processes

_LISTED_RE = re.compile(r"^(\S.*): (\d+)$")     # `pytest --collect-only -qq`: "path: tests"


def listed_tests(log: Path, junit: Path) -> dict[str, int]:
    """{test file: its number of entries in a report}, as pytest itself lists them. A file that
    skips itself whole is not in the log; the report names it, and it has one entry."""
    found = {m[1]: int(m[2]) for m in map(_LISTED_RE.match, _read_text(log).splitlines()) if m}
    for case in _testcases(junit):
        found[case.get("name", "").replace(".", "/") + ".py"] = 1
    return found


def split_files(sizes: dict[str, int], times: dict[str, float], n: int) -> list[list[str]]:
    """The files divided over at most `n` lists, longest first, always to the list with the least
    so far. A file with no time in `times` gets its size, at the seconds per byte of the others.
    Never an empty list: pytest with no file named runs everything. Each list is sorted, the
    order of the whole suite."""
    known = [f for f in sizes if f in times]
    per_byte = sum(times[f] for f in known) / max(1, sum(sizes[f] for f in known)) or 1
    weight = {f: times.get(f, size * per_byte) for f, size in sizes.items()}
    load, lists = [0.0] * n, [[] for _ in range(n)]
    for f in sorted(weight, key=lambda f: (-weight[f], f)):
        i = min(range(n), key=lambda i: (load[i], len(lists[i])))
        load[i] += weight[f]
        lists[i].append(f)
    return [sorted(x) for x in lists if x]


def _by_file(files, junits: list[Path]):
    """(file, testcase) for every case in the reports. JUnit names a test by its file's dotted
    path and its class; a case of none of `files` is given under that name."""
    dotted = {f.removesuffix(".py").replace("/", "."): f for f in files}
    for case in (c for path in junits for c in _testcases(path)):
        parts = (case.get("classname") or case.get("name", "")).split(".")
        prefixes = [".".join(parts[:i]) for i in range(len(parts), 0, -1)]
        yield next((dotted[p] for p in prefixes if p in dotted), prefixes[0]), case


def split_mismatch(listed: dict[str, int], junits: list[Path]) -> list[str]:
    """"file: N of M" for every file with another number of tests in the reports than pytest
    listed: 0 for a file in no list, twice M for one in two lists. It is compared with pytest's
    own list, never with the lists of split_files, so a mistake there cannot hide itself."""
    seen = Counter(f for f, _ in _by_file(listed, junits))
    return [f"{f}: {seen[f]} of {listed.get(f, 0)}" for f in sorted({*seen, *listed})
            if seen[f] != listed.get(f, 0)]


def times_path(ledger: Path) -> Path:
    return branches_dir(ledger) / "file-times.json"


def read_times(ledger: Path) -> dict[str, float]:
    """Seconds per test file in the last pass; empty when there is none that can be read."""
    return {f: s for f, s in _read_json(times_path(ledger)).items()
            if isinstance(s, (int, float)) and not isinstance(s, bool)}


def write_times(ledger: Path, listed: dict[str, int], junits: list[Path]) -> None:
    """Best effort: without the file, the next run divides by size."""
    times = dict.fromkeys(listed, 0.0)
    for f, case in _by_file(listed, junits):
        times[f] += float(case.get("time", 0))
    path = times_path(ledger)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(times), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


# One result line of `pytest -v`: "path::test[param] FAILED   [ 12%]", with an optional reason in
# brackets. Greedy up to the last result word, so a parameter that spells one is not read as it.
_RESULT_RE = re.compile(r"^(.+::.+) (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?: \(.*\))?"
                        r"\s*\[ *(\d+)%\]$")


def _read_text(log) -> str:
    try:
        return Path(log).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def live_progress(logs) -> dict | None:
    """{"percent", "passed", "failing", "log"} from the pytest -v log of a run, or from the list
    of its logs, finished or still being written; None when there is no log to read. failing:
    test ids, each once, in the order they failed. A test that passed and then failed in teardown
    is failing, not passed. Several logs: percent is their mean (the lists are made to take the
    same time), log the first with a failure, else the first, and "logs" names all."""
    logs = [str(x) for x in (logs if isinstance(logs, list) else [logs]) if x]
    if not any(Path(x).is_file() for x in logs):
        return None
    percents, passed, failing, first_bad = [], set(), {}, None
    for log in logs:
        percent = 0
        for m in map(_RESULT_RE.match, _read_text(log).splitlines()):
            if m is None:
                continue
            percent = int(m[3])
            if m[2] == "PASSED":
                passed.add(m[1])
            elif m[2] in ("FAILED", "ERROR"):
                failing[m[1]] = None
                first_bad = first_bad or log
        percents.append(percent)
    return {"percent": sum(percents) // len(percents), "passed": len(passed - set(failing)),
            "failing": list(failing), "log": first_bad or logs[0],
            **({"logs": logs} if len(logs) > 1 else {})}


def _tail(log: Path, n: int = 15) -> str:
    return "\n".join(_read_text(log).splitlines()[-n:])


def _rss_mb(groups: set[int]) -> int | None:
    """The resident memory of these process groups together, or None when ps cannot say. Shared
    pages count once per process; compressed memory is not in it."""
    try:
        out = subprocess.run(["ps", "-Ao", "pgid=,rss="], capture_output=True, text=True,
                             timeout=2).stdout
        kb = sum(int(rss) for pgid, rss in map(str.split, out.splitlines())
                 if int(pgid) in groups)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return round(kb / 1024) or None


class _Proc:
    """One pytest process of a run: the files it gets (none: all), its own temp folder, its
    report beside that folder, its log, and how it ended."""

    def __init__(self, files: list[str], tmp: Path, log: Path):
        self.files, self.tmp, self.log = files, tmp, log
        self.junit = tmp.with_name(tmp.name + ".xml")
        self.popen = self.started = self.rc = self.seconds = None
        self.stopped = False        # by this tool, so its rc says nothing

    def note_end(self) -> None:
        """Waits for the end, which has come or is near."""
        self.rc, self.seconds = self.popen.wait(), round(time.monotonic() - self.started, 1)

    def died(self) -> bool:
        """Ended in a way no finished run of tests ends: 0 passed, 1 failures, 5 no tests, each
        with a report."""
        return not self.stopped and (self.rc not in (0, 1, 5) or not self.junit.exists())


def _still_running(procs: list[_Proc]) -> bool:
    """Notes every process that has ended. False once all have, or one died."""
    for p in procs:
        if p.rc is None and p.popen.poll() is not None:
            p.note_end()
    ended = [p for p in procs if p.rc is not None]
    return len(ended) < len(procs) and not any(p.died() for p in ended)


def _stop(procs: list[_Proc]) -> None:
    """Kill the process group of every process that runs, all of them before waiting for one."""
    running = [p for p in procs if p.popen is not None and p.rc is None]
    for p in running:
        p.stopped = True
        try:
            os.killpg(p.popen.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):   # it has just ended (macOS: the latter)
            pass
    for p in running:
        p.note_end()


def _run_pytest(wt: Path, procs: list[_Proc], timeout: float, mode: tuple[str, ...] = ("-v",),
                keep_fds: tuple[int, ...] = (), on_start=None) -> tuple[bool, int | None]:
    """Runs `procs` at once. (False on timeout, the highest reading of their memory in MB). No
    process is left running, whichever way this ends; each one's rc says how it ended.

    keep_fds: the suite lock's fds, inherited by pytest. flock belongs to the open file
    description, so while pytest holds its copy the lock outlives this process: killing the
    named holder no longer frees the slot while its pytest keeps running (Grok 585ac8c5 F3).

    on_start(pids): called once every process runs (the holder record stores them).

    Any interrupt while waiting (Ctrl-C, SystemExit) kills the process groups before it
    propagates (parked 1294.F1): pytest runs in its own session, so it would not get the
    terminal's SIGINT, and with the inherited lock fd it would keep the slot held after this
    process unwound. TERM takes the same path: _TERM turns it into an exception, and a TERM held
    since before the start is raised here, once the pids are known. LIMIT: SIGKILL of this
    process cannot be caught; that case is the
    "has exited; its pytest is still running" refusal."""
    _TERM.hold()
    started = next_reading = time.monotonic()
    peak = None
    try:
        for p in procs:
            p.tmp.mkdir()
            # -v, not -q: -q names no test before the end, and live_progress reads the ids.
            # --rootdir: with files named, pytest would take their common folder.
            argv = [sys.executable, "-m", "pytest", *mode, "-p", "no:cacheprovider",
                    "--rootdir=.", f"--junitxml={p.junit}", *p.files]
            p.started = time.monotonic()
            with p.log.open("wb") as out:
                p.popen = subprocess.Popen(argv, cwd=wt, stdout=out, stderr=subprocess.STDOUT,
                                           env={**child_env(), "TMPDIR": str(p.tmp)},
                                           stdin=subprocess.DEVNULL, start_new_session=True,
                                           pass_fds=keep_fds)
        if on_start is not None:
            on_start([p.popen.pid for p in procs])
        _TERM.release()
        while _still_running(procs):
            now = time.monotonic()
            if now - started >= timeout:
                return False, peak
            if now >= next_reading:
                next_reading = now + RSS_EVERY_S
                peak = max(peak or 0, _rss_mb({p.popen.pid for p in procs}) or 0) or None
            time.sleep(POLL_S)
        return True, peak
    finally:
        # A TERM or Ctrl-C would break the stopping off and leave the rest running. Blocked, it
        # waits, and raises at the unblocking, so the run still ends by it. The outer try is for
        # one that comes just before the block.
        try:
            signal.pthread_sigmask(signal.SIG_BLOCK, _INTERRUPTS)
        finally:
            try:
                _stop(procs)
            finally:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, _INTERRUPTS)


# ---------------------------------------------------------------- one suite at a time
# 2026-11-21: two runs overlapped twice in one night, and the org's pgrep check missed
# suite_record runs. The slot is now an flock on the shared ledger (inbox_lock.file_lock), so
# the kernel releases it when a run exits or crashes and no stale lock can outlive its run.
# The holder record sits next to the lock file, outside the repo, and is read only to NAME
# the holder in a refusal; it never decides who holds the lock.

def _alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# PER BRANCH (S11, 2026-11-29; ORG 13:28 suite_locked refusal): the lock is per branch, so
# suites on different branches run at once and a second run on the SAME branch is refused.
# How many run at once is the org's call (its memory gate), never this lock's. Each run also
# holds a SHARED flock on the ledger's own lock file, the lock copies made before this change
# take EXCLUSIVE for a whole run: new runs share it with each other, an old copy's run and a
# new run exclude each other (the old copy assumes it is alone), and `status`, which probes
# that lock exclusively, still reads held while any suite of either copy runs.
# Paths: one directory per ledger beside the ledger's lock sidecar; in it, per branch, the
# lock target and the holder record. One definition: branch_key.

_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def canonical_name(key: str) -> str:
    """A lock key as one spelling: a ref or full sha as given, a bare name as refs/heads/<name>
    (Fable r1 F4: 'feat' and 'refs/heads/feat' took two locks)."""
    if key.startswith("refs/") or _FULL_SHA_RE.fullmatch(key):
        return key
    return f"refs/heads/{key}"


def branch_key(branch: str) -> str:
    """File-name-safe and collision-free: a readable prefix plus a hash of the canonical name."""
    name = canonical_name(branch)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name.removeprefix("refs/heads/"))[:60]
    return f"{safe}-{hashlib.sha256(name.encode('utf-8')).hexdigest()[:12]}"


def lock_keys(root: Path, branch: str) -> list[str]:
    """The locks a run of `branch` takes, sorted (one order, so two runs cannot deadlock).
    A name git resolves to a local branch: refs/heads/X, however it was spelled. Anything else
    git resolves to a commit (a sha, short or full, a tag): every branch whose tip it is, or the
    full sha when none is (Fable r1 F4, ORG 11 ruling). A name git cannot resolve: keyed as a
    branch name; the run then fails on the missing ref."""
    full = _git(root, "rev-parse", "--symbolic-full-name", branch)
    name = full.stdout.strip() if full.returncode == 0 else ""
    if name.startswith("refs/heads/"):
        return [name]
    sha = resolve_commit(root, branch)
    if sha is None:
        return [canonical_name(branch)]
    heads = _git(root, "for-each-ref", "--points-at", sha, "--format=%(refname)", "refs/heads/")
    found = sorted(x for x in heads.stdout.split() if x) if heads.returncode == 0 else []
    return found or [sha]


def branches_dir(ledger: Path) -> Path:
    lock = lock_path_for(ledger)
    return lock.with_name(lock.name + ".branches")


def branch_target(ledger: Path, branch: str) -> Path:
    """The path file_lock locks for one branch's suite (its sidecar is derived from it)."""
    return branches_dir(ledger) / branch_key(branch)


def live_log_path(ledger: Path, branch: str) -> Path:
    """Where this process's run of `branch` writes pytest's output. Outside the repo and outside
    the temp worktree, so it outlives a run that is killed."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return branches_dir(ledger) / "logs" / f"{branch_key(branch)}-{stamp}-{os.getpid()}.log"


def prune_logs(folder: Path, keep: int) -> None:
    """Delete all but the newest `keep` logs. A running suite's log is among the newest: it is
    being written."""
    def written(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:      # another run passed and deleted its log since the glob
            return 0
    logs = sorted(folder.glob("*.log"), key=written, reverse=True)
    for old in logs[keep:]:
        old.unlink(missing_ok=True)


def append_target(ledger: Path) -> Path:
    """The path file_lock locks for the one-line ledger append (runs can finish together)."""
    return ledger.with_name(ledger.name + ".append")


def holder_path(ledger: Path, branch: str | None = None) -> Path:
    """One branch's holder record, or (branch None) the record of a run from a copy made
    before the per-branch lock, which status still names."""
    if branch is not None:
        return branches_dir(ledger) / (branch_key(branch) + ".holder.json")
    lock = lock_path_for(ledger)
    return lock.with_name(lock.name + ".holder.json")


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_holder(ledger: Path, branch: str | None = None) -> dict:
    return _read_json(holder_path(ledger, branch))


def _stale(h: dict) -> bool:
    """A record is stale when the run that wrote it AND every pytest it started (pytest_pids,
    written once pytest runs; pytest_pid, the first, is what older copies read) are gone: then neither can be holding the
    lock (parked 1306.F1 / 1322.F4). A dead run with a live pytest is NOT stale: that pytest
    holds the lock through the inherited fds (Grok 585ac8c5 F3). Only records that carry the
    pytest_pid key can be judged; an older copy's record is named as before.
    LIMIT: a reused pid reads as alive."""
    return bool(h) and "pytest_pid" in h and not _alive(h.get("pid")) \
        and not any(_alive(p) for p in [h["pytest_pid"], *h.get("pytest_pids", [])])


def current_holder(ledger: Path, branch: str | None = None) -> dict:
    """The holder record, or {} when it is stale (see _stale)."""
    h = read_holder(ledger, branch)
    return {} if _stale(h) else h


def running_holders(ledger: Path) -> list[dict]:
    """Every live holder record: each branch's, then an old copy's. Read only to NAME holders;
    the locks alone decide held. Oldest first."""
    found = []
    d = branches_dir(ledger)
    try:
        paths = sorted(d.glob("*.holder.json"))
    except OSError:
        paths = []
    seen = set()
    for path in paths:
        h = _read_json(path)
        mark = (h.get("pid"), h.get("started_at"), h.get("branch"))
        if h and not _stale(h) and mark not in seen:
            seen.add(mark)
            found.append(h)
    legacy = current_holder(ledger)
    if legacy:
        found.append(legacy)
    return sorted(found, key=lambda h: str(h.get("started_at", "")))


def _note_pytest_pids(ledger: Path, pids: list[int], branch: str | None = None,
                      logs: list[Path] = ()) -> None:
    """Add the pids and live logs of the pytest processes to this run's holder record. Called
    under the lock by its holder."""
    h = read_holder(ledger, branch)
    if h.get("pid") == os.getpid():
        hp = holder_path(ledger, branch)
        tmp = hp.with_name(hp.name + ".tmp")
        tmp.write_text(json.dumps({**h, "pytest_pid": pids[0], "pytest_pids": pids,
                                   **({"log": str(logs[0]), "logs": [str(x) for x in logs]}
                                      if logs else {})}), encoding="utf-8")
        os.replace(tmp, hp)


_SHARED: dict[str, int] = {}   # str(lock_path_for(ledger)) -> fd holding LOCK_SH


def shared_fd(ledger: Path) -> int | None:
    """The fd this process holds the ledger's lock SHARED on inside suite_lock, else None.
    Handed to pytest with the branch lock's fd, so both outlive a killed run (C2)."""
    return _SHARED.get(str(lock_path_for(ledger)))


@contextmanager
def _shared_ledger_lock(ledger: Path, deadline: float):
    lock = lock_path_for(ledger)
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise
                if time.monotonic() >= deadline:
                    raise LockTimeout(f"an old-copy suite run holds {lock}") from None
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    except BaseException:
        os.close(fd)
        raise
    _SHARED[str(lock)] = fd
    try:
        yield fd
    finally:
        _SHARED.pop(str(lock), None)
        os.close(fd)


@contextmanager
def suite_lock(ledger: Path, branch: str, wait: float, keys: list[str] | None = None):
    """Hold the ledger lock shared and every key's branch lock (default: the branch's own)
    for the block. Raises SuiteLocked, naming the holder, if any is still held after `wait`."""
    keys = sorted({canonical_name(k) for k in (keys or [branch])})
    deadline = time.monotonic() + wait
    stack = ExitStack()
    try:
        try:
            stack.enter_context(_shared_ledger_lock(ledger, deadline))
        except LockTimeout:
            raise SuiteLocked(current_holder(ledger)) from None
        for key in keys:
            target = branch_target(ledger, key)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                stack.enter_context(file_lock(target,
                                              timeout=max(0.0, deadline - time.monotonic())))
            except LockTimeout:
                raise SuiteLocked(current_holder(ledger, key)) from None
    except BaseException:
        stack.close()
        raise
    with stack:
        record = json.dumps({
            "pid": os.getpid(), "branch": branch,
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "session": os.environ.get("CLAUDE_SESSION_ID", ""),
            "pytest_pid": None,     # set once pytest runs (_note_pytest_pid)
        })
        paths = [holder_path(ledger, k) for k in keys]
        for hp in paths:
            hp.write_text(record, encoding="utf-8")
        try:
            yield keys
        finally:
            # Removed before the locks are released, so a reader never sees this run named
            # after the next run on this branch has taken the lock.
            for hp in paths:
                hp.unlink(missing_ok=True)


def _out(payload: dict, code: int) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return code


def _fail(code: str, message: str, **extra) -> int:
    return _out({"status": "fail", "code": code, "message": message, "recorded": False,
                 **extra}, 1)


class _Attempt:
    """One `run` that has a ledger. fail() is its only way to end without a pass, so every such
    end leaves a row."""

    def __init__(self, ledger: Path, branch: str, base: str, processes: int = PROCESSES):
        self.ledger = ledger
        self.ids = {"branch": branch, "base": base}
        self.processes = processes
        self.logs: list[Path] = []          # set once pytest is about to start
        self.started: float | None = None

    def fail(self, code: str, message: str, **extra) -> int:
        _TERM.hold()        # a TERM from here on would leave a second row for one run
        verdict = (code if code in ("timeout", "interrupted") else
                   "refused" if self.started is None else "fail")
        facts = {**self.ids, **extra}
        if self.started is not None:
            progress = live_progress(self.logs) or {}
            junit = "collected" in facts        # a readable report beats the log
            facts = {"duration_s": round(time.monotonic() - self.started, 1),
                     **({**progress, **facts} if junit else {**facts, **progress}),
                     "failing_from": "junit" if junit else "log"}
        row = {"kind": "suite", "verdict": verdict, "code": code, "message": message[:500],
               **{k: v for k, v in facts.items() if k not in ("output_tail", "holder")},
               "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "tool_version": TOOL_VERSION}
        if code != "ledger_unreadable":     # never append to a ledger that does not parse
            try:
                append_row(self.ledger, row)
            except OSError as e:            # the run's own outcome is still what is reported
                facts["row_error"] = str(e)
        return _fail(code, message, **facts)


def cmd_run(root: Path, branch: str, base: str, timeout: int | None = None, wait: float = 0,
            reuse: bool = False, processes: int = PROCESSES) -> int:
    try:
        common_git = common_dir(root)
    except GitError as e:
        return _fail("git_error", str(e))
    ledger = common_git.parent / LEDGER
    if timeout is None:
        timeout = default_timeout(ledger)
    attempt = _Attempt(ledger, branch, base, processes)
    with _TERM.installed():
        try:
            return _run_in_slot(root, common_git, attempt, branch, base, timeout, wait, reuse)
        except Terminated:
            # Raised through suite_lock, so pytest is gone and the locks are free by now.
            return attempt.fail("interrupted", "stopped by TERM")


def _run_in_slot(root: Path, common_git: Path, attempt: _Attempt, branch: str, base: str,
                 timeout: int, wait: float, reuse: bool) -> int:
    try:
        with suite_lock(attempt.ledger, branch, wait, lock_keys(root, branch)) as keys:
            return _run_locked(root, common_git, attempt, branch, base, timeout, keys,
                               reuse=reuse)
    except SuiteLocked as e:
        h = e.holder
        who = (f"pid {h.get('pid', '?')} on branch {h.get('branch', '?')}, "
               f"started {h.get('started_at', '?')}") if h else "a run that has not named itself yet"
        if h and not _alive(h.get("pid")):
            who += (" (that process has exited; its pytest is still running and holds the "
                    "lock until it finishes)")
        return attempt.fail("suite_locked", f"another suite is running: {who}. Retry later, or "
                            "pass --wait SECONDS to queue behind it.", holder=h, waited_s=wait)


def _holder_view(h: dict) -> dict:
    pid = h.get("pid") if h else None
    return {"branch": h.get("branch") if h else None,
            "started_at": h.get("started_at") if h else None, "pid": pid,
            "pid_alive": _alive(pid) if pid is not None else None,
            "progress": live_progress(h.get("logs") or h.get("log")) if h else None}


def _probe(target: Path) -> bool:
    """True when `target`'s lock is held, by this process or another: one non-blocking
    attempt, released at once. OSError (an unusable lock location) propagates."""
    # file_lock is re-entrant within a thread: inside this process's own hold the probe would
    # enter without asking the kernel and read free (Codex S6d r4 F1, P0). Ask first.
    if held_fd(target) is not None:
        return True
    try:
        with file_lock(target, timeout=0):
            pass
    except LockTimeout:
        return True
    return False


def cmd_status(root: Path, branch: str | None = None) -> int:
    """Whether a suite is running, read from the locks themselves (2026-11-25, S6d; per
    branch since S11, 2026-11-29).

    The org used to grant the suite slot by parsing `ps`, and that reading was wrong twice in
    one night. With no --branch this asks the ledger's own lock, exclusively: every run holds
    it (a run from this copy shared, a run from a copy made before S11 exclusive), so exit 1
    means some suite is running, whichever copy started it. `held` names every running
    branch from its holder record (the lock alone decides held); with no record yet (a run
    that has not named itself) the list is empty and the top-level fields are null. The
    top-level branch / started_at / pid / pid_alive name the oldest holder, as before.
    pid_alive false means the run that took the lock has exited while its pytest still holds
    it. progress (live_progress) is null until pytest starts and for a run of a copy older than
    2026-12-23, whose record names no log. With --branch B it asks only B's own lock (every
    spelling of B takes one lock): exit 0
    means B's lock is free. B may still not start: a run from a copy made before S11 holds
    the ledger exclusively and refuses every new run (Fable r1 F3).
    LIMIT: the probe holds the lock for an instant, so a `run` started at that same instant
    (with the default --wait 0) refuses with suite_locked. The slot flow (status, then a
    grant, then run) never starts a run during the probe.
    """
    try:
        ledger = common_dir(root).parent / LEDGER
    except GitError as e:
        # Exit 2, as `check` does: exit 1 means held, and an error must not read as either.
        return _out({"status": "error", "code": "git_error", "message": str(e)}, 2)
    try:
        if branch is not None:
            for key in lock_keys(root, branch):
                if _probe(branch_target(ledger, key)):
                    h = current_holder(ledger, key)
                    return _out({"status": "held", **_holder_view(h), "branch": branch}, 1)
            return _out({"status": "free", "branch": branch}, 0)
        held = _probe(ledger)
    except OSError as e:
        # The lock sidecar could not be created or opened (Codex S6d r3 F1): neither free nor
        # held, so exit 2, never the 1 that means held. LockTimeout subclasses OSError, so
        # _probe catches it first.
        return _out({"status": "error", "code": "lock_error", "message": str(e)}, 2)
    if not held:
        return _out({"status": "free", "held": []}, 0)
    holders = running_holders(ledger)
    return _out({"status": "held", **_holder_view(holders[0] if holders else {}),
                 "held": [_holder_view(h) for h in holders]}, 1)


def gate_verdict(main: Path, base_sha: str, tip_sha: str,
                 merged_commit: str) -> tuple[str | None, str]:
    """Would the push gate refuse this branch? (None, note) when it would not, else
    (fail code, message). S5, 2026-11-26: a stacked branch passed its suite and then
    failed the gate on its parent's paths 3 times on 11-25, about 16 minutes each.

    merged_commit is the commit run builds (parents base_sha, tip_sha; git's merge
    tree), which is a one-merge chain, so the gate's own merge-push function judges it:
    paths changed against base need rows keyed to the branch tip's tree, plus the open-P0
    check. No gate logic is copied here.

    A tip that already IS a verified merge chain (land_branch --merge-push --suite runs
    the suite on its chain tip) is judged as that chain, check_chain(main, base, tip),
    the push land_branch will make: merging it into base again would put the chain tip's
    merge tree where a branch tip belongs, which no review row is keyed to. It is never
    skipped: Codex 2026-11-26 F1 (P0) showed a skip on chain shape let any hand-built
    chain run unjudged, since walk() proves topology, not that preview_gate ran. Limit:
    during land_branch --dry-run, review rows not yet copied to main's ledger (its
    backfill, normally empty because codex_verify mirrors) are not seen here, so such a
    dry run refuses; fail closed. There is no option to turn this check off.

    Fails closed: a gate that cannot answer refuses, as the push gate does.
    """
    import cross_model_gate
    import merge_chain
    with _no_git_env():
        return _gate_verdict(cross_model_gate, merge_chain, main, base_sha, tip_sha,
                             merged_commit)


@contextlib.contextmanager
def _no_git_env():
    """GIT_* dropped while the gate runs, the rule _git above follows: merge_chain._git
    and cross_model_gate pass os.environ to git, so a GIT_DIR exported by a hook would
    point them at another repository than `main` (test_a_stray_git_dir_does_not_redirect
    _the_run). The source fix belongs in those modules; reported to the org 2026-11-26."""
    saved = {k: v for k, v in os.environ.items() if k.startswith("GIT_")}
    for k in saved:
        del os.environ[k]
    try:
        yield
    finally:
        os.environ.update(saved)


def _gate_verdict(cross_model_gate, merge_chain, main: Path, base_sha: str, tip_sha: str,
                  merged_commit: str) -> tuple[str | None, str]:
    judged = merged_commit
    try:
        merge_chain.walk(main, base_sha, tip_sha)
        judged = tip_sha
    except merge_chain.ChainError:
        pass
    except merge_chain.GitError as e:
        return "gate_unreadable", f"could not read {tip_sha[:8]} as a merge chain: {e}"
    try:
        v = cross_model_gate.check_chain(main, base_sha, judged)
    except Exception as e:  # any failure inside the gate: refuse, never run unjudged
        return "gate_unreadable", f"the push gate failed: {type(e).__name__}: {e}"
    if v is None:
        return "gate_unreadable", ("the push gate did not judge "
                                   f"{judged[:8]} as a merge chain")
    if v.blocked:
        return "gate_would_refuse", ("the push gate would refuse this branch, so the "
                                     "suite was not started.\n" + v.message)
    return None, v.message


def _run_locked(root: Path, common_git: Path, attempt: _Attempt, branch: str, base: str,
                timeout: int, keys: list[str], reuse: bool = False) -> int:
    ledger = attempt.ledger
    base_sha = resolve_commit(root, base)
    tip_sha = resolve_commit(root, branch)
    if base_sha is None or tip_sha is None:
        missing = base if base_sha is None else branch
        return attempt.fail("git_error", f"{missing} is not a commit in {root}")
    try:
        stale = stack_check.check(str(root), branch, base_sha)  # codify #3
    except stack_check.StackCheckError as e:
        return attempt.fail("git_error", str(e))
    if stale:
        return attempt.fail("stale_stack", stack_check.format_refusals(branch, stale),
                            parents=[r.parent for r in stale])
    try:
        tree = merged_tree(root, base_sha, tip_sha)
    except Conflict as e:
        return attempt.fail("merge_conflict", f"merge conflict in: {', '.join(e.paths)}",
                            paths=e.paths)
    except GitError as e:
        return attempt.fail("git_error", str(e))
    ct = _git(root, "commit-tree", tree, "-p", base_sha, "-p", tip_sha, "-m",
              f"suite_record: merge {branch} into {base}", env=_IDENT)
    if ct.returncode != 0:
        return attempt.fail("git_error", f"git commit-tree failed: {ct.stderr.strip()}")
    merged_commit = ct.stdout.strip()
    ids = {"tree": tree, "branch": branch, "base": base, "base_sha": base_sha,
           "branch_tip": tip_sha, "merged_commit": merged_commit}
    attempt.ids = ids
    refuse, gate = gate_verdict(common_git.parent, base_sha, tip_sha, merged_commit)
    if refuse:
        return attempt.fail(refuse, gate)
    if reuse:
        # After the stack check, the merge and the gate, all unchanged: reuse skips pytest
        # only. The key is this merge's (tree, base_sha), with base_sha resolved just above.
        try:
            hit = find_pass(ledger, reuse_key(tree, base_sha))
        except LedgerError as e:
            return attempt.fail("ledger_unreadable", str(e))
        if hit is not None:
            return _out({"status": "ok", "action": "run", **ids, "recorded": False,
                         "reused": True, "reused_row": {k: hit.get(k) for k in REUSED_FIELDS},
                         "ledger": str(ledger), "gate": gate}, 0)

    _TERM.hold()        # until _run_pytest has every pytest's pid
    tmp = Path(tempfile.mkdtemp(prefix="suite-record-"))
    wt = tmp / "wt"
    admin = None
    try:
        add = _git(root, "worktree", "add", "--detach", str(wt), merged_commit)
        if add.returncode != 0:
            return attempt.fail("git_error", f"git worktree add failed: {add.stderr.strip()}")
        # Read git's record of this worktree now, before the merged tree's code runs in it:
        # that code can rewrite wt/.git, so it must not choose what cleanup deletes.
        admin = admin_dir(wt, common_git)
        log = live_log_path(ledger, branch)
        log.parent.mkdir(parents=True, exist_ok=True)
        prune_logs(log.parent, KEEP_LOGS - attempt.processes)
        attempt.started = time.monotonic()
        fds = tuple(fd for fd in [held_fd(branch_target(ledger, k)) for k in keys]
                    + [shared_fd(ledger)] if fd is not None)

        def run_all(procs: list[_Proc], mode: tuple[str, ...]) -> tuple[bool, int | None]:
            attempt.logs = [p.log for p in procs]

            def noted(pids: list[int]) -> None:
                for k in keys:
                    _note_pytest_pids(ledger, pids, k, attempt.logs)
            return _run_pytest(wt, procs, timeout - (time.monotonic() - attempt.started),
                               mode=mode, keep_fds=fds, on_start=noted)

        # First pytest lists its tests. When it cannot (an import error, no tests), that is the
        # result, as it is of one process, which then runs nothing either.
        procs = [_Proc([], tmp / "list", log)]
        ended, peak = run_all(procs, ("--collect-only", "-qq"))
        listed = listed_tests(log, procs[0].junit) if ended and procs[0].rc == 0 else {}
        if listed:
            log.unlink(missing_ok=True)
            sizes = {f: (wt / f).stat().st_size if (wt / f).is_file() else 0 for f in listed}
            procs = [_Proc(files, tmp / str(i), log.with_name(f"{log.stem}-{i}.log")) for i, files
                     in enumerate(split_files(sizes, read_times(ledger), attempt.processes))]
            ended, peak = run_all(procs, ("-v",))
        _TERM.hold()
        duration = round(time.monotonic() - attempt.started, 1)
        ran = {"processes": len(procs), "process_s": [p.seconds for p in procs],
               "peak_rss_mb": peak}
        if not ended:
            return attempt.fail("timeout", f"timeout after {timeout} s", duration_s=duration,
                                **ran)
        # The process whose exit code speaks for the run: the one that died, else the first with
        # failures. 5 (no tests) speaks only when all say it: a list can hold nothing but files
        # that skip themselves.
        speaks = next((p for p in procs if p.died()), None) or next(
            (p for p in procs if p.rc == 1 and not p.stopped), None)
        rc = speaks.rc if speaks else 5 if all(p.rc == 5 for p in procs) else 0
        where = (f" in process {procs.index(speaks) + 1} of {len(procs)}"
                 if speaks and len(procs) > 1 else "")
        junits = [p.junit for p in procs]
        each = [parse_junit(j) for j in junits]
        counts = {k: sum(c[k] for c in each) for k in each[0]} if all(each) else None
        cases = junit_cases(*junits)
        skips = cases["skips_by_reason"]
        # Every failing test by name: the report dies with the temp dir, and the 15-line
        # output_tail named 14 of S12's 19 failures (ORG ae route, 2026-11-30).
        common = {"returncode": rc, "duration_s": duration, **ran,
                  "output_tail": _tail((speaks or procs[0]).log),
                  **(counts or {}), "skips_by_reason": skips,
                  "failing": cases["failing"]}
        if rc == 5 and not speaks:
            return attempt.fail("pytest_exit_5", "pytest exit 5: collected 0 tests", **common)
        if counts is None:
            if speaks and each[procs.index(speaks)]:    # it reported; the stopped ones did not
                return attempt.fail(f"pytest_exit_{rc}", f"pytest exit {rc}{where}; the other "
                                    "processes were stopped", **common)
            return attempt.fail("no_report", f"pytest exit {rc}{where} wrote no readable JUnit "
                                "report", **common)
        # The report is the evidence, not the exit code: a hook can force exit 0.
        if counts["failed"] or counts["errors"]:
            return attempt.fail("tests_failed",
                                f"{counts['failed']} failed, {counts['errors']} errors, "
                                f"{counts['passed']} passed", **common)
        if rc != 0:
            return attempt.fail(f"pytest_exit_{rc}", f"pytest exit {rc}{where}", **common)
        wrong = split_mismatch(listed, junits)
        if wrong:
            return attempt.fail("split_mismatch", "tests in the reports against tests listed by "
                                f"pytest, {len(wrong)} files differ, {len(listed)} listed: "
                                f"{'; '.join(wrong[:5])}",
                                files=wrong, **common)
        if counts["collected"] <= 0:
            return attempt.fail("zero_collected", "collected 0 tests", **common)
        if counts["skipped"] >= counts["collected"]:
            return attempt.fail("all_skipped", f"all {counts['collected']} collected tests skipped",
                                **common)
        row = {"kind": "suite", "verdict": "pass", **ids, **counts, "skips_by_reason": skips,
               "duration_s": duration, **ran,
               "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "tool_version": TOOL_VERSION}
        append_row(ledger, row)
        write_times(ledger, listed, junits)
        for p in procs:
            p.log.unlink(missing_ok=True)
        return _out({"status": "ok", "action": "run", **row, "recorded": True,
                     "ledger": str(ledger), "gate": gate}, 0)
    finally:
        # Only this run's worktree is cleaned up: its directory, then git's record of it.
        # A repository-wide `git worktree prune` would also drop the record of any other
        # worktree whose directory is absent at that moment.
        shutil.rmtree(tmp, ignore_errors=True)
        if admin is not None:
            shutil.rmtree(admin, ignore_errors=True)


def cmd_check(root: Path, tip: str, base: str) -> int:
    def err(code: str, message: str) -> int:
        return _out({"status": "error", "code": code, "message": message}, 2)

    base_sha = resolve_commit(root, base)
    tip_sha = resolve_commit(root, tip)
    if base_sha is None or tip_sha is None:
        return err("bad_ref", f"{base if base_sha is None else tip} is not a commit in {root}")
    try:
        tree = merged_tree(root, base_sha, tip_sha)
        ok = has_pass(ledger_path(root), tree)
    except Conflict as e:
        return _out({"status": "ok", "action": "check", "recorded": False,
                     "code": "merge_conflict", "paths": e.paths}, 1)
    except GitError as e:
        return err("git_error", str(e))
    except LedgerError as e:
        return err("ledger_unreadable", str(e))
    return _out({"status": "ok", "action": "check", "tree": tree, "base_sha": base_sha,
                 "tip": tip_sha, "recorded": ok}, 0 if ok else 1)


def _nonneg(v: str) -> float:
    try:
        f = float(v)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {v}") from None
    if not math.isfinite(f):     # parked 1306.F2 / 1322.F3: NaN passed `< 0`, inf never ends
        raise argparse.ArgumentTypeError(f"--wait must be a finite number: {v}")
    if f < 0:
        raise argparse.ArgumentTypeError("--wait must be >= 0")
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run or check the full suite on a merged tree.")
    ap.add_argument("--repo-root", default=".")
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--branch", required=True)
    run.add_argument("--base", default=DEFAULT_BASE)
    run.add_argument("--timeout", type=int, default=None,
                     help=f"seconds pytest may run (default: {LIMIT_FACTOR} times the longest of "
                          f"the last {RECENT_PASSES} passes, at least {DEFAULT_TIMEOUT})")
    run.add_argument("--wait", type=_nonneg, default=0.0,
                     help="seconds to queue behind a running suite (default 0: refuse)")
    run.add_argument("--reuse", action="store_true",
                     help="exit 0 without running pytest when a PASS row has this merge's "
                          "tree and base_sha (reuse_key); the gate still runs")
    run.add_argument("--processes", type=int, choices=range(1, MAX_PROCESSES + 1),
                     default=PROCESSES, metavar="N",
                     help=f"pytest processes the test files are divided over (1 to {MAX_PROCESSES}"
                          f", default {PROCESSES})")
    run.add_argument("--repo-root", dest="repo_root_sub", default=None)
    chk = sub.add_parser("check")
    chk.add_argument("--tip", required=True)
    chk.add_argument("--base", default=DEFAULT_BASE)
    chk.add_argument("--repo-root", dest="repo_root_sub", default=None)
    st = sub.add_parser("status", help="is a suite running: exit 0 free, 1 held (reads the lock)")
    st.add_argument("--branch", default=None,
                    help="only this branch's lock: exit 0 when it could start now")
    st.add_argument("--repo-root", dest="repo_root_sub", default=None)
    args = ap.parse_args(argv)
    root = Path(args.repo_root_sub or args.repo_root)
    if args.command == "run":
        return cmd_run(root, args.branch, args.base, args.timeout, args.wait, args.reuse,
                       args.processes)
    if args.command == "status":
        return cmd_status(root, args.branch)
    return cmd_check(root, args.tip, args.base)


if __name__ == "__main__":
    sys.exit(main())
