#!/usr/bin/env python3
"""Every `while <truthy constant>` loop in tools/ is either rewritten with a bound that holds
by construction (a finite range, Path.parents, a for over a known sequence) or listed below
with a reason (L12, approved by the owner 2026-11-29, swarm 112926b S8).

Why: a loop whose only exit is a condition the body must advance turns into a hang when a
mutant (or a bug) stops the advance. The 11-28 swarm hit it five times in one night: a
while-loop's IF_FALSE mutant hung a mutation run (design_checklist.conftest_paths was
rewritten over Path.parents for it), and a timed-out mutant is a real defect that no
mutation-allow.json entry can cover.

Scope: `while True`, `while 1` and any other `while` on a constant that is truthy. A `while`
on a real condition is not judged here: whether its body advances the condition cannot be
read reliably from the AST, and guessing would block valid loops (a known gap, stated, not
hidden).

The allowlist is keyed by file, enclosing function (dotted qualname, "<module>" at top
level) and the loop's ordinal within that function, not by line number, so editing the file
above a loop does not move its entry. Each reason states what ends the loop. An entry with
an empty reason, or one that matches no loop any more, fails: a stale entry would cover the
next loop written into that function.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"

PAGINATION = ("pagination over an API page token; ends when the response carries no next "
              "page token. Bounded by the remote result set, not by construction; a mutant "
              "that drops the break loops on the last page")

# (file relative to the repo root, enclosing qualname, ordinal) -> reason
ALLOWED: dict[tuple[str, str, int], str] = {
    ("tools/calendar_fetch.py", "fetch", 0): PAGINATION,
    ("tools/gmail_fetch.py", "_list_ids_since", 0): PAGINATION,
    ("tools/gmail_fetch.py", "fetch_new_messages", 0): PAGINATION,
    ("tools/gmail_fetch.py", "fetch_labeled_messages", 0):
        PAGINATION + "; also ends at --max-messages when one is given",
    ("tools/sent_artifact_check.py", "list_sent_ids", 0): PAGINATION,
    ("tools/voice_extract.py", "main", 0): PAGINATION,
    ("tools/sf_property_records.py", "query", 0):
        "offset pagination over a Socrata dataset; ends on a short page or on the first "
        "request error, each request has a 60 s timeout",
    ("tools/capacity_probe.py", "main", 0):
        "a sampling daemon by design: it runs until the operator stops it (SIGINT/SIGTERM) "
        "or a header mismatch returns; there is no finite count to bound it by",
    ("tools/check_memory_frontmatter_write.py", "printf_text", 0):
        "printf format reuse: each pass pops at least one argument when the format has "
        "any conversion (n_args > 0), and the n_args == 0 case breaks on the first pass, "
        "so it ends after at most len(args) passes",
    ("tools/check_replace_all_safety.py", "embedded_words", 0):
        "str.find scan; ends when find returns -1. The start offset is advanced past each "
        "hit inside the body (condition-bounded; a mutant that stops the advance hangs)",
    ("tools/draft_capture.py", "capture", 0):
        "unique-name probe with mkdir(exist_ok=False); ends at the first free name, bounded "
        "by the number of existing captures with that base name",
    ("tools/hook_runtime.py", "read_stdin_bounded_ex", 0):
        "bounded read: ends at the monotonic deadline, at EOF, at a select error, or at "
        "max_bytes; the deadline check runs first on every pass",
    ("tools/inbox_lock.py", "file_lock", 0):
        "lock acquisition retry; ends on acquire or raises LockTimeout at the monotonic "
        "deadline, checked on every failed attempt",
    ("tools/mutation_check.py", "acquire_run_lock", 0):
        "run-lock acquisition retry; ends on acquire or returns False at the monotonic "
        "deadline, checked on every failed attempt",
    ("tools/suite_record.py", "_shared_ledger_lock", 0):
        "lock acquisition retry; ends on acquire or raises LockTimeout at the monotonic "
        "deadline, checked on every failed attempt (pinned by "
        "test_suite_record_shared_lock_loop_raises_at_its_deadline)",
    ("tools/shell_tokens.py", "_read_heredoc_bodies", 0):
        "line scan over a string of length n; pos advances to the next line end + 1 on each "
        "pass and the first check breaks at pos >= n (condition-bounded)",
    ("tools/shell_tokens.py", "_Reader.commands", 0):
        "command reader over a string of length n; the Q321 b progress guard at the top of "
        "each pass raises _Refuse('no progress') when i does not advance, and the end-of-"
        "input branch returns or raises (pinned by tests/scripts/test_shell_tokens_progress.py)",
    ("tools/shell_tokens.py", "_Reader.read_pending", 0):
        "heredoc line scan; the Q321 b progress guard raises _Refuse('no progress') when pos "
        "does not advance, and a missing newline raises 'unterminated heredoc' "
        "(pinned by tests/scripts/test_shell_tokens_progress.py)",
    ("tools/shell_tokens.py", "_Reader.dquote", 0):
        "scan of a double-quoted string over a string of length n; every branch advances i "
        "(i + 1, i + 2, or the position returned by dollar, which is always greater than its "
        "argument) or raises, and i >= n raises 'unterminated quote' (condition-bounded; no "
        "separate progress guard)",
    ("tools/shell_tokens.py", "_Reader.param", 0):
        "scan of a ${...} word over a string of length n; every branch advances j (j + 1, "
        "j + 2, or the position returned by dquote/dollar, which is always greater than its "
        "argument) or raises, and j >= n raises 'unterminated ${' (condition-bounded; no "
        "separate progress guard)",
    ("tools/todo_daily_metrics.py", "parse_daily_log", 0):
        "streak walk backward one day per pass; ends at the first day with no completion, "
        "bounded by the number of days in the log",
}


def _truthy_constant(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and bool(node.value)


def unbounded_loops(source: str) -> list[tuple[str, int, int]]:
    """(qualname, ordinal, lineno) for every `while <truthy constant>` in `source`."""
    found: list[tuple[str, int, int]] = []
    counts: dict[str, int] = {}

    def visit(node: ast.AST, qual: str) -> None:
        for child in ast.iter_child_nodes(node):
            q = qual
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = child.name if qual == "<module>" else f"{qual}.{child.name}"
            if isinstance(child, ast.While) and _truthy_constant(child.test):
                n = counts.get(qual, 0)
                counts[qual] = n + 1
                found.append((qual, n, child.lineno))
            visit(child, q)

    visit(ast.parse(source), "<module>")
    return found


def tool_files() -> list[Path]:
    """Every .py under tools/, skipping hidden directories (mutation caches) and __pycache__."""
    return sorted(p for p in TOOLS.rglob("*.py")
                  if not any(part.startswith(".") or part == "__pycache__"
                             for part in p.relative_to(TOOLS).parts[:-1]))


def scan() -> dict[tuple[str, str, int], int]:
    out = {}
    for p in tool_files():
        rel = p.relative_to(ROOT).as_posix()
        for qual, n, line in unbounded_loops(p.read_text(encoding="utf-8")):
            out[(rel, qual, n)] = line
    return out


# ------------------------------------------------------------------ the scanner itself


def test_scanner_finds_planted_loops():
    """Positive control: the same function the repo scan uses flags each planted shape."""
    src = (
        "while True:\n    break\n"
        "def f():\n    while 1:\n        break\n    while 'x':\n        break\n"
        "class C:\n    async def g(self):\n        while True:\n            break\n"
    )
    assert unbounded_loops(src) == [("<module>", 0, 1), ("f", 0, 4), ("f", 1, 6),
                                    ("C.g", 0, 10)]


def test_scanner_ignores_bounded_and_conditional_loops():
    src = ("for i in range(3):\n    pass\n"
           "while x < 3:\n    x += 1\n"
           "while False:\n    pass\n"
           "while 0:\n    pass\n")
    assert unbounded_loops(src) == []


def test_scan_covers_the_tools_tree():
    """The repo scan reads real files: at least one known allowlisted loop is found, and
    nested packages under tools/ are included."""
    files = tool_files()
    assert TOOLS / "inbox_lock.py" in files
    assert any(p.parent != TOOLS for p in files), "nested tools/ packages were not scanned"
    assert ("tools/inbox_lock.py", "file_lock", 0) in scan()


# ------------------------------------------------------------------ the rule


def test_every_unbounded_loop_in_tools_is_allowlisted_with_a_reason():
    missing = {k: line for k, line in scan().items() if k not in ALLOWED}
    assert not missing, (
        "unbounded `while <constant>` loop(s) in tools/ with no allowlist entry. Bound the "
        "loop by construction (for over range(N), Path.parents, a known sequence) or add an "
        "entry to ALLOWED in tests/scripts/test_bounded_loops.py stating what ends it:\n"
        + "\n".join(f"  {f}:{line} in {q} (#{n})" for (f, q, n), line in sorted(missing.items())))


def test_every_allowlist_entry_has_a_reason():
    empty = [k for k, reason in ALLOWED.items() if not (reason or "").strip()]
    assert not empty, f"allowlist entries with no reason: {empty}"


def test_no_stale_allowlist_entries():
    found = scan()
    stale = [k for k in ALLOWED if k not in found]
    assert not stale, ("allowlist entries that match no loop (remove them, or a later loop "
                       f"in that function inherits the exemption): {stale}")


# ------------------------------------------------------------------ pinned bounds


def raises_at_deadline(source: str, qual: str, ordinal: int, exc: str) -> bool:
    """True when loop #`ordinal` of `qual` holds an `if time.monotonic() >= deadline:` whose
    body raises `exc(...)`. Lets an allowlist reason that names a deadline be checked against
    the code, so deleting the bound fails a test (org 120126 ruling, 2026-12-01)."""
    loops: list[ast.While] = []

    def visit(node: ast.AST, q: str) -> None:
        for child in ast.iter_child_nodes(node):
            cq = q
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                cq = child.name if q == "<module>" else f"{q}.{child.name}"
            if (isinstance(child, ast.While) and _truthy_constant(child.test)
                    and q == qual):
                loops.append(child)
            visit(child, cq)

    visit(ast.parse(source), "<module>")
    if len(loops) <= ordinal:
        return False
    for node in ast.walk(loops[ordinal]):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)):
            continue
        c = node.test
        left = c.left
        if not (isinstance(left, ast.Call) and isinstance(left.func, ast.Attribute)
                and left.func.attr == "monotonic" and isinstance(left.func.value, ast.Name)
                and left.func.value.id == "time"):
            continue
        if not (len(c.ops) == 1 and isinstance(c.ops[0], ast.GtE)
                and isinstance(c.comparators[0], ast.Name)
                and c.comparators[0].id == "deadline"):
            continue
        if any(isinstance(s, ast.Raise) and isinstance(s.exc, ast.Call)
               and isinstance(s.exc.func, ast.Name) and s.exc.func.id == exc
               for b in node.body for s in ast.walk(b)):
            return True
    return False


def test_suite_record_shared_lock_loop_raises_at_its_deadline():
    """The ALLOWED entry for suite_record._shared_ledger_lock says the loop ends at a
    monotonic deadline. Pin that: the loop must raise LockTimeout on
    `time.monotonic() >= deadline`. Planted controls first, so the checker can fail."""
    bounded = ("import time\ndef f(deadline):\n    while True:\n"
               "        if time.monotonic() >= deadline:\n            raise LockTimeout('x')\n")
    assert raises_at_deadline(bounded, "f", 0, "LockTimeout")
    assert not raises_at_deadline(bounded.replace(">=", "<"), "f", 0, "LockTimeout")
    assert not raises_at_deadline("def f(deadline):\n    while True:\n        pass\n",
                                  "f", 0, "LockTimeout")
    src = (TOOLS / "suite_record.py").read_text(encoding="utf-8")
    assert raises_at_deadline(src, "_shared_ledger_lock", 0, "LockTimeout"), (
        "suite_record._shared_ledger_lock's retry loop no longer raises LockTimeout at "
        "time.monotonic() >= deadline; its ALLOWED reason in this file is then false")
