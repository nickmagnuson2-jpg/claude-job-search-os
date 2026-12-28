#!/usr/bin/env python3
"""md_table.py — shared mechanism for the atomic markdown-table writers.

Until 2026-10-21 these helpers were copied into up to eleven tools (pipe_write,
networking_write, act_apply, remember_apply, todo_write, personal_todo_write,
person_write, my_world_synthesis, granola_save, living_log_append,
migrate_todos_column_drift). Each group of identical copies lives here once. Three
differences from what they replaced: table_insert_pos takes the caller's is_data_row as
a fourth argument; safe_cell is todo_write's former _safe_cell; and write_atomic creates
a missing parent folder, which the copies in todo_write, personal_todo_write,
granola_save and living_log_append did not.

MECHANISM ONLY. What counts as a data row (which header names to skip) is each
writer's policy, so `table_insert_pos` takes the caller's `is_data_row`. Variants
that differ on purpose stay in their own files: the todo writers read with a
narrower error catch, match section headers exactly rather than by regex, and
emit errors without a code.
"""
import argparse
import contextlib
import json
import os
import re
import sys
from pathlib import Path


def read_file(path: Path) -> str:
    """File contents, or "" when the file cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError):
        return ""


def read_file_narrow(path: Path) -> str:
    """File contents, or "" when the file is missing or not permitted.

    Narrower than read_file on purpose: any other OSError (the path is a folder,
    a device error) raises instead of reading as an empty file."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError):
        return ""


def require_text(root: Path, rel: str, *, optional: bool = False) -> str:
    """The text of the data file `rel` under `root`, for a reader that reports counts.

    A file that is missing, empty, unreadable or cut off before its table is reported by name
    through out_error, so it is never shown as a count of zero. A table without rows is a real
    zero. `optional` is for a second file that a new user does
    not have yet: only then a missing one reads as "", and the caller names it."""
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8")
    except FileNotFoundError:
        if optional:
            return ""
        out_error(f"no file yet: {rel}", "no_file")
    except (OSError, UnicodeError) as e:
        out_error(f"{rel} cannot be read: {type(e).__name__}", "unreadable_file")
    if not text.strip():
        out_error(f"{rel} exists but is empty", "empty_file")
    if not any(line.startswith("|") for line in text.splitlines()):  # the parsers' own rule, no strip
        out_error(f"{rel} exists but holds no table", "no_table")
    return text


