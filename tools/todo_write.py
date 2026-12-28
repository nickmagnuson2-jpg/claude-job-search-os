#!/usr/bin/env python3
"""
todo_write.py — Atomic mutations for data/job-todos.md.

Handles add/done/clear/sync without loading the file into Claude's context window.
Each command reads the file, performs a targeted line-level mutation, and writes back.

Commands:
  add <task> <priority> <due> <notes>  — append row to Active section
  update <task_fragment> --field val   — edit an ACTIVE row's fields in place without
                                         retyping the rest. Fields: --task, --priority,
                                         --due, --notes (replaces), --notes-append,
                                         --notes-prepend. STATUS IS NOT UPDATABLE —
                                         done/withdraw/supersede own that transition.
                                         --task/--due/--notes stamp a `[rev <date>: ...]`
                                         marker into notes, since they overwrite; the
                                         append/prepend forms lose nothing and do not.
                                         No marker when the edit only INSERTED text
                                         (subsequence test), since nothing was lost.
  done <task_fragment>                 — move matching row to Completed (a completion)
  rotate <task_fragment> --due D       — close a RECURRING Active row and recreate it with
         [--priority P] [--notes N]      Due D, in ONE write, reported ok only after the
         [--expect-due D] [--op-id ID]   re-read file proves it (exactly one live row, the
         [--closed-on D]                 new Due, the op-id marker, Completed +1). Matches
                                         ## Active only and refuses 0 or 2+ matches.
                                         --expect-due aborts if the row's Due changed since
                                         the caller read it. Use it, never `done`, for a
                                         recurring row: `done` alone retires it.
  withdraw <task_fragment>             — mark matching row Withdrawn, not Done (NOT a completion;
                                         also corrects a row already mis-marked Completed)
  clear                                — move Done/Withdrawn rows to Completed
  sync                                 — auto-withdraw Active todos whose company has a
                                         terminal stage anywhere in the pipeline (either
                                         section); a live row for that company always wins
  audit                                — READ-ONLY. Report rows whose physical section
                                         disagrees with their status column (a row under
                                         ## Completed still marked Pending). Such rows are
                                         invisible to done/update and to the Active list,
                                         yet todos_summary.py still counts them, so they
                                         inflate the overdue count indefinitely. 18 existed
                                         in the live file on 2026-08-17, produced by the
                                         2026-08-05 bad sync + restore-from-backup.
                                         Reports line numbers; never writes — disposition
                                         (done vs withdraw vs back-to-Active) is judgment.
  list [--status <Status>] [--grep <substring>]
                                        — print todos (Active + Completed) as structured JSON;
                                         verify a mutation landed without grepping the raw file.
                                         --status filters on exact status (Pending/In Progress/
                                         Done/Withdrawn); --grep filters task+notes substring
                                         (case-insensitive). Filters compose (AND).

Every mutation is ROUND-TRIP VERIFIED: save_lines re-reads the written file with
todo_daily_metrics.section_row_counts (the downstream consumer) and rolls the file back
if the reader sees different per-section row counts, or a missing section. Verifying a
write with the tool that made it proves nothing about the tool that reads it -- see
tests/scripts/test_todo_write_roundtrip.py for the 2026-08-17 failure this closes.

Output: JSON to stdout
  Success: {"status": "ok", "action": "...", "summary": "...", ...extra}
  Failure: {"status": "error", "message": "..."}

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add "Task name" Med 2026-03-01 "Notes"
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py done "task fragment"
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py clear
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py sync
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py list --status Pending
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py list --grep "acme corp"
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py audit
"""
import contextlib
import json
import re
import sys
import uuid
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Shared freeform-stage classifier (single source of truth). See stage_vocab.py.
# Enrolled 2026-08-14: this module previously carried its own exact-match
# TERMINAL_STAGES = {"Withdrawn","Rejected","Accepted"}, which made `sync` blind to
# every descriptive close ("Closed - they passed", "Declined", "Considered - passed").
from stage_vocab import closed_todo_word, is_closed_todo_status, is_terminal_stage  # noqa: E402

# Shared ordinary-English-vs-brand-token classifier (single source of truth). The same
# problem this module hit in `sync` -- a company whose name is an everyday word matching
# ordinary prose -- was already solved for the PII denylist, so the classifier is imported
# rather than reimplemented here (CLAUDE.md: consolidate duplicated domain logic).
from gen_pii_denylist import is_distinctive_single, load_dictionary  # noqa: E402
from inbox_lock import file_lock  # noqa: E402
import todo_read  # noqa: E402  (row/header rule and the logical day: one source)
from md_table import file_holds, merge_notes, out_ok, parse_cols, safe_cell, table_insert_pos, write_atomic  # noqa: E402
# Shared weekday/date parser (single source of truth with the outbound-draft hook).
from check_draft_weekday import find_mismatches  # noqa: E402

TODOS_FILE = "data/job-todos.md"
# Every other command reads the whole file and replaces it, so it holds the file's lock.
READ_ONLY = ("list", "audit")
LOCK_TIMEOUT = 30.0   # seconds
PIPELINE_FILE = "data/job-pipeline.md"
COMPLETED_HEADER = "| Task | Priority | Completed | Notes |"
COMPLETED_SEP = "| --- | --- | --- | --- |"
# What `add` starts from when there is no to-do file (a new user's first to-do).
NEW_TODOS_TEXT = """# Job Search To-Dos

> Managed by the `/todo` skill. Manual edits are fine.
> Priority: High | Med | Low — Status: Pending → In Progress → Done

## Active

| Task | Priority | Due | Status | Notes |
| --- | --- | --- | --- | --- |

## Completed

| Task | Priority | Completed | Notes |
| --- | --- | --- | --- |
"""



# ---------------------------------------------------------------------------
# I/O helpers
# ---------------------------------------------------------------------------

def read_file(path: Path) -> str:
    """Read file contents or return empty string if missing."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError):
        return ""


def out_error(message: str, **extra) -> None:
    d = {"status": "error", "message": message}
    d.update(extra)
    print(json.dumps(d, ensure_ascii=False))
    sys.exit(1)


def refuse_wrong_weekdays(*texts: str) -> None:
    """Refuse the write when a weekday contradicts its date ("Fri 8/15" on a Saturday).

    Checks only the text the caller is writing now, never the rest of the row: an
    `update --task` that corrects a bad label stamps the old one into a rev marker,
    and checking that marker would block the correction itself.
    Origin: memory/feedback_run_date_dont_infer_local_time.md (a week of mislabelled
    daily reps, 2026-08-14).
    """
    hits = [hit for text in texts if text for hit in find_mismatches(text, date.today())]
    if hits:
        listed = "; ".join(f'"{phrase}" is a {fix}' for phrase, fix in hits)
        out_error(
            f"Weekday/date mismatch, row not written: {listed}. Compute the weekday "
            f"from the date (`date -j -f %Y-%m-%d YYYY-MM-DD +%A`), never infer it. "
            f"To record an old wrong label, describe it without the pair.",
            reason="weekday_mismatch",
        )


# ---------------------------------------------------------------------------
# Misfiled rows
# ---------------------------------------------------------------------------
# A "misfiled row" sits physically under ## Completed while its status column still
# reads Pending / In Progress. It is produced by a bad `sync` + restore-from-backup:
# the 2026-08-05 sync withdrew 18 todos, the file was restored, and the restore left a
# contiguous block relocated into Completed with their status untouched.
#
# Such a row is invisible to `done` and `update` (both search ## Active only) and
# invisible to anyone reading the Active list -- yet todos_summary.py still counts it
# Pending, so it inflates the overdue count on every /standup indefinitely. An audit on
# 2026-08-17 found 18 of them in the owner's live file.
#
# The column-shift trap: a misfiled row is in ACTIVE format
#   Task | Priority | Due | Status | Notes
# inside a section whose schema is COMPLETED format
#   Task | Priority | Completed | Notes
# so the STATUS value lands in the position the Completed schema reads as `notes`.
# Any repair that ignores this leaves the literal string "Pending" in a completed row's
# notes column. That is what MISFILED_STATUSES + the notes-scrub in cmd_done handle.
#
# Origin: memory/feedback_todo_write_done_misses_misfiled_rows.md (2 fires: 8/06, 8/17).

MISFILED_STATUSES = {"pending", "in progress"}


def is_misfiled_row(cols: list[str]) -> bool:
    """True if a row inside ## Completed still carries an un-finished status value.

    Discriminates on the STATUS VALUE, not on mere presence in the section -- a
    genuinely completed row lives there legitimately and must not be flagged.
    """
    if len(cols) < 4:
        return False
    return cols[3].strip().lower() in MISFILED_STATUSES


def find_misfiled(lines: list[str]) -> list[tuple[int, list[str]]]:
    """Return [(line_index, cols)] for every misfiled row under ## Completed."""
    comp_start, comp_end = find_section(lines, "## Completed")
    if comp_start == -1:
        return []
    return [
        (i, parse_cols(lines[i]))
        for i in range(comp_start, comp_end)
        if is_data_row(lines[i]) and is_misfiled_row(parse_cols(lines[i]))
    ]


