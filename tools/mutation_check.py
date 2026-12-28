#!/usr/bin/env python3
"""
mutation_check.py — deterministic mutation testing: does a green suite actually test anything?

WHY THIS EXISTS
    A passing test suite is ambiguous evidence. It is green either because the behavior
    works, or because no test can SEE the behavior. Prose ("write meaningful tests")
    cannot tell those apart, because it needs in-moment judgment. Mutation survival can:
    break the code on purpose, and if every test still passes, the suite is decorative
    at that spot. That is a COUNT, not an opinion.

    Origin, 2026-08-19. In one session, all of these were green and all were hollow:
      - `--personal` could be turned into a no-op and NO test failed (the flag decides
        whether private mail lands in a PUBLIC repo).
      - Both primary harvest parsers of the PII denylist could `return set()` and 20/20
        of their tests passed -- and the stopwords guard built on them goes VACUOUS when
        they die, because an empty entity set trivially has "no offenders."
      - A guard hook's whole Bash branch, its /dev/ filter, and its scoping could each be
        removed with only some of them noticed.

    Each was found by hand-mutating and re-running. This automates that so it is not
    optional and not dependent on remembering.

WHAT IT DOES NOT DO
    It does not prove tests are good. A mutant killed by an unrelated crash still counts
    as killed. It measures ONE property: that some test observes each mutated decision.
    It is also blind to the failure mode where a test only passes because of test-ordering
    side effects -- for that, run the file alone (`--isolation` does this).

EQUIVALENT MUTANTS ARE REAL
    Some mutants cannot change behavior (a redundant guard that a later check subsumes).
    Those may be allowlisted in `tools/mutation-allow.json`, but ONLY with a written
    reason. The reason is a required field, not a shrug: an allowlist without one is how
    this decays back into "green means done." An entry never covers a mutant that was NOT
    MEASURED: a hang or a growing list is to be bounded in code, not a claim about behaviour.
    A matching entry is named in `allowlist_ignored_timeouts` and the run still fails.

NOT MEASURED IS NOT KILLED
    `timed_out` counts the mutants whose tests ran out of time, went over MEMORY_LIMIT_MB or
    were ended by a signal. Each names its `ended_by` in `timed_out_mutants`, a signal with
    its number.

USAGE
    PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py tools/foo.py
    ... tools/foo.py --tests tests/scripts/test_foo.py --json
    ... tools/foo.py --isolation          # also run each mapped test file ALONE
    ... --tests a.py b.py --allow-source-only b.py   # b only READS the source
    ... --list                            # show mutants without running them

EXIT CODES
    0  every mutant killed (or allowlisted with a reason)
    2  at least one mutant SURVIVED or was NOT MEASURED, or an isolation run failed, or a test
       file never ran alone (isolation timed out or was refused: isolation_unmeasured)
    1  usage / setup error (no tests mapped, unparseable target, ...), a full run before
       the review round on HEAD's tree is complete (review_round_required), a run estimated
       past --max-hours (run_projected_past_max_hours), or the target
       could not be put back: `code` is target_diverged (another process edited it
       during the run, and it was left as found) or target_not_restored

WHAT IT LEAVES ON DISK
    On every exit it can act on (normal, exception, SIGTERM, SIGINT, SIGHUP) the target
    is put back to its PRE-RUN content, read back, and the result is reported: silence
    means restored, `TARGET NOT RESTORED` on stderr means it was not. SIGKILL and power
    loss cannot be handled here; the backup stays and the next run recovers from it.
"""
from __future__ import annotations

import argparse
import ast
import atexit
import contextlib
import ctypes
import fcntl
import functools
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

# MUTATION_REPO_ROOT overrides for tests, mirroring the PII_REPO_ROOT /
# SESSION_REPO_ROOT / GMAIL_LABELS_CONF_PATH seams elsewhere in tools/. Without
# it this tool cannot be exercised against a fixture repo, which would leave the
# gate that demands mutation evidence with none of its own.
# Tests set it. Floored at 1: 0 would divide by zero after the first mutant (Codex
# commit-3 round 2 F3).
PROGRESS_EVERY = max(1, int(os.environ.get("MUTATION_PROGRESS_EVERY", "25")))
# RESOLVED (S5, 2026-11-25): --in-worktree roots its tree in tempfile.mkdtemp(), which is
# /var/folders/... on macOS, and /var is a symlink to /private/var. Unresolved, the root
# kept the /var spelling while pytest's cwd resolved to /private/var, so every /var test
# path sat outside pytest's rootdir and tests/conftest.py never loaded ("Unknown
# pytest.mark.live_data"); the LIVE-DATA-ABSENT skip never fired and whole-file baselines
# went red (S1, twice on 2026-11-25). One resolve here makes every cwd and path agree.
REPO_ROOT = Path(os.environ.get("MUTATION_REPO_ROOT",
                                str(Path(__file__).resolve().parent.parent))).resolve()
ALLOW_FILE = REPO_ROOT / "tools" / "mutation-allow.json"

# tests/conftest.py exits with this when a *.mutation_backup exists anywhere in the tree.
# It means "I refused to measure", never "your test failed".
# Imported, never re-declared: tests/conftest.py produces this exit code and this file
# matches on it. A second literal would drift silently. See tools/conftest_guard.py.
# Sibling import: resolve tools/ explicitly rather than relying on sys.path[0] being
# the script dir. Running this as a script works either way, but importing it (a test
# helper, mutation_sweep, an ad-hoc loader) does not, and a bare import made this
# module unimportable outside a pytest run that had already inserted tools/.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import vault_paths  # noqa: E402
from conftest_guard import (  # noqa: E402
    CONFTEST_REFUSAL, backup_dir, backup_path, prune_orphans,
)
DEFAULT_TIMEOUT = 300
# Seconds of test time allowed per mapped file, so the limit grows with the mapping: 78 to
# 101 mapped files timed out at a flat 300 s with 0 mutants measured (2026-12-22). 12 s is
# the 90th percentile of baseline seconds per file over the 28 saved runs with 10 to 24
# test files (output/analysis, 2026-12-23), so the limit starts to grow at 26 files.
TIMEOUT_PER_FILE = 12


def default_timeout(n_files: int) -> int:
    """The limit when --timeout is not given. One number for the baseline and every mutant:
    a mutant that reaches the full set needs as long as the baseline did."""
    return max(DEFAULT_TIMEOUT, TIMEOUT_PER_FILE * n_files)


# Pytest's own short-summary lines: `FAILED path::test_name - reason` / `ERROR path`.
# Used to name the failing test in a baseline_red verdict, because a verdict without
# evidence cost seven nights of unreadable sweep logs (2026-09-14).
_FAILED_RE = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.M)


# ---------------------------------------------------------------------------
# Mutation operators
# ---------------------------------------------------------------------------
# Each returns a list of (lineno, col, op_name, description, new_node_factory).
# Everything is derived from the AST in source order, so a given file always
# produces the same mutants in the same order. No randomness, no sampling: a
# non-deterministic gate cannot be a gate.

class _Mutator(ast.NodeTransformer):
    """Applies exactly ONE mutation, identified by (lineno, col_offset, op)."""

    def __init__(self, target_key):
        self.target = target_key
        self.applied = False

    def _hit(self, node, op):
        return (node.lineno, node.col_offset, op) == self.target

    def visit_If(self, node):
        self.generic_visit(node)
        if self._hit(node, "IF_FALSE"):
            self.applied = True
            node.test = ast.Constant(value=False)
        elif self._hit(node, "IF_TRUE"):
            self.applied = True
            node.test = ast.Constant(value=True)
        return node

    def visit_Compare(self, node):
        self.generic_visit(node)
        if self._hit(node, "NEGATE_CMP"):
            self.applied = True
            return ast.UnaryOp(op=ast.Not(), operand=node)
        return node

    def visit_Return(self, node):
        self.generic_visit(node)
        if self._hit(node, "RETURN_NONE"):
            self.applied = True
            node.value = ast.Constant(value=None)
        return node

    def visit_Expr(self, node):
        self.generic_visit(node)
        if self._hit(node, "DROP_CALL"):
            self.applied = True
            return ast.Pass()
        return node

    def visit_Continue(self, node):
        if self._hit(node, "DROP_CONTINUE"):
            self.applied = True
            return ast.Pass()
        return node