def write_atomic(path: Path, content: str) -> None:
    """Write via a sibling temp file and an atomic rename, creating the folder if needed.

    Raises OSError on failure, after removing its temp file. Callers depend on the raise:
    networking_write undoes a capture link and remember_apply isolates one note's
    failure from the rest of its batch. A CLI writer with no handler of its own calls
    write_atomic_or_exit instead.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass  # never written, or already gone: the original error is the one to raise
        raise


def write_atomic_or_exit(path: Path, content: str, **extra) -> None:
    """write_atomic for a CLI writer: an OSError (a read-only data/ dir, a full disk)
    becomes the JSON error the writer promises on stdout, code write_failed, exit 1,
    instead of a traceback (1495.F1, 2026-11-26).

    The message names only `path`: this call cannot know what the caller saved before
    it. A caller that writes several files passes that in `extra` (granola_save sends
    written=[...]), and the extra fields go into the error JSON (Codex 1.F1 on 55ec0274).
    """
    try:
        write_atomic(path, content)
    except OSError as exc:
        out_error(f"{path} could not be written ({exc})",
                  "write_failed", path=str(path), **extra)


@contextlib.contextmanager
def writer_lock(path: Path, error=None):
    """Hold the file's lock (inbox_lock) from the read to the write of a tool that replaces
    the whole file. Two such tools at the same moment both read the same text, and the second
    write dropped what the first had stored and reported (2026-12-28: 28 of 30 pipe_write adds
    answered ok, 24 rows were in the file).

    A lock that is not free in JOBSEARCH_LOCK_TIMEOUT seconds (default 30) is refused and the
    body does not run: with the JSON error `locked` and exit 1, or, when `error` is given, by
    raising error(message), for a caller with an error answer of its own."""
    from inbox_lock import file_lock   # same folder; only the writers need it
    with contextlib.ExitStack() as held:   # so an OSError of the body is not caught here
        try:
            held.enter_context(file_lock(
                path, timeout=float(os.environ.get("JOBSEARCH_LOCK_TIMEOUT", "30"))))
        except OSError as exc:   # LockTimeout is one
            message = f"{path} is locked, nothing was written; run the command again ({exc})"
            if error is None:
                out_error(message, "locked")
            raise error(message) from exc
        yield


def load_lines(path: Path) -> tuple[str, list[str]]:
    """(content, lines without line endings), or the file_not_found error JSON and exit 1."""
    content = read_file(path)
    if not content:
        out_error(f"File not found or empty: {path}", "file_not_found")
    lines = [ln.rstrip("\n").rstrip("\r") for ln in content.splitlines(keepends=True)]
    return content, lines


def out_ok(action: str, summary: str, **extra) -> None:
    d = {"status": "ok", "action": action, "summary": summary}
    d.update(extra)
    print(json.dumps(d, ensure_ascii=False))


def file_holds(path: Path, text: str) -> bool:
    """Whether `text` is in the file as whole lines, read from disk after a write. A writer's
    `stored` field comes from here, so it never says stored because the write call returned."""
    return f"\n{text.strip(chr(10))}\n" in f"\n{read_file(path)}\n"


def out_error(message: str, code: str = "error", **extra) -> None:
    d = {"status": "error", "message": message, "code": code}
    d.update(extra)
    print(json.dumps(d, ensure_ascii=False))
    sys.exit(1)


class JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser whose usage errors print only the error JSON, on stdout.

    A stock argparse rejection writes only to stderr, so a caller parsing stdout got
    an empty string and a JSONDecodeError that hid the real usage message (96 fires
    on pipe_write.py alone, 2026-06 to 2026-10). 5f22a203 added the JSON and kept the
    stock stderr text; that text still broke the common `2>&1 | python3 -c json.load`
    pattern with the same JSONDecodeError (S6 triage, 2026-11-25), so stderr is now
    empty. The JSON message carries the usage line. Exit code stays 2. Subparsers
    inherit the class from add_subparsers().
    """

    def error(self, message: str) -> None:
        print(json.dumps({"status": "error", "code": "usage",
                          "message": f"{message}. {self.format_usage().strip()}"},
                         ensure_ascii=False))
        sys.exit(2)


def safe_cell(s: str) -> str:
    """Turn a literal "|" into "/" so a value cannot split its row into extra columns
    (the cause of the 2026-07 job-todos.md column drift)."""
    return s.replace("|", "/") if s else s


def merge_notes(current: str, prepend: str | None = None, append: str | None = None) -> str:
    """A Notes cell with text added at either end. "" and "—" count as empty.

    Both ends apply when both are given. todo_write's inline copy built the append from
    the ORIGINAL notes, so `--notes-prepend A --notes-append B` silently dropped A.
    """
    notes = "" if current.strip() in ("", "—") else current
    if prepend:
        notes = f"{prepend} {notes}".strip()
    if append:
        notes = f"{notes} {append}".strip()
    return notes


def is_sep_row(line: str) -> bool:
    return bool(re.match(r"^\s*\|[-: |]+\|\s*$", line))


def parse_cols(line: str) -> list:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def find_section(lines: list, pattern: str) -> tuple:
    """Find the section whose header matches a regex. Returns (start_idx, end_idx),
    end exclusive, or (-1, -1)."""
    start = -1
    for i, line in enumerate(lines):
        if re.match(pattern, line, re.I):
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


def table_insert_pos(lines: list, sec_start: int, sec_end: int, is_data_row) -> int:
    """Index at which to insert a new row: after the last data row, else after the
    separator, else after the first pipe row, else at the section end."""
    last = -1
    for i in range(sec_start, sec_end):
        if is_data_row(lines[i]):
            last = i
    if last != -1:
        return last + 1
    for i in range(sec_start, sec_end):
        if lines[i].startswith("|") and "---" in lines[i]:
            return i + 1
    for i in range(sec_start, sec_end):
        if lines[i].startswith("|"):
            return i + 1
    return sec_end