# ---------------------------------------------------------------------------
# Table row helpers
# ---------------------------------------------------------------------------

def is_data_row(line: str) -> bool:
    """Return True for markdown table data rows (not header or separator)."""
    if not line.startswith("|"):
        return False
    # Separator rows: | --- | --- | ...
    if re.match(r"^\|\s*:?-+:?\s*\|", line):
        return False
    # Header rows: the first cell is exactly "Task" (todo_read.is_row, one rule for the
    # reader and this writer) or "Company". A prefix test hid any to-do starting "Task".
    return todo_read.is_row(line) and todo_read.first_cell(line) != "Company"


def fmt_active(task: str, priority: str, due: str, status: str, notes: str) -> str:
    task, priority, due, status, notes = (
        safe_cell(task), safe_cell(priority), safe_cell(due), safe_cell(status), safe_cell(notes))
    return f"| {task} | {priority} | {due} | {status} | {notes} |"


def fmt_completed(task: str, priority: str, completed: str, notes: str) -> str:
    task, priority, completed, notes = (
        safe_cell(task), safe_cell(priority), safe_cell(completed), safe_cell(notes))
    return f"| {task} | {priority} | {completed} | {notes} |"


# ---------------------------------------------------------------------------
# Section navigation
# ---------------------------------------------------------------------------

def find_section(lines: list[str], header: str) -> tuple[int, int]:
    """
    Find a section by its ## header line.
    Returns (start_idx, end_idx) where end_idx is one past the last line.
    Returns (-1, -1) if not found.
    """
    start = -1
    for i, line in enumerate(lines):
        if line.strip() == header:
            start = i
            break
    if start == -1:
        return (-1, -1)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break
    return (start, end)


def insert_into_completed(lines: list[str], row: str) -> None:
    """
    Append a row to the Completed section, creating the section if absent.
    Re-finds the section each call so indices stay correct after prior mutations.
    """
    comp_start, comp_end = find_section(lines, "## Completed")
    if comp_start == -1:
        lines.append("")
        lines.append("## Completed")
        lines.append("")
        lines.append(COMPLETED_HEADER)
        lines.append(COMPLETED_SEP)
        lines.append(row)
    else:
        pos = table_insert_pos(lines, comp_start, comp_end, is_data_row)
        lines.insert(pos, row)


# ---------------------------------------------------------------------------
# File load / save
# ---------------------------------------------------------------------------

def load_todos(todos_path: Path) -> tuple[str, list[str]]:
    """Return (raw_content, stripped_lines). Exits on missing file."""
    content = read_file(todos_path)
    if not content:
        out_error(f"File not found or empty: {todos_path}")
    lines = [ln.rstrip("\n").rstrip("\r") for ln in content.splitlines(keepends=True)]
    return content, lines


def _count_rows(lines: list[str], header: str) -> int:
    """Data rows under `header`, counted the WRITER's way (line-by-line walk)."""
    start, end = find_section(lines, header)
    if start == -1:
        return -1
    return sum(1 for i in range(start, end) if is_data_row(lines[i]))


def writer_section_counts(lines: list[str]) -> tuple[int, int]:
    """(active_rows, completed_rows) as this module sees them."""
    return _count_rows(lines, "## Active"), _count_rows(lines, "## Completed")


def reader_section_counts(path: Path) -> tuple[int, int]:
    """(active_rows, completed_rows) as the DOWNSTREAM CONSUMER sees them.

    Deliberately imported from todo_daily_metrics rather than reimplemented: the
    entire point is to cross the writer/reader boundary. A local reimplementation
    would share this module's blind spots and prove nothing.
    """
    import todo_daily_metrics as tdm

    return tdm.section_row_counts(path.read_text(encoding="utf-8"))


def save_lines(path: Path, lines: list[str], original_content: str) -> None:
    """Rejoin lines, write atomically, then VERIFY WITH THE CONSUMER.

    Round-trip invariant: after the write, the downstream parser must see the same
    number of rows in each section that this module just wrote. On divergence the
    file is rolled back to `original_content` and the command errors, so a mutation
    that would corrupt the reader's view never lands.

    Why this exists (2026-08-17): a Notes cell containing the literal "## Completed"
    made todo_daily_metrics' unanchored section regex match inside a table row. Its
    Completed section collapsed from 744 rows to 2 and `completed_today` reported 0
    while five rows read "Completed 2026-08-17". Every check this module had passed,
    because they all walk lines and were never vulnerable — the writer's checks and
    the writer's bug were on the same side of the boundary. The regex is now anchored,
    but the class is not regex-specific: any future divergence between how these two
    modules read the file is caught here, at the write, instead of surfacing as a
    plausible-looking wrong number in the daily log.

    Cost is one extra parse per mutation on a file that is written a handful of times
    a day. Cheap enough not to think about.
    """
    content = "\n".join(lines)
    if original_content.endswith("\n"):
        content += "\n"
    write_atomic(path, content)

    expected = writer_section_counts(lines)
    try:
        actual = reader_section_counts(path)
    except Exception as exc:  # parser raised (schema drift, etc.) -> still a divergence
        write_atomic(path, original_content)
        out_error(
            f"Round-trip check could not parse the file after the write, so the "
            f"mutation was rolled back: {type(exc).__name__}: {exc}",
            reason="roundtrip_unreadable",
        )
        return

    # A missing section (-1) must fail even when both sides agree it is missing:
    # count-equality alone would happily pass a file whose header was deleted, since
    # writer and reader would concur on "not found". Structure is an invariant, not a
    # quantity. Caught by test_guard_catches_a_real_section_destroying_write.
    if -1 in expected or -1 in actual:
        write_atomic(path, original_content)
        out_error(
            f"Round-trip check found a MISSING SECTION after the write — "
            f"writer (active={expected[0]}, completed={expected[1]}), "
            f"reader (active={actual[0]}, completed={actual[1]}); -1 means the "
            f"section header was not found. The mutation was ROLLED BACK. "
            f"job-todos.md must always carry both '## Active' and '## Completed'.",
            reason="roundtrip_missing_section",
            writer_counts=list(expected),
            reader_counts=list(actual),
        )
        return

    if expected != actual:
        write_atomic(path, original_content)
        out_error(
            f"Round-trip mismatch — the write landed but the downstream parser sees a "
            f"different file. Writer counted (active={expected[0]}, "
            f"completed={expected[1]}); reader sees (active={actual[0]}, "
            f"completed={actual[1]}). The mutation was ROLLED BACK and the file is "
            f"unchanged. Most likely a cell contains text the reader mistakes for "
            f"structure (a literal '## Active'/'## Completed' at the start of a line).",
            reason="roundtrip_mismatch",
            writer_counts=list(expected),
            reader_counts=list(actual),
        )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_add(args: list[str], todos_path: Path) -> None:
    """Append a new Pending row to the Active section."""
    if not args or args[0].lstrip().startswith("-"):   # `add -h` stored a to-do named "-h"
        out_error("Usage: add <task> [priority] [due] [notes]; a task does not start with '-'")

    task = args[0]
    priority = args[1] if len(args) > 1 and args[1] not in ("--", "-", "") else "Med"
    due = args[2] if len(args) > 2 and args[2] not in ("--", "-", "") else "—"
    notes = args[3] if len(args) > 3 and args[3] not in ("--", "-", "") else "—"

    if priority not in ("High", "Med", "Low"):
        priority = "Med"

    refuse_wrong_weekdays(task, notes)
    # A new user's first to-do (SU-9, 2026-11-29): no file yet, so `add` starts it. Every
    # other command still refuses on a missing file.
    # Absent only: an EXISTING empty file is refused by load_todos, never written over (1.F2).
    created = not todos_path.exists()
    if created:
        content = NEW_TODOS_TEXT
        lines = content.splitlines()
    else:
        content, lines = load_todos(todos_path)

    act_start, act_end = find_section(lines, "## Active")
    if act_start == -1:
        out_error("Could not find ## Active section in job-todos.md")

    # Duplicate check (fuzzy — warn but still add)
    warning = None
    task_lower = task.lower()
    for i in range(act_start, act_end):
        if is_data_row(lines[i]):
            cols = parse_cols(lines[i])
            if cols and cols[0] and task_lower in cols[0].lower():
                warning = f"Similar task already exists: {cols[0]}"
                break

    pos = table_insert_pos(lines, act_start, act_end, is_data_row)
    row = fmt_active(task, priority, due, "Pending", notes)
    lines.insert(pos, row)
    save_lines(todos_path, lines, content)   # write_atomic makes data/ (md_table.py:54)

    result: dict = {
        "status": "ok", "action": "added",
        "summary": f"Added: {task} [{priority}]" + (f" (created {TODOS_FILE})" if created else ""),
        "task": task, "priority": priority, "due": due, "created_file": created,
        "stored": file_holds(todos_path, row),
    }
    if warning:
        result["warning"] = warning
    print(json.dumps(result, ensure_ascii=False))