def enumerate_mutants(tree: ast.AST) -> list[tuple]:
    """All (lineno, col, op) mutation points, in deterministic source order."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            out.append((node.lineno, node.col_offset, "IF_FALSE"))
            out.append((node.lineno, node.col_offset, "IF_TRUE"))
        elif isinstance(node, ast.Compare):
            out.append((node.lineno, node.col_offset, "NEGATE_CMP"))
        elif isinstance(node, ast.Return) and node.value is not None:
            if not (isinstance(node.value, ast.Constant) and node.value.value is None):
                out.append((node.lineno, node.col_offset, "RETURN_NONE"))
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            out.append((node.lineno, node.col_offset, "DROP_CALL"))
        elif isinstance(node, ast.Continue):
            out.append((node.lineno, node.col_offset, "DROP_CONTINUE"))
    return sorted(set(out))


class SelfMutationRefused(Exception):
    """This file was named as a target. A decision, not a failure to analyse."""


def count_mutants(target: Path) -> int:
    """How many mutants `target` has. Reads and parses; touches nothing else.

    For a tool that has mapped tests this is the number `--list` prints, for callers that
    want only the number. (`--list` prints no count at all for a tool with no mapped tests,
    and it runs stranded-file recovery before it counts; this does neither.)
    `mutation_sweep --targets` used to get it by starting `mutation_check.py <tool> --list`
    once per tool, and `--list` runs main()'s whole prologue first: tree lock, orphan
    pruning, stranded-file recovery, a backup of the target, an atexit restore. Counting a
    corpus of ~160 tools therefore took the lock 160 times and wrote 160 backups of real
    tools. Two tests of the sweep do that scan on the real repo, so (measured 2026-10-05):

      * every tool that maps their file had a 430s baseline against the 300s budget and
        was never measured, for as long as the baseline has existed;
      * a child SIGKILLed at that timeout stranded its backup, which made pytest and
        cross-model dispatch refuse to run the next morning (three logged blocks);
      * under a sweep the children inherit MUTATION_SWEEP_ACTIVE, skip the lock, and
        "recover" the tool being measured, deleting the live run's only backup.

    Raises SelfMutationRefused for this file, and SyntaxError / OSError / ValueError for a
    file it cannot read or parse. It never returns a number for a file it did not analyse.
    """
    target = Path(target)
    if target.resolve() == SELF:
        raise SelfMutationRefused(
            "refusing to enumerate mutation_check.py as a mutation target")
    return len(enumerate_mutants(ast.parse(target.read_text(encoding="utf-8"))))


def enclosing_function(tree: ast.AST, lineno: int) -> str:
    """Innermost def containing `lineno`; used for a line-drift-resistant key."""
    best, best_span = "<module>", None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno)
            if node.lineno <= lineno <= end:
                span = end - node.lineno
                if best_span is None or span < best_span:
                    best, best_span = node.name, span
    return best


def mutant_key(rel_path: str, func: str, op: str, source_line: str) -> str:
    """Stable identity for the allowlist.

    Deliberately NOT the line number, which drifts on every edit above it. Uses the
    enclosing function plus a hash of the stripped source line, so a mutant keeps its
    identity when unrelated code moves.
    """
    h = hashlib.sha1(source_line.strip().encode("utf-8")).hexdigest()[:8]
    return f"{rel_path}::{func}::{op}::{h}"


def unique_keys(rel_path: str, tree: ast.AST, src_lines: list[str],
                points: list[tuple[int, int, str]]) -> dict[tuple[int, int, str], str]:
    """{(line, col, op): key}, one distinct key per mutant site.

    mutant_key alone collides when one function holds the same stripped line twice with the
    same operator (two `sys.exit(0)` in one main), so one allowlist entry silently covered a
    second, never-reviewed mutant (S1's finding, 2026-11-23/25). Sites sharing a key are
    numbered in (line, column) order: occurrence 1 keeps mutant_key's value exactly, so
    every existing allowlist entry keeps its meaning; occurrence N >= 2 gets ".N" on the hash
    part. An existing entry therefore still covers occurrence 1 only, and occurrences 2+ show
    up as survivors until reviewed under their own key: an extra survivor, never a hidden one.
    allowlist_write's validate_key accepts the suffix (still four '::' parts)."""
    seen: dict[str, int] = {}
    out: dict[tuple[int, int, str], str] = {}
    for line, col, op in sorted(points, key=lambda p: (p[0], p[1], p[2])):
        text = src_lines[line - 1] if 0 < line <= len(src_lines) else ""
        base = mutant_key(rel_path, enclosing_function(tree, line), op, text)
        seen[base] = seen.get(base, 0) + 1
        out[(line, col, op)] = base if seen[base] == 1 else f"{base}.{seen[base]}"
    return out


# ---------------------------------------------------------------------------
# Test mapping
# ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=4096)
def code_refs(source: str) -> tuple[str, tuple[str, ...]] | None:
    """The parts of a test file that can actually REFERENCE a module, in two groups:
    (identifiers, string literals). Identifiers are names, attribute names, def/class
    names and imported module names. Comments and docstrings are in neither group.
    None means the file would not parse, and the caller keeps it selected.

    TWO GROUPS BECAUSE THEY NEED DIFFERENT TESTS (2026-10-06). An identifier equal to the
    module's name is a reference. A string literal that merely contains the name as a word
    is usually a sentence: tools/sweep.py was mapped to 14 test files, 10 of them through
    the English word "sweep" in an assertion message or a job name ("mutation-sweep"), and
    one of those was test_mutation_sweep.py, slow enough that sweep.py could not be
    measured inside the time limit. See _LITERAL_REF for what a literal has to look like.

    Origin 2026-08-31. map_tests selected files with `if stem in text` over the raw source:
    a bare substring scan, no word boundary, prose included. For tools/todo_write.py that
    chose 15 files instead of 6 (56s per run instead of 2s), and at 541 mutants the sweep
    blew its 5h cap and recorded UNAUDITED_TIMEOUT - the tool went unmeasured. The three
    costly extras named the tool only in prose, and the worst match was the string
    `personal_todo_write` (a DIFFERENT tool that merely contains this name) inside a
    comment listing launchd jobs.

    Two deliberate choices about which way to err:

    STRING LITERALS ARE KEPT. Many tests invoke a tool as a subprocess rather than
    importing it (`subprocess.run([..., "tools/todo_write.py"])`). Dropping literals would
    un-cover every CLI-invoked tool and convert real kills into survivors.

    UNPARSEABLE FILES FAIL OPEN. A file that will not parse returns None and map_tests
    keeps it selected. Excluding it would drop real coverage; including it only costs
    runtime. When the analysis is uncertain, measure more rather than less.

    REMEMBERED BY CONTENT (2026-10-06). map_tests calls this for every test file, once per
    tool, so mapping the corpus parsed 222 files 184 times: 86s, against 0.43s to parse
    each file once. Keyed on the source text itself, never the path, so an edited file is
    simply a different key and there is no staleness to reason about. A path-keyed memo
    would freeze a mapping at whatever the file said the first time it was read.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None  # fail open: map_tests keeps an unparseable file selected

    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", None) or []
            first = body[0] if body else None
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                docstrings.add(id(first.value))

    parts: list[str] = []
    literals: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            parts.append(node.id)
        elif isinstance(node, ast.Attribute):
            parts.append(node.attr)
        elif isinstance(node, ast.arg):
            parts.append(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parts.append(node.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                parts.extend([a.name, a.asname or ""])
        elif isinstance(node, ast.ImportFrom):
            parts.append(node.module or "")
            for a in node.names:
                parts.extend([a.name, a.asname or ""])
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                literals.append(node.value)
    return "\n".join(parts), tuple(literals)


def _literal_ref(names: set[str]) -> re.Pattern:
    """What a string literal must contain to count as naming one of `names`.

    A file name (`todo_write.py`, as in a subprocess argv or a path), a dotted path into
    the module (`todo_write.main`, as in monkeypatch.setattr or `-m`), or the bare name
    as the WHOLE string (importlib.import_module("todo_write")). Not the name as one word
    among others.

    Measured on the real repo, 2026-10-06, old rule against this one over every
    tools/*.py: 652 tool-to-test pairs become 638, and no pair is added. The 14 dropped
    are in 4 tools and each was read: eleven are the word "sweep" in prose or in
    "mutation-sweep", one is an `outreach_status:` stamp in fixture text, one is a
    free-text note naming schema_guard, one is "attention" inside another file's name
    ("what-captures-attention.md"). None imports, runs or patches the tool.
    """
    alt = "|".join(re.escape(n) for n in sorted(names))
    # A hyphen before the name is part of a longer word ("mutation-sweep.plist"), so it
    # is excluded with the word characters and the dot.
    # `tools.<name>` is the one dotted prefix that IS a reference: the package-qualified
    # form, as in importlib.import_module("tools.todo_write") or a patch target.
    return re.compile(
        r"(?:(?<![\w.\-])|(?<=\btools\.))(?:%s)(?:\.py\b|\.[A-Za-z_])"
        r"|^\s*(?:tools\.)?(?:%s)\s*$" % (alt, alt))


def covering_names(stem: str, tools_dir: Path) -> set[str]:
    """`stem` plus every tools/ module that transitively imports it.

    A test can exercise a target WITHOUT naming it: it imports `check_pipe_close_via_update`,
    which imports `hook_command_lint`, so mutating hook_command_lint can fail that test -- a
    real kill. Selecting only on the target's own name would drop that file and report the
    mutant as a survivor.

    Found 2026-08-31 while tightening map_tests off raw-substring matching: of 66 selections
    the tightening dropped, exactly 2 had such an indirect path
    (hook_command_lint <- test_check_pipe_close_via_update, todo_daily_metrics <-
    test_todo_write_roundtrip). Both are cheap to keep, and losing a real kill is the one
    error this whole change exists to avoid.
    """
    imports: dict[str, set[str]] = {}
    for f in tools_dir.glob("*.py"):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        imports[f.stem] = set(re.findall(r"^\s*(?:import|from)\s+(\w+)", text, re.M))

    covering = {stem}
    changed = True
    while changed:                      # fixpoint; terminates, `covering` only grows
        changed = False
        for mod, deps in imports.items():
            if mod not in covering and deps & covering:
                covering.add(mod)
                changed = True
    return covering


def map_tests(target: Path, repo_root: Path | None = None) -> list[Path]:
    """Test files that plausibly cover `target`, by name and by import reference.

    `repo_root` is explicit for callers in another module. mutation_sweep imports this
    function to decide selection, and a module-level REPO_ROOT resolved at ITS import time
    can differ from the caller's -- which is exactly how selection and measurement drifted
    apart before. Passing it removes the coupling instead of documenting it.
    """
    stem = target.stem
    tests_dir = (repo_root or REPO_ROOT) / "tests"
    if not tests_dir.exists():
        return []
    hits = set()
    # Selection by NAME. `test_<stem>.py` plus the split-suite convention this repo
    # actually uses (`test_todo_write_guard.py`, `_roundtrip`, `_sync`, ...). A filename
    # is a deliberate authoring signal and carries no prose, so it is matched by prefix
    # rather than by word boundary - `test_todo_write_roundtrip.py` has no word break
    # after the stem, and requiring one would drop all six of that tool's real suites.
    # `test_personal_todo_write*.py` is NOT selected: the prefix is anchored at the start.
    for path in (tests_dir / "scripts").glob(f"test_{stem}*.py"):
        hits.add(path)
    names = covering_names(stem, target.parent)
    word = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in sorted(names)) + r")\b")
    literal = _literal_ref(names)
    for path in tests_dir.rglob("test_*.py"):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        refs = code_refs(text)
        if refs is None:
            hits.add(path)              # would not parse: measure more rather than less
            continue
        identifiers, literals = refs
        if word.search(identifiers) or any(literal.search(s) for s in literals):
            hits.add(path)
    return sorted(hits)


# Two independent sources for the failure reason, because ONE is not reliable:
#   summary  `FAILED path::test - AssertionError: msg`   (-rf)
#   traceback `path:LINE: AssertionError: msg`            (--tb=line)
# The summary form OMITS the reason for some ids (notably a parametrized test whose
# id renders as `name[]`). Relying on it alone made every kill look like a non-assertion
# kill, i.e. the tool accused correct tests of asserting nothing (found 2026-08-19 by
# probing pytest's real output instead of assuming it).
_SUMMARY_RE = re.compile(r"^(?:FAILED|ERROR)\s+\S+\s+-\s+([A-Za-z_][\w.]*)", re.M)
_TB_RE = re.compile(r"^\S+:\d+:\s+([A-Za-z_][\w.]*)", re.M)
# `Failed` is what pytest.raises emits when the expected exception does NOT arrive.
# That is an assertion about behavior, not an incidental crash, so it counts as one.
#
# `assert` is pytest's rendering of a BARE assertion, and it is here because omitting it
# made this whole metric measure the wrong thing (found 2026-08-26). Under `--tb=line`
# pytest prefixes "AssertionError:" only when it generates a multi-line explanation:
#
#   assert 'neg' == 'pos'   ->  test.py:3: AssertionError: assert 'neg' == 'pos'
#   assert 1 == 2           ->  test.py:3: assert 1 == 2
#
# so an ordinary `assert got == 2` was filed as a CRASH kill, while the same assertion
# over strings was filed correctly. The bug was conditional on the compared TYPE, which
# made weak_kill_count incomparable between an int-heavy tool and a string-heavy one and
# is why adding message strings to existing tests moved it 31 -> 11 with no code change.
#
# Capturing the bare token is unambiguous: `assert` is a Python keyword, so it can never
# be the name of an exception class arriving on that line.
_ASSERTION_KINDS = {"AssertionError", "Failed", "assert"}


def control_kills(output: str) -> int:
    """Failing test ids (FAILED or ERROR summary lines) in one pytest run's output.

    Counted from the ids pytest names, never from the exit code: "no tests ran" (exit 5),
    a path that no longer exists (exit 4) and a usage error are all non-zero and none of
    them is a test that saw the target (L9, 2026-11-27: a control run that collected
    nothing must read as a failed control, never a pass).
    """
    return len(_FAILED_RE.findall(output))


class _ControlInert(Exception):
    """Raised inside main()'s mutation try-block so the target is restored by the same
    finally that protects every mutant before the refusal is printed."""


class _EstimateRefused(Exception):
    """As _ControlInert, for the estimate made once the line map has settled the scope."""


# Held for the life of the process. flock is released by the OS when the fd closes, so
# this must stay referenced -- a garbage-collected fd silently drops the lock.
_RUN_LOCK_FDS: dict[str, int] = {}

# Set by mutation_sweep in the env of the mutation_check children it spawns. Those children
# are running UNDER a lock the sweep already holds; making them queue for it would deadlock
# the sweep against itself.
SWEEP_ENV = "MUTATION_SWEEP_ACTIVE"

# Set by THIS tool in the env of every test process it starts (mutant runs and the
# isolation pass), because it holds the tree lock for its whole life. It is deliberately
# NOT SWEEP_ENV and acquire_run_lock does not read it: SWEEP_ENV makes the lock itself
# return success, so exporting that to tests would let any test start a second mutation of
# the same tree unlocked. This one is honoured only by callers that READ the tree, today
# `mutation_sweep --targets`, which would otherwise be refused by the run executing it.
LOCK_HELD_ENV = "MUTATION_TREE_LOCK_HELD"


def _run_lock_path(root: Path | None = None) -> Path:
    """One lock per REPO, keyed the way backups are.

    NOT one global lock: two different checkouts are independent trees and must not block
    each other. NOT the `.mutation_backup` suffix either -- `conftest_guard.stranded_backups`
    matches on that suffix, so a lock file named that way would itself read as a stranded
    mutation and refuse the entire test suite.
    """
    enc = str(root or REPO_ROOT).replace("%", "%25").replace("/", "%2F")
    return backup_dir() / (enc + LOCK_SUFFIX)


def run_lock_held(root: Path) -> bool:
    """True when a mutation run holds the lock for `root`, or when that cannot be told.

    The question callers used to answer with `pgrep -f mutation_check.py`, which also
    matches any process whose arguments merely NAME this file (a review of it, an editor),
    so it could report a run that did not exist. The flock is held for exactly the life of
    a run and released by the OS when the run dies, so trying it without waiting answers
    the question directly.
    """
    lock = _run_lock_path(Path(root).resolve())
    try:
        fd = os.open(lock, os.O_RDWR)
    except FileNotFoundError:
        return False                    # no run has ever taken this repo's lock
    except OSError:
        return True                     # cannot tell: say alive, so callers stay careful
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:                     # BlockingIOError included: someone holds it
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


LOCK_SUFFIX = ".mutation-run.lock"


def prune_stale_locks() -> list[Path]:
    """Delete lock files whose tree no longer exists, returning what was removed.

    The lock is one file per repo root, in a store shared by every tree. Releasing an
    flock does not remove the file, and every test that runs this tool in a throwaway
    repo leaves one behind for a directory pytest then deletes: 713 of them on
    2026-09-23, 1,083 on 2026-10-06, and nothing removed any. Same reason and same rule
    as prune_orphans: a file that names a tree which is gone cannot be in use.

    Three checks, in this order, before a file is removed. The tree is missing. The lock
    can be taken without waiting, so no process holds it. The tree is STILL missing once
    the lock is held, which covers a tree created at the same path in between (pytest
    reuses its temp directory names).
    """
    removed: list[Path] = []
    store = backup_dir()
    if not store.is_dir():
        return removed
    for lock in sorted(store.glob("*" + LOCK_SUFFIX)):
        root = Path(lock.name[:-len(LOCK_SUFFIX)].replace("%2F", "/").replace("%25", "%"))
        if root.exists():
            continue
        try:
            fd = os.open(lock, os.O_RDWR)
        except OSError:
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not root.exists():
                os.unlink(lock)
                removed.append(lock)
        except OSError:
            pass                            # held, or already gone: not ours to remove
        finally:
            os.close(fd)
    return removed


def release_run_lock() -> None:
    """Drop the lock so one process can run several sweeps in sequence (the test suite)."""
    fd = _RUN_LOCK_FDS.pop(str(_run_lock_path()), None)
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass


DEFAULT_RUN_LOCK_WAIT = 600.0


def acquire_run_lock(wait: float = 0.0) -> tuple[bool, str]:
    """Take an exclusive lock on the mutation tree. (acquired, holder).

    WAIT, DO NOT REFUSE (2026-09-07). This refused instantly and told the caller to
    "wait for it", which meant every caller hand-rolled the waiting. In one evening one
    session was refused five times across four concurrent sessions and wrote the same
    `while ls <backup dir>; do sleep; done` loop in bash each time -- roughly 25 minutes
    of blocked wall-clock, plus a suite run whose 34 failures were pure concurrency
    noise. A guard that is correct and unusable gets worked around, and a hand-rolled
    wait polls the wrong thing: the backup directory is empty between mutants, so the
    loop races back in mid-run.

    Waiting here polls the lock itself, which is the only thing that is actually true.
    `wait=0` keeps the old non-blocking behaviour for callers that want to fail fast.

    RE-ENTRANT WITHIN A PROCESS. flock is per open-file-description, so a second `open` of
    the same path from the SAME process conflicts with the first -- which broke 28 sweep
    tests on first attempt, because each test called run_sweep in one pytest process and
    every call after the first was refused by its own predecessor.

    WHY THIS EXISTS (2026-09-06). Nothing stopped two mutation runs from rewriting the same
    tools/*.py at once, and it happened three times in one evening: a second Claude Code
    session ran mutation_check while a sweep was live, which produced a spurious
    `baseline_red` on an unrelated tool, and twice made the test suite refuse to run for
    reasons that looked like corruption. Two runs also restore from each other's backups,
    which can leave a file holding another mutant's source.

    flock rather than a pidfile ON PURPOSE. The OS releases an flock when the holding
    process dies, including a SIGKILL or a power loss. A pidfile would have survived the
    2026-09-05 crash and blocked every subsequent sweep until someone deleted it by hand --
    trading a concurrency bug for a stale-lock bug that is worse, because it fails closed on
    a machine nobody has looked at yet.
    """
    if os.environ.get(SWEEP_ENV):
        return True, ""                     # spawned BY a sweep that already holds it
    lock_path = _run_lock_path()
    if str(lock_path) in _RUN_LOCK_FDS:
        return True, ""                     # this process already holds it
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    started = time.monotonic()
    deadline = started + max(0.0, wait)
    announced = False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                holder = os.read(fd, 128).decode("utf-8", "replace").strip() or "unknown"
            except OSError:
                holder = "unknown"
            if time.monotonic() >= deadline:
                os.close(fd)
                return False, holder
            if not announced:
                # stderr, not stdout: stdout is the JSON contract and a caller
                # parsing it must not receive progress chatter.
                print(f"mutation_check: tree held by {holder}; waiting up to "
                      f"{wait:.0f}s", file=sys.stderr, flush=True)
                announced = True
            time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
    os.ftruncate(fd, 0)
    os.write(fd, f"pid={os.getpid()} since={time.strftime('%Y-%m-%dT%H:%M:%S')}".encode())
    _RUN_LOCK_FDS[str(lock_path)] = fd
    # Same log inbox_lock writes, so the two contention sources are comparable in one
    # place. Best effort and deliberately last: a logging fault must never cost a lock
    # that is already held.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import inbox_lock
        inbox_lock.log_contention("mutation-tree-lock", time.monotonic() - started)
    except Exception:
        pass
    return True, ""


def _kill_process_group(proc: subprocess.Popen) -> None:
    """SIGKILL the child's entire process group, falling back to the child alone.

    The group id is proc.pid (every caller starts the child with start_new_session), NOT
    os.getpgid(proc.pid): when pytest has exited but a grandchild still holds the pipe,
    the leader is an unreaped zombie, getpgid raises ESRCH on macOS, and the fallback
    below reaps it and sends nothing, orphaning the grandchild (Fable F3 on S4, verified
    2026-11-29 with a probe on this machine)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def _main_checkout(root: Path) -> Path | None:
    """The main checkout's root when `root` is a linked git worktree, else None.
    vault_paths.main_checkout is the one locator (11-26 S4); it returns `root` itself when
    `root` is not a linked worktree or cannot be placed, which reads here as None."""
    main = Path(vault_paths.main_checkout(root))
    return main.resolve() if main != Path(root) else None


def _test_env_base(environ=None, root: Path | None = None) -> dict:
    """The environment the test subprocesses inherit.

    In a linked worktree (plan A3, output/mutation-parallel-102826/plan.md), any variable
    whose value is a path inside the MAIN checkout is dropped. `CLAUDE_PROJECT_DIR` is the
    known case: hooks and tools resolve the repo from it, so a worker mutating its own copy
    would otherwise test the live checkout. Dropping by value, not by name, also covers the
    tool-specific overrides (SEAL_REPO_ROOT, PII_REPO_ROOT, FRICTION_LEDGER, ...) that a
    session may have set. In the main checkout nothing else is dropped.

    SWEEP_ENV is dropped everywhere. mutation_sweep sets it for the mutation_check it
    spawns, not for that run's tests: a test that inherits it sees acquire_run_lock return
    success without a lock and resolve_scope switch to whole_file, so a scope test fails
    under the sweep and passes everywhere else (baseline_red, 2026-11-08).
    """
    environ = dict(os.environ if environ is None else environ)
    environ.pop(SWEEP_ENV, None)
    dropped = set(dropped_env_names(environ, root))
    return {k: v for k, v in environ.items() if k not in dropped}


def dropped_env_names(environ=None, root: Path | None = None) -> list[str]:
    """The names `_test_env_base` drops in a linked worktree: every variable whose value
    is a path inside the MAIN checkout. Empty outside a linked worktree.

    WHY (S1, 2026-11-28). On 2026-11-27 FACTS_REPO_ROOT pointed at the main checkout, was
    dropped here, and the tests that needed it turned the baseline red with no word about
    why. A baseline_red now names what was removed. Names only: values are paths.
    """
    environ = dict(os.environ if environ is None else environ)
    main = _main_checkout(root or REPO_ROOT)
    if main is None:
        return []
    main = main.resolve()

    def points_home(value: str) -> bool:
        for piece in value.split(os.pathsep):
            if not piece.startswith(("/", "~")):
                continue
            try:
                q = Path(piece).expanduser().resolve()
            except (OSError, RuntimeError):
                continue
            if q == main or main in q.parents:
                return True
        return False

    return sorted(k for k, v in environ.items() if k != SWEEP_ENV and points_home(v))


# The most memory the tests of one run may hold together. A mutant that loops and fills a list
# held 25 GB on a 16 GB machine long before the time limit (2026-12-27, launch_swarm.py).
# macOS refuses setrlimit for this (RLIMIT_AS, _DATA, _RSS at 4 and 64 GB), so it is read.
MEMORY_LIMIT_MB = 4096
MEMORY_READ_EVERY = 1.0


class _MemoryExceeded(Exception):
    """The process group held `args[0]` MB, more than its limit, and was ended."""


def _footprint_kb(pid: int) -> int:
    """The memory macOS charges to a process, compressed and swapped pages included. 0 for a
    process that is gone and on a system without libproc."""
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    except OSError:
        return 0
    info = (ctypes.c_uint64 * 64)()      # struct rusage_info_v0; [9] is ri_phys_footprint
    return info[9] // 1024 if lib.proc_pid_rusage(pid, 0, info) == 0 else 0


def _group_memory_mb(pgid: int) -> int:
    """Memory held by a process group. 0 when ps gives no answer: the next reading or the time
    limit decides then. A child that started its own session is not in the group. The resident
    size alone is not enough: it leaves out compressed pages (707 MB held read as 9 MB)."""
    try:
        out = subprocess.run(["ps", "-axo", "pgid=,pid=,rss="], capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0
    rows = (line.split() for line in out.splitlines())
    return sum(max(int(row[2]), _footprint_kb(int(row[1])))
               for row in rows if len(row) == 3 and row[0] == str(pgid)) // 1024


def _communicate(proc: subprocess.Popen, timeout: float, memory_limit_mb: int | None):
    """proc.communicate, which also raises _MemoryExceeded once the group is over the limit."""
    if memory_limit_mb is None:
        return proc.communicate(timeout=timeout)
    deadline = time.monotonic() + timeout
    while deadline - time.monotonic() > MEMORY_READ_EVERY:
        try:
            return proc.communicate(timeout=MEMORY_READ_EVERY)
        except subprocess.TimeoutExpired:
            held = _group_memory_mb(proc.pid)
        if held > memory_limit_mb:
            raise _MemoryExceeded(held)
    # Always one more full interval: the reading may have used up the time, and a run that
    # finished meanwhile is not a timeout. The limit can pass by one interval.
    return proc.communicate(timeout=MEMORY_READ_EVERY)


def _run_reaping_descendants(cmd: list[str], env: dict[str, str], timeout: int,
                             cwd: str | Path | None = None,
                             stop_grace: float | None = None,
                             memory_limit_mb: int | None = None,
                             ) -> subprocess.CompletedProcess:
    """subprocess.run, except a timeout kills the whole PROCESS GROUP, and a stop asks it
    to stop (SIGTERM, then SIGKILL after STOP_GRACE) so a mutation_check child restores.

    WHY THIS EXISTS (2026-09-06). `subprocess.run(timeout=...)` SIGKILLs only the DIRECT
    child. Here that child is pytest, and the tools pytest exercises spawn subprocesses of
    their own. Those GRANDCHILDREN survive the kill, are reparented to launchd (ppid 1),
    and run forever.

    Observed that day: a sweep spawned
    `check_prep_doc.py tests/fixtures/w4/compliant-prep.md` four seconds in. The runner
    timed out, moved to the next tool, and the sweep ran to completion -- while that
    grandchild sat at 98.8% CPU and was still going 36 minutes later, after the sweep had
    exited. It had to be killed by hand.

    One orphan appeared in the first four seconds of a 33-minute run. The 2026-09-05 run
    went unattended for over nine hours and ended with the machine wedged badly enough to
    need a power cycle, with no panic and no clean shutdown recorded. Orphans accumulating
    at that rate, each pinning a core, is the best-supported mechanism for it.

    `start_new_session=True` puts the child in its own process group, so `killpg` reaches
    every descendant it spawned rather than just the one process we can see.
    """
    # cwd is a PARAMETER, not this module's REPO_ROOT: mutation_sweep calls this with its
    # own root, and its tests drive it against a throwaway fixture repo. Defaulting to
    # REPO_ROOT here silently ran the sweep's engine in the REAL tree during those tests,
    # so the stub engine recorded nothing and 18 tests failed on an empty call list.
    held = _hold_stop_handlers()
    try:
        proc = subprocess.Popen(cmd, cwd=str(cwd or REPO_ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env,
                                start_new_session=True)
        try:
            out, err = _communicate(proc, timeout, memory_limit_mb)
        except (subprocess.TimeoutExpired, _MemoryExceeded):
            _kill_process_group(proc)
            # Drain after the kill so the pipes close and no zombie is left behind. The
            # group is already dead, so this returns immediately; the bound is paranoia.
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            raise
        except BaseException:
            # A STOP, not a timeout (S4 hybrid, 11-29; mutation.md 09:48 RULING). This
            # process was told to stop (a handler raised SystemExit, or Ctrl-C). The
            # child may be a mutation_check (mutation_sweep.py calls this runner) with a
            # mutant on a live tool: SIGKILL would strand it. SIGTERM lets its handler
            # restore the target; SIGKILL follows only after STOP_GRACE.
            _stop_process_group(proc, STOP_GRACE if stop_grace is None else stop_grace)
            raise
    finally:
        _release_stop_handlers(held)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


# How long a stopped child gets to restore its target before SIGKILL. A mutation_check
# restore is one file write and a read-back; 30 s covers a loaded machine. A caller whose
# child is itself a runner (mutation_sweep -> mutation_check -> pytest) must wait longer
# than the child's own grace plus its drain, or it kills the child before the child kills
# its pytest group, which is in another session (Fable F1 on S4): see NESTED_STOP_GRACE.
STOP_GRACE = 30
STOP_DRAIN = 10
NESTED_STOP_GRACE = STOP_GRACE + STOP_DRAIN + 5


def _raise_stop(signum, _frame):
    raise SystemExit(128 + signum)


def _hold_stop_handlers() -> dict:
    """While the test run is alive, a stop signal that would kill this interpreter
    outright (the default action) raises SystemExit instead, so the stop path above runs
    and the test group is not orphaned (S10, 11-28: a pytest ran on at ppid 1 for 16
    minutes). A handler someone installed is left alone. Off the main thread: nothing."""
    held = {}
    for sig in _HELD_SIGNALS:
        try:
            if signal.getsignal(sig) == signal.SIG_DFL:
                signal.signal(sig, _raise_stop)
                held[sig] = signal.SIG_DFL
        except (ValueError, OSError):
            pass
    return held


def _release_stop_handlers(held: dict) -> None:
    """Put SIG_DFL back only where our handler is still the one installed."""
    for sig, prev in held.items():
        try:
            if signal.getsignal(sig) is _raise_stop:
                signal.signal(sig, prev)
        except (ValueError, OSError):
            pass


def _stop_process_group(proc: subprocess.Popen, grace: float) -> None:
    """SIGTERM the child's group, wait up to STOP_GRACE, then SIGKILL whatever is left.
    The group id is the child's pid (start_new_session), so the final kill reaches
    grandchildren even after the child itself has exited. The SIGKILL sits in `finally`,
    so a second stop during the grace ends the wait early but never skips the kill."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.communicate(timeout=grace)
    except BaseException:
        pass
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            proc.communicate(timeout=STOP_DRAIN)
        except BaseException:
            pass


# Kinds that say nothing about the mutant: no verdict, no cache entry, never a kill.
UNMEASURED_KINDS = ("timeout", "memory", "signal")


def run_tests(test_files: list, timeout: int,
              target: Path | None = None,
              details: dict | None = None,
              extra_args: list[str] | None = None,
              extra_env: dict[str, str] | None = None,
              stop_first: bool = True) -> tuple[bool, str]:
    """(passed, kill_kind).

    kill_kind classifies HOW the suite noticed a mutation, which is the difference
    between a test that ASSERTS something about output and one that merely CRASHES:

      "assertion"  at least one failure was an AssertionError -> a test checked a value
      "error"      failures were all non-assertion (ImportError, TypeError, collection
                   error, ...) -> the mutation was OBSERVED but nothing was asserted
      "timeout"    the run exceeded the time limit. NOT a kill and NOT a survivor: a
                   mutant that loops forever and a suite that was merely slow that
                   night look identical from here, so the caller records it as
                   unmeasured (2026-10-06; it used to be scored as a kill)
      "memory"     the tests went over MEMORY_LIMIT_MB and were ended. Unmeasured too
      "signal"     a signal ended pytest: a crash of its own, or someone from outside. The
                   two look identical from here, so it is unmeasured too
      ""           the suite passed (mutant survived)

    WHY THIS EXISTS: plain mutation survival measures OBSERVABILITY, not assertion
    quality. A suite that kills every mutant by crashing has perfect mutation scores
    and near-zero assertions -- exactly the hollow-but-green state this tool is meant
    to expose. Distinguishing the two costs one regex over pytest's summary lines.

    A weak kill is REPORTED, never failed on by default: some code legitimately signals
    by raising, so an error-kill is the correct observation there. Failing on it would
    make the gate noisy, and a noisy gate gets disabled -- which is worse than no gate,
    because it still reads as protection.
    """
    # `test_files` may hold node ids (`/abs/test_x.py::test_a`) as well as paths: the
    # line-map tier passes the ids that execute a mutated line.
    # stop_first=False only for the kind recheck of a subset kill: there every failure's
    # reason is wanted, not the first.
    cmd = [sys.executable, "-m", "pytest", "-q", *(["-x"] if stop_first else []),
           "--no-header", "--tb=line", "-rf", *(extra_args or []), *map(str, test_files)]
    # tests/conftest.py refuses to run when a *.mutation_backup exists, because that means
    # the tree is mid-mutation and any pass/fail is measuring a file nobody meant to test
    # (2026-08-24 incident, see that fixture's docstring). These subprocesses are the ONE
    # caller for which a mutated tree is correct, so they are exempted explicitly rather
    # than by the fixture trying to guess who spawned it.
    # PYTHONDONTWRITEBYTECODE: this loop rewrites the target dozens of times per second,
    # and CPython invalidates a cached .pyc by (mtime, size) -- a granularity coarse enough
    # that a later mutant can be executed as an EARLIER mutant's bytecode. That produces
    # FALSE KILLS, the one error this tool must never make: a false survivor costs a test
    # nobody needed, a false kill certifies that a suite protects a behavior it does not.
    # Measured 2026-08-31 on ss_route_conversation.py -- a mutant that survives by hand
    # 3 of 3 reported KILLED in 5 of 6 runs, correct only on the first run after the cache
    # was cleared. Writing no bytecode at all makes the whole class unreachable.
    # LOCK_HELD_ENV: this process holds the tree lock for its whole life, so a read-only
    # caller these tests start must be told its own ancestor has it. Without it a test
    # that starts `mutation_sweep --targets` is refused by the run executing it
    # (2026-10-06: this turned mutation_sweep.py's own baseline red in 15s).
    env = {**_test_env_base(), "MUTATION_CHECK_ACTIVE": "1",
           "PYTHONDONTWRITEBYTECODE": "1", LOCK_HELD_ENV: "1"}
    # MUTATION_CHECK_TARGET names the ONE file this run is deliberately rewriting.
    # A guard that detects corrupted source cannot tell an intended mutant from real
    # corruption, so without this it fires on every mutant and the mutant is scored
    # KILLED regardless of what the mutation changed -- a false-perfect survived=0.
    # Measured 2026-09-06: every tool whose mapped tests include the unparse ratchet in
    # test_no_silent_failures.py reported exactly 0 survivors (5 of 5 tools, 0 of 180
    # mutants) while tools without it survived at 34.1%.
    # Naming the single path rather than setting a blanket "suppress" flag is the point:
    # BYSTANDER corruption still fails, and that is the case that actually recurs
    # (vault_paths.py 2026-08-19 and 2026-08-28, todo_write.py 2026-09-05).
    if target is not None:
        env["MUTATION_CHECK_TARGET"] = str(target.relative_to(REPO_ROOT))
    env.update(extra_env or {})
    try:
        r = _run_reaping_descendants(cmd, env, timeout, memory_limit_mb=MEMORY_LIMIT_MB)
    except _MemoryExceeded as e:
        if details is not None:
            details.update(timed_out=False, failed=[],
                           ended={"ended_by": "memory", "memory_mb": e.args[0]},
                           output=f"the tests held {e.args[0]} MB, over the limit of "
                                  f"{MEMORY_LIMIT_MB} MB, and were ended. Not a red suite.")
        return False, "memory"
    except subprocess.TimeoutExpired:
        if details is not None:
            details.update(timed_out=True, timeout=timeout, failed=[],
                           ended={"ended_by": "time"},
                           output=f"run exceeded the {timeout}s timeout; no pytest "
                                  f"output was produced. This is a TIMEOUT, not a red "
                                  f"suite -- the distinction changes the fix.")
        return False, "timeout"
    if r.returncode == 0:
        return True, ""
    out = r.stdout + r.stderr
    if details is not None:
        # Node ids first: the single most useful line is WHICH test died.
        details.update(timed_out=False, returncode=r.returncode,
                       failed=_FAILED_RE.findall(out)[:20],
                       output=out[-4000:])
    if r.returncode < 0:
        if details is not None:
            details.update(ended={"ended_by": "signal", "signal": -r.returncode})
        return False, "signal"
    kinds = set(_SUMMARY_RE.findall(out)) | set(_TB_RE.findall(out))
    if not kinds:
        # Unparseable, NOT "no assertion". Reporting an unknown as a weak kill would
        # accuse a correct test of checking nothing -- a false accusation is worse
        # than a missing signal, because it sends someone to rewrite a good test.
        return False, "unknown"
    return False, ("assertion" if kinds & _ASSERTION_KINDS else "error")


# ---------------------------------------------------------------------------
# Speed (2026-11-04): diff scope, per-line test selection, verdict cache
# ---------------------------------------------------------------------------
# WHY. check_public_pii took ~17s per mutant x 733 mutants (~3.5h) for a 6-line change, and
# with three mutation slots per machine, sessions queued for a slot all day. Three changes,
# each chosen by Nick on 2026-11-04, and each built so that it can only make a run FASTER,
# never change a verdict:
#
#   1. DIFF SCOPE. By default only mutants on lines changed against a base are run. The
#      overnight sweep keeps the whole file (see resolve_scope).
#   2. PER-LINE SELECTION. One pass records which test ids execute which lines; a mutant
#      runs first against the ids that reach it. A SURVIVED verdict is still only ever
#      reached after the FULL mapped set has run, exactly as before, so selection can only
#      speed up kills. A kill by a subset is trusted only after that same subset passes on
#      the unmutated source (an order-dependent test fails alone, and would otherwise be a
#      FALSE KILL, the one error this tool must never make).
#   3. VERDICT CACHE. A mutant whose inputs are byte-identical to a measured one reuses its
#      verdict. A cached SURVIVED is reported as a survivor, like a fresh one.
#
# DEFAULTS (Nick, 2026-11-05): diff scope ON. Per-line selection is OPT-IN (--line-map):
# once subsets became true prefixes of the run it measured slower than the file tier. The
# cache is OPT-IN (--cache): Codex round 3 found inputs its key misses (gitignored test
# inputs, --timeout, volatile environment), and a stale cached KILLED is a false kill. The
# key has to be made safe before the cache is defaulted on.

def mutant_spans(tree: ast.AST) -> dict[tuple, tuple[int, int]]:
    """{(lineno, col, op): (first line, last line)} of the code each mutant replaces.

    For an `if`, the span is the `if` line through the end of its TEST, not its body: a
    change inside the body is the body's own mutants' business, and an IF_TRUE mutant does
    not alter a line in the body."""
    spans: dict[tuple, tuple[int, int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            end = getattr(node.test, "end_lineno", None) or node.lineno
            for op in ("IF_FALSE", "IF_TRUE"):
                spans[(node.lineno, node.col_offset, op)] = (node.lineno, end)
        elif isinstance(node, (ast.Compare, ast.Return, ast.Expr, ast.Continue)):
            end = getattr(node, "end_lineno", None) or node.lineno
            for op in ("NEGATE_CMP", "RETURN_NONE", "DROP_CALL", "DROP_CONTINUE"):
                spans[(node.lineno, node.col_offset, op)] = (node.lineno, end)
    return spans


def _git(args: list[str], root: Path, timeout: int = 30) -> subprocess.CompletedProcess | None:
    """git in `root`, with GIT_* dropped (a run started from a hook must ask about the tree
    it stands in). None when git cannot be asked at all."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        return subprocess.run(["git", *args], cwd=str(root), env=env, capture_output=True,
                              text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def resolve_base(root: Path, ref: str | None) -> str | None:
    """The commit to diff against: `ref` if given, else merge-base(HEAD, origin/main).
    None when git cannot resolve it (not a checkout, no origin/main, a bad ref)."""
    if ref:
        r = _git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], root)
    else:
        r = _git(["merge-base", "HEAD", "origin/main"], root)
    if r is None or r.returncode != 0 or not r.stdout.strip():
        return None
    return r.stdout.strip().splitlines()[0]


_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


def parse_hunks(diff_text: str) -> tuple[set[int], set[int]]:
    """(changed, deleted_at) from `git diff -U0` output, in NEW-file line numbers.

    `changed` is every added or modified line. A hunk that only deletes has a new-side
    count of 0; git then names the line BEFORE the gap (0 for the top of the file), and
    that line goes in `deleted_at`."""
    changed: set[int] = set()
    deleted_at: set[int] = set()
    for m in _HUNK_RE.finditer(diff_text):
        start = int(m.group(1))
        count = 1 if m.group(2) is None else int(m.group(2))
        if count == 0:
            deleted_at.add(start)
        else:
            changed.update(range(start, start + count))
    return changed, deleted_at


def diff_scope(target: Path, base: str, root: Path) -> dict | None:
    """What changed in `target` between `base` and the WORKING TREE (uncommitted edits
    count: they are what this run mutates). None when git cannot answer.

    A file that does not exist at `base` (new, untracked, or renamed) is `new_file`: every
    mutant in it is in scope, because nothing about it was measured at the base."""
    rel = target.resolve().relative_to(root.resolve()).as_posix()
    exists = _git(["cat-file", "-e", f"{base}:{rel}"], root)
    if exists is None:
        return None
    if exists.returncode != 0:
        return {"new_file": True, "changed": set(), "deleted_at": set()}
    r = _git(["diff", "-U0", "--no-color", "--no-ext-diff", base, "--", rel], root)
    if r is None or r.returncode != 0:
        return None
    changed, deleted_at = parse_hunks(r.stdout)
    return {"new_file": False, "changed": changed, "deleted_at": deleted_at}


def _function_spans(tree: ast.AST) -> list[tuple[int, int]]:
    return [(n.lineno, getattr(n, "end_lineno", n.lineno)) for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def in_scope(span: tuple[int, int], scope: dict, functions: list[tuple[int, int]]) -> bool:
    """Is a mutant whose code spans `span` part of this diff?

    CHANGED LINES: the mutant's own code overlaps one.
    DELETED LINES: a deletion leaves no line to point at, but it changes what its
    surroundings do (a removed guard leaves the code after it unguarded). So every mutant
    in the innermost function enclosing the gap is in scope. The gap sits between line
    `n` and `n + 1`; each of the two is checked, since a deletion at a function's edge
    belongs to either side. A gap outside every function scopes the mutants on those two
    lines only.
    NEW FILE: everything (handled by the caller)."""
    start, end = span
    if any(start <= n <= end for n in scope["changed"]):
        return True
    for gap in scope["deleted_at"]:
        for line in (gap, gap + 1):
            enclosing = [f for f in functions if f[0] <= line <= f[1]]
            if enclosing:
                lo, hi = min(enclosing, key=lambda f: f[1] - f[0])
                if lo <= start and end <= hi:
                    return True
            elif start <= line <= end:
                return True
    return False



def changed_first(catalog: list, spans: dict, scope: dict, functions: list) -> tuple[list, int]:
    """The catalog with mutants on changed lines first, in file order within each group, and
    how many there are. A whole-file run otherwise measures in file order, so a --max-hours
    cap can spend its budget above the changed code: C2 (2026-11-17) ran 59 of 936 mutants
    and none on its changed lines. Without a diff (`changed` absent) the order is kept."""
    if scope.get("changed") is None:
        return list(catalog), 0
    hit = [e for e in catalog
           if in_scope(spans.get((e["line"], e["col"], e["op"]), (e["line"], e["line"])),
                       scope, functions)]
    ids = {id(e) for e in hit}
    return hit + [e for e in catalog if id(e) not in ids], len(hit)

def _test_sources(text: str) -> tuple[dict[str, str], str] | None:
    """({test name: its source}, everything else) for a test file; None if it will not
    parse. A test class counts as one unit per method, plus its other lines in "the rest"
    of that class, which is folded into the module rest: a fixture or helper defined in the
    file changes every test that may use it."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    tests: dict[str, str] = {}
    rest: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name.startswith("test"):
            tests[node.name] = ast.dump(node, include_attributes=False)
        elif isinstance(node, ast.ClassDef):
            other = []
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                        and sub.name.startswith("test"):
                    tests[f"{node.name}::{sub.name}"] = ast.dump(sub, include_attributes=False)
                else:
                    other.append(ast.dump(sub, include_attributes=False))
            rest.append(f"class {node.name}: " + "|".join(other)
                        + "|" + "|".join(ast.dump(d) for d in node.decorator_list))
        else:
            rest.append(ast.dump(node, include_attributes=False))
    return tests, "\n".join(rest)


# pytest reads these from the rootdir or an ancestor; a change to any of them can select
# or deselect tests with no test file changing (Codex round 7 F1). The shared files by
# name, and pytest's own by PREFIX (pytest.ini, pytest.toml, .pytest.ini, .pytest.toml in
# pytest 9; Codex round 8 F1 found a hard-coded list of them already out of date), so a
# future format is covered without editing this.
_PYTEST_CONFIG_FILES = frozenset({"pyproject.toml", "setup.cfg", "tox.ini"})
_PYTEST_CONFIG_PREFIXES = ("pytest.", ".pytest.")


# The ways a test can reach a helper's docstrings, comments or source, whichever helper it is:
# a docstring or source attribute, a module's path, or a listing of files. A match costs time
# (the lines that test executes join the scope), so the pattern is broad on purpose.
# A glob for another extension ("*.tmp") cannot list a helper.
_READS_TEXT_RE = re.compile(
    r"__doc__|\bget_?doc|\bget_?source|\bgetcomments\b|\bgetfile\b|--help|(?:format|print)_help"
    r"|\w\.__file__|[\"']__file__[\"']|__spec__|\bfind_spec\b|__loader__|__cached__"
    r"|\bco_filename\b|\blinecache\b|\bpydoc\b"
    r"|\br?glob\((?!\s*f?[\"'][^\"'\n]*\.(?!py\b)\w+[\"'])|\biterdir\(|\blistdir\(|\bscandir\(|\bos\.walk\(|\bls-files\b|\bls-tree\b"
    r"|[\"']grep[\"']")


def _may_read_text(test_text: str, stem: str) -> bool:
    """Can this test see a docstring or comment of the helper `stem`: by one of the ways
    above, or by naming its file ("x.py", or "x" as a string that a suffix is added to)?"""
    return bool(_READS_TEXT_RE.search(test_text)
                or re.search(rf"\b{re.escape(stem)}\.py\b|[\"']{re.escape(stem)}[\"']", test_text))


def _code_only(text: str) -> str | None:
    """`text` as an AST dump without docstrings, comments or positions, so two sources with
    the same dump run the same code. None when it does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) \
                and ast.get_docstring(node, clean=False) is not None:
            node.body = node.body[1:]
    return ast.dump(tree, include_attributes=False)


def changed_test_inputs(base: str, root: Path, test_files: list,
                        stem: str = "") -> dict | None:
    """Test-side inputs of this target that differ between `base` and the working tree.
    Untracked files count. None when git cannot answer. Returns

      whole  [(path, why)] inputs that can reach ANY test, so the scope is the whole file:
             a changed conftest.py (pytest loads it implicitly), a changed
             non-test module a mapped test imports, a changed file under tests/ a mapped
             test names (fixture data), ANY file deleted under tests/, an UNMAPPED .py under
             tests/ changed other than by appending tests (no reachability inference), any
             conftest.py anywhere, a pytest config file (pyproject.toml, setup.cfg,
             tox.ini, or any pytest.* / .pytest.* file), and a
             mapped test file that LOST a test function (its lines are in no current map).
      tests  [path] mapped test files that changed without losing a test: added, edited.
             Their effect is bounded by the lines their tests execute (resolve_test_lines).
      test_names  {path: names or None}: for an edited file whose only change is inside
             test functions, the tests that are new or edited; None means every test in
             the file (a new file, or a change to its imports, fixtures or helpers).
      text_only  [path] imported helpers that changed only in docstrings or comments
             (_code_only). They do not widen the run (2026-12-22: a docstring edit to
             launch_swarm.py widened a swarm_retro.py run to 27 test files, and its
             baseline timed out). A mapped test file that may read that text
             (_may_read_text) is listed under `tests` with every test in it, so the
             target lines it executes are measured. Not covered: a line such a test
             stopped executing because of the text edit, and text read by a tool the test
             runs instead of by the test itself.
    """
    status = _git(["diff", "--name-status", "--no-renames", "--no-ext-diff", base, "--"], root)
    untracked = _git(["ls-files", "--others", "--exclude-standard"], root)
    if status is None or untracked is None or status.returncode != 0 \
            or untracked.returncode != 0:
        return None
    changed: dict[str, str] = {}
    for line in status.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            changed[parts[-1]] = parts[0][0]
    for p in untracked.stdout.splitlines():
        if p.strip():
            changed.setdefault(p, "A")

    def rel(p) -> str | None:
        try:
            return Path(p).resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            return None

    mapped = {r for r in (rel(t) for t in test_files) if r}
    imported: set[str] = set()
    texts: list[str] = []
    text_of: dict[str, str] = {}
    for t in test_files:
        try:
            text = Path(t).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        texts.append(text)
        if rel(t):
            text_of[rel(t)] = text
        imported |= _imported_names(text)
    # tools/ modules the tests reach through other modules count too (round 2 A.F2).
    reached = {p.resolve().relative_to(root.resolve()).as_posix()
               for p in _local_deps(texts, root / "tools")
               if root.resolve() in p.resolve().parents}
    # A helper or fixture OUTSIDE tests/ (a tools/ module a test imports, a root-level file
    # a test names) is checked too (Codex 110526 A.F3). The target itself is skipped here.
    target_rel = f"tools/{stem}.py" if stem else None

    def at_base(p: str) -> str | None:
        r = _git(["show", f"{base}:{p}"], root)
        return r.stdout if r is not None and r.returncode == 0 else None

    # DELETED and UNMAPPED test inputs (2026-11-05). Whether a deleted test reached the
    # target used to be INFERRED through an import graph, and four review rounds each
    # found another edge it missed (Codex 8.F3, 11.F1, 12.F1, 13.F1): a module in
    # between, a deleted module below a live one, an import inside exec(), a live module
    # that dropped its import. The inference is gone. Any file deleted under tests/
    # measures the whole file, and so does any change to an UNMAPPED test file other than
    # appending tests. Whole file is a superset of the diff: this can only cost time, on
    # rare diffs, never a verdict.
    whole: list[tuple[str, str]] = []
    tests: list[str] = []
    text_only: list[str] = []
    test_names: dict[str, set[str] | None] = {}
    for p, st in sorted(changed.items()):
        name = Path(p).name
        if p == target_rel or p.startswith(".mutation-cache/"):
            continue                  # the target's own diff is resolve_scope's business
        in_tests = p.startswith("tests/")
        # A deleted file goes through the same checks as an edited one (deleting a
        # conftest changes what every test does); a deleted .py under tests/ ends at the
        # unmapped-module branch below, as "deleted test file".
        # (Before 2026-11-04 every deleted non-test file was skipped; found by
        # self-mutation, where removing that skip changed nothing any test saw.)
        gone_note = " (deleted)" if st == "D" else ""
        if in_tests and p in mapped:
            old = at_base(p)
            names: set[str] | None = None        # None: every test in the file counts
            if old is not None:
                before = _test_sources(old)
                now = _test_sources((root / p).read_text(encoding="utf-8", errors="ignore"))
                if before is None or now is None:
                    whole.append((p, "test file does not parse"))
                    continue
                gone = sorted(set(before[0]) - set(now[0]))
                if gone:
                    whole.append((p, "test removed: " + ", ".join(gone[:3])
                                  + (", ..." if len(gone) > 3 else "")))
                    continue
                # Only ADDED tests may narrow the scope. An edited existing test can stop
                # executing a line its old version checked, and the line map is built from
                # the edited version, so those lines would silently leave the scope (Codex
                # 110526 A.F1). The same holds for the file's own fixtures and helpers.
                edited = sorted(n for n in now[0] if n in before[0] and before[0][n] != now[0][n])
                if edited or before[1] != now[1]:
                    what = ("existing test edited: " + ", ".join(edited[:3])
                            + (", ..." if len(edited) > 3 else "")) if edited \
                        else "module-level test code changed"
                    whole.append((p, what))
                    continue
                names = {n for n in now[0] if n not in before[0]}
            tests.append(p)
            test_names[p] = names
        elif name == "conftest.py":
            # ANY conftest.py, not only under tests/: a root one is loaded for every test
            # below it and can deselect a killing test (Codex round 7 F1).
            whole.append((p, "conftest changed" + gone_note))
        elif name in _PYTEST_CONFIG_FILES or name.startswith(_PYTEST_CONFIG_PREFIXES):
            # `addopts = -k 'not test_cap'` deselects the only killing test with no test
            # file changing (Codex round 7 F1). Any such file anywhere: time, not verdicts.
            whole.append((p, "pytest configuration changed" + gone_note))
        elif p.endswith(".py") and not name.startswith("test_") and (
                Path(p).stem in imported or p in reached):
            if st != "D":
                old = _code_only(at_base(p) or "")
                if old is not None and old == _code_only(
                        (root / p).read_text(encoding="utf-8", errors="ignore")):
                    text_only.append(p)
                    continue
            whole.append((p, "imported helper changed" + gone_note))
        elif not name.startswith("test_") and any(name in text or p in text for text in texts):
            # Fixture data a mapped test names (job-search-ee, 2026-11-04): a weakened
            # fixture weakens the test like an edited assertion. Matched by name too, so a
            # common name can over-trigger; that costs time, never coverage.
            whole.append((p, "referenced fixture changed" + gone_note))
        elif in_tests and p.endswith(".py"):
            # An UNMAPPED test module: map_tests does not select it NOW, but its base
            # version may have reached the target (it dropped `import front` along with
            # the test that killed a mutant). Only appended tests are safe to ignore.
            # Any .py under tests/, not only test_*.py: pytest's python_files can
            # collect other names (check_*.py; Codex round 7 F2). A helper module that
            # changes here also widens the scope: time, never a verdict.
            if st == "D":
                whole.append((p, "deleted test file"))
                continue
            old = at_base(p)
            if old is None:
                continue                         # a new file: add-only by definition
            before = _test_sources(old)
            now = _test_sources((root / p).read_text(encoding="utf-8", errors="ignore"))
            if before is None or now is None:
                whole.append((p, "test file does not parse"))
                continue
            lost = sorted(n for n in before[0] if before[0][n] != now[0].get(n))
            if lost or before[1] != now[1]:
                whole.append((p, "unmapped test file: test removed or edited: "
                              + ", ".join(lost[:3]) + (", ..." if len(lost) > 3 else "")
                              if lost else "unmapped test file: module-level code changed"))
        elif in_tests and st == "D":
            whole.append((p, "file deleted under tests/"))
    for t, text in sorted(text_of.items()):
        if any(_may_read_text(text, Path(p).stem) for p in text_only):
            test_names[t] = None                 # every test in the file, changed or not
            if t not in tests:
                tests.append(t)
    return {"whole": whole, "tests": tests, "test_names": test_names,
            "text_only": text_only}


def resolve_test_lines(line_map: dict, changed_tests: list[str], root: Path,
                       names: dict | None = None) -> set[int]:
    """Target lines executed by the changed tests: every test in a file of `changed_tests`,
    or only the tests `names[file]` lists when it is a set (parametrized ids count as
    their function)."""
    wanted: dict[str, set[str] | None] = {}
    for p in changed_tests:
        wanted[str((root / p).resolve())] = (names or {}).get(p)
    lines: set[int] = set()
    for line, ids in line_map.items():
        for tid in ids:
            path, _, rest = tid.partition("::")
            try:
                path = str(Path(path).resolve())
            except OSError:
                pass
            if path not in wanted:
                continue
            only = wanted[path]
            if only is None or re.sub(r"\[.*\]$", "", rest) in only:
                lines.add(line)
                break
    return lines


def resolve_scope(args, target: Path, root: Path, test_files: list | None = None) -> dict:
    """Which mutants this run measures. Returns {"mode", "base", "reason", ...}.

    DEFAULT IS THE DIFF against merge-base(HEAD, origin/main), because the question a
    session asks is "does the suite see what I just changed" (the 6-line change that took
    3.5h). Two things keep the whole file:
      --whole-file           explicit, any caller;
      MUTATION_SWEEP_ACTIVE  set by mutation_sweep in every child it starts. The sweep
                             measures the corpus, not a diff, and must keep doing so
                             without its own code changing (its argv is
                             `<tool> --isolation --json`).
    --base REF picks the base explicitly and wins over the sweep default.

    When the base cannot be resolved the run measures the WHOLE file and says why, never
    zero mutants: an unanswerable scope must cost time, not coverage.

    A CHANGED TEST (job-search-ee for Nick, 2026-11-04). The diff of the code can be empty
    while the diff of its tests weakens them, and a code-only scope would then report
    no_changed_mutants for exactly the commit the mutation rule exists to catch. An edited
    or added mapped test can only expose a mutant on a line that test EXECUTES, so the scope
    becomes the changed code lines plus those lines (mode "diff", `pending_tests`; main()
    resolves them from the line map, and measures the whole file if the map cannot be
    built). Inputs that can reach any test (changed_test_inputs' `whole`) force the whole
    file outright."""
    if args.whole_file:
        return {"mode": "whole_file", "base": None, "reason": "--whole-file"}
    if not args.base and os.environ.get(SWEEP_ENV):
        return {"mode": "whole_file", "base": None, "reason": f"{SWEEP_ENV} (overnight sweep)"}
    base = resolve_base(root, args.base)
    if base is None:
        what = f"--base {args.base}" if args.base else "merge-base(HEAD, origin/main)"
        return {"mode": "whole_file", "base": None,
                "reason": f"could not resolve {what}; measuring the whole file"}
    d = diff_scope(target, base, root)
    if d is None:
        return {"mode": "whole_file", "base": base,
                "reason": "git could not diff the target; measuring the whole file"}
    if d["new_file"]:
        return {"mode": "whole_file", "base": base,
                "reason": "the target does not exist at the base (new, untracked or renamed)"}
    t = changed_test_inputs(base, root, test_files or [], target.stem)
    if getattr(args, "changed_lines_only", False):
        # Never widened. Everything the default would have widened or added for is
        # recorded, so the record cannot read as more than it measured (S5, 2026-11-25).
        if t is None:
            skipped = ["changed test inputs could not be listed (git failed)"]
        else:
            skipped = [f"{p} ({why})" for p, why in t["whole"]] + \
                      [f"{p} (changed mapped test, or one that may read a changed helper's "
                       "text: the target lines it executes were not added)" for p in t["tests"]]
        return {"mode": "changed_lines_only", "base": base,
                "reason": "--changed-lines-only: the target's changed lines only",
                "changed": d["changed"], "deleted_at": d["deleted_at"],
                "widen_skipped": skipped}
    if t is None:
        return {"mode": "whole_file", "base": base,
                "reason": "git could not list changed test files; measuring the whole file"}
    if t["whole"]:
        listed = [f"{p} ({why})" for p, why in t["whole"]]
        return {"mode": "whole_file", "base": base,
                "changed": d["changed"], "deleted_at": d["deleted_at"],  # for changed_first
                "tests_changed": [p for p, _ in t["whole"]] + t["tests"],
                "reason": "test inputs that can reach any test changed since the base: "
                          + "; ".join(listed[:5]) + ("; ..." if len(listed) > 5 else "")}
    out = {"mode": "diff", "base": base, "reason": "diff against the base",
           "changed": d["changed"], "deleted_at": d["deleted_at"]}
    if t["text_only"]:
        out["helpers_text_only"] = t["text_only"]
    if t["tests"]:
        out.update(pending_tests=t["tests"], tests_changed=t["tests"],
                   pending_test_names=t["test_names"],
                   reason="diff against the base, plus the target lines the changed "
                          "tests execute" + (" (and those of tests that may read the text of "
                                             "a helper in helpers_text_only)"
                                             if t["text_only"] else ""))
    return out


# --- per-line selection -------------------------------------------------------------------

LINEMAP_MODULE = Path(__file__).resolve().parent / "mutation_linemap.py"
# Longest node-id argv the subset tier passes before it falls back to whole files.
MAX_ID_ARGV_CHARS = 100_000


def build_line_map(target: Path, test_files: list, timeout: int) -> tuple[dict | None, dict]:
    """({line: {absolute test node ids}}, info) from one pass of the mapped tests with the
    recorder loaded; (None, info) when no usable map came out.

    The recorder (mutation_linemap.py) is COPIED into a scratch directory, with a
    sitecustomize shim, and that directory goes on PYTHONPATH for this pass only, so Python
    children that inherit the environment record too. The mutant runs never see it.

    The pass runs the UNMUTATED source. If it is red, or records nothing, the map is
    discarded and the run uses the file tier exactly as before: a map built from a failing
    run cannot be trusted to name the tests that reach a line."""
    info: dict = {"status": None, "seconds": 0.0, "lines": 0, "tests": 0}
    started = time.monotonic()
    try:
        import mutation_linemap as lm
    except Exception as e:
        info.update(status=f"recorder_unavailable: {type(e).__name__}")
        return None, info
    with tempfile.TemporaryDirectory(prefix="mutation-linemap-") as d:
        shim, out = Path(d) / "shim", Path(d) / "out"
        shim.mkdir()
        shutil.copyfile(LINEMAP_MODULE, shim / "_mutation_linemap.py")
        (shim / "sitecustomize.py").write_text(lm.SITECUSTOMIZE, encoding="utf-8")
        base_pp = _test_env_base().get("PYTHONPATH", "")
        env = {"PYTHONPATH": os.pathsep.join(p for p in (str(shim), base_pp) if p),
               lm.ENV_TARGET: str(target.resolve()), lm.ENV_OUT: str(out),
               lm.ENV_TEST: lm.OUTSIDE}
        details: dict = {}
        passed, _ = run_tests(test_files, timeout, details=details,
                              extra_args=["-p", "_mutation_linemap"], extra_env=env)
        info["seconds"] = round(time.monotonic() - started, 1)
        if not passed:
            info.update(status="map_pass_failed" if not details.get("timed_out")
                        else "map_pass_timed_out", failed=details.get("failed", []))
            return None, info
        mapping = lm.by_line(lm.read_records(str(out)))
        info["order"] = lm.read_order(str(out))
    if not mapping:
        info.update(status="map_empty")
        return None, info
    info.update(status="ok", lines=len(mapping),
                tests=len(set().union(*mapping.values())))
    return mapping, info


def covering_ids(span: tuple[int, int], line_map: dict) -> set[str]:
    """Test ids that executed any line of a mutant's code."""
    ids: set[str] = set()
    for n in range(span[0], span[1] + 1):
        ids |= line_map.get(n, set())
    return ids


def subset_argv(ids: set[str], order: list[str] | None = None) -> list[str]:
    """The covering ids as pytest arguments: every test up to the LAST covering one, in
    the full run's collection order, across files. The subset is then a true prefix of the
    full run, so any test state the full run builds before those tests is there too, and a
    failure in the subset is one the full run reaches as well: no false KILLED by
    construction (Codex 110526 A.F4/B.F2; round 2 A.F1/B.F1/C.F2/D.F1 showed a per-file
    prefix still missed state set by an EARLIER file). Too long for argv: the same prefix
    as whole files, in order (a longer prefix of the same run, so the same guarantee).
    With no order recorded, the ids run sorted, and validation is the only guard."""
    if not order:
        argv = sorted(ids)
        if sum(len(a) + 1 for a in argv) > MAX_ID_ARGV_CHARS:
            argv = sorted({a.partition("::")[0] for a in argv})
        return argv
    pos = {tid: i for i, tid in enumerate(order)}
    last = max((pos[t] for t in ids if t in pos), default=-1)
    argv = order[:last + 1] + sorted(t for t in ids if t not in pos)   # unseen ids still run
    if sum(len(a) + 1 for a in argv) > MAX_ID_ARGV_CHARS:
        files: list[str] = []
        for a in argv:
            f = a.partition("::")[0]
            if f not in files:
                files.append(f)
        argv = files
    return argv


# --- verdict cache ------------------------------------------------------------------------

CACHE_DIR_ENV = "MUTATION_CACHE_DIR"
CACHE_VERSION = 1
_IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+(\w+)", re.M)
_TOOL_PATH_RE = re.compile(r"tools/(\w+)\.py")


def _imported_names(text: str) -> set[str]:
    """Every module-name component a source imports: `import a.b` gives a and b, and
    `from tools import x, y` gives tools, x and y. A first-word regex saw only `tools`
    there, so a changed tools/x.py never reached the cache key (Codex 110526 A.F2).
    A file that will not parse falls back to that regex: more names is the safe side."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set(_IMPORT_RE.findall(text))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                names.update(a.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            names.update((node.module or "").split("."))
            names.update(a.name for a in node.names)
    names.discard("")
    return names


def cache_dir(root: Path | None = None) -> Path:
    """Gitignored, inside the checkout (`.mutation-cache/`), so every tree, including the
    throwaway repos the test suite builds, has its own. MUTATION_CACHE_DIR overrides."""
    override = os.environ.get(CACHE_DIR_ENV)
    return Path(override) if override else (root or REPO_ROOT) / ".mutation-cache"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    try:
        return _sha(path.read_bytes())
    except OSError:
        return "unreadable"


def _local_deps(texts: list[str], tools_dir: Path) -> set[Path]:
    """tools/*.py modules the given sources import or name as `tools/<x>.py`, followed
    transitively through what those modules import."""
    modules = {f.stem: f for f in tools_dir.glob("*.py")} if tools_dir.is_dir() else {}
    pending = set()
    for text in texts:
        pending |= _imported_names(text) | set(_TOOL_PATH_RE.findall(text))
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen or name not in modules:
            continue
        seen.add(name)
        try:
            text = modules[name].read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        pending |= _imported_names(text) | set(_TOOL_PATH_RE.findall(text))
    return {modules[n] for n in seen}


def cache_context(target: Path, original: str, test_files: list, root: Path) -> str:
    """One hash of everything a verdict depends on that this tool can name.

    The WHOLE target file, not only the mutated function (Nick asked for at least the
    function). A mutant in f is killed or not by what f CALLS, and a cached KILLED that a
    callee edit made stale is a false kill. The mapped test files, by content. Every file
    under tests/ that is not a test file (conftest.py, helpers, fixture data), because
    any test can read them. The tools/ modules the target and the tests import or name,
    transitively. This tool and its recorder, by content, and the Python version.

    The test environment too, minus variables known to change between shells
    (_env_fingerprint).

    And the checkout itself (_repo_state): a hit needs an identical tree.

    NOT covered, and the reason the cache is opt-in (--cache) since 2026-11-05:
    gitignored trees, --timeout, environment variables _env_fingerprint drops, the
    network, the clock. The checkout's absolute path: MUTATION_REPO_ROOT and
    MUTATION_IN_WORKTREE_CHILD hash as "<root>" (so two --in-worktree runs of one HEAD share
    keys), and the cwd is not hashed, so a test whose result depends on where the checkout
    sits can have a verdict replayed from another path (Codex 11-25 s5b F1, parked). Nor the
    HEAD commit itself: _repo_state keys on its tree, so two commits with one tree share
    verdicts (F2, parked)."""
    def rel(p: Path) -> str:
        try:
            return p.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return str(p)

    tests = sorted({Path(t) for t in test_files}, key=str)
    support: dict[str, str] = {}
    tests_dir = root / "tests"
    if tests_dir.is_dir():
        for p in sorted(tests_dir.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts or ".pytest_cache" in p.parts:
                continue
            if p.name.startswith("test_") and p.suffix == ".py":
                continue                      # only the MAPPED test files count
            support[rel(p)] = _file_sha(p)
    texts = [original]
    for t in tests:
        try:
            texts.append(t.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    deps = _local_deps(texts, target.parent)
    deps.discard(target)
    ctx = {
        "version": CACHE_VERSION,
        "tool": _file_sha(SELF), "recorder": _file_sha(LINEMAP_MODULE),
        "python": sys.version,
        "env": _env_fingerprint(root),
        "target": rel(target), "target_sha": _sha(original.encode("utf-8")),
        "tests": {rel(t): _file_sha(t) for t in tests},
        "support": support,
        "deps": {rel(p): _file_sha(p) for p in sorted(deps, key=str)},
        "repo": _repo_state(root),
    }
    return _sha(json.dumps(ctx, sort_keys=True).encode("utf-8"))


# Environment variables that change between shells and sessions without changing what a
# test does. Anything not listed is hashed, so an unknown volatile variable costs cache
# misses, never a replayed verdict (Codex 110526 B.F1: a test whose assertion an
# environment variable enables made a cached KILLED replay after the variable changed).
_VOLATILE_ENV = {"PWD", "OLDPWD", "SHLVL", "_", "COLUMNS", "LINES", "SECURITYSESSIONID",
                 "TERM_SESSION_ID", "LaunchInstanceID", "LOGNAME_SESSION"}
_VOLATILE_PREFIXES = ("CLAUDE", "ITERM", "TERM_", "SSH_", "XPC_", "__CF",
                      "Apple_", "OTEL_", "VSCODE_")
# MUTATION_* and GIT_* are hashed (round 2 A.F4/C.F3/D.F4): a test can read them.


# These name the run's own root, which --in-worktree makes fresh per run under a temp path.
# They are hashed as "<root>" when they point at REPO_ROOT, so two runs of the same tree in
# two temp worktrees share keys (S5, 2026-11-25); any other value is hashed as written.
def _env_fingerprint(root: Path | None = None) -> str:
    """`root` is the tree being keyed (cache_context's), never assumed to be this process's
    REPO_ROOT: a caller can key a fixture tree from another checkout."""
    env = _test_env_base()
    keyed = Path(root or REPO_ROOT).resolve()
    for k in ("MUTATION_REPO_ROOT", IN_WORKTREE_CHILD_ENV):
        if k in env and Path(env[k]).resolve() == keyed:
            env[k] = "<root>"
    kept = sorted((k, v) for k, v in env.items()
                  if k not in _VOLATILE_ENV and not k.startswith(_VOLATILE_PREFIXES))
    return _sha(json.dumps(kept).encode("utf-8"))


def _repo_state(root: Path) -> str:
    """HEAD's tree, the working-tree diff against it, and every untracked, non-ignored
    file's content. A test can read any file in the checkout (a root-level fixture, a doc),
    so a cache hit must mean the checkout is identical (Codex 110526 round 2 A.F3/B.F2/
    C.F1/D.F2). Gitignored trees (data/, output/) are not covered. Not a git checkout, or
    git failing: a unique value, so nothing is ever replayed."""
    tree = _git(["rev-parse", "HEAD^{tree}"], root)
    diff = _git(["diff", "HEAD", "--binary", "--no-ext-diff"], root, timeout=120)
    untracked = _git(["ls-files", "--others", "--exclude-standard", "-z"], root)
    if not all(r is not None and r.returncode == 0 for r in (tree, diff, untracked)):
        return f"unknown-{os.getpid()}-{time.time_ns()}"
    parts = [tree.stdout.strip(), _sha(diff.stdout.encode("utf-8", "surrogateescape"))]
    for rel_path in sorted(p for p in untracked.stdout.split("\0") if p):
        if set(Path(rel_path).parts) & {".mutation-cache", ".pytest_cache", "__pycache__"}:
            continue                     # this tool's cache and the interpreter's own
        parts.append(f"{rel_path}:{_file_sha(root / rel_path)}")
    return _sha("\n".join(parts).encode("utf-8"))


def cache_key(context: str, entry: dict) -> str:
    return _sha(f"{context}|{entry['line']}|{entry['col']}|{entry['op']}".encode("utf-8"))


def cache_get(key: str, root: Path | None = None) -> dict | None:
    path = cache_dir(root) / key[:2] / f"{key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("verdict") not in ("killed", "survived"):
        return None
    return data


def cache_put(key: str, verdict: str, kind: str, root: Path | None = None) -> None:
    """Record a FINAL verdict. Timeouts and unfinished mutants are never cached: nothing
    was learned about them. Best effort and atomic (several slots may write at once)."""
    path = cache_dir(root) / key[:2] / f"{key}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"verdict": verdict, "kind": kind,
                                   "at": time.strftime("%Y-%m-%dT%H:%M:%S")}),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def audit_test_quality(test_files: list[Path]) -> dict:
    """Static defects that mutation testing structurally cannot see.

    A test with NO assertion cannot fail for the right reason -- it can only fail by
    crashing, so it registers as a kill while checking nothing. A tautological
    assertion (`assert True`, `assert x == x`) is worse: it looks like a check and is
    unfalsifiable. Neither shows up as a surviving mutant, because both still observe
    a crash. This is the half of "does the test actually test something" that lives in
    the test source rather than in the mutation result.
    """
    ASSERT_METHODS = ("assertEqual", "assertTrue", "assertFalse", "assertIn",
                      "assertRaises", "assertIs", "assertIsNone", "assertNotEqual",
                      "assertAlmostEqual", "assertGreater", "assertLess")
    assertion_free, tautological = [], []

    for path in test_files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        try:
            rel = str(path.relative_to(REPO_ROOT))
        except ValueError:
            rel = str(path)          # outside the root (fixture repos, ad-hoc paths)

        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not fn.name.startswith("test"):
                continue

            has_assert = False
            for node in ast.walk(fn):
                if isinstance(node, ast.Assert):
                    has_assert = True
                    t = node.test
                    # `assert <literal>` — unfalsifiable
                    if isinstance(t, ast.Constant):
                        tautological.append({"file": rel, "test": fn.name,
                                             "line": node.lineno,
                                             "why": f"assert on the constant {t.value!r}"})
                    # `assert x == x` — compares a value to itself
                    elif (isinstance(t, ast.Compare) and len(t.comparators) == 1
                          and isinstance(t.ops[0], (ast.Eq, ast.Is))):
                        try:
                            if ast.dump(t.left) == ast.dump(t.comparators[0]):
                                tautological.append({"file": rel, "test": fn.name,
                                                     "line": node.lineno,
                                                     "why": "compares a value to itself"})
                        except Exception:
                            pass
                elif isinstance(node, ast.Call):
                    f = node.func
                    name = getattr(f, "attr", None) or getattr(f, "id", None)
                    if name in ASSERT_METHODS or name == "raises":
                        has_assert = True
                elif isinstance(node, ast.With):
                    for item in node.items:
                        if "raises" in ast.dump(item.context_expr):
                            has_assert = True

            if not has_assert:
                assertion_free.append({"file": rel, "test": fn.name, "line": fn.lineno})

    return {"assertion_free": assertion_free, "tautological": tautological}


SELF = Path(__file__).resolve()


# backup_path is imported from conftest_guard, not defined here: the guard, the sweep's
# repair step and this file must agree on where a backup lives, and it moved out of the
# working tree on 2026-09-01 (iCloud was making conflict copies of it). One definition.


def recover_if_stranded(target: Path) -> str | None:
    """Restore a file left mutated by a previous crashed run.

    THE INCIDENT THIS EXISTS FOR (2026-08-19, first self-audit of this tool): the tool
    was run ON ITSELF. Its own test suite contains a test that invokes the tool against
    a REAL repo file. So a mutant that broke the restore logic executed, restored
    nothing, and left a BYSTANDER file (`tools/vault_paths.py`) mutated -- `living_log`
    silently returning None. A second file was corrupted the same way. Both were caught
    only because the full suite went red afterwards.

    Two lessons, both encoded below: a tool that rewrites live source must be able to
    recover WITHOUT itself being correct, and it must never mutate itself.
    """
    bak = backup_path(target)
    if not bak.exists():
        return None
    try:
        original = bak.read_text(encoding="utf-8")
        if target.read_text(encoding="utf-8") != original:
            target.write_text(original, encoding="utf-8")
            bak.unlink()
            return "restored a file stranded by a previous crashed run"
        bak.unlink()
        return None
    except OSError:
        return "FOUND a stranded backup but could not restore it -- restore by hand"


_IN_FLIGHT: tuple[Path, str] | None = None

# The text this process last put on the target: the pre-run content until the first mutant
# is written, then the latest mutant. A later mutant and the restore may replace THIS or
# the pre-run content and nothing else. Anything else on disk was put there by someone
# else, and this tool has no way to rebuild it.
_LAST_WRITTEN: str | None = None

# Whether the pre-run content was identical to git HEAD. True / False / None (unknown: not
# a git checkout, untracked file, git unavailable). It decides nothing. It is reported, so
# that a reader of a failure knows whether git still holds the pre-run content.
_HEAD_MATCHED: bool | None = None

# What the one restore of this run found, kept so that later callers (the atexit hook, a
# signal arriving during the isolation pass) repeat it instead of touching the file again.
_RESTORE_OUTCOME: dict | None = None

RESTORED, DIVERGED, FAILED = "restored", "diverged", "failed"

# Copies set aside when the target is left as found. In the backup store, which is outside
# every working tree. The names must NOT end in `.mutation_backup`: that suffix makes
# tests/conftest.py refuse the suite and makes the next run's recover_if_stranded write
# the file over the target, which is the overwrite these copies exist to avoid.
ASIDE_ORIGINAL = ".pre-run-original"
ASIDE_MUTANT = ".last-mutant"

_HELD_SIGNALS = tuple(getattr(signal, n) for n in ("SIGTERM", "SIGINT", "SIGHUP")
                      if hasattr(signal, n))


class TargetDiverged(Exception):
    """The target holds content this run did not write. Nothing was overwritten."""


@contextlib.contextmanager
def _signals_held():
    """Hold SIGTERM / SIGINT / SIGHUP until the block ends, then let them arrive.

    The handler restores the target, and it decides what to do from what it reads on
    disk. `write_text` truncates and then writes, so a handler that ran between the two
    would read an empty file, take it for someone else's content and leave it empty. The
    same applies between a write and the line that records it. The signal is not lost:
    the OS keeps it pending and delivers it when the mask is put back.
    """
    try:
        old = signal.pthread_sigmask(signal.SIG_BLOCK, _HELD_SIGNALS)
    except (AttributeError, ValueError, OSError):
        yield                     # no pthread_sigmask on this platform: run unprotected
        return
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


def _shout(text: str) -> None:
    """Write to stderr through the file descriptor.

    Called from a signal handler, which can interrupt the main thread inside a write to
    sys.stderr; a second write through the same buffered object raises RuntimeError
    there. stderr, never stdout: stdout is the JSON contract.
    """
    try:
        os.write(2, (text.rstrip("\n") + "\n").encode("utf-8", "replace"))
    except OSError:
        pass


def instrumented(original: str, marker: Path, plant: bool = False) -> str | None:
    """`original` with one line that touches `marker` whenever the module runs.

    plant=True also raises right after the touch: the positive control (see
    files_that_run). A test that executes the target must then fail.

    Placed after the docstring and any `from __future__` imports, which must stay first.
    None when no safe place exists (a statement sharing a line with the one before it).
    """
    try:
        body = ast.parse(original).body
    except SyntaxError:
        return None
    i = 0
    if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        i = 1
    while i < len(body) and isinstance(body[i], ast.ImportFrom) and body[i].module == "__future__":
        i += 1
    lines = original.splitlines(keepends=True)
    line = f"__import__('pathlib').Path({str(marker)!r}).touch()\n"
    if plant:
        line = (f"__import__('pathlib').Path({str(marker)!r}).touch(); "
                f"raise RuntimeError({CONTROL_SENTINEL!r})\n")
    if i < len(body):
        node = body[i]
        if node.col_offset != 0:
            return None
        at = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]) - 1
    else:
        at = len(lines)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
    text = "".join(lines[:at] + [line] + lines[at:])
    try:
        compile(text, "<instrumented>", "exec")
    except SyntaxError:
        return None
    return text


CONTROL_SENTINEL = "mutation_check positive control: planted mutant"


def files_that_run(target: Path, original: str, test_files: list[Path],
                   timeout: int, kills: dict | None = None) -> list[Path] | None:
    """The test files that execute `target` at all, found by running each once against a
    copy that touches a marker file. None when the target cannot be instrumented.

    WHY (2026-10-25). Selection is deliberately broad: a test that runs a script as a
    subprocess names it only in a string, so any mention of the path selects the file.
    That made each todo_daily_metrics mutant rerun 30 files and 1,918 tests in about 50s.
    The two biggest, a PII-hook suite and a guard-edit suite, mention the path only in
    example commands and never run it. A file that never runs the target can still catch a
    mutant by READING its source, so this list only orders the work; see main().

    The instrumented copy goes through write_mutant like any mutant, so the restore that
    protects every mutant protects it too.

    POSITIVE CONTROL (S1, 2026-11-28). The same run is also the control: the instrumented
    copy raises right after touching the marker, so it is a planted mutant every test that
    executes the target must die on. `kills` (when given) receives, per file, the number
    of failing test ids under it (control_kills), counted only when the marker shows the
    target ran. A file that never ran the target cannot see a mutant, and main() refuses
    to measure with it. A file that ran it but passed anyway (a test that expects the
    target to fail, Codex r1 F2) is not refused; main() lists it as unkilled. Origin: 2026-11-27 mutation B, where a test file
    loaded an unmutated copy through an absolute path and contributed 81 of 192 survivors;
    this probe had already shown that file never ran the target. Planting adds no run.
    """
    with tempfile.TemporaryDirectory(prefix="mutation-probe-") as d:
        marker = Path(d) / "ran"
        text = instrumented(original, marker, plant=True)
        if text is None:
            return None
        write_mutant(target, original, text)
        kept = []
        for f in test_files:
            marker.unlink(missing_ok=True)
            details: dict = {}
            # -rfE: run_tests' own -rf lists FAILED ids only. A test that imports the
            # raising target at module level dies in collection, which pytest lists as
            # ERROR only under -rE; without it that file counted 0 (found red-first).
            passed, _ = run_tests([f], timeout, details=details, extra_args=["-rfE"])
            ran = marker.exists()
            if kills is not None:
                # A failure counts only when the target ran (Codex r1 F1): a file that
                # loads another copy can still fail by READING the planted source.
                kills[str(f)] = control_kills(details.get("output", "")) \
                    if ran and not passed else 0
            if ran:
                kept.append(f)
        return kept


def matches_head(target: Path, text: str, root: Path | None = None) -> bool | None:
    """Is `text` identical to the committed version of `target`? None when unknown.

    Read-only (`git show`), and never a guess: any failure to ask git is None. GIT_*
    variables are dropped so that a run started from a git hook asks about the tree it is
    standing in, not the one the hook's environment points at.
    """
    root = Path(root or REPO_ROOT)
    try:
        rel = Path(target).resolve().relative_to(root.resolve()).as_posix()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        r = subprocess.run(["git", "show", f"HEAD:./{rel}"], cwd=str(root), env=env,
                           capture_output=True, timeout=15)
        if r.returncode != 0:
            return None
        # read_text() translates line endings, so the committed bytes get the same
        # treatment before the comparison.
        head = r.stdout.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return head == text


def _write_owned(target: Path, text: str) -> None:
    """Write the target and record what was written, with no signal able to separate the two.

    Also deletes the target's cached bytecode. PYTHONDONTWRITEBYTECODE (run_tests) only reaches
    children that inherit it; a test that starts a child with a fresh environment writes the
    target's .pyc anyway, and CPython checks a .pyc only by (mtime, size), so a same-size mutant
    written in the same second ran as the earlier mutant: a false KILLED (2026-10-30). Deleting
    it on every write leaves no earlier mutant's bytecode to read.
    """
    global _LAST_WRITTEN
    with _signals_held():
        target.write_text(text, encoding="utf-8")
        _LAST_WRITTEN = text
    # The exact paths this interpreter would read, never a pattern: a glob matched 'ab' for
    # 'a[b]', and a name prefix matched the sibling 'foo.bar.py' for 'foo.py'.
    for opt in ("", 1, 2):
        Path(importlib.util.cache_from_source(str(target), optimization=opt)).unlink(
            missing_ok=True)


def write_mutant(target: Path, original: str, mutated: str) -> None:
    """Put a mutant on disk, unless the file is not what this run left there.

    THE INCIDENT THIS EXISTS FOR (2026-09-06, twice in one day). Each mutant was written
    over whatever the file held, and the final restore did the same. A peer session lost
    93 uncommitted lines in a tool that way, and hours later a backgrounded run reverted
    an edit made by the session that had started it. Both commands reported success and
    the file matched its last commit afterwards, so there was nothing to notice.

    The check is a read followed by a write, so an edit landing in the microseconds
    between them is still lost. The window used to be the whole run.
    """
    with _signals_held():
        on_disk = target.read_text(encoding="utf-8")
        if on_disk != original and on_disk != _LAST_WRITTEN:
            raise TargetDiverged(str(target))
        _write_owned(target, mutated)


def _set_aside(target: Path, original: str) -> dict:
    """Keep the pre-run content and the last mutant when the target is left as found.

    The pre-run content may exist nowhere else (uncommitted work), so it is written
    first and the `.mutation_backup` is removed only once that copy is on disk. The
    backup has to go: the next run's recover_if_stranded, and the sweep's repair step,
    both write a backup over the target without looking at what is there.
    """
    bak = backup_path(target)
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{os.getpid()}"
    out: dict = {"original_saved_at": None, "mutant_saved_at": None}
    try:
        bak.parent.mkdir(parents=True, exist_ok=True)
        aside = bak.with_name(f"{bak.stem}.{stamp}{ASIDE_ORIGINAL}")
        aside.write_text(original, encoding="utf-8")
        out["original_saved_at"] = str(aside)
        if _LAST_WRITTEN is not None and _LAST_WRITTEN != original:
            mutant = bak.with_name(f"{bak.stem}.{stamp}{ASIDE_MUTANT}")
            mutant.write_text(_LAST_WRITTEN, encoding="utf-8")
            out["mutant_saved_at"] = str(mutant)
    except OSError as e:
        out["aside_error"] = f"{type(e).__name__}: {e}"
    if out["original_saved_at"]:
        try:
            bak.unlink()
        except OSError:
            pass
    elif bak.exists():
        out["backup"] = str(bak)      # the only copy left; say where it is
    return out


def _restore(target: Path, original: str) -> dict:
    """One attempt to put the target back. Returns what happened; raises nothing expected."""
    out = {"target": str(target), "head_matched": _HEAD_MATCHED}
    bak = backup_path(target)
    try:
        try:
            on_disk = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            on_disk = None            # nothing on disk, so nothing to destroy
        if on_disk is not None and on_disk != original and on_disk != _LAST_WRITTEN:
            return {**out, "state": DIVERGED, **_set_aside(target, original)}
        if on_disk != original:
            _write_owned(target, original)
        # Read it back. A write that raised nothing is not evidence that the file
        # now holds the text.
        if target.read_text(encoding="utf-8") != original:
            raise OSError("the file does not hold the pre-run content after the write")
    except (OSError, ValueError) as e:
        # The backup is deliberately KEPT: it is how the next run recovers.
        return {**out, "state": FAILED, "error": f"{type(e).__name__}: {e}",
                "backup": str(bak) if bak.exists() else None}
    try:
        bak.unlink()
    except OSError:
        pass
    return {**out, "state": RESTORED}


def _failure_report(outcome: dict) -> str:
    target = outcome["target"]
    lines = [f"mutation_check: TARGET NOT RESTORED: {target}"]
    if outcome["state"] == DIVERGED:
        lines += [
            "  The file holds content this run did not write: it is neither the pre-run",
            "  content nor the last mutant. Another process edited it during the run.",
            "  It was left exactly as found, because writing over it would delete that edit.",
            "  If the edit was made on top of a mutant, the file still contains the mutation.",
        ]
        if outcome.get("original_saved_at"):
            lines.append(f"  Pre-run content saved at: {outcome['original_saved_at']}")
        else:
            lines.append(f"  Pre-run content could NOT be saved aside "
                         f"({outcome.get('aside_error')}); it is still in the backup "
                         f"{outcome.get('backup')}, which the next mutation_check run on "
                         f"this file will write over the target.")
        if outcome.get("mutant_saved_at"):
            lines.append(f"  Last mutant this run wrote: {outcome['mutant_saved_at']}")
            lines.append("  A diff of that file against the target shows the other edit alone.")
    else:
        lines += [
            f"  Putting the pre-run content back failed: {outcome.get('error')}",
            "  The file may hold a mutant.",
            f"  Pre-run content is in the backup: {outcome.get('backup')}",
            "  Running mutation_check on this file again restores it from that backup.",
        ]
    head = outcome.get("head_matched")
    if head is True:
        lines.append("  The pre-run content was identical to git HEAD, so `git diff` on the "
                     "file shows everything that is different now.")
    elif head is False:
        lines.append("  The pre-run content had uncommitted changes, so it is NOT in git. "
                     "The copy named above is the only one.")
    else:
        lines.append("  The pre-run content could not be compared with git HEAD (not a "
                     "checkout, or the file is untracked), so do not assume git has it.")
    return "\n".join(lines)


def _restore_in_flight() -> dict | None:
    """Put the target back, check that it took, and report if it did not.

    Runs ONCE per run. The `finally` in main(), the signal handler and atexit all call
    it; every call after the first returns the first one's outcome and does not touch the
    file. That matters: after the restore this tool no longer owns the file, and the
    atexit call used to compare it with the pre-run content again and write that back,
    reverting anything edited during the isolation pass.

    Returns None when nothing was armed. Signals are held for the duration, so a second
    signal cannot abandon a restore half way.
    """
    global _IN_FLIGHT, _RESTORE_OUTCOME
    with _signals_held():
        if _IN_FLIGHT is None:
            return _RESTORE_OUTCOME
        target, original = _IN_FLIGHT
        outcome = _restore(target, original)
        _IN_FLIGHT = None
        _RESTORE_OUTCOME = outcome
        _disarm_signals()
        if outcome["state"] != RESTORED:
            _shout(_failure_report(outcome))
    return outcome


# The handlers arm_restore replaced, put back once the restore has run (S5, 11-26: an
# in-process run left _on_signal as SIGINT's handler, so a later KeyboardInterrupt in
# the same process became SystemExit(130)).
_PREV_HANDLERS: dict = {}


def _disarm_signals() -> None:
    for sig, prev in list(_PREV_HANDLERS.items()):
        try:
            signal.signal(sig, signal.SIG_DFL if prev is None else prev)
        except (ValueError, OSError):
            pass
    _PREV_HANDLERS.clear()


def _on_signal(signum, _frame):
    outcome = _restore_in_flight()
    if outcome is not None and outcome["state"] == RESTORED:
        try:
            name = signal.Signals(signum).name
        except ValueError:
            name = f"signal {signum}"
        # Said out loud because a killed run prints no result, and the question after
        # killing one is always what the file holds now (2026-09-03: asked three times).
        _shout(f"mutation_check: stopped by {name}; {outcome['target']} was restored to "
               f"its pre-run content and read back to confirm.")
    raise SystemExit(128 + signum)


def arm_restore(target: Path, original: str, head_matched: bool | None = None) -> None:
    """Restore the target even if this process is SIGTERMed mid-mutation.

    THE INCIDENT THIS EXISTS FOR (2026-08-26). `finally` covers a clean exit and it
    covers SIGINT, because SIGINT raises KeyboardInterrupt in Python. It does NOT cover
    SIGTERM, which kills the interpreter outright. An overnight sweep was stopped that
    way and left four live tools mutated on disk with stranded backups -- one of them
    pipe_write.py with its archive-section test inverted, which would have appended a
    duplicate `## Archived` header to the real job-pipeline.md on the next /pipe call.
    The hazard had been written up in prose hours earlier, in the same run that then
    tripped over it again. A handler is the enforcement tier; the write-up was not.

    WHAT "RESTORE" MEANS: the content the file had when this run started, never git HEAD.
    A file with uncommitted edits is a normal thing to measure, and restoring it to HEAD
    would delete those edits. `head_matched` is carried only so a failure report can say
    whether git also holds the pre-run content.
    """
    global _IN_FLIGHT, _LAST_WRITTEN, _HEAD_MATCHED, _RESTORE_OUTCOME
    _IN_FLIGHT = (target, original)
    _LAST_WRITTEN = original
    _HEAD_MATCHED = head_matched
    _RESTORE_OUTCOME = None
    atexit.register(_restore_in_flight)
    for sig in _HELD_SIGNALS:
        try:
            prev = signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            continue      # not on the main thread, or unsupported on this platform
        if prev is not _on_signal:
            _PREV_HANDLERS.setdefault(sig, prev)


def load_allowlist() -> dict:
    try:
        return json.loads(ALLOW_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


# Modules every wired hook imports. Mutating one changes every live guard at once, so it
# is refused like a wired hook. Named, not computed: two modules cover the known cases.
LIVE_HOOK_IMPORTS = {"hook_runtime.py", "shell_tokens.py"}


def _is_linked_worktree(root: Path) -> bool:
    """True only when git says `root` is a LINKED worktree (git-dir != git-common-dir).
    Any failure to ask git is False, so the refusal below fails closed."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        out = subprocess.run(["git", "rev-parse", "--git-dir", "--git-common-dir"],
                             cwd=str(root), env=env, capture_output=True, text=True,
                             timeout=15).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return False
    return len(out) == 2 and (root / out[0]).resolve() != (root / out[1]).resolve()


LIVE_WIRED_MESSAGE = (
    "{name} is a wired hook (or a module wired hooks import) and a Claude Code session is "
    "live (CLAUDECODE set): mutating it in place makes this session's own tool calls answer "
    "to the mutant. Commit the change, then rerun with --in-worktree: the run happens in a "
    "throwaway linked worktree made from HEAD and removed afterwards (by hand: `git worktree "
    "add --detach <scratch>/wt HEAD`, run from inside it, `git worktree remove --force "
    "<scratch>/wt`). Or pass "
    "--allow-live-wired when no session is issuing tool calls.")


def _in_repo(arg: str) -> str:
    """An absolute path inside the repo, made relative so the worktree child resolves it in
    its own checkout, not back in the live tree (review 744.F1). Outside the repo: refuse."""
    if arg.startswith("-") or not Path(arg).is_absolute():
        return arg
    try:
        return str(Path(arg).resolve().relative_to(REPO_ROOT.resolve()))
    except ValueError:
        raise ValueError(f"{arg} is outside the repository; a worktree run cannot reach it")


IN_WORKTREE_FLAG = "--in-worktree"
# Set in the env of the child a worktree run starts, to the child's own tree. The child IS
# the throwaway tree, so it never dispatches again, whatever its argv says (Grok
# 214344b883 F1 backstop). The value is the tree, not a bare "1": everything the child
# starts inherits the variable, its pytest run included, and a bare marker made
# --in-worktree a silent no-op in any nested run from another tree (Codex 10272694f2 F1).
IN_WORKTREE_CHILD_ENV = "MUTATION_IN_WORKTREE_CHILD"


def _under_root(arg: str) -> Path:
    """A command-line path, absolute, with its DIRECTORY resolved the way REPO_ROOT is, so a
    /var spelling of a /private/var tree still lies under the root and pytest gets paths
    that agree with its cwd. The file name is kept as given: a symlinked file stays the
    path the caller named."""
    p = Path(arg)
    if not p.is_absolute():
        p = REPO_ROOT / p
    return p.parent.resolve() / p.name


def _is_worktree_child() -> bool:
    """True only in the child a worktree run started: the marker names this REPO_ROOT."""
    marker = os.environ.get(IN_WORKTREE_CHILD_ENV)
    return bool(marker) and Path(marker).resolve() == REPO_ROOT.resolve()


def _is_in_worktree_flag(arg: str) -> bool:
    """The flag or any abbreviation argparse accepts for it. `--in` is the shortest unique
    prefix (`--i` also matches --isolation, which argparse rejects as ambiguous)."""
    return arg.startswith("--in") and IN_WORKTREE_FLAG.startswith(arg)


def worktree_argv(argv: list[str]) -> list[str]:
    """This run's arguments for the copy inside the worktree: everything but the flag (in
    any abbreviation argparse accepts), with absolute in-repo paths made relative."""
    return [_in_repo(a) for a in argv if not _is_in_worktree_flag(a)]


def git_blob_id(data: bytes) -> str:
    """The id git gives `data` as a blob (`git hash-object`, SHA-1 object format), computed
    here so a file outside any repo, or a run with no git, still gets one."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def run_identity(target: Path, original: str, test_files: list,
                 root: Path | None = None) -> tuple[str | None, dict[str, str]]:
    """(HEAD commit, {path: blob id}) for the files this run measures.

    WHY (S1/S7 follow-up, 11-28): the JSON named no commit, so design_checklist's
    mutation-record took the run's commit as a typed --run-commit, a number a session
    could get wrong. The target's blob is of its bytes when the run started (the
    content it measures, which differs from HEAD's when the file has uncommitted
    edits); each test file's blob likewise. Paths are repo-relative
    where the file is inside the repo, absolute otherwise. The commit is None when git
    cannot answer (not a repo, no git), never a guess.
    """
    root = Path(root or REPO_ROOT)
    commit = None
    try:
        r = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=str(root),
                           env=_env_without_git(), capture_output=True, text=True,
                           timeout=15)
        if r.returncode == 0 and r.stdout.strip():
            commit = r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass

    def key(path: Path) -> str:
        q = Path(path).resolve()
        try:
            return q.relative_to(root.resolve()).as_posix()
        except ValueError:
            return str(q)

    # Bytes, not `original`: read_text translates newlines, so a CRLF target hashed from
    # it was not git's id (Fable r1 F4 on S13o, ported from 1afa798a). Called before any
    # mutant is written, so the file on disk holds the content the run measures.
    try:
        blobs = {key(target): git_blob_id(Path(target).read_bytes())}
    except OSError:
        blobs = {key(target): git_blob_id(original.encode("utf-8"))}
    for t in test_files:
        try:
            blobs[key(t)] = git_blob_id(Path(t).read_bytes())
        except OSError:
            blobs[key(t)] = None
    return commit, blobs


# One row per finished run that tried a break, in the main checkout (output/ is gitignored and
# backed up). What a FIRST run missed was kept nowhere: the records saved for landing are
# written after the tests were repaired. Nothing reads a row to decide whether a run may start (swarm 122726 S10).
RESULT_ROWS = Path("output") / "analysis" / "mutation-runs" / "results.jsonl"
RESULT_ROWS_ENV = "MUTATION_RESULT_ROWS"        # tests/conftest.py: a throwaway file
# The branch a run measures, from a starter whose copy of the tree is detached: run_in_worktree,
# and the driver that tests this file. main() takes it out of the environment, so the tests
# never inherit it.
RESULT_BRANCH_ENV = "MUTATION_RESULT_BRANCH"


def add_result_row(result: dict, branch: str | None) -> None:
    """Append `result`'s counts as one JSON line, or nothing when the run tried no break: a
    reader takes a file's first row as its first run. A row that cannot be written is said on
    stderr and changes neither the result nor the exit code."""
    missed, allowed, timed_out = result["survived"], result["allowlisted"], result["timed_out"]
    tried = result["killed"] + missed + allowed + timed_out
    if not tried:
        return
    row = {"started_at": result["started_at"],
           "ended_at": datetime.now().astimezone().isoformat(timespec="seconds"),
           "branch": branch, "commit": result["run_commit"], "target": result["target"],
           "scope": result["scope"]["mode"], "status": result["status"],
           "tried": tried, "missed": missed,
           "missed_list": [{"key": e["key"], "line": e["line"]} for e in result["survivors"]],
           "allowlisted": allowed, "timed_out": timed_out, "unfinished": result["unfinished"]}
    path = Path(os.environ.get(RESULT_ROWS_ENV)
                or Path(vault_paths.main_checkout(REPO_ROOT)) / RESULT_ROWS)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # One unbuffered write in append mode, so two runs ending together keep both rows.
        with path.open("ab", buffering=0) as f:
            f.write((json.dumps(row) + "\n").encode("utf-8"))
    except OSError as e:
        print(f"mutation_check: no result row written to {path}: {e}", file=sys.stderr,
              flush=True)


def _env_without_git() -> dict[str, str]:
    """The environment minus GIT_*. An inherited GIT_DIR (a hook, a caller's override)
    would make `git worktree add HEAD` read another checkout's HEAD (Grok 214344b883 F2)."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def run_inputs(args, skip_outside: bool = False) -> set[str]:
    """The files a run reads, as repo-relative paths: the target, its mapped tests and any
    --tests paths. Read from argparse's own result, so option order cannot hide the
    target (review 747.F1 / 749.F1). A --tests path outside the repo raises ValueError, or
    is left out with skip_outside: this repo's git cannot say whether it changed, and it
    must not hide the paths git can answer for (Grok round 3 F1 on mutation-order-1222)."""
    def rel(a: str) -> str:
        return _in_repo(a if Path(a).is_absolute() else str(REPO_ROOT / a))

    inputs = {rel(args.target)}
    for t in args.tests or []:
        try:
            inputs.add(rel(t))
        except ValueError:
            if not skip_outside:
                raise
    target = REPO_ROOT / rel(args.target)
    if not args.tests and target.exists():   # explicit --tests replace the mapping
        inputs |= {rel(str(x)) for x in map_tests(target, REPO_ROOT)}
    return inputs


def uncommitted_inputs(root: Path, only: set[str] | None = None) -> list[str]:
    """Changed or untracked paths under tools/ and tests/, limited to `only` when given. A
    worktree is made from HEAD, so any of these would be missing from it and the run would
    test the wrong code. Scoped to the run's own inputs, because another session's
    uncommitted work elsewhere in tools/ is not this run's business (2026-10-27)."""
    # Scoped runs check their own inputs wherever they live (review 747.F2).
    spec = ["--", "tools", "tests"] if only is None else []
    proc = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"] + spec,
                          capture_output=True, text=True, cwd=str(root),
                          env=_env_without_git())
    paths = [line[3:].split(" -> ")[-1] for line in proc.stdout.splitlines() if line.strip()]
    return [q for q in paths if only is None or q in only]


_FORWARDED_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def _run_forwarding_signals(cmd: list[str], cwd: str, env: dict) -> int:
    """Run the --in-worktree child, passing SIGTERM, SIGINT and SIGHUP on to it.

    S5, 2026-11-25: with subprocess.run a SIGTERM ended only this parent. The child kept
    mutating in the temp worktree, and the cleanup in run_in_worktree's finally (worktree
    remove + prune) never ran, so the worktree was removed by hand. Now the signal reaches
    the child (which restores its target on all three), this parent waits for it to exit,
    and then returns normally so the finally runs. The previous handlers are put back.

    Own session: a terminal Ctrl-C signals the whole foreground process group, so a child
    in this parent's group would get SIGINT twice (once direct, once forwarded), and the
    second could interrupt its own restore. Only the forwarded copy reaches it now."""
    # Handlers BEFORE the child starts (Codex 11-25 s5c F2): a signal that lands while Popen
    # is still starting it is queued and forwarded the moment the child exists, instead of
    # killing this parent with no forwarding and no cleanup.
    proc = None
    pending: list[int] = []

    def forward(signum, _frame):
        if proc is None:
            pending.append(signum)
            return
        try:
            proc.send_signal(signum)
        except ProcessLookupError:
            pass

    previous = {s: signal.signal(s, forward) for s in _FORWARDED_SIGNALS}
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, start_new_session=True)
        for signum in pending:
            try:
                proc.send_signal(signum)
            except ProcessLookupError:
                pass
        return proc.wait()
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def run_in_worktree(argv: list[str], args, branch: str | None = None) -> int:
    """Run this tool in a throwaway linked worktree from HEAD, then remove it (2026-10-27:
    the refusal used to print these steps for the caller to do by hand)."""
    try:
        child_argv, inputs = worktree_argv(argv), run_inputs(args)
    except ValueError as e:
        print(json.dumps({"status": "error", "code": "path_outside_repo", "message": str(e)}))
        return 1
    dirty = uncommitted_inputs(REPO_ROOT, only=inputs)
    if dirty:
        print(json.dumps({"status": "error", "code": "uncommitted_inputs",
                          "message": "commit first: a worktree is made from HEAD, so these "
                                     "changes would be missing from it",
                          "paths": dirty}))
        return 1
    scratch = Path(tempfile.mkdtemp(prefix="mutation-wt-"))
    wt = scratch / "wt"
    git_env = _env_without_git()
    add = subprocess.run(["git", "worktree", "add", "--detach", str(wt), "HEAD"],
                         capture_output=True, text=True, cwd=str(REPO_ROOT), env=git_env)
    if add.returncode != 0:
        print(json.dumps({"status": "error", "code": "worktree_add_failed",
                          "message": add.stderr.strip()}))
        return 1
    try:
        # MUTATION_REPO_ROOT is pinned to the new worktree: inherited, it would point the
        # child back at the caller's tree and mutate it in place after all.
        env = {**git_env, "MUTATION_REPO_ROOT": str(wt), IN_WORKTREE_CHILD_ENV: str(wt),
               RESULT_BRANCH_ENV: branch or ""}
        # The --cache store stays in the CALLER'S tree (S5, 2026-11-25): in the temp
        # worktree it was deleted at exit, so a second run of the same HEAD replayed
        # nothing (hits 0 on every --in-worktree record that day). cache_dir() returns
        # a caller's own MUTATION_CACHE_DIR when one is set, so that one is kept.
        # ONLY with the cache on (Grok 11-25 s5b F1, org ruling): off, the variable does
        # nothing for the child and leaks into every nested test run, where a test that
        # expects the default then fails (a false baseline_red).
        if args.cache and not args.no_cache:
            env[CACHE_DIR_ENV] = str(cache_dir())
        else:   # a caller-set one too: git_env copied os.environ (Codex 11-25 d220eeef F1)
            env.pop(CACHE_DIR_ENV, None)
        return _run_forwarding_signals(
            [sys.executable, str(wt / "tools" / "mutation_check.py")] + child_argv,
            cwd=str(wt), env=env)
    finally:
        rm = subprocess.run(["git", "worktree", "remove", "--force", str(wt)],
                            capture_output=True, text=True, cwd=str(REPO_ROOT), env=git_env)
        shutil.rmtree(scratch, ignore_errors=True)
        # If remove failed, the directory is gone now; prune drops git's record of it
        # (review 744.F4), and a failure of either is reported, not swallowed (747.F4).
        pr = subprocess.run(["git", "worktree", "prune"], capture_output=True, text=True,
                            cwd=str(REPO_ROOT), env=git_env)
        for step, res in (("worktree remove", rm), ("worktree prune", pr)):
            if res.returncode != 0:
                print(f"mutation_check: {step} failed for {wt}: {res.stderr.strip()}",
                      file=sys.stderr)


def live_wired_refusal(target: Path, args) -> dict | None:
    """Refuse to rewrite a live guard while a Claude Code session is issuing tool calls.

    This tool mutates its target IN PLACE, so a wired hook (or a module wired hooks import)
    judges the session's own Bash/Write/Edit calls with whatever mutant is on disk. Fired
    3x through this tool directly (2026-09-07, 10-01, 10-22); mutation_sweep's own
    CLAUDECODE skip never saw those runs. CLAUDECODE is set in every Claude Code tool call
    and absent under launchd, so unattended runs are untouched. --list rewrites nothing.
    """
    if args.list or not os.environ.get("CLAUDECODE"):
        return None
    if target.name == "hook_runtime.py" and not args.tests:
        return {"code": "tests_required",
                "message": "pass --tests for hook_runtime.py: every test file maps to it, "
                           "and an unscoped run cost 16 min per mutant on 2026-10-22."}
    if args.allow_live_wired or _is_linked_worktree(REPO_ROOT):
        return None
    import mutation_sweep  # lazy: mutation_sweep imports this module at its top
    try:
        wired = mutation_sweep.currently_wired(REPO_ROOT)
    except Exception:
        wired = {target.name}   # an unreadable registry is not an empty one
    if target.name not in wired | LIVE_HOOK_IMPORTS:
        return None
    return {"code": "live_wired_target_refused",
            "message": LIVE_WIRED_MESSAGE.format(name=target.name)}


# The pace check: after this many mutants, a run with --max-hours is stopped when its own pace
# projects past PACE_MARGIN times the limit. Set on 705 saved runs whose end is known
# (2026-12-23): stopping at 25 mutants with this margin stops 12 of the 17 that ran past
# 2 h and 1 that did not; a margin of 1 stops 14 and 8. Earlier than 25 is not measured,
# because runs print their time only every 25 mutants.
PACE_AFTER = 25
PACE_MARGIN = 1.25


def estimate_run(baseline_seconds: float, mutants: int, line_map: bool) -> float:
    """Estimated seconds of a run after its baseline: one full pass of the test files per
    mutant, one for files_that_run and one for the line map when it is built. An ESTIMATE,
    not a bound: most mutants fail early under -x and cost less, while a survivor of the
    first tier costs up to two passes."""
    return baseline_seconds * (mutants + 1 + int(line_map)) if mutants else 0.0


def estimate_refusal(args, baseline_seconds: float, mutants: int, line_map: bool,
                     test_files: list) -> dict | None:
    """Refuse a run estimated past --max-hours, before its first mutant. A run stopped by the
    limit is never a record: 181 minutes of such runs in one night (2026-12-22)."""
    seconds = estimate_run(baseline_seconds, mutants, line_map)
    if args.max_hours is None or args.accept_estimate or seconds <= args.max_hours * 3600:
        return None
    return {"code": "run_projected_past_max_hours",
            "message": f"estimated {seconds / 3600:.1f} h for {mutants} mutants at a "
                       f"{baseline_seconds} s baseline, over --max-hours {args.max_hours:g}. No "
                       "mutant was run. Name fewer or faster files with --tests, or narrow the "
                       "scope. The estimate is often high, because most mutants fail early: "
                       "--accept-estimate starts the run anyway, and the pace check after "
                       f"{PACE_AFTER} mutants still stops one that is too slow.",
            "estimate_seconds": round(seconds, 1), "baseline_seconds": baseline_seconds,
            "mutants": mutants, "max_hours": args.max_hours,
            "tests": [str(t) for t in test_files]}


def pace_stop(done: int, total: int, setup_seconds: float, loop_seconds: float,
              max_hours: float | None) -> dict | None:
    """The projection that stops a run at PACE_AFTER mutants, or None to go on."""
    if max_hours is None or done != PACE_AFTER:
        return None
    projected = setup_seconds + loop_seconds / done * total
    if projected <= PACE_MARGIN * max_hours * 3600:
        return None
    return {"after_mutants": done, "projected_seconds": round(projected, 1),
            "note": f"a projection from the first {done} of {total} mutants, not a "
                    "measurement: they may be slower or faster than the rest"}


def output_dir_refusal(target: Path) -> dict | None:
    """Refuse a target under output/ of a main checkout, also inside a clone kept there.
    While such a run is in flight tests/conftest.py refuses every test run of that checkout,
    landings included (2026-12-22: S8's run in output/ refused S3's landing check twice)."""
    for d in target.resolve().parents:
        if d.name == "output" and (d.parent / ".git").is_dir():
            return {"code": "target_under_output",
                    "message": f"{target} is under {d}. A run there makes every test run of "
                               f"{d.parent} refuse to start. Put the tree outside the "
                               "checkout, for example under "
                               f"{Path.home() / 'Library' / 'Caches' / 'claude-worktrees'}, "
                               "and run it there."}
    return None


def review_order_refusal(args, root: Path) -> dict | None:
    """Refuse a full run on a tree whose review round is not complete (RULING Q364 b,
    2026-12-21: review first, then one mutation run on the stable tip).

    Complete: HEAD's tree is one of review_rounds' reviewed trees for this work, and its
    verified rows come from the model families the push gate requires for the changed paths.
    A run rewrites its target in place, so one started while the second model still reads
    could show that model a mutant. The target and its tests must match HEAD, or the run
    would measure code nobody reviewed.

    Not refused: --list and --isolation-only (no mutant), --changed-lines-only (the scope for
    a check during a build), the overnight sweep, the child of an --in-worktree run (its
    parent was asked), work already on main, and a checkout with no review ledger or no
    review gate (a public clone, a copied tool). Fails closed when git cannot say what is on main."""
    if args.list or args.isolation_only or args.changed_lines_only \
            or os.environ.get(SWEEP_ENV) or _is_worktree_child():
        return None
    # Imported here for the same reason as swarm_events in main().
    try:
        import cross_model_gate as gate
        import review_rounds
    except ModuleNotFoundError as e:
        if e.name not in ("cross_model_gate", "review_rounds"):
            raise
        return None         # a copy of this tool in a checkout without the review gate
    try:
        main_root = gate.main_checkout_of(root)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        main_root = None
    ledgers = [gate.ledger_path(r) for r in (root, main_root) if r is not None]
    if not any(p.is_file() for p in ledgers):
        return None

    def ask(*cmd: str) -> str | None:
        r = _git(list(cmd), root)
        return r.stdout.strip() if r is not None and r.returncode == 0 else None

    def refuse(why: str) -> dict:
        return {"code": "review_round_required",
                "message": f"{why}. RULING Q364 b: review the committed tip first, then run "
                           "mutation once on it. To check your own lines during a build, "
                           "pass --changed-lines-only."}

    main_refs = [r for r in ("origin/main", "main")
                 if ask("rev-parse", "--verify", "--quiet", r)]
    if not main_refs:
        return refuse("neither origin/main nor main resolves, so unreviewed work cannot be "
                      "told from landed work")
    # Either ref: origin/main is stale until the next fetch or push, and a landing moves
    # local main first (Codex round 3 F1 on mutation-order-1222).
    if any(ask("rev-list", "--count", f"{r}..HEAD") == "0" for r in main_refs):
        return None
    main_ref = main_refs[0]
    head, tree = ask("rev-parse", "HEAD"), ask("rev-parse", "HEAD^{tree}")
    branch = ask("symbolic-ref", "--quiet", "--short", "HEAD")
    if tree is None or tree not in review_rounds.review_rounds(ledgers, root, branch, head,
                                                               main_ref):
        return refuse(f"no review round covers the tree of HEAD ({(head or '?')[:8]})")
    numstat = ask("diff", "--numstat", "--no-renames", f"{main_ref}...HEAD") or ""
    changes = [(path, int(a) if a.isdigit() else 0, int(d) if d.isdigit() else 0)
               for a, d, path in (ln.split("\t", 2) for ln in numstat.splitlines())]
    need = max(1, gate.qualifies(changes).need_models)
    families = {gate.row_model(r) for r in gate.read_gate_ledger(root)[0]
                if r.get("tree") == tree and not r.get("waived") and gate.row_is_usable(r)}
    if not gate.families_cover(families, need, [], "", []):
        return refuse(f"the review round on HEAD ({head[:8]}) is not complete: verified "
                      f"reviews from {sorted(families) or 'no family'}, {need} needed")
    dirty = uncommitted_inputs(root, only=run_inputs(args, skip_outside=True))
    if dirty:
        return refuse("uncommitted changes that no review saw: " + ", ".join(dirty))
    return None


# A process that ends between ps and lsof, or a git call that times out under load, reads as
# unreadable once; a state that is still unreadable after this many reads refuses.
REVIEW_READS = 3
REVIEW_READ_PAUSE = 1.0


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:         # another user's process
        pass
    return True


def live_review_refusal(args, root: Path) -> dict | None:
    """Refuse beside a live review or sweep of this worktree (next item e5da65dd19f9).

    A run rewrites its target in place, so the reviewer reads mutants and its row covers no
    tree (2026-12-24: both reviews of a round were sent again). codex_verify refuses the
    other order, a review started during a run (refuse_under_active_mutation).
    --list writes no file and passes beside a review. Beside a sweep it is refused: it takes
    the tree lock, which the sweep's tests ask for (2026-12-24: 37 failures, one sweep lost).
    What cannot be read is not "no review"."""
    try:
        import check_review_in_progress as live
    except ModuleNotFoundError as e:
        if e.name != "check_review_in_progress":
            raise
        return None         # a copy of this tool in a checkout without that guard
    unknown = ""
    for read in range(REVIEW_READS):
        if read:
            time.sleep(REVIEW_READ_PAUSE)
        procs = live.review_processes()
        unknown = "the process table could not be read" if procs is None else ""
        for pid, argv in procs or []:
            sweep = "--sweep" in argv
            if args.list and not sweep:
                continue
            kind = "sweep" if sweep else "review"
            checkout = live.review_checkout(pid, argv)
            if checkout == root.resolve():
                return {"code": "review_in_progress",
                        "message": f"a {kind} (codex_verify.py, pid {pid}) is reading "
                                   f"{checkout}, and a mutation run there would change its "
                                   "files or hold the lock its tests need. Run this again "
                                   "when it has ended, or run it with --in-worktree."}
            if checkout is None and _pid_alive(pid):
                unknown = f"the checkout of a live {kind} (pid {pid}) could not be read"
        if not unknown:
            return None
    return {"code": "review_state_unknown",
            "message": f"{unknown}, so a review or sweep of {root} cannot be ruled out. "
                       "Run this again, or run it with --in-worktree."}


def _outside_repo(target: Path) -> bool:
    return not (target.is_relative_to(REPO_ROOT) and target.resolve().is_relative_to(REPO_ROOT))


def _is_self_target(target: Path, args) -> bool:
    return target.resolve() == SELF and not args.isolation_only


def never_mutated(args) -> bool:
    """main() refuses this target by its own code: missing, outside the repo, or this file."""
    target = _under_root(args.target)
    return not target.exists() or _outside_repo(target) or _is_self_target(target, args)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="python file to mutate (e.g. tools/foo.py)")
    ap.add_argument("--tests", nargs="*", default=None,
                    help="test files (default: auto-mapped by name + import reference)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--list", action="store_true", help="enumerate mutants, run nothing")
    ap.add_argument("--isolation", action="store_true",
                    help="also run each mapped test file ALONE (catches suites that only "
                         "pass because another file polluted sys.path during collection)")
    ap.add_argument("--isolation-only", action="store_true",
                    help="run the baseline and the isolation pass, and no mutant: status "
                         "isolation_only. For a hand-mutation record, whose mutants are its "
                         "own rows (design_checklist isolation_run, Q218 b). Implies "
                         "--isolation; allowed on mutation_check.py itself, since it writes "
                         "no mutant, and on a target Python cannot parse (a shell "
                         "script), since it parses none")
    ap.add_argument("--strict", action="store_true",
                    help="also FAIL on weak kills (mutants killed without any assertion "
                         "firing) and on assertion-free / tautological tests. Off by "
                         "default: some code legitimately signals by raising, and a noisy "
                         "gate gets disabled, which is worse than no gate.")
    ap.add_argument("--timeout", type=int, default=None,
                    help="seconds one pass of the test files may take, for the baseline and "
                         f"for each mutant (default: {DEFAULT_TIMEOUT}, or {TIMEOUT_PER_FILE} "
                         "per test file when that is more)")
    ap.add_argument("--max-hours", type=float, default=None,
                    help="stop starting new mutants after this many hours; the rest are "
                         "reported as unfinished (status 'incomplete'), never as killed. A "
                         "run estimated past the limit is refused before its first mutant, "
                         f"and one whose pace over the first {PACE_AFTER} mutants projects "
                         f"past {PACE_MARGIN:g} times the limit is stopped there")
    ap.add_argument("--accept-estimate", action="store_true",
                    help="start a run whose estimate is over --max-hours; the pace check and "
                         "the limit still apply")
    ap.add_argument("--wait", type=float, default=DEFAULT_RUN_LOCK_WAIT,
                    help="seconds to wait for the tree lock before giving up "
                         "(0 = fail immediately, the pre-2026-09-07 behaviour)")
    ap.add_argument("--allow-source-only", action="append", default=[], metavar="FILE",
                    help="a --tests file that never runs the target and kills mutants by "
                         "READING its source; exempt from the positive-control refusal and "
                         "recorded in source_only_tests. Must also be named in --tests.")
    ap.add_argument("--allow-live-wired", action="store_true",
                    help="mutate a wired hook in place even though CLAUDECODE is set. Only "
                         "when no session is issuing tool calls; prefer a linked worktree.")
    ap.add_argument("--in-worktree", action="store_true",
                    help="run in a throwaway linked worktree made from HEAD and removed "
                         "afterwards, also when this checkout is itself a linked worktree "
                         "(then from its HEAD); the way to test a wired hook during a live "
                         "session. "
                         "Refuses if the target or its mapped tests have uncommitted changes.")
    ap.add_argument("--whole-file", action="store_true",
                    help="measure every mutant in the file. The default measures only "
                         "mutants on lines changed against --base; the overnight sweep "
                         "(MUTATION_SWEEP_ACTIVE) defaults to the whole file.")
    ap.add_argument("--changed-lines-only", action="store_true",
                    help="measure ONLY the mutants on the target's changed lines against "
                         "--base, never widening to the whole file when a mapped test, an "
                         "imported sibling or fixture data changed. What the default would "
                         "have widened for is recorded in scope.widen_skipped. As rule 10 "
                         "mutation evidence (org ruling, 2026-11-25): the record counts on "
                         "its own when widen_skipped is empty; when it is not, it counts "
                         "only if the READY evidence gives a one-line reason per skipped "
                         "item why that change cannot alter a changed-line verdict. Not "
                         "with --whole-file; refused under the overnight sweep without "
                         "--base.")
    ap.add_argument("--base", default=None,
                    help="git ref to diff against (default: merge-base of HEAD and "
                         "origin/main). Implies diff scope, even under the sweep.")
    ap.add_argument("--line-map", action="store_true",
                    help="OPT-IN per-line test selection: each mutant first runs the tests "
                         "that execute its line (with every test before them). Off by default "
                         "since 2026-11-05: on pipe_write it measured slower than the file tier "
                         "once subsets became true prefixes of the run (see the PR).")
    ap.add_argument("--no-line-map", action="store_true",
                    help="build no line map at all, not even for changed-test scoping (a "
                         "changed mapped test then measures the whole file)")
    ap.add_argument("--cache", action="store_true",
                    help="OPT-IN verdict cache (.mutation-cache/): replay a verdict whose "
                         "inputs are unchanged and store new ones. Off by default since "
                         "2026-11-05: its key does not yet cover gitignored test inputs, "
                         "--timeout or volatile environment, and a stale KILLED is a false "
                         "kill. Make the key safe before defaulting it on.")
    ap.add_argument("--no-cache", action="store_true",
                    help="neither read nor write the verdict cache; wins over --cache")
    args = ap.parse_args()
    if args.changed_lines_only and args.whole_file:
        ap.error("--changed-lines-only and --whole-file are opposite scopes; pass one")
    if args.isolation_only:
        for flag, given in (("--list", args.list), ("--strict", args.strict)):
            if given:
                ap.error(f"--isolation-only runs no mutant, so {flag} says nothing in it")
        args.isolation = True
    # After the swarm's window end no new mutation run starts (brief 122026 S2). Read before
    # the worktree dispatch, so neither the parent nor a child starts.
    # Imported here, not at the top: design_checklist imports this module as a library, and
    # a fake main checkout in test_land_branch carries only the files that import needs.
    import swarm_events
    here = swarm_events.branch_of(REPO_ROOT)
    branch = os.environ.pop(RESULT_BRANCH_ENV, None) or here      # for the result row
    ended = swarm_events.end_refusal(REPO_ROOT, here, "mutation_check")
    if ended:
        print(json.dumps({"status": "error", "code": "swarm_ended", "message": ended}))
        return 1
    if args.changed_lines_only and not args.base and os.environ.get(SWEEP_ENV):
        print(json.dumps({"status": "error", "code": "changed_lines_only_under_sweep",
                          "message": "the overnight sweep measures the corpus; "
                                     "--changed-lines-only needs an explicit --base there"}))
        return 1
    # Honored from anywhere, a linked worktree included (FT:26, 2026-11-16). It used to be
    # skipped there, so the run mutated the caller's worktree in place and froze it (one
    # froze ~8 h). The child never sees the flag (worktree_argv drops it in any
    # abbreviation), and the child env marker stops a second dispatch regardless.
    # A target this tool never mutates is not dispatched: the checks below refuse it by its
    # own code, whatever the branch's review state (3388.F2, 3389.F1).
    if args.in_worktree and not _is_worktree_child() and not never_mutated(args):
        refusal = review_order_refusal(args, REPO_ROOT)
        if refusal:
            print(json.dumps({"status": "error", **refusal}))
            return 1
        return run_in_worktree(sys.argv[1:], args, branch)

    target = _under_root(args.target)
    if not target.exists():
        print(json.dumps({"status": "error", "message": f"no such file: {target}"}))
        return 1
    # A target outside this checkout has no repo-relative name, no mapped tests and no git
    # history here; relative_to(REPO_ROOT) below raised a bare ValueError on it (friction
    # row 2026-08-31..2026-10-23, 5 fires on a skill script under the home directory).
    # Resolved too (Codex 2336.F2): an in-checkout symlink to an outside file passed the
    # lexical check, and the backup and mutant writes follow the link.
    if _outside_repo(target):
        print(json.dumps({"status": "error", "code": "target_outside_repo",
                          "message": f"{target} is not under {REPO_ROOT}. mutation_check "
                                     f"mutates files of the checkout it runs from: run the "
                                     f"copy of mutation_check in the target's own repo."}))
        return 1

    if _is_self_target(target, args):
        print(json.dumps({"status": "error", "code": "self_mutation_refused",
                          "message": "refusing to mutate mutation_check.py itself. A "
                                     "mutant that breaks the restore logic corrupts "
                                     "whatever its own test suite touches -- this "
                                     "happened on 2026-08-19 and corrupted two "
                                     "unrelated files. Test this tool with "
                                     "tests/scripts/test_mutation_check.py instead."}))
        return 1

    refusal = (None if args.list else output_dir_refusal(target)) \
        or live_wired_refusal(target, args) or review_order_refusal(args, REPO_ROOT) \
        or live_review_refusal(args, REPO_ROOT)
    if refusal:
        print(json.dumps({"status": "error", **refusal}))
        return 1

    # Refuse to start while another run owns the tree. Before prune_orphans and
    # recover_if_stranded deliberately: both TOUCH the shared backup store, and doing that
    # under a live run from another process is how a file ends up holding another mutant's
    # source. The lock lives in the backup dir, which is outside the repo, so it can never
    # be committed and never appears in `git status` as mystery noise.
    acquired, holder = acquire_run_lock(wait=args.wait)
    if not acquired:
        print(json.dumps({
            "status": "error", "code": "run_in_flight",
            "message": f"another mutation run owns the tree ({holder}); gave up after "
                       f"{args.wait:.0f}s. "
                       f"Two runs rewrite the same tools/*.py and restore from each other's "
                       f"backups. To wait for it, rerun with `--wait <seconds>`, which blocks on "
                       f"the tree lock itself rather than on a process-name grep."}))
        return 1

    # Asked again: a review may have started while this run waited for the lock.
    refusal = live_review_refusal(args, REPO_ROOT)
    if refusal:
        print(json.dumps({"status": "error", **refusal}))
        return 1

    # --list READS THE TREE. It holds the lock above, because the target is unstable while
    # another run rewrites it, and then changes neither the target nor any backup: no
    # pruning, no stranded-file recovery, no backup, no atexit restore. Taking the lock
    # does create the store directory and this tree's lock file, so it is not write-free. It used to fall through all four before listing, so
    # listing a tool "recovered" it -- a backup that differed from the target was written
    # over the target and deleted, which under a live run is the run's mutant replaced
    # behind its back and its only on-disk original thrown away (2026-10-05/06).
    recovered = None
    if not args.list:
        # Unrestorable leftovers from trees that no longer exist. The store is shared and
        # outside every tree it serves, so nothing else would ever clear them.
        prune_orphans()
        prune_stale_locks()
        recovered = recover_if_stranded(target)

    original = target.read_text(encoding="utf-8")
    head_matched = None
    if not args.list:
        # Asked BEFORE the backup exists, so the git call adds no time during which a
        # kill would leave a backup behind.
        head_matched = matches_head(target, original)
        backup_dir().mkdir(parents=True, exist_ok=True)
        backup_path(target).write_text(original, encoding="utf-8")
        arm_restore(target, original, head_matched)
        if head_matched is False:
            print(f"mutation_check: note: {target} differs from git HEAD before this run "
                  f"(uncommitted edits, or a mutant an earlier run left behind). This run "
                  f"restores the content it started from, not HEAD.",
                  file=sys.stderr, flush=True)
    src_lines = original.splitlines()
    if args.isolation_only:
        # Builds no mutant, so the target is never parsed: an empty module yields no
        # mutation point, and any file type works (org-4 ruling 2026-12-21 08:44: a hand
        # record of tools/backup-data.sh needs its isolation pass too).
        tree = ast.Module(body=[], type_ignores=[])
    else:
        try:
            tree = ast.parse(original)
        except SyntaxError as e:
            print(json.dumps({"status": "error", "message": f"unparseable: {e}"}))
            return 1

    rel = str(target.relative_to(REPO_ROOT))
    test_files = ([_under_root(t) for t in args.tests] if args.tests else map_tests(target))
    if not test_files:
        print(json.dumps({"status": "error", "code": "no_tests",
                          "message": f"no test files map to {rel}; a file with no tests "
                                     "cannot be mutation-checked -- write one first"}))
        return 1
    # --allow-source-only (org 2f ruling (b), 2026-11-27): an explicit claim, so a name that
    # is not among the test files is a usage error, never an exemption of nothing.
    # Auto-mapped runs count the exempted file in "every mapped file is inert", so the flag
    # would disable that refusal (Fable S1 source-only r1 F1): it needs explicit --tests.
    if args.allow_source_only and not args.tests:
        print(json.dumps({"status": "error", "code": "source_only_needs_tests",
                          "message": "--allow-source-only needs explicit --tests; in an "
                                     "auto-mapped run it would disable the inert refusal"}))
        return 1
    source_only = list(dict.fromkeys(str(_under_root(f)) for f in args.allow_source_only))
    stray = [f for f in source_only if f not in {str(x) for x in test_files}]
    if stray:
        print(json.dumps({"status": "error", "code": "source_only_not_in_tests",
                          "message": "--allow-source-only names files that are not in --tests: "
                                     + ", ".join(stray), "files": stray}))
        return 1

    if args.timeout is None:
        args.timeout = default_timeout(len(test_files))

    points = enumerate_mutants(tree)
    allow = load_allowlist()

    catalog = []
    keys = unique_keys(rel, tree, src_lines, points)
    for lineno, col, op in points:
        line = src_lines[lineno - 1] if 0 < lineno <= len(src_lines) else ""
        func = enclosing_function(tree, lineno)
        key = keys[(lineno, col, op)]
        occ = key.rsplit("::", 1)[1].partition(".")[2]
        catalog.append({"line": lineno, "col": col, "op": op, "func": func,
                        "key": key, "key_occurrence": int(occ) if occ else 1,
                        "source": line.strip()[:100]})

    # Scope: the whole file, or the mutants on lines the diff touched (resolve_scope).
    spans = mutant_spans(tree)
    scope = resolve_scope(args, target, REPO_ROOT, test_files)
    mutants_in_file = len(catalog)
    if scope.get("pending_tests") and (args.list or args.no_line_map):
        # The changed tests' lines come from the line map, and neither path builds one.
        why = "--list runs no tests" if args.list else "--no-line-map"
        scope = {"mode": "whole_file", "base": scope["base"],
                 "changed": scope["changed"], "deleted_at": scope["deleted_at"],
                 "tests_changed": scope["tests_changed"],
                 "reason": f"mapped tests changed and their lines need the line map "
                           f"({why}); measuring the whole file"}
    pending_tests = scope.get("pending_tests")
    full_catalog = catalog
    if scope["mode"] in ("diff", "changed_lines_only") and not pending_tests:
        functions = _function_spans(tree)
        catalog = [e for e in catalog
                   if in_scope(spans.get((e["line"], e["col"], e["op"]),
                                         (e["line"], e["line"]), ),
                               scope, functions)]
    scope_out = {"mode": scope["mode"], "base": scope["base"], "reason": scope["reason"],
                 "mutants_in_file": mutants_in_file, "mutants_in_scope": len(catalog)}
    if args.isolation_only:
        scope_out["isolation_only"] = True
    changed_ids: set[int] = set()   # mutants on changed lines (changed_first)
    if scope.get("tests_changed"):
        scope_out["tests_changed"] = scope["tests_changed"]
    if scope["mode"] in ("diff", "changed_lines_only"):
        scope_out["changed_lines"] = sorted(scope["changed"])
        scope_out["deleted_after_lines"] = sorted(scope["deleted_at"])
    if scope.get("helpers_text_only"):
        scope_out["helpers_text_only"] = scope["helpers_text_only"]
    if scope["mode"] == "changed_lines_only":
        scope_out["widen_skipped"] = scope["widen_skipped"]
    if scope["mode"] == "whole_file" and scope["reason"] != "--whole-file" \
            and not os.environ.get(SWEEP_ENV):
        print(f"mutation_check: scope: whole file ({scope['reason']})",
              file=sys.stderr, flush=True)

    if args.list:
        print(json.dumps({"status": "ok", "target": rel, "mutants": len(catalog),
                          "scope": scope_out,
                          "tests": [str(t) for t in test_files], "catalog": catalog},
                         indent=2))
        return 0

    # Taken before the baseline: what the run measured, not what the tree holds after it.
    run_commit, blobs = run_identity(target, original, test_files)
    started_at = datetime.now().astimezone().isoformat(timespec="seconds")

    # Baseline: the suite must be green BEFORE mutating, or every result is meaningless.
    baseline_details: dict = {}
    baseline_started = time.monotonic()
    baseline_pass, _ = run_tests(test_files, args.timeout, details=baseline_details)
    baseline_seconds = round(time.monotonic() - baseline_started, 1)
    if not baseline_pass:
        ended = baseline_details.get("ended") or {}
        code, message = {
            "time": ("baseline_timeout",
                     f"mapped tests exceeded the {args.timeout}s timeout on "
                     f"unmutated source; this is NOT a failing suite"),
            "memory": ("baseline_memory",
                       f"mapped tests held {ended.get('memory_mb')} MB on unmutated source, "
                       f"over the limit of {MEMORY_LIMIT_MB} MB; this is NOT a failing suite"),
            "signal": ("baseline_signal",
                       f"signal {ended.get('signal')} ended the mapped tests on unmutated "
                       f"source; this is NOT a failing suite"),
        }.get(ended.get("ended_by"),
              ("baseline_red", "mapped tests fail on unmutated source; fix that first"))
        dropped = dropped_env_names(root=REPO_ROOT)
        if dropped:
            print("mutation_check: baseline red in a linked worktree; these variables "
                  "pointed into the main checkout and were not passed to the tests: "
                  + ", ".join(dropped), file=sys.stderr, flush=True)
        print(json.dumps({"status": "error",
                          "dropped_env": dropped,
                          "code": code, "message": message,
                          "failed_tests": baseline_details.get("failed", []),
                          "output_tail": baseline_details.get("output", ""),
                          "tests": [str(t) for t in test_files]}))
        return 1

    # With changed tests the scope is not final until the line map: the mutants on changed
    # lines are in it whatever the map says, so they are checked now and the rest after it.
    builds_map = not args.no_line_map and bool(args.line_map or pending_tests)
    known = changed_first(catalog, spans, scope, _function_spans(tree))[1] \
        if pending_tests else len(catalog)
    refusal = estimate_refusal(args, baseline_seconds, known, builds_map, test_files)
    if refusal:
        print(json.dumps({"status": "error", "target": rel, **refusal}))
        return 1

    pace = None
    survived, killed, allowed, weak = [], 0, [], []
    unclassified, timed_out = [], []
    ignored_timeouts: list = []     # allowlist entries matching a timed-out mutant
    diverged = False
    control_per_file: dict[str, int] = {}
    control_refusal: list[str] | None = None
    control_unkilled: list[str] = []
    fast, probe_seconds, full_reruns = None, 0.0, 0
    # Per-line selection and cache bookkeeping (see the Speed section).
    line_map, map_info = None, {"status": "skipped"}
    line_order: list[str] = []
    sel = {"subset_runs": 0, "subset_kills": 0, "subset_invalid": 0, "subsets_validated": 0,
           "subset_weak_rechecked": 0, "subset_kind_from_full_subset": 0,
           "no_covering_test": 0}
    subset_ok: dict[tuple, bool] = {}
    use_cache = args.cache and not args.no_cache
    cache_ctx = cache_context(target, original, test_files, REPO_ROOT) if use_cache else None
    cache_stats = {"enabled": use_cache, "hits": 0, "writes": 0,
                   "dir": str(cache_dir()) if use_cache else None}
    # A5 (plan, output/mutation-parallel-102826/plan.md): two runs went 8+ hours with no
    # output (2026-10-25, 2026-10-27). A progress line every PROGRESS_EVERY mutants, a
    # --max-hours stop, and the total wall time in the result.
    run_started, done, unfinished = time.monotonic(), 0, []
    try:
        # Two tiers. Each mutant runs first against the files that execute the target;
        # only a mutant that survives them is run against every mapped file. A kill in
        # the first tier is a kill in the full set, and a survivor is only reported after
        # the full set has had its chance, so the verdicts match a full run.
        # No mutants in scope: nothing to probe or map. The baseline above still ran, so a
        # red suite is still reported, and --isolation below still runs.
        probe_started = time.monotonic()
        if catalog:
            try:
                fast = files_that_run(target, original, test_files, args.timeout,
                                      kills=control_per_file)
            except TargetDiverged:
                diverged = True
        probe_seconds = round(time.monotonic() - probe_started, 1)
        # The positive control (files_that_run). An explicit --tests file is a claim that
        # it tests the target, so 0 control kills refuses the run. Auto-mapping is broad
        # (a file that only mentions the path is selected), so there the run refuses only
        # when no mapped file can see the target. Nothing has been mutated yet.
        if catalog and not diverged and fast is not None:
            ran = {str(t) for t in fast}
            inert = [str(t) for t in test_files
                     if str(t) not in ran and str(t) not in source_only]
            control_unkilled = [str(t) for t in test_files
                                if str(t) in ran and control_per_file.get(str(t), 0) < 1]
            if control_unkilled:
                print("mutation_check: positive control: these files run the target but no "
                      "test failed when it raised on import; they cannot detect a crash of "
                      "it: " + ", ".join(control_unkilled), file=sys.stderr, flush=True)
            if inert and (args.tests or len(inert) == len(test_files)):
                control_refusal = inert
                raise _ControlInert()
        tiered = bool(fast) and len(fast) < len(test_files)
        # The per-line map is built on the unmutated source, after the probe has put it
        # back (files_that_run writes an instrumented copy through write_mutant).
            # The map is built for SELECTION (--line-map) or for changed-test SCOPING
        # (pending_tests); --line-map only decides whether subsets are used.
        use_selection = args.line_map and not args.no_line_map
        sel["enabled"] = use_selection
        if catalog and not diverged and not args.no_line_map and (use_selection or pending_tests):
            try:
                write_mutant(target, original, original)
                line_map, map_info = build_line_map(target, test_files, args.timeout)
                line_order = map_info.pop("order", []) or []
            except TargetDiverged:
                diverged = True
            if line_map is None and not diverged:
                print(f"mutation_check: per-line selection off ({map_info['status']}); "
                      f"every mutant runs the file tier, then the full mapped set",
                      file=sys.stderr, flush=True)
        if pending_tests and not diverged:
            # Changed tests: scope = changed code lines + target lines those tests execute.
            # No map means no bound on what they reach: the whole file, and it is said.
            if line_map is None:
                scope_out.update(mode="whole_file", reason=(
                    f"mapped tests changed and the line map could not be built "
                    f"({map_info['status']}); measuring the whole file"))
                scope_out.pop("changed_lines", None)
                scope_out.pop("deleted_after_lines", None)
                print(f"mutation_check: scope: whole file ({scope_out['reason']})",
                      file=sys.stderr, flush=True)
            else:
                test_lines = resolve_test_lines(line_map, pending_tests, REPO_ROOT,
                                                scope.get("pending_test_names"))
                widened = {**scope, "changed": set(scope["changed"]) | test_lines}
                functions = _function_spans(tree)
                catalog = [e for e in full_catalog
                           if in_scope(spans.get((e["line"], e["col"], e["op"]),
                                                 (e["line"], e["line"])), widened, functions)]
                scope_out["test_lines"] = sorted(test_lines)
            scope_out["mutants_in_scope"] = len(catalog)

        # On every run that measures mutants (--list returns earlier and measures none):
        # without a diff the order is kept and the count is 0. With one, mutants on changed
        # code lines go first, also in diff mode, where changed tests can widen the scope to
        # lines they execute; those widened mutants follow (Codex 5.F2 / Grok 6.F1).
        catalog, n_changed = changed_first(catalog, spans, scope, _function_spans(tree))
        changed_ids = {id(e) for e in catalog[:n_changed]}
        scope_out["changed_mutants"] = n_changed
        if pending_tests and not diverged:
            refusal = estimate_refusal(args, baseline_seconds, len(catalog), builds_map,
                                       test_files)
            if refusal:
                raise _EstimateRefused()

        def subset_is_valid(argv: tuple) -> bool:
            """Does this subset pass on the UNMUTATED source? Asked once per subset. A
            subset that fails without any mutation (an order-dependent test, an id pytest
            cannot select) proves nothing about a mutant, so its kills are not trusted."""
            if argv not in subset_ok:
                write_mutant(target, original, original)
                ok, _ = run_tests(list(argv), args.timeout)
                subset_ok[argv] = ok
                sel["subsets_validated"] += 1
            return subset_ok[argv]

        loop_started = time.monotonic()
        for n, entry in enumerate([] if diverged else catalog):
            if args.max_hours is not None and \
                    time.monotonic() - run_started > args.max_hours * 3600:
                unfinished = catalog[n:]
                break
            pace = pace_stop(n, len(catalog), loop_started - run_started,
                             time.monotonic() - loop_started, args.max_hours)
            if pace:
                print(f"mutation_check: stopped after {n}/{len(catalog)} mutants: projected "
                      f"{pace['projected_seconds'] / 3600:.1f} h, over --max-hours "
                      f"{args.max_hours:g} ({pace['note']})", file=sys.stderr, flush=True)
                unfinished = catalog[n:]
                break
            if done and done % PROGRESS_EVERY == 0:
                print(f"mutation_check: {done}/{len(catalog)} mutants run, {killed} killed, "
                      f"{len(survived)} survived, {len(timed_out)} not measured, "
                      f"{round(time.monotonic() - run_started)}s", file=sys.stderr, flush=True)
            done += 1
            key = entry["key"]
            ck = cache_key(cache_ctx, entry) if use_cache else None
            hit = cache_get(ck) if use_cache else None
            if hit is not None:
                # Identical inputs were measured before. Reported exactly like a fresh
                # verdict: a cached SURVIVED is a survivor (and fails the run), and the
                # allowlist is applied now, not when the verdict was stored.
                cache_stats["hits"] += 1
                if hit["verdict"] == "survived":
                    if key in allow and str(allow[key]).strip():
                        allowed.append({**entry, "reason": allow[key], "cached": True})
                    else:
                        survived.append({**entry, "cached": True})
                else:
                    killed += 1
                    if hit.get("kind") == "error":
                        weak.append({**entry, "killed_by": "error", "cached": True})
                    elif hit.get("kind") == "unknown":
                        unclassified.append({**entry, "killed_by": "unknown", "cached": True})
                continue
            mut = _Mutator((entry["line"], entry["col"], entry["op"]))
            new_tree = mut.visit(ast.parse(original))
            if not mut.applied:
                continue
            ast.fix_missing_locations(new_tree)
            try:
                mutated = ast.unparse(new_tree)
            except Exception:
                continue
            if mutated == original:
                continue
            try:
                write_mutant(target, original, mutated)
            except TargetDiverged:
                # Someone else's content is on disk. Stop: the mutants measured so far
                # ran against a file that was being edited, and the next write would
                # delete that edit. The restore below reports it and leaves it alone.
                diverged = True
                break
            # `target` is passed ONLY here, never on the baseline run above: at baseline
            # the file is unmutated, so a ratchet firing on it means real corruption and
            # must still turn the run baseline_red.
            decided = False
            if line_map is not None and use_selection:
                ids = covering_ids(spans.get((entry["line"], entry["col"], entry["op"]),
                                             (entry["line"], entry["line"])), line_map)
                if not ids:
                    # Nothing recorded for this line: not "no test reaches it", only "the
                    # recorder did not see one". The tiers below decide it.
                    sel["no_covering_test"] += 1
                else:
                    argv = tuple(subset_argv(ids, line_order))
                    sel["subset_runs"] += 1
                    passed, kind = run_tests(list(argv), args.timeout, target)
                    if not passed and kind not in UNMEASURED_KINDS:
                        try:
                            if subset_is_valid(argv) and kind == "assertion":
                                decided = True
                                sel["subset_kills"] += 1
                            elif subset_ok.get(argv):
                                # Killed, but the FIRST failure under -x was a crash, not an
                                # assertion. --strict fails on weak kills, so a subset must not
                                # call a kill weak that the old path would not (measured on
                                # pipe_write: taking the subset's first failure made 3 mutants
                                # newly weak). Step 1, cheap: the same subset WITHOUT -x; if
                                # any of its tests failed on an assertion, the kill is an
                                # assertion kill. Step 2, only when none did: the old tiers
                                # decide, exactly as before (re-running the tiers for every
                                # crash kill cost ~250s on pipe_write). Validation may have
                                # put the unmutated source back, so the mutant goes back first.
                                sel["subset_weak_rechecked"] += 1
                                write_mutant(target, original, mutated)
                                p2, k2 = run_tests(list(argv), args.timeout, target,
                                                   stop_first=False)
                                if not p2 and k2 == "assertion":
                                    decided, kind = True, "assertion"
                                    sel["subset_kills"] += 1
                                    sel["subset_kind_from_full_subset"] += 1
                            else:
                                sel["subset_invalid"] += 1
                                # The validation put the unmutated source back.
                                write_mutant(target, original, mutated)
                        except TargetDiverged:
                            diverged = True       # same handling as the write above
                            break
                    # A subset that PASSES, or was not measured, decides nothing: the tiers below
                    # run, and a survivor is only ever reported after the full mapped set.
            if not decided:
                details: dict = {}
                passed, kind = run_tests(fast if tiered else test_files, args.timeout,
                                         target, details=details)
                if passed and tiered:
                    full_reruns += 1
                    passed, kind = run_tests(test_files, args.timeout, target,
                                             details=details)
            if use_cache and kind not in UNMEASURED_KINDS:
                cache_put(ck, "survived" if passed else "killed", kind)
                cache_stats["writes"] += 1
            if passed:
                if key in allow and str(allow[key]).strip():
                    allowed.append({**entry, "reason": allow[key]})
                else:
                    survived.append(entry)
            elif kind in UNMEASURED_KINDS:
                # UNMEASURED, never killed (2026-10-06). The limit is one number shared by
                # the baseline and every mutant, and night runs measure about twice as slow
                # as day runs, so a mutant whose tests only ran long was being scored as a
                # kill. A false kill is the one error this tool must not make: it certifies
                # that a suite protects a behaviour it does not. A mutant that really does
                # hang is named here instead, where someone can read it.
                # The same holds for tests ended for memory or by a signal: `ended_by` says
                # which. One list, because every reader of it means "not measured".
                entry = {**entry, **details["ended"]}
                timed_out.append(entry)
                # The allowlist never covers one (org 67 ruling, 11-28, on org 1e's 15:13
                # precedent: bound the loop in code). Before, timeouts were never looked
                # up, so an entry for one was inert and read as an accepted survivor
                # (Fable r4 F4 on S3); now a matching entry is named, not obeyed.
                if key in allow and str(allow[key]).strip():
                    ignored_timeouts.append({**entry, "reason": allow[key]})
            else:
                killed += 1
                # Killed WITHOUT an assertion firing: the suite noticed the mutation
                # only by crashing. Observability without assertion.
                if kind == "error":
                    weak.append({**entry, "killed_by": kind})
                elif kind == "unknown":
                    unclassified.append({**entry, "killed_by": kind})
    except (_ControlInert, _EstimateRefused):
        pass
    finally:
        outcome = _restore_in_flight()

    if diverged or outcome is None or outcome["state"] != RESTORED:
        # No result is printed. A partial count from a run whose target was being edited
        # would read as a measurement.
        state = (outcome or {}).get("state")
        print(json.dumps({
            "status": "error",
            "code": "target_not_restored" if state == FAILED else "target_diverged",
            "message": ("the target was edited by another process during the run and was "
                        "left as found; the results are discarded. See stderr for where "
                        "the pre-run content was saved."
                        if state != FAILED else
                        "the target could not be put back to its pre-run content. See "
                        "stderr; the backup was kept."),
            "target": rel,
            "restore_state": state,
            "original_saved_at": (outcome or {}).get("original_saved_at"),
            "mutant_saved_at": (outcome or {}).get("mutant_saved_at"),
            "backup": (outcome or {}).get("backup"),
            "target_matched_head_at_start": head_matched,
            "tests": [str(t) for t in test_files]}))
        return 1

    if refusal:
        print(json.dumps({"status": "error", "target": rel, **refusal}))
        return 1

    if control_refusal is not None:
        msg = ("positive control failed: these test files never executed the target "
               "under a planted mutant of it (a copy loaded from another path, all tests "
               "skipped, or nothing collected), so they cannot see a mutant. No mutant was "
               "run. Files: " + ", ".join(control_refusal))
        print(f"mutation_check: {msg}", file=sys.stderr, flush=True)
        print(json.dumps({"status": "error", "code": "control_inert", "message": msg,
                          "target": rel, "inert_tests": control_refusal,
                          "control_kills_per_file": control_per_file,
                          "source_only_tests": source_only,
                          "tests": [str(t) for t in test_files]}))
        return 1

    scope_out["changed_mutants_unfinished"] = sum(id(e) in changed_ids for e in unfinished)
    audit = audit_test_quality(test_files)
    result = {
        "recovered_stranded_file": recovered,
        # "ok" claims every mutant got a verdict. One that timed out did not, so a run
        # with timeouts and no survivors is its own status rather than a clean one.
        # Inline, not behind a helper: tests/scripts/test_coverage_field_has_fail_closed_
        # consumer.py reads the string arms of "status" here to know what this tool emits.
        # "incomplete" outranks "survivors": a run stopped by --max-hours has not looked at
        # every mutant, so its survivor list is a lower bound (Codex commit-3 review F2).
        # "ok" claims every mutant got a verdict, so timeouts are their own status.
        # "no_changed_mutants": a diff-scoped run whose diff touched no mutable line. Its
        # own status, never "ok", so that "nothing was measured" cannot read as "all killed".
        # "isolation_only": --isolation-only ran no mutant by design. Its own status, never
        # "ok", so a plain record (which needs "ok") refuses it; the isolation pass below
        # still overrides it with isolation_failed / isolation_unmeasured.
        "status": ("isolation_only" if args.isolation_only
                   else "incomplete" if unfinished
                   else "survivors" if survived
                   else "mutants_timed_out" if timed_out
                   else "no_changed_mutants" if not catalog else "ok"),
        "target": rel,
        "scope": scope_out,
        # Per-line selection (build_line_map). `no_covering_test` mutants ran the file tier
        # and the full mapped set, as every mutant did before; it is said, not hidden.
        "selection": {"line_map": map_info, **sel},
        "cache": cache_stats,
        # True means: put back to the pre-run content AND read back. Not inferred.
        "target_restored": True,
        "target_matched_head_at_start": head_matched,
        # The commit and the blob of every file measured (run_identity), so a record is
        # tied to a tree without a typed commit.
        "run_commit": run_commit,
        "started_at": started_at,       # before the baseline; ISO time with its UTC offset
        "blobs": blobs,
        "tests": [str(t) for t in test_files],
        "killed": killed,
        "survived": len(survived),
        "timed_out": len(timed_out),
        "timed_out_mutants": timed_out,
        "allowlist_ignored_timeouts": ignored_timeouts,
        "timeout": args.timeout,
        # The unmutated suite's own duration: the margin every mutant run has under the
        # same limit, and the only measurement of how much slower a night run is.
        "baseline_seconds": baseline_seconds,
        "run_seconds": round(time.monotonic() - run_started, 1),
        "max_hours": args.max_hours,
        "estimate_seconds": round(estimate_run(baseline_seconds, len(catalog), builds_map), 1),
        # Set when the pace check stopped the run (status incomplete), with its projection.
        "pace_stop": pace,
        "unfinished": len(unfinished),
        "unfinished_mutants": [e["key"] for e in unfinished],
        # The first tier (see files_that_run). null when the target could not be
        # instrumented, in which case every mutant ran against every mapped file.
        "fast_tests": None if fast is None else [str(t) for t in fast],
        # The positive control (files_that_run): failing test ids per file against a
        # planted mutant, counted only when the target ran. 0 for a file that ran it is
        # listed in control_unkilled; a file that never ran it refuses the run. null when no
        # control ran (no mutants in scope, or the target could not be instrumented).
        "control_kills_per_file": control_per_file if fast is not None else None,
        "source_only_tests": source_only,
        # Files that ran the target but where no test failed when it raised (Codex r1 F2).
        "control_unkilled": control_unkilled,
        "probe_seconds": probe_seconds,
        "full_reruns": full_reruns,
        "allowlisted": len(allowed),
        "survivors": survived,
        "allowlisted_detail": allowed,
        # Reported, not failed on by default -- see run_tests(). --strict promotes
        # these to failures for a suite you want held to the higher bar.
        "weak_kills": weak,
        "weak_kill_count": len(weak),
        "unclassified_kills": len(unclassified),
        "assertion_free_tests": audit["assertion_free"],
        "tautological_assertions": audit["tautological"],
    }

    if args.isolation:
        lonely, refused, timed_out_alone = [], [], []
        for t in test_files:
            cmd = [sys.executable, "-m", "pytest", "-q", "--no-header", str(t)]
            # PYTHONDONTWRITEBYTECODE for the same reason as run_tests: this pass must not
            # repopulate the .pyc cache that the mutation loop depends on being absent.
            # LOCK_HELD_ENV for the same reason as run_tests: the lock is still held here,
            # and this pass builds its own environment, so it has to say so itself.
            # BOUNDED, and reaped by process group (2026-10-06). This was a bare
            # subprocess.run with no timeout: one file that hangs when run alone consumed
            # the rest of the sweep's 5-hour allowance for the tool, and a plain timeout
            # would have orphaned whatever pytest had started (the 2026-09-06 class).
            try:
                r = _run_reaping_descendants(
                    # _test_env_base, not os.environ: the same worktree scrub as the
                    # mutation runs (Codex commit-3 review F1).
                    cmd, {**_test_env_base(), "PYTHONDONTWRITEBYTECODE": "1", LOCK_HELD_ENV: "1"},
                    args.timeout)
            except subprocess.TimeoutExpired:
                # Nothing was learned about this file. Unmeasured, never "fails alone".
                timed_out_alone.append(str(t))
                continue
            if r.returncode == CONFTEST_REFUSAL:
                # tests/conftest.py refused to run because a *.mutation_backup exists
                # somewhere in the tree -- a sibling run's wreckage, not a property of
                # this test file. Recording it as an isolation failure is a false
                # accusation, and on 2026-08-26 it produced 41 of them from one stranded
                # backup. Unmeasured is not the same as failing.
                refused.append(str(t))
            elif r.returncode != 0:
                lonely.append(str(t))
        result["isolation_failures"] = lonely
        if timed_out_alone:
            result["isolation_timed_out"] = timed_out_alone
            result["status"] = "isolation_unmeasured"
        if refused:
            result["isolation_refused"] = refused
            result["status"] = "isolation_unmeasured"
        if lonely:
            result["status"] = "isolation_failed"
        if unfinished:
            # Codex commit-3 round 2 F1: isolation findings must not hide that the run
            # stopped early; they stay in their own fields.
            result["status"] = "incomplete"

    # An unfinished run is not a pass: exit 2 so nothing reads it as green. Nor is a run
    # with a timed-out mutant (org 67 ruling, 11-28): it exited 0 with status
    # mutants_timed_out, which a caller reading only the exit code took as a pass.
    hard_fail = (bool(survived) or isolation_hard_fail(result) or bool(unfinished)
                 or bool(timed_out))
    if args.strict:
        hard_fail = hard_fail or bool(weak) or bool(audit["assertion_free"]) \
            or bool(audit["tautological"])
        # Set BEFORE printing. It was set after the print, so a strict failure printed
        # "status": "ok" while exiting 2 (simplify.md #8, found 2026-10-28).
        if hard_fail and result["status"] == "ok":
            result["status"] = "strict_failed"
    if timed_out:
        causes = [f"signal {e['signal']}" if "signal" in e else e["ended_by"] for e in timed_out]
        print("mutation_check: not measured, so not a pass (exit 2) until the code or the test "
              "is changed; an allowlist entry does not cover it: "
              + ", ".join(f"{e['key']} ({c})" for e, c in zip(timed_out, causes)),
              file=sys.stderr, flush=True)
    add_result_row(result, branch)
    print(json.dumps(result, indent=2))
    return 2 if hard_fail else 0


def isolation_hard_fail(result: dict) -> bool:
    """Does the isolation pass fail the run? A file that fails alone does, and so does one
    that was never run alone: timed out or refused (C3, 120426 ready-by-morning design R2,
    Codex r1 F2). The status still says `isolation_unmeasured`, not `isolation_failed`; only
    the exit code changes, so a caller reading the exit code no longer takes it as a pass."""
    return bool(result.get("isolation_failures") or result.get("isolation_timed_out")
                or result.get("isolation_refused"))


if __name__ == "__main__":
    sys.exit(main())