REGISTRY_FILE = "data/source-checks.json"
_ROTATION_MARKER = re.compile(r"\[[\w.-]+:\d{4}-\d{2}-\d{2}:[0-9a-f]+\]")


def recurring_reason(task: str, notes: str, repo_root: Path) -> str:
    """Why this row is a recurring row, or "" if it is not one.

    Spec 090826 section 6, option (a), owner ruling, 2026-10-30: `done` refuses a recurring row,
    because closing one without its successor silently retires a lead source. Two
    signals, either is enough:
      - the task matches a `todo_fragment` in data/source-checks.json (the registry
        source_check.py rotates from); a missing or unreadable registry adds nothing;
      - the Notes carry a rotation marker `[<id>:<YYYY-MM-DD>:<hex>]`, which only
        `rotate` writes.
    """
    if _ROTATION_MARKER.search(notes or ""):
        return "its Notes carry a rotation marker"
    try:
        sources = json.loads((repo_root / REGISTRY_FILE).read_text(encoding="utf-8"))["sources"]
        fragments = [s["todo_fragment"] for s in sources
                     if isinstance(s, dict) and isinstance(s.get("todo_fragment"), str)]
    except (OSError, ValueError, KeyError, TypeError):
        fragments = []  # no usable registry adds nothing
    # One return for both outcomes: "" (not recurring) is the next() default, so no
    # separate `return ""` exists whose None-vs-"" difference callers cannot see.
    return next((f"it matches the registered source fragment {frag!r} in {REGISTRY_FILE}"
                 for frag in fragments
                 if frag.strip() and frag.strip().lower() in task.lower()), "")


def _refuse_if_recurring(task: str, notes: str, todos_path: Path) -> None:
    """Exit with a refusal if `done` would close a recurring row. Both of cmd_done's paths
    call this: the live row and the misfiled-row repair (Fable 21.F8, 2026-10-30)."""
    why = recurring_reason(task, notes, todos_path.parent.parent)
    if why:
        out_error(f"Refusing to close a recurring row with `done`: {task!r} ({why}). Closing it "
                  f"without its successor silently retires a lead source. Use "
                  f"`source_check.py mark <id>` or `todo_write.py rotate \"$(cat -- <file:fragment>)\" --due "
                  f"YYYY-MM-DD`. To retire it on purpose, remove it from {REGISTRY_FILE}, or "
                  f"`withdraw` it.", reason="recurring_row", task=task)


def cmd_done(args: list[str], todos_path: Path) -> None:
    """Move a matching Active row to Completed."""
    if not args:
        out_error("Usage: done <task_fragment>")

    fragment = args[0].lower()
    # The 04:00 logical day every daily tool reads (todo_read.logical_today), so a to-do
    # closed after midnight counts toward the day being worked, not the calendar date.
    today_str = todo_read.logical_today().strftime("%Y-%m-%d")

    content, lines = load_todos(todos_path)

    act_start, act_end = find_section(lines, "## Active")
    if act_start == -1:
        out_error("Could not find ## Active section in job-todos.md")

    matches = []
    for i in range(act_start, act_end):
        if not is_data_row(lines[i]):
            continue
        cols = parse_cols(lines[i])
        if cols and cols[0] and fragment in cols[0].lower():
            matches.append((i, cols))

    if not matches:
        # Fallback: the row may be MISFILED -- physically in ## Completed but still
        # Pending. Repair it in place (it is already in the right section; only the
        # status cell is wrong) and say so, rather than reporting a false absence.
        # Deliberately narrow: only rows whose status is un-finished qualify, so a
        # genuine completion is never matched and never silently re-dated.
        misfiled = [
            (i, cols) for i, cols in find_misfiled(lines)
            if cols and cols[0] and fragment in cols[0].lower()
        ]
        if len(misfiled) > 1:
            opts = "\n".join(f"  - {c[0]}" for _, c in misfiled)
            out_error(f"Multiple misfiled matches — be more specific:\n{opts}")
        if len(misfiled) == 1:
            row_idx, cols = misfiled[0]
            task = cols[0]
            priority = cols[1] if len(cols) > 1 else "Med"
            # cols[2] is the Due date under the ACTIVE schema; cols[3] is the status
            # word, which must NOT survive into the notes column. Anything past cols[3]
            # is the real notes payload.
            orig_due = cols[2].strip() if len(cols) > 2 else ""
            tail = " | ".join(cols[4:]).strip() if len(cols) > 4 else ""
            _refuse_if_recurring(task, tail, todos_path)
            bits = [f"Completed {today_str}", "repaired misfiled row 2026-08-17"]
            if orig_due and orig_due != "—":
                bits.append(f"was due {orig_due}")
            if tail:
                bits.append(tail)
            lines[row_idx] = fmt_completed(task, priority, today_str, " | ".join(bits))
            save_lines(todos_path, lines, content)
            out_ok("done", f"Completed (repaired misfiled row): {task}",
                   task=task, repaired_misfiled=True, found_in_section="## Completed")
            return
        out_error(f"No task found matching: {args[0]}")
    if len(matches) > 1:
        options = "\n".join(f"  - {c[0]}" for _, c in matches)
        out_error(f"Multiple matches — be more specific:\n{options}")

    row_idx, cols = matches[0]
    task = cols[0]
    priority = cols[1] if len(cols) > 1 else "Med"
    # Join extra cols back in case notes contained a pipe character
    notes = " | ".join(cols[4:]) if len(cols) > 4 else "—"

    _refuse_if_recurring(task, notes, todos_path)

    suffix = f"Completed {today_str}"
    completed_notes = suffix if notes in ("—", "") else f"{suffix} | {notes}"

    lines.pop(row_idx)
    insert_into_completed(lines, fmt_completed(task, priority, today_str, completed_notes))
    save_lines(todos_path, lines, content)

    act_s, act_e = find_section(lines, "## Active")
    remaining = sum(1 for i in range(act_s, act_e) if is_data_row(lines[i])) if act_s != -1 else 0

    out_ok("done", f"Completed: {task}", task=task, remaining_active=remaining)


def _find_in_section(lines: list[str], start: int, end: int, fragment: str) -> list[tuple[int, list[str]]]:
    """Return [(line_index, cols)] for data rows in [start, end) whose task contains fragment."""
    matches = []
    for i in range(start, end):
        if not is_data_row(lines[i]):
            continue
        cols = parse_cols(lines[i])
        if cols and cols[0] and fragment in cols[0].lower():
            matches.append((i, cols))
    return matches


def active_rows(lines: list[str]) -> list[tuple[int, list[str]]]:
    """[(line_index, cols)] for every data row under ## Active, and nowhere else.

    The one section-aware reader for "is this row live". source_check.py imports it
    instead of scanning the whole file (finding 37.F1: a Pending row stranded under
    ## Completed read as live, so a retired lead source was reported as fine).
    """
    start, end = find_section(lines, "## Active")
    # No guard for a missing section: find_section returns (-1, -1), and range(-1, -1) is empty.
    return [(i, parse_cols(lines[i])) for i in range(start, end) if is_data_row(lines[i])]


ROTATE_FLAGS = {"--due", "--priority", "--notes", "--expect-due", "--op-id", "--closed-on"}
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_rotate_flags(args: list[str]) -> tuple[str, dict[str, str]]:
    fragment, flags, i = None, {}, 0
    while i < len(args):
        a = args[i]
        if a in ROTATE_FLAGS:
            if i + 1 >= len(args):
                out_error(f"{a} needs a value")
            flags[a] = args[i + 1]
            i += 2
            continue
        if fragment is not None:
            out_error(f"rotate takes one task fragment; got a second: {a!r}")
        fragment = a
        i += 1
    if not fragment:
        out_error("Usage: rotate <task_fragment> --due YYYY-MM-DD [--priority P] [--notes N] "
                  "[--expect-due YYYY-MM-DD] [--op-id ID] [--closed-on YYYY-MM-DD]")
    for key in ("--due", "--expect-due", "--closed-on"):
        if key in flags:
            if not _ISO_DATE.match(flags[key]):
                out_error(f"{key} must be YYYY-MM-DD, got {flags[key]!r}")
            try:
                date.fromisoformat(flags[key])
            except ValueError:
                out_error(f"{key} is not a real calendar date: {flags[key]!r}")
    if "--due" not in flags:
        out_error("rotate needs --due YYYY-MM-DD (the recreated row's due date)")
    if "--op-id" in flags and not re.fullmatch(r"[\w:.-]+", flags["--op-id"]):
        out_error(f"--op-id may hold only letters, digits and : . _ -, got {flags['--op-id']!r}")
    if "--priority" in flags and flags["--priority"] not in ("High", "Med", "Low"):
        out_error(f"--priority must be High, Med or Low, got {flags['--priority']!r}")
    return fragment, flags


def verify_rotation(before: list[str], after: list[str], task: str, due: str,
                    op_id: str, closed_on: str) -> list[str]:
    """Every way the post-state can fail to be a rotation. Empty list = rotated.

    Built to FAIL on a no-op (finding 37.F4: the old check accepted any Pending row,
    which the pre-existing row satisfies). Conditions 2, 3 and 4 each tell "rotated"
    from "nothing happened" on their own; three are kept on purpose so the check
    cannot quietly decay into a tautology.
    """
    problems = []
    live = [c for _, c in active_rows(after)
            if c and c[0] == task and len(c) > 3 and c[3].strip() == "Pending"]
    if len(live) != 1:
        problems.append(f"expected exactly 1 live Pending row for the task, found {len(live)}")
    else:
        row = live[0]
        if row[2].strip() != due:
            problems.append(f"live row's Due is {row[2].strip()!r}, not {due!r}")
        if op_id not in " | ".join(row[4:]):
            problems.append("live row's Notes do not carry the rotation marker")

    def closed(lines):
        s, e = find_section(lines, "## Completed")
        if s == -1:
            return 0
        return sum(1 for i in range(s, e) if is_data_row(lines[i])
                   and (lambda c: c and c[0] == task and len(c) > 2 and c[2].strip() == closed_on)(
                       parse_cols(lines[i])))
    if closed(after) != closed(before) + 1:
        problems.append(f"## Completed did not gain exactly one row for the task on {closed_on}")
    # A missing section counts as 0 rows: rotate creates ## Completed when the file has none
    # (found 2026-10-30; before, -1 for "missing" made a correct rotation fail this check).
    ba, bc = (max(n, 0) for n in writer_section_counts(before))
    aa, ac = (max(n, 0) for n in writer_section_counts(after))
    if (aa, ac) != (ba, bc + 1):
        problems.append(f"section counts went ({ba}, {bc}) -> ({aa}, {ac}); expected ({ba}, {bc + 1})")
    return problems


def cmd_rotate(args: list[str], todos_path: Path) -> None:
    """Close a recurring Active row and recreate it, in ONE verified write.

    Exists so "close a recurring row without its successor" cannot be committed: there
    is one write, and it is reported ok only after the re-read file passes
    verify_rotation(). Spec: output/analysis/090826-source-check-upstream-rotate-spec.md.
    """
    fragment, flags = _parse_rotate_flags(args)
    due = flags["--due"]
    closed_on = flags.get("--closed-on") or todo_read.logical_today().strftime("%Y-%m-%d")
    op_id = flags.get("--op-id") or f"rotate:{closed_on}:{uuid.uuid4().hex[:6]}"
    refuse_wrong_weekdays(flags.get("--notes", ""))

    content, lines = load_todos(todos_path)
    if find_section(lines, "## Active")[0] == -1:
        out_error("Could not find ## Active section in job-todos.md")
    frag = fragment.lower()
    # Live means Pending or In Progress: a Done/Withdrawn row still sitting in ## Active
    # (not yet cleared) is not a recurring check to rotate (review 6.F1).
    matches = [(i, c) for i, c in active_rows(lines) if c and c[0] and frag in c[0].lower()
               and len(c) > 3 and c[3].strip().lower() in MISFILED_STATUSES]
    if not matches:
        stranded = [c[0] for _, c in find_misfiled(lines) if c and c[0] and frag in c[0].lower()]
        extra = (f" A Pending row matching it sits under ## Completed ({stranded[0]!r}); that row "
                 f"is not live. Run `todo_write.py audit`." if stranded else "")
        out_error(f"No live row: nothing under ## Active matches {fragment!r}.{extra}",
                  reason="no_live_row")
    if len(matches) > 1:
        out_error(f"{len(matches)} Active rows match {fragment!r}; refusing to guess: "
                  + "; ".join(c[0] for _, c in matches), reason="ambiguous",
                  matches=[c[0] for _, c in matches])
    row_idx, cols = matches[0]
    task = cols[0]
    old_priority = cols[1] if len(cols) > 1 else "Med"
    old_due = cols[2].strip() if len(cols) > 2 else ""
    old_notes = " | ".join(cols[4:]) if len(cols) > 4 else "—"
    if "--expect-due" in flags and old_due != flags["--expect-due"]:
        out_error(f"The live row's Due is {old_due!r}, not the expected {flags['--expect-due']!r}; "
                  f"something changed it since it was read. Nothing written.",
                  reason="expect_due_mismatch")

    before = list(lines)
    suffix = f"Completed {closed_on} (rotated, {op_id})"
    lines.pop(row_idx)
    insert_into_completed(lines, fmt_completed(
        task, old_priority, closed_on, suffix if old_notes in ("—", "") else f"{suffix} | {old_notes}"))
    new_notes = flags.get("--notes") or old_notes
    new_notes = f"[{op_id}] {new_notes}" if new_notes not in ("—", "") else f"[{op_id}]"
    act_s, act_e = find_section(lines, "## Active")
    lines.insert(table_insert_pos(lines, act_s, act_e, is_data_row),
                 fmt_active(task, flags.get("--priority", old_priority), due, "Pending", new_notes))
    save_lines(todos_path, lines, content)

    _, written = load_todos(todos_path)
    problems = verify_rotation(before, written, task, due, op_id, closed_on)
    if problems:
        write_atomic(todos_path, content)
        out_error("Rotation did not verify, so the file was restored: " + "; ".join(problems),
                  reason="rotate_unverified", problems=problems)
    out_ok("rotate", f"Rotated: {task} (next due {due})", task=task, closed_on=closed_on,
           new_due=due, op_id=op_id)


def cmd_withdraw(args: list[str], todos_path: Path) -> None:
    """Mark a matching todo Withdrawn (NOT Done) so it never counts as a completion.

    - If the task is in ## Active: move it to ## Completed marked "Withdrawn <today>".
    - If it is already in ## Completed (e.g. mis-marked "Completed <date>" when it was
      actually superseded): rewrite it in place to "Withdrawn <date>", preserving the date.
    Withdrawn rows are excluded from completion counts by tools/todo_daily_metrics.py.
    """
    if not args:
        out_error("Usage: withdraw <task_fragment>")

    fragment = args[0].lower()
    today_str = todo_read.logical_today().strftime("%Y-%m-%d")
    content, lines = load_todos(todos_path)

    # 1) Active section: move the row out, marked Withdrawn.
    act_start, act_end = find_section(lines, "## Active")
    # A missing ## Active needs no guard: find_section returns (-1, -1), so the search is empty.
    matches = _find_in_section(lines, act_start, act_end, fragment)
    if len(matches) > 1:
        opts = "\n".join(f"  - {c[0]}" for _, c in matches)
        out_error(f"Multiple matches — be more specific:\n{opts}")
    if len(matches) == 1:
        row_idx, cols = matches[0]
        task = cols[0]
        priority = cols[1] if len(cols) > 1 else "Med"
        notes = " | ".join(cols[4:]) if len(cols) > 4 else "—"
        lines.pop(row_idx)
        insert_into_completed(lines, fmt_completed(task, priority, f"Withdrawn {today_str}", notes))
        save_lines(todos_path, lines, content)
        out_ok("withdrawn", f"Withdrawn: {task}", task=task)
        return

    # 2) Completed section: correct an already-archived row to Withdrawn.
    comp_start, comp_end = find_section(lines, "## Completed")
    # A missing ## Completed needs no guard: find_section returns (-1, -1), so the search is empty.
    matches = _find_in_section(lines, comp_start, comp_end, fragment)
    if len(matches) > 1:
        # Among Completed matches these are NOT equally plausible targets: a
        # MISFILED row (status still Pending) is the only un-finished one, so it
        # is uniquely identifiable and is what the caller meant. Narrow to it.
        # Deliberately narrow -- two misfiled rows remain genuinely ambiguous.
        # Origin 2026-08-17: repairing the live file created exactly this state (a
        # recovered duplicate beside the stranded original) and withdraw deadlocked.
        misfiled_matches = [(i, c) for i, c in matches if is_misfiled_row(c)]
        if len(misfiled_matches) == 1:
            matches = misfiled_matches
        else:
            opts = "\n".join(f"  - {c[0]}" for _, c in matches)
            out_error(f"Multiple matches — be more specific:\n{opts}")
    if len(matches) == 1:
        row_idx, cols = matches[0]
        task = cols[0]
        priority = cols[1] if len(cols) > 1 else "Med"
        completed_cell = cols[2] if len(cols) > 2 else ""
        notes = cols[3] if len(cols) > 3 else "—"
        # A MISFILED row's status word sits in the position this schema reads as
        # `notes`, so scrub it or the repaired row ends up saying "Pending" forever.
        # Caught on REAL data 2026-08-17 after the fixture suite passed: withdraw
        # only ever stripped a leading "Completed <date>" marker.
        stranded_status = notes.strip().lower() in MISFILED_STATUSES
        if "withdrawn" in completed_cell.lower() or "withdrawn" in notes.lower():
            if not stranded_status:
                out_ok("withdrawn", f"Already withdrawn: {task}", task=task, changed=False)
                return
            # Already withdrawn but carrying the residue of a pre-fix repair: scrub
            # it in place rather than leaving a permanently confusing row.
            lines[row_idx] = fmt_completed(task, priority, completed_cell,
                                           "— | was misfiled, status residue scrubbed 2026-08-17")
            save_lines(todos_path, lines, content)
            out_ok("withdrawn", f"Scrubbed stranded status on: {task}",
                   task=task, changed=True, scrubbed_status_residue=True)
            return
        # Preserve the original date if present, else use today.
        m = re.search(r"\d{4}-\d{2}-\d{2}", f"{completed_cell} {notes}")
        date_token = m.group(0) if m else today_str
        # Strip a leading "Completed <date>" marker from notes so no completion marker remains.
        clean_notes = re.sub(r"^Completed\s+\d{4}-\d{2}-\d{2}\s*\|?\s*", "", notes).strip() or "—"
        if stranded_status:
            clean_notes = "— | was misfiled under ## Completed, repaired 2026-08-17"
        lines[row_idx] = fmt_completed(task, priority, f"Withdrawn {date_token}", clean_notes)
        save_lines(todos_path, lines, content)
        out_ok("withdrawn", f"Corrected to Withdrawn: {task}", task=task, changed=True)
        return

    out_error(f"No task found matching: {args[0]}")


UPDATE_FIELD_FLAGS = {"--task", "--priority", "--due",
                      "--notes", "--notes-append", "--notes-prepend"}

# Changing one of these DESTROYS the prior value, so it earns a revision marker.
# --notes-append/--notes-prepend destroy nothing by construction, and priority is
# trivially recoverable, so neither is stamped. Record what a change LOSES, not
# every change -- otherwise rows already carrying 1-2k of notes grow without bound.
UPDATE_DESTRUCTIVE = {"--task", "--due", "--notes"}
REV_VALUE_CAP = 120


def is_insertion_only(old: str, new: str) -> bool:
    """True when `new` is `old` with text inserted and nothing removed.

    The test is SUBSEQUENCE containment, not substring. Substring only recognises a
    pure prefix or suffix edit; it misses an insertion into the MIDDLE, which is the
    common shape -- and was the exact shape of this verb's first live use, where a
    tracker went in after the date and before the colon. Every character of `old`
    still present, in order, is precisely the statement "nothing was deleted".

    Deletions, truncations and replacements all break the ordering and correctly
    still record. "Ship the widget" -> "Ship the thing" is NOT insertion-only: after
    "Ship the " there is no `w` left to match.
    An empty `old` needs no special case: all() over no characters is True.
    """
    it = iter(new)
    return all(ch in it for ch in old)


def _parse_update_flags(args: list[str]) -> tuple[str, dict[str, str]]:
    """`update <fragment> --flag value ...` in any order. Returns (fragment, fields)."""
    usage = ("Usage: update <task_fragment> [--task X] [--priority X] [--due X] "
             "[--notes X] [--notes-append X] [--notes-prepend X]  (one or more)")
    if not args:
        out_error(usage)
    fragment = args[0]
    if fragment.startswith("--"):
        out_error(f"update needs a task fragment FIRST, before any flag. {usage}")

    fields: dict[str, str] = {}
    i = 1
    while i < len(args):
        flag = args[i]
        if flag not in UPDATE_FIELD_FLAGS:
            out_error(f"update: unknown field flag {flag}. "
                      f"Allowed: {', '.join(sorted(UPDATE_FIELD_FLAGS))}")
        if i + 1 >= len(args):
            out_error(f"update: {flag} needs a value")
        if flag in fields:
            out_error(f"update: {flag} given twice")
        fields[flag] = args[i + 1]
        i += 2

    if not fields:
        out_error(f"update: nothing to change — pass at least one field flag. {usage}")
    if "--notes" in fields and ({"--notes-append", "--notes-prepend"} & set(fields)):
        out_error("update: --notes REPLACES the whole cell, so combining it with "
                  "--notes-append/--notes-prepend is ambiguous. Pick one.")
    return fragment, fields


def cmd_update(args: list[str], todos_path: Path) -> None:
    """Edit an ACTIVE row's fields in place, without retyping the ones you are not changing.

    Built 2026-08-14 after the missing verb cost real work twice in one day: every
    edit meant `supersede` plus a re-`add` with the full task AND notes retyped, on
    rows carrying 1-2k characters of notes. That is a transcription-error generator.

    STATUS IS NOT UPDATABLE, deliberately. done/withdraw/supersede own the status
    transitions and carry side effects (section move, date stamp, and the
    Withdrawn-vs-Completed distinction tools/todo_daily_metrics.py counts on). A
    second path to the same state change is how two code paths start disagreeing.

    ACTIVE ROWS ONLY. Editing an archived row is rarer and riskier, and `withdraw`
    already handles the one archived-row correction that actually comes up.

    DESTRUCTIVE CHANGES LEAVE A TRAIL. --task/--due/--notes overwrite a value that is
    then gone, so each stamps `[rev <date>: <field> was "<old>"]` into notes -- unless
    the edit only INSERTED text, which loses nothing. See is_insertion_only.
    """
    fragment_raw, fields = _parse_update_flags(args)
    refuse_wrong_weekdays(*fields.values())
    fragment = fragment_raw.lower()
    content, lines = load_todos(todos_path)

    act_start, act_end = find_section(lines, "## Active")
    if act_start == -1:
        out_error("No ## Active section found")

    matches = _find_in_section(lines, act_start, act_end, fragment)
    if not matches:
        # Refuse accurately. Mutating a stranded row's fields would cement the
        # strandedness, so update does NOT repair -- but a bare "No ACTIVE task found"
        # is what sent the 2026-08-06 investigation chasing match-string variants for
        # four turns against a row that was visibly alive in the file. Name the section.
        misfiled = [
            (i, cols) for i, cols in find_misfiled(lines)
            if cols and cols[0] and fragment in cols[0].lower()
        ]
        if misfiled:
            names = ", ".join(repr(c[0]) for _, c in misfiled)
            out_error(
                f"Found {names} in ## Completed with an un-finished status — this is a "
                f"MISFILED ROW, not an absent one. `update` will not mutate a stranded "
                f"row. Run `todo_write.py audit` to see all of them, then `done` or "
                f"`withdraw` to resolve this one.",
                reason="misfiled_row",
                found_in_section="## Completed",
            )
        out_error(f"No ACTIVE task found matching: {fragment_raw}")
    if len(matches) > 1:
        opts = "\n".join(f"  - {c[0]}" for _, c in matches)
        out_error(f"Multiple matches — be more specific:\n{opts}")

    row_idx, cols = matches[0]
    task = cols[0]
    priority = cols[1] if len(cols) > 1 else "Med"
    due = cols[2] if len(cols) > 2 else "—"
    status = cols[3] if len(cols) > 3 else "Pending"
    # Legacy rows may carry literal pipes in notes; rejoin exactly as cmd_withdraw does.
    notes = " | ".join(cols[4:]) if len(cols) > 4 else "—"

    today_str = todo_read.logical_today().strftime("%Y-%m-%d")
    revs: list[str] = []

    def _stamp(field_name: str, old: str, new: str) -> None:
        """Record the prior value ONLY when the change actually destroys it.

        Three ways nothing is lost, and none earns a marker:
          - there was no prior value
          - the cell held the "—" placeholder, which means "empty"
          - the edit was INSERTION-ONLY (see is_insertion_only)

        Not hypothetical. The first live use of this verb inserted a tracker into five
        task strings and stamped five markers quoting text still fully present in the
        new value. A trail that records non-losses is noise, and noise in an audit
        trail is worse than none: it trains you to skim past the real entries.
        """
        old = (old or "").strip()
        new = (new or "").strip()
        if not old or old == "—" or is_insertion_only(old, new):
            return
        shown = old if len(old) <= REV_VALUE_CAP else old[:REV_VALUE_CAP].rstrip() + "..."
        revs.append(f'[rev {today_str}: {field_name} was "{shown}"]')

    changed: list[str] = []

    if "--task" in fields:
        _stamp("task", task, fields["--task"])
        task = fields["--task"]
        changed.append("task")
    if "--priority" in fields:
        priority = fields["--priority"]
        changed.append("priority")
    if "--due" in fields:
        _stamp("due", due, fields["--due"])
        due = fields["--due"]
        changed.append("due")

    if "--notes" in fields:
        _stamp("notes", notes, fields["--notes"])
        notes = fields["--notes"].strip()     # trimmed like every other Notes cell (Fable 24.F2)
        changed.append("notes")
    elif {"--notes-prepend", "--notes-append"} & set(fields):
        notes = merge_notes(notes, fields.get("--notes-prepend"), fields.get("--notes-append"))
        changed += [f[2:] for f in ("--notes-prepend", "--notes-append") if f in fields]

    if revs:
        notes = f"{notes} {' '.join(revs)}".strip()

    lines[row_idx] = fmt_active(task, priority, due, status, notes)
    save_lines(todos_path, lines, content)
    out_ok("updated", f"Updated ({', '.join(changed)}): {task[:70]}",
           task=task, changed=changed, revisions_recorded=len(revs))


def cmd_supersede(args: list[str], todos_path: Path) -> None:
    """Withdraw EVERY Active row whose task starts with the given prefix.

    Keeps a single live item per logical group. Callers (e.g. networking_write.py)
    supersede a contact's prior auto-generated follow-up before adding a fresh one,
    so repeated logging doesn't stack duplicate "Follow up: <name> — ..." rows.
    Superseded rows move to Completed marked "Withdrawn <today>" (not a completion).
    """
    if not args:
        out_error("Usage: supersede <task-prefix>")

    prefix = args[0].lower()
    content, lines = load_todos(todos_path)
    act_start, act_end = find_section(lines, "## Active")
    if act_start == -1:
        out_error("Could not find ## Active section in job-todos.md")

    today_str = todo_read.logical_today().strftime("%Y-%m-%d")
    matches = []
    for i in range(act_start, act_end):
        if is_data_row(lines[i]):
            cols = parse_cols(lines[i])
            status = cols[3] if len(cols) > 3 else ""
            if (cols and cols[0] and cols[0].lower().startswith(prefix)
                    and not is_closed_todo_status(status)):
                matches.append((i, cols))

    if not matches:
        out_ok("supersede", f"No active todos matching prefix: {args[0]}", superseded=0)
        return

    # Delete from Active (reverse order to keep indices valid), then archive as Withdrawn.
    for i, _ in reversed(matches):
        del lines[i]
    for _, cols in matches:
        task = cols[0]
        priority = cols[1] if len(cols) > 1 and cols[1] else "Med"
        notes = cols[4] if len(cols) > 4 else "—"
        insert_into_completed(lines, fmt_completed(task, priority, f"Withdrawn {today_str}", notes))

    save_lines(todos_path, lines, content)
    out_ok("supersede", f"Superseded {len(matches)} todo(s) matching: {args[0]}",
           superseded=len(matches), tasks=[c[0] for _, c in matches])


def cmd_clear(todos_path: Path) -> None:
    """Move all Done/Withdrawn rows from Active to Completed."""
    today_str = todo_read.logical_today().strftime("%Y-%m-%d")

    content, lines = load_todos(todos_path)

    act_start, act_end = find_section(lines, "## Active")
    if act_start == -1:
        out_error("Could not find ## Active section in job-todos.md")

    to_move = []
    for i in range(act_start, act_end):
        if not is_data_row(lines[i]):
            continue
        cols = parse_cols(lines[i])
        # Dated closures ("Withdrawn 2026-05-20 (reason)") count too; an exact match left
        # them stranded in Active (444.F6).
        if len(cols) >= 4 and is_closed_todo_status(cols[3]):
            to_move.append((i, cols))

    if not to_move:
        out_ok("clear", "No Done or Withdrawn items to archive", archived=0, done=0, withdrawn=0)
        return

    done_count = sum(1 for _, c in to_move if closed_todo_word(c[3]) == "done")
    withdrawn_count = len(to_move) - done_count

    # Build completed rows before mutating lines
    completed_rows = []
    for _, cols in to_move:
        task = cols[0]
        priority = cols[1] if len(cols) > 1 else "Med"
        notes = " | ".join(cols[4:]) if len(cols) > 4 else "—"
        completed_date = (today_str if closed_todo_word(cols[3]) == "done"
                          else f"Withdrawn {today_str}")
        completed_rows.append(fmt_completed(task, priority, completed_date, notes))

    # Remove from Active in reverse order so earlier indices stay valid
    for idx, _ in reversed(to_move):
        lines.pop(idx)

    # Append to Completed one at a time (insert_into_completed re-finds section each call)
    for row in completed_rows:
        insert_into_completed(lines, row)

    save_lines(todos_path, lines, content)

    parts = []
    if done_count:
        parts.append(f"{done_count} Done")
    if withdrawn_count:
        parts.append(f"{withdrawn_count} Withdrawn")
    out_ok("clear", f"Archived: {' + '.join(parts)}",
           done=done_count, withdrawn=withdrawn_count, archived=done_count + withdrawn_count)


# ---------------------------------------------------------------------------
# Company-match evidence (used by `sync`)
# ---------------------------------------------------------------------------
# A company name appearing SOMEWHERE in a todo's task text is weak evidence that the
# todo is about that opportunity. Measured 2026-09-14 on the owner's live files: 27
# candidates, roughly 6 genuine. Two independent mechanisms produced the rest, so the
# fix is two independent tests and a match must clear both.

# Clause separators that end a todo's SUBJECT and begin its body. A todo is written
# "<what to do> — <why / context / origin / REOPEN gate>", and the company citations
# that are NOT opportunity threads live in that second half: parentheticals, origin
# notes, REOPEN gates, "reuse the X format" pointers.
#
# The sentence split deliberately requires whitespace after the period so a filename
# ("check_public_pii.py write-target") is not read as a sentence boundary.
_SUBJECT_SPLIT = re.compile(r"\s+[\u2014\u2013]\s+|\s+--?\s+|:\s+|\.\s+(?=[A-Z(])")

# A leading all-caps status marker ("PARKED", "SYSTEM-BUILD") is a prefix, not a subject:
# treating it as the subject would make every parked todo unmatchable, which hides real
# ones instead of just the false ones.
_STATUS_MARKER = re.compile(r"[A-Z][A-Z0-9/ -]{1,19}")


def todo_subject(task: str) -> str:
    """The first clause of a todo's task text, skipping any leading status marker.

    'PARKED - build X: rationale' -> 'build X'
    'Apply to Acme' -> 'Apply to Acme'
    """
    for seg in _SUBJECT_SPLIT.split(task):
        seg = seg.strip()
        if not seg or _STATUS_MARKER.fullmatch(seg):
            continue
        return seg
    return ""


def is_distinctive_company(name: str, dictionary: set[str]) -> bool:
    """Is `name` distinctive enough that finding it in prose means something?

    Multi-token names are distinctive as a PHRASE even when every component is an
    ordinary word ('Anchor Point'), matching the tier split in gen_pii_denylist. A
    single token has to clear the shared classifier: ordinary English words, and
    anything under four characters, are not evidence of anything.

    The cost is a real false negative: a genuinely terminal company whose name is an
    everyday word will never be surfaced by `sync`. That direction is the cheap one --
    `sync` is a preview whose candidates a human triages, so a missed candidate costs
    one manual withdrawal while a false candidate costs a live todo.
    """
    tokens = [t for t in re.split(r"[^A-Za-z0-9.]+", name) if t]
    return len(tokens) > 1 or (len(tokens) == 1 and is_distinctive_single(tokens[0], dictionary))


def cmd_sync(todos_path: Path, pipeline_path: Path, apply: bool = False) -> None:
    """Report (default) or withdraw (--apply) Active todos for terminal companies.

    PREVIEW BY DEFAULT, deliberately. Company-name matching against the task column
    cannot tell an opportunity todo from a todo that merely names the company, and on
    real data the difference is most of the result. Measured 2026-08-14 against the
    owner's live files: 31 candidates, of which roughly 4 were genuine. The rest were

      * name collisions with ordinary English (a company literally named after a common
        verb matched every todo using that verb),
      * live work matched through a shared channel or marketplace name,
      * relationship follow-ups ("Follow up: Casey Doe"), which outlive the opportunity
        by design and are the category the owner most wants preserved,
      * infra and learning todos that name-drop a company in the task text.

    Deciding which is which is judgment, so it belongs to the caller (a skill pass or
    the owner), not to a regex here. This command's job is to find candidates and report
    them honestly. `--apply` writes; bare `sync` never touches the file.

    A candidate needs two pieces of evidence, added 2026-09-14 after the same
    measurement on the live files returned 27 candidates of which ~6 were genuine:

      1. The company name must be DISTINCTIVE (is_distinctive_company). A single-token
         name that is an ordinary English word, or shorter than four characters, matched
         prose rather than a company. Names that fail this are reported in
         `skipped_companies`, so the exclusion is visible rather than silent.
      2. The name must appear in the todo's SUBJECT (todo_subject), not anywhere in the
         task text. Infra, learning and reflection todos cite companies in their body
         clause -- origin notes, REOPEN gates, parentheticals -- and those citations are
         not opportunity threads.
    """
    today_str = todo_read.logical_today().strftime("%Y-%m-%d")

    pipeline_content = read_file(pipeline_path)
    if not pipeline_content:
        out_ok("sync", "Pipeline file not found — skipping sync", withdrawn=0)
        return

    def _stage_rows(section: str | None):
        """Yield (company, stage) for every data row in a pipeline section."""
        if not section:
            return
        for line in section.splitlines():
            if (not line.startswith("|")
                    or line.startswith("| Company")
                    or re.match(r"^\|\s*:?-+", line)):
                continue
            cols = parse_cols(line)
            if len(cols) >= 3 and cols[0]:
                yield cols[0], cols[2]

    archived_match = re.search(r"^## Archived.*?\n(.*?)(?=^## |\Z)", pipeline_content,
                              re.DOTALL | re.MULTILINE)
    active_match = re.search(r"^## Active Pipeline.*?\n(.*?)(?=^## |\Z)",
                             pipeline_content, re.DOTALL | re.MULTILINE)
    archived_section = archived_match.group(1) if archived_match else None
    active_section = active_match.group(1) if active_match else None

    # Companies with a LIVE (non-terminal) row anywhere are never terminal, even if a
    # stale row elsewhere says otherwise. A company can legitimately appear twice (an
    # old withdrawn application plus a current live loop); the live row wins.
    # Origin: 2026-08-08, a stale duplicate row mass-withdrew 18 todos.
    live: set[str] = {
        company.lower()
        for company, stage in _stage_rows(active_section)
        if not is_terminal_stage(stage)
    }

    # Terminal companies come from BOTH sections. Archiving is the tidy path, but a row
    # closed in place with a descriptive stage ("Closed - they passed") is just as
    # terminal, and on 2026-08-14 that was 30 of them on the live pipeline — every one
    # invisible to this command while it used an exact-match stage set.
    seen: set[str] = set()
    terminal: list[tuple[str, str]] = []
    for company, stage in (*_stage_rows(archived_section), *_stage_rows(active_section)):
        key = company.lower()
        if key in live or key in seen or not is_terminal_stage(stage):
            continue
        seen.add(key)
        terminal.append((company, stage))

    if not terminal:
        out_ok("sync", "No terminal-stage companies in the pipeline", withdrawn=0)
        return

    # Drop company names too weak to be evidence (see is_distinctive_company). Reported,
    # not silently dropped: an unexplained absence reads as a broken command.
    dictionary = load_dictionary()
    skipped: list[str] = []
    distinctive: list[tuple[str, str]] = []
    for company, stage in terminal:
        if is_distinctive_company(company, dictionary):
            distinctive.append((company, stage))
        else:
            skipped.append(company)
    terminal = distinctive

    if not terminal:
        out_ok("sync", "No terminal-stage companies with a distinctive name",
               withdrawn=0, candidates=[], skipped_companies=skipped)
        return

    content, lines = load_todos(todos_path)

    act_start, act_end = find_section(lines, "## Active")
    if act_start == -1:
        out_error("Could not find ## Active section in job-todos.md")

    to_withdraw: list[tuple[int, list[str], str, str]] = []
    for i in range(act_start, act_end):
        if not is_data_row(lines[i]):
            continue
        cols = parse_cols(lines[i])
        # Skip rows already marked terminal
        if len(cols) >= 4 and is_closed_todo_status(cols[3]):
            continue
        # Match the SUBJECT of the TASK column only, on a word boundary. Matching the
        # joined row meant a todo that merely name-dropped the company in its Notes
        # ("reuse the Acme case format") was withdrawn along with it; matching the whole
        # task column meant the same thing for a company cited in the body clause.
        task_text = todo_subject(cols[0])
        for company, stage in terminal:
            if re.search(rf"\b{re.escape(company)}\b", task_text, re.IGNORECASE):
                to_withdraw.append((i, cols, company, stage))
                break

    if not to_withdraw:
        out_ok("sync", "No active todos matched terminal pipeline companies",
               withdrawn=0, candidates=[], skipped_companies=skipped)
        return

    candidates = [
        {"task": cols[0], "priority": cols[1] if len(cols) > 1 else "Med",
         "company": company, "stage": stage}
        for _, cols, company, stage in to_withdraw
    ]

    if not apply:
        out_ok(
            "sync",
            f"{len(candidates)} candidate(s) found — NOTHING WRITTEN. "
            f"Review, then re-run with --apply to withdraw.",
            withdrawn=0, candidates=candidates, applied=False,
            skipped_companies=skipped,
        )
        return

    # Build completed rows
    completed_rows = []
    notices = []
    for _, cols, company, stage in to_withdraw:
        task = cols[0]
        priority = cols[1] if len(cols) > 1 else "Med"
        notes = " | ".join(cols[4:]) if len(cols) > 4 else "—"
        auto_note = f"Auto-withdrawn {today_str} — {company} pipeline entry marked {stage}"
        full_notes = auto_note if notes in ("—", "") else f"{notes} | {auto_note}"
        completed_rows.append(fmt_completed(task, priority, f"Withdrawn {today_str}", full_notes))
        notices.append(f"{company} ({stage})")

    # Remove from Active in reverse order
    for idx, _, _, _ in reversed(to_withdraw):
        lines.pop(idx)

    for row in completed_rows:
        insert_into_completed(lines, row)

    save_lines(todos_path, lines, content)

    n = len(to_withdraw)
    companies = list(dict.fromkeys(c for _, _, c, _ in to_withdraw))  # deduped, ordered
    out_ok("sync", f"{n} to-do(s) auto-withdrawn — {'; '.join(dict.fromkeys(notices))}",
           withdrawn=n, companies=companies)


def cmd_list(args: list[str], todos_path: Path) -> None:
    """Print Active + Completed todos as structured JSON, with optional filters.

    Exists to verify a mutation landed without grepping the raw markdown file
    (an errored/mistyped subcommand's empty grep output is UNKNOWN, not ABSENT —
    see memory/feedback_verify_mutation_via_raw_file_not_tool_subcommand.md).
    """
    status_filter = None
    grep_filter = None
    i = 0
    while i < len(args):
        if args[i] == "--status" and i + 1 < len(args):
            status_filter = args[i + 1]
            i += 2
        elif args[i] == "--grep" and i + 1 < len(args):
            grep_filter = args[i + 1].lower()
            i += 2
        else:
            i += 1

    content, lines = load_todos(todos_path)
    entries: list[dict] = []

    # No guard on a missing section: find_section returns (-1, -1) and range(-1, -1)
    # is empty, so an absent ## Active or ## Completed simply contributes no entries.
    act_start, act_end = find_section(lines, "## Active")
    for i in range(act_start, act_end):
        if not is_data_row(lines[i]):
            continue
        cols = parse_cols(lines[i])
        # Filter separator-row noise (project convention: e.get("task") != "---").
        if not cols or not cols[0] or cols[0] == "---":
            continue
        entries.append({
            "section": "Active",
            "task": cols[0],
            "priority": cols[1] if len(cols) > 1 else "",
            "due": cols[2] if len(cols) > 2 else "",
            "status": cols[3] if len(cols) > 3 else "",
            "notes": " | ".join(cols[4:]) if len(cols) > 4 else "—",
        })

    comp_start, comp_end = find_section(lines, "## Completed")
    for i in range(comp_start, comp_end):
        if not is_data_row(lines[i]):
            continue
        cols = parse_cols(lines[i])
        if not cols or not cols[0] or cols[0] == "---":
            continue
        completed = cols[2] if len(cols) > 2 else ""
        status = "Withdrawn" if completed.lower().startswith("withdrawn") else "Done"
        # Some Completed rows have drifted to 5 columns (a stray Active-shaped row
        # migrated without reflow) — join everything past col 3 so trailing notes
        # text a --grep filter relies on isn't silently dropped.
        notes = " | ".join(cols[3:]) if len(cols) > 3 else "—"
        entries.append({
            "section": "Completed",
            "task": cols[0],
            "priority": cols[1] if len(cols) > 1 else "",
            "due": completed,
            "status": status,
            "notes": notes,
        })

    if status_filter:
        entries = [e for e in entries if e["status"].lower() == status_filter.lower()]
    if grep_filter:
        entries = [
            e for e in entries
            if grep_filter in e["task"].lower() or grep_filter in e["notes"].lower()
        ]

    out_ok("list", f"{len(entries)} todo(s)", count=len(entries), entries=entries)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def cmd_audit(todos_path: Path) -> None:
    """Report rows whose physical section disagrees with their status column. READ-ONLY.

    Exists because this class of damage is otherwise found by accident: the rows are
    invisible to `done`/`update` and to a human reading the Active list, while
    todos_summary.py still counts them. Reports line numbers so a hand-repair is
    possible, and never writes -- disposition (done vs withdraw vs move back to Active)
    is a judgment call that belongs to the caller.
    """
    _, lines = load_todos(todos_path)
    misfiled = find_misfiled(lines)
    rows = [
        {
            "line": i + 1,
            "task": cols[0],
            # find_misfiled() only returns rows is_misfiled_row() accepted, which
            # requires at least 4 columns, so these indexes always exist.
            "priority": cols[1],
            "due": cols[2],
            "status": cols[3],
        }
        for i, cols in misfiled
    ]
    summary = (
        f"{len(rows)} misfiled row(s): under ## Completed but still un-finished"
        if rows else "No misfiled rows — every row's section agrees with its status"
    )
    out_ok("audit", summary, misfiled_count=len(rows), misfiled=rows)


# The subcommands that take real --flags, and which. Every other subcommand is
# positional-only. tools/check_todo_write_kwargs.py (a Bash guard) keeps its own copy of
# the keys, because a hook must not import this module; test_check_todo_write_kwargs pins
# the two together so a new flag-taking subcommand cannot be blocked by a stale guard
# (review 4.F1, 2026-10-30: `rotate` was).
SUBCOMMAND_FLAGS = {
    "list": {"--status", "--grep"},
    "sync": {"--apply"},
    "update": set(UPDATE_FIELD_FLAGS),
    "rotate": set(ROTATE_FLAGS),
}


def main() -> None:
    # Extract --repo-root from anywhere in argv so it works before or after the command
    argv = sys.argv[1:]
    repo_root = Path.cwd()
    filtered = []
    i = 0
    while i < len(argv):
        if argv[i] == "--repo-root" and i + 1 < len(argv):
            repo_root = Path(argv[i + 1])
            i += 2
        else:
            filtered.append(argv[i])
            i += 1

    if not filtered:
        out_error("Usage: todo_write.py <add|update|done|rotate|withdraw|supersede|clear|sync|list> [args...]")

    cmd = filtered[0].lower()
    extra_args = filtered[1:]

    # Reject unknown --flags before they silently slot into wrong columns.
    # todo_write.py is positional-only; the only flag is --repo-root (handled above).
    # A BARE "--" (or "-") is allowed: cmd_add treats it as a "use default"
    # placeholder for an omitted priority/due/notes. Reject only "--word" kwarg-style
    # flags (len > 2), not the bare placeholder — otherwise cmd_add's documented "--"
    # sentinel is unreachable (the contradiction that made /todo's "--" instruction
    # fail, 2026-06-06).
    # Per memory/feedback_atomic_script_positional_args.md (script-tier promotion 2026-05-21).
    # `list` is the one query subcommand and takes real --flags (--status, --grep).
    # `sync` takes --apply: it previews by default and only writes when asked.
    # `update` is partial-field by design: naming the field is the whole point, and a
    # positional form would need sentinel placeholders for every column you are NOT
    # changing, which reintroduces exactly the retyping this verb exists to delete.
    allowed_flags = SUBCOMMAND_FLAGS.get(cmd, set())
    unknown_flags = [
        a for a in filtered if a.startswith("--") and len(a) > 2 and a not in allowed_flags
    ]
    if unknown_flags:
        out_error(
            f"Unknown flag(s): {', '.join(unknown_flags)}. "
            "todo_write.py is positional-only — pass bare values, not --flag names "
            "(except `list`, which takes --status/--grep). "
            "Put every TASK, NOTES, FRAGMENT and SUBSTRING in by file: \"$(cat -- <file:text>)\" with the path outside_text.py value-path prints. "
            "Usage: add TASK [PRIORITY] [DUE] [NOTES]  |  "
            "update FRAGMENT [--task|--priority|--due|--notes|--notes-append|--notes-prepend] X  |  "
            "done FRAGMENT  |  rotate FRAGMENT --due D [...]  |  withdraw FRAGMENT  |  supersede PREFIX  |  clear  |  sync  |  "
            "list [--status STATUS] [--grep SUBSTRING]  |  audit  |  --repo-root PATH (anywhere)"
        )

    todos_path = repo_root / TODOS_FILE
    pipeline_path = repo_root / PIPELINE_FILE

    with contextlib.ExitStack() as held:
        if cmd not in READ_ONLY:
            try:
                held.enter_context(file_lock(todos_path, timeout=LOCK_TIMEOUT))
            except OSError as exc:   # LockTimeout is one
                out_error(f"{todos_path} could not be locked, nothing was written ({exc})",
                          reason="not_locked")
        if cmd == "add":
            cmd_add(extra_args, todos_path)
        elif cmd == "done":
            cmd_done(extra_args, todos_path)
        elif cmd == "rotate":
            cmd_rotate(extra_args, todos_path)
        elif cmd == "withdraw":
            cmd_withdraw(extra_args, todos_path)
        elif cmd == "update":
            cmd_update(extra_args, todos_path)
        elif cmd == "supersede":
            cmd_supersede(extra_args, todos_path)
        elif cmd == "clear":
            cmd_clear(todos_path)
        elif cmd == "sync":
            cmd_sync(todos_path, pipeline_path, apply="--apply" in extra_args)
        elif cmd == "list":
            cmd_list(extra_args, todos_path)
        elif cmd == "audit":
            cmd_audit(todos_path)
        else:
            out_error(f"Unknown command: {cmd}. Use: add, update, done, rotate, withdraw, supersede, clear, sync, list, audit")


if __name__ == "__main__":
    main()
