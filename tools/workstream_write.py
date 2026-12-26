#!/usr/bin/env python3
"""workstream_write.py -- append a dated section to a workstream file, with the time read from
the clock by this script, never typed.

    add-section FILE --title TITLE (--body-file PATH | --body TEXT | --body-file -)
    add-next    FILE --action TEXT --done-when TEXT
    done        FILE --item ID (--commit SHA | --ruling Q<n>)   |   done FILE --list
    set-field   FILE --field NAME --value TEXT
    archive     FILE (--reason TEXT [--folded-into SLUG] | --before YYYY-MM-DD)

add-section writes, at the end of FILE:

    ## YYYY-MM-DD HH:MM by `date` | TITLE
    <body>

WHY (C3, output/overnight-112126/DECISIONS.md; rule feedback_log_timestamps_from_date_not_estimates):
a typed time in a log heading drifted 35 min on 2026-11-21 (hooks.md, "18:12" written at 18:47),
and briefs and check-ins carried "~15:20" and "21:1x" stamps. Here the time has no input slot:
the CLI takes no time argument, the title may not start with a date or time, and the body may
not carry a dated heading of its own.

APPEND ONLY, for add-section (the add-only rule for workstream files, orchestration.md
2026-11-21 17:26): add-section never rewrites or reorders the file (it reads it only for
its checks and its last byte). It takes inbox_lock.file_lock on FILE (so
two writer calls serialize) and appends with one O_APPEND write, the same primitive `cat >>`
uses, so a lock-unaware `cat >>` running at the same moment is never lost. A whole-file
read-modify-write could drop it.

ADD-NEXT appends one {"date", "action", "done_when"} item to the ```json next block under the
header table. The date is today's, from the clock: workstream_state refuses an item dated after
today, and an item dated before today is already stale, so there is no --date. The file is
parsed by workstream_state's own reader (imported, never copied, so the writer and the check
that failed S3's suite on 2026-11-23 cannot disagree); a block that is already invalid is
refused rather than appended to. The item is inserted as text just before the list's closing
`]`: no existing item is re-serialized, reordered or touched, and the result is re-parsed and
checked to equal the old items plus the new one, with every original byte still in place. The
read-modify-write runs under inbox_lock.atomic_update, which retries when a lock-unaware writer
(a `cat >>`) changes the file mid-transform.

DONE (P11, owner 2026-12-20) closes a next item, and only with proof: a commit that is on local
main, or an owner ruling with a `resolved` event in the decision queue. It appends a closing
entry, {"date", "closes", "by"}, to the same next block, the way add-next appends an item; the
item it closes is never rewritten, moved or removed. A LESSON-FIX item (parse_lesson_fix, the one
definition of its form) closes with --commit only when the test it names passes in the main
checkout's working tree, which can hold uncommitted edits, passes at that commit and fails at the
commit's first parent (lesson_fix_problems). `closes` is item_id() of the item, which
`done FILE --list` and add-next print. The form is defined here once (CLOSE_KEYS, walk_next)
and workstream_state's reader calls it. The proof shows that the commit or ruling exists, not
that it did the work; for a LESSON-FIX item the test is the evidence for that.

WRITE_STATE_BLOCK (single-writer-1205, no CLI: workstream_state.render calls it) replaces the
generated STATE-BLOCK. It is a whole-file read and replace under the same file_lock, as render
did before it moved here, so lock-aware writers serialize with it; a lock-unaware `cat >>`
landing between its read and its replace would be lost, as it was in render.

SET-FIELD (L3, swarm 120226) replaces the value of ONE existing row of the header table (the
first `| Field | Value |` table, read by workstream_state.read_header, imported). Header rows had
no writer: on 2026-12-02 the org applied the knowledge-base header's Probe row by hand. It
refuses a field the table does not already have (creating a row is a registry decision), a
field with two rows, and a value with a line break; a pipe in the value is written as a backslash-escaped pipe. Only
that one line changes: the result is re-parsed and checked to differ from the old text in that
line alone, with the row reading back as the value given. A row inside the STATE-BLOCK is never
read or touched (read_header blanks it). Runs under inbox_lock.atomic_update.

Scope: FILE must already exist, end in .md, and sit in a directory named data/workstreams.
Creating a workstream is a registry decision, not a log entry: it has its own subcommand.

CREATE (Nick 2026-12-04: "make sure that all of these things are being written by scripts and
not being handwritten") writes a NEW file with the full backlog header, a PROBE line and a json
next block, after workstream_state.check_workstream accepts the rendered text; O_EXCL, never
overwrites. ARCHIVE moves a TERMINAL or PARKED workstream (or one --folded-into another) to
data/workstreams/archive/, appends the reason to archive/_archived.jsonl and drops the slug
from backlog-exempt.json. ARCHIVE --before YYYY-MM-DD moves only the old entries of a live
file (archive_before); launch_swarm.py runs it on orchestration.md. Before these existed, workstreams were written with Write and
retired with mv.

Output: JSON. ok -> {"status": "ok", "file", "heading", "bytes"} exit 0;
error -> {"status": "error", "code", "message"} exit 1 (usage errors exit 2 via argparse).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inbox_lock import ConcurrentModification, LockTimeout, atomic_update, file_lock  # noqa: E402
import workstream_state as _ws  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

# The workstream_state names add-next and the exempt refusal reuse. Private ones by org f1's ruling (2026-11-23), so
# no other branch touches workstream_state.py; test_every_workstream_state_name_the_writer_
# imports_still_exists fails by name if one is renamed.
STATE_NAMES = ("_visible_lines", "read_header", "_read_next", "NEXT_FENCE", "MIN_ACTION",
               "load_exemptions", "ExemptFileError", "EXEMPT_FILE", "next_due_date",
               "_splice", "_atomic_write")

HEADING_FMT = "## {stamp} by `date` | {title}"
STAMP_FMT = "%Y-%m-%d %H:%M"
LOCK_TIMEOUT_S = 30
# A body line that would read as a dated section heading of its own.
DATED_HEADING = re.compile(r"^[ \t]*##[ \t]+\d{4}-\d{2}-\d{2}")
# A title that starts with a date or a time is a typed stamp in another slot.
TYPED_STAMP = re.compile(r"^\s*(?:~\s*)?(?:\d{4}-\d{2}-\d{2}|\d{1,2}:\d)")


class WriteError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# --- the closing entry: its one definition (workstream_state's reader calls these) ----------
CLOSE_KEYS = {"date", "closes", "by"}
CLOSED_BY = re.compile(r"commit [0-9a-f]{40}|RULING Q[1-9]\d*")
COMMIT_ARG = re.compile(r"[0-9a-fA-F]{7,40}")
RULING_ARG = re.compile(r"Q[1-9]\d*")
ITEM_ID_LEN = 12


def item_id(item: dict) -> str:
    """The name a closing entry uses for an item: a hash of its content, so it does not change
    when items are added. ASCII JSON, so a lone surrogate in the text cannot fail to encode."""
    text = json.dumps(item, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:ITEM_ID_LEN]


def is_close(item) -> bool:
    return isinstance(item, dict) and "closes" in item


def walk_next(items: list) -> tuple[list, dict]:
    """(open items, {index: reason} for bad closing entries), read in block order: an entry
    closes the items before it with its id, so the same item added again later is open."""
    still_open, seen, bad = [], set(), {}
    for n, item in enumerate(items):
        if not is_close(item):
            if isinstance(item, dict):
                still_open.append(item)
                seen.add(item_id(item))
            continue
        target, by = item["closes"], item.get("by")
        if set(item) != CLOSE_KEYS:
            bad[n] = "a closing entry holds exactly date, closes and by"
        elif not isinstance(by, str) or not CLOSED_BY.fullmatch(by):
            bad[n] = f"by {by!r} is not 'commit <full sha>' or 'RULING Q<n>'"
        elif not isinstance(target, str) or target not in seen:
            bad[n] = f"closes {target!r} names no item before it"
        elif all(item_id(i) != target for i in still_open):
            bad[n] = f"closes {target!r}, which is already closed"
        else:
            still_open = [i for i in still_open if item_id(i) != target]
    return still_open, bad


def open_items(items: list) -> list:
    return walk_next(items)[0]


def newest_item_date(items: list) -> str:
    """The newest date of a valid block's items, closed ones included and closing entries not.
    The stale-next refusal and the suite's check both call this. If a closed item stopped
    counting, closing the newest item would make both fail."""
    return max(i["date"] for i in items if not is_close(i))


# --- the LESSON-FIX item: its one definition (the weekly scan imports these) -----------------
# An ordinary item may start with the words ("Lesson-fix the scan"); the number or colon makes the form.
LESSON_FIX_START = re.compile(r"\s*LESSON-FIX\s*[\d:#]", re.IGNORECASE)
LESSON_FIX = re.compile(r"LESSON-FIX ([1-9]\d*): (tools/(?:\w[\w-]*/)*\w[\w-]*\.py) \[rules: ([a-z0-9_]+\.md(?:, [a-z0-9_]+\.md)*)\] "
                        r"(?:\[reopens ([0-9a-f]{12})\] )?\S.*", re.DOTALL)
TEST_ID = re.compile(r"tests/[^\s:]+\.py::(?:\w+::)?test\w*")
LESSON_FIX_FORM = ("action 'LESSON-FIX N: tools/<name>.py [rules: feedback_a.md, feedback_b.md] <text>' and one "
                   "test id (tests/<path>.py::test_<name>) in done_when")


def parse_lesson_fix(item: dict) -> dict | None:
    """{number, file, rules, reopens, test} of a LESSON-FIX item, None for any other item, or
    WriteError for one that starts like a LESSON-FIX and does not hold the form."""
    action = str(item.get("action") or "")
    if not LESSON_FIX_START.match(action):
        return None
    m = LESSON_FIX.fullmatch(action)
    tests = TEST_ID.findall(str(item.get("done_when") or ""))
    if not m or len(tests) != 1:
        raise WriteError("bad_lesson_fix", f"a LESSON-FIX item has the form {LESSON_FIX_FORM}")
    return {"number": int(m.group(1)), "file": m.group(2), "rules": m.group(3).split(", "),
            "reopens": m.group(4), "test": tests[0]}


def lesson_fix_action(number: int, file: str, rules: list, text: str,
                      reopens: str | None = None) -> str:
    """The action text parse_lesson_fix reads."""
    again = f"[reopens {reopens}] " if reopens else ""
    return f"LESSON-FIX {number}: {file} [rules: {', '.join(rules)}] {again}{text}"


def closed_lesson_fixes(items: list) -> list:
    """The LESSON-FIX items a commit closed and no later item reopens, each parse_lesson_fix's
    dict plus id and closed (the date). One a ruling closed is left out: the owner dropped it."""
    fixes, closed = {}, []
    for item in items:
        if is_close(item):
            fix = fixes.get(item["closes"])
            if fix and item["by"].startswith("commit "):
                closed.append({**fix, "id": item["closes"], "closed": item["date"]})
        else:
            try:
                fix = parse_lesson_fix(item)
            except WriteError:      # typed by hand, so add_next never saw it: it cannot be matched
                continue
            if fix:
                fixes[item_id(item)] = fix
    reopened = {f["reopens"] for f in fixes.values()}
    return [c for c in closed if c["id"] not in reopened]


def _now() -> datetime:
    """The only source of the stamp. Tests replace this; the CLI has no way to."""
    return datetime.now().astimezone()


def check_target(path: Path) -> Path:
    if path.suffix != ".md":
        raise WriteError("not_markdown", f"{path} is not a .md file")
    resolved = path.resolve()
    if resolved.parent.name != "workstreams" or resolved.parent.parent.name != "data":
        raise WriteError("not_a_workstream",
                         f"{path} is not in a data/workstreams/ directory")
    if not resolved.is_file():
        raise WriteError("no_such_workstream",
                         f"{path} does not exist; creating a workstream is a registry "
                         "decision, not a log entry")
    return resolved


def check_title(title: str) -> str:
    title = title.strip()
    if not title:
        raise WriteError("empty_title", "--title is empty")
    if "\n" in title or "\r" in title:
        raise WriteError("multiline_title", "--title must be one line")
    if TYPED_STAMP.match(title):
        raise WriteError("typed_stamp_in_title",
                         f"--title starts with a typed date or time ({title[:20]!r}); the "
                         "heading's stamp comes from the clock, so leave it out")
    return title


def check_body(body: str) -> str:
    for n, line in enumerate(body.splitlines(), 1):
        if DATED_HEADING.match(line):
            raise WriteError("dated_heading_in_body",
                             f"body line {n} is a dated '## YYYY-MM-DD' heading; each dated "
                             "section is one add-section call")
    return body.strip("\n")


def render(title: str, body: str, now: datetime, blank_line: bool = False) -> tuple[str, str]:
    """(heading, block to append). The block opens with a blank line, like `cat >>` entries.
    blank_line puts one more between the heading and the body: the layout land_branch.py
    --verify-landed records have always had (an org session quotes them)."""
    heading = HEADING_FMT.format(stamp=now.strftime(STAMP_FMT), title=title)
    gap = "\n" if blank_line else ""
    block = f"\n{heading}\n{gap}{body}\n" if body else f"\n{heading}\n"
    return heading, block


def newest_next_date(text: str, today) -> str | None:
    """The newest item date in a VALID json next block, else None (no table, no block, or a
    block workstream_state refuses: those files are not this check's to judge). A closed item
    still counts and a closing entry never does, so `done` changes no file's answer."""
    header = _ws.read_header(text)
    if not header["table"]:
        return None
    items, reasons = _ws._read_next(_ws._visible_lines(text), header["end"], today)
    if reasons:
        return None
    return newest_item_date(items)


def stale_next_message(target, newest: str, today: str) -> str:
    return (f"the newest next item in {target} is dated {newest}, older than today ({today}): "
            f"run `tools/workstream_write.py add-next {target} --action ... --done-when ...` "
            "first")


def check_not_exempt(target: Path, today) -> None:
    """Refuse a dated section in a workstream listed in backlog-exempt.json after its cutover.

    2026-11-25 20:14: a section written this way into table-writers.md made workstream_state
    report a problem and broke every suite and the preflight for about 20 minutes. The list
    is read with workstream_state's own parser, so this writer and the check that fails the
    suite cannot disagree. A malformed list refuses (the suite fails on it anyway). A dated
    section ON the cutover day is allowed: the backlog check flags only headings after it.
    KNOWN GAP: a `cat >>` heading write bypasses this writer, and no hook reads the list
    (check_workstream_heading_time checks typed times and stale next items only); no fire
    recorded through that path (org 3e, 2026-11-26: reopen when it fires once)."""
    try:
        cutover, slugs = _ws.load_exemptions(target.parent)
    except _ws.ExemptFileError as e:
        raise WriteError("exempt_file_invalid", f"{e}; fix it before writing a dated "
                         "section") from None
    if cutover is not None and target.stem in slugs and today > cutover:
        raise WriteError("exempt_workstream",
                         f"{target.stem} is listed in {_ws.EXEMPT_FILE} (cutover {cutover}), "
                         "and a dated section after the cutover breaks the backlog check and "
                         "every suite. Fill its backlog header rows and remove the slug from "
                         f"{_ws.EXEMPT_FILE} first, or log in a non-exempt workstream")


def add_section(path: Path, title: str, body: str, *, blank_line: bool = False) -> dict:
    target = check_target(path)
    title = check_title(title)
    body = check_body(body)
    try:
        with file_lock(target, timeout=LOCK_TIMEOUT_S):
            now = _now()
            check_not_exempt(target, now.date())
            # STALE NEXT (owner ruling, 2026-11-23, codify #5): a dated section newer than the header's
            # newest next item is the shape that failed S3's 07:59 suite. Refused here because
            # this heading never appears in a command the guard could read.
            today = now.date().isoformat()
            # Midnight grace (L45): the due date comes from workstream_state.next_due_date,
            # the function the suite check uses, so the two cannot disagree.
            due = _ws.next_due_date(now.date(), now.strftime("%H:%M")).isoformat()
            newest = newest_next_date(target.read_text(encoding="utf-8"), now.date())
            if newest is not None and newest < due:
                raise WriteError("stale_next", stale_next_message(target, newest, today))
            # Stamped inside the lock, so sections from serialized writers stay in clock order.
            heading, block = render(title, body, now, blank_line)
            data = block.encode("utf-8")
            if target.stat().st_size and not _ends_with_newline(target):
                data = b"\n" + data
            fd = os.open(target, os.O_WRONLY | os.O_APPEND)
            try:
                written = os.write(fd, data)
            finally:
                os.close(fd)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    if written != len(data):
        raise WriteError("short_write", f"wrote {written} of {len(data)} bytes to {target}")
    return {"status": "ok", "file": str(target), "heading": heading, "bytes": written}


def write_state_block(path: Path, block: str) -> None:
    """Replace (or append) the generated STATE-BLOCK of one workstream file; the write
    workstream_state.render makes (single-writer-1205: this module writes every workstream
    file). Read and replace happen under the file's own lock, the one add-section and
    add-next take: without it a render that read before an add-section and wrote after it
    erased that section, which had already returned ok (MERGED item 7). The file's mode is
    kept. Raises workstream_state.MarkerError on a malformed marker pair and LockTimeout."""
    with file_lock(path, timeout=LOCK_TIMEOUT_S):
        text = path.read_text(encoding="utf-8")
        _ws._atomic_write(path, _ws._splice(text, block))


def _check_text(field: str, value: str) -> str:
    if len(value.strip()) < _ws.MIN_ACTION:
        raise WriteError(f"short_{field}",
                         f"--{field.replace('_', '-')} must be at least {_ws.MIN_ACTION} "
                         "characters" + (" stating the observable result that means done"
                                         if field == "done_when" else ""))
    return value


def _next_items(text: str, today) -> tuple[list, list]:
    """(visible lines, entries of the next block), or WriteError when it has no valid block."""
    header = _ws.read_header(text)
    if not header["table"]:
        raise WriteError("no_header_table", "no '| Field | Value |' header table, so there "
                         "is no next block to append to")
    lines = _ws._visible_lines(text)
    items, reasons = _ws._read_next(lines, header["end"], today)
    if reasons:
        raise WriteError("next_block_invalid", "the next block is already invalid, fix it "
                         "first: " + "; ".join(reasons))
    return lines, items


def _insert_item(text: str, item: dict, today) -> str:
    """`text` with `item` appended to its next block, or WriteError. Pure: no I/O."""
    lines, items = _next_items(text, today)
    start = next(i for i, ln in enumerate(lines) if ln.strip() == _ws.NEXT_FENCE)
    close = next(k for k in range(start + 1, len(lines)) if lines[k].strip() == "```")
    raw = text.splitlines(keepends=True)
    before, block, after = "".join(raw[:start + 1]), "".join(raw[start + 1:close]), \
        "".join(raw[close:])
    k = block.rindex("]")
    head = block[:k].rstrip()
    rendered = "\n".join("  " + ln for ln in
                         json.dumps(item, indent=2, ensure_ascii=False).splitlines())
    insertion = ",\n" + rendered
    new = before + head + insertion + block[len(head):] + after
    # Verify, never assume: same items plus one, and every original byte still in place.
    new_items, new_reasons = _ws._read_next(_ws._visible_lines(new),
                                            _ws.read_header(new)["end"], today)
    if new_reasons or new_items != items + [item] or new.replace(insertion, "", 1) != text:
        raise WriteError("insert_unverified", "the appended block did not re-parse to the "
                         "old items plus the new one; nothing was written: "
                         + "; ".join(new_reasons))
    return new


def add_next(path: Path, action: str, done_when: str) -> dict:
    target = check_target(path)
    action, done_when = _check_text("action", action), _check_text("done_when", done_when)
    seen = {}

    def transform(text: str) -> str:
        now = _now()
        item = {"date": now.date().isoformat(), "action": action, "done_when": done_when}
        parse_lesson_fix(item)      # add-only: a malformed one could never be corrected
        seen["item"] = item
        return _insert_item(text, item, now.date())

    try:
        res = atomic_update(target, transform, timeout=LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise WriteError("concurrent_modification", str(e)) from None
    return {"status": "ok", "file": str(target), "item": seen["item"],
            "id": item_id(seen["item"]), "attempts": res["attempts"]}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    """git in `root`, with GIT_* dropped: a GIT_DIR exported by a hook would override -C (the
    same rule as suite_record._git). A copy on purpose: a hook imports this module, and no tool
    that holds the rule is classified in check_guard_edit_approval.py. The guard-lane next item
    "one classified git helper that drops GIT_*" (orchestration.md, 2026-12-22) replaces it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          env=env)


def _commit_proof(root: Path, commit: str) -> str:
    """'commit <full sha>' for a commit on local main, or WriteError. Only a sha is taken: a
    branch name or HEAD moves, so it would not say later which commit closed the item."""
    if not COMMIT_ARG.fullmatch(commit):
        raise WriteError("bad_commit", f"--commit {commit!r} is not a sha of 7 to 40 hex digits")
    found = _git(root, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
    sha = found.stdout.strip()
    # startswith: git also resolves a branch NAMED like a short sha, and a tag object's own sha.
    if found.returncode != 0 or not sha.startswith(commit.lower()):
        raise WriteError("no_such_commit", f"--commit {commit} names no single commit in {root}")
    if _git(root, "merge-base", "--is-ancestor", sha,
            f"refs/heads/{_ws.MAIN_BRANCH}").returncode != 0:
        raise WriteError("commit_not_on_main", f"{sha} is not on local {_ws.MAIN_BRANCH}; close "
                         "the item after the branch lands")
    return f"commit {sha}"


def _ruling_proof(root: Path, ruling: str) -> str:
    """'RULING Q<n>' for a question the decision queue records as resolved, or WriteError."""
    if not RULING_ARG.fullmatch(ruling):
        raise WriteError("bad_ruling", f"--ruling {ruling!r} is not Q<n>")
    try:
        resolved = _ws.resolved_rulings(root)
    except _ws.QueueUnreadable as e:
        raise WriteError(e.code, str(e)) from None
    if ruling not in resolved:
        raise WriteError("ruling_not_resolved", f"{ruling} has no resolved event in the decision "
                         "queue; record the ruling with tools/decision_write.py first")
    return f"RULING {ruling}"


# promotion_schema decides what a passing test is. It runs in a subprocess because a guard hook
# imports this module, and an import of promotion_schema would have to be classified there.
EVIDENCE_CODE = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                 "import promotion_schema, workstream_write; "
                 "print(json.dumps(workstream_write.lesson_fix_problems("
                 "promotion_schema, Path(sys.argv[2]), *sys.argv[3:6])))")


def lesson_fix_problems(schema, root: Path, file: str, test: str, sha: str) -> list:
    """Why `test` does not show that commit `sha` fixed `file`; [] when it does. `schema` is the
    promotion_schema module. The test must pass its evidence check in `root` now, and must fail
    without the fix: a test that only names the file, or asserts nothing about it, passes there."""
    problems = schema._check_exit1_evidence(
        "LESSON-FIX", {"exit1_gate": file, "exit1_evidence": test}, root)
    if not problems:
        problems = [p for p in [_passes_without_fix(schema, root, test, sha)] if p]
    return problems


def _passes_without_fix(schema, root: Path, test: str, sha: str) -> str | None:
    """None when `test` passes at `sha` and fails at its first parent with `sha`'s test file, both
    in one scratch worktree; else the reason. Only a test that ran and failed counts: an error in
    collection or in a fixture would let any test beside a new import through. For a merge
    commit the first parent is main before the branch. A git step that fails raises."""
    def git(where: Path, *args: str) -> None:
        r = _git(where, *args)
        if r.returncode != 0:
            raise RuntimeError(f"git {args[0]} {args[-1]}: {r.stderr.strip()}")

    with tempfile.TemporaryDirectory(prefix="lesson-fix-") as d:
        wt = Path(d) / "wt"
        try:
            git(root, "worktree", "add", "-q", "--detach", str(wt), sha)
            verdict = schema._pytest_verdict(wt, test)
            if verdict:
                return f"at {sha[:12]}: {verdict}"
            git(wt, "checkout", "-q", "--detach", f"{sha}^1")
            git(wt, "checkout", "-q", sha, "--", test.split("::")[0])
            rc, out = schema._pytest(wt, "-q", test)
        finally:
            _git(root, "worktree", "remove", "--force", str(wt))
    before = f"at the first parent of {sha[:12]}"
    if rc == 0:
        return f"this test also passes without the fix ({before})"
    if rc == -1:
        return f"the test could not run {before} ({out[:120]})"
    if rc != 1 or "\nFAILED " not in out:      # a collection or fixture error is not a failure
        return (f"the test did not run {before} (pytest exit {rc}), so it did not fail there; "
                "use what the fix adds inside the test, not in an import or a fixture")
    return None


def _check_lesson_fix(root: Path, fix: dict, sha: str) -> None:
    """WriteError unless lesson_fix_problems finds none. A check that cannot answer refuses."""
    r = subprocess.run([sys.executable, "-c", EVIDENCE_CODE, str(Path(__file__).resolve().parent),
                        str(root), fix["file"], fix["test"], sha], capture_output=True, text=True)
    try:
        problems = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        problems = None
    if r.returncode != 0 or not isinstance(problems, list):
        problems = [f"the evidence check did not answer (exit {r.returncode}): "
                    f"{r.stderr.strip()[-300:]}"]
    if problems:
        raise WriteError("lesson_fix_not_proven", f"{fix['test']} does not prove the fix of "
                         f"{fix['file']} (read in the working tree of {root} and at the commit), so "
                         f"the item stays open: {'; '.join(problems)}. Give the commit that holds "
                         "the fix and a test that fails without it. Only if the owner dropped this "
                         "fix, close the item with that ruling (done --ruling): a later lesson no "
                         "longer reopens it. On a timeout, run this again later")


def done(path: Path, item: str, *, commit: str | None = None, ruling: str | None = None) -> dict:
    """Close the open next item whose id is `item`, by appending a closing entry."""
    target = check_target(path)
    if commit is None and ruling is None:
        raise WriteError("no_proof", "a next item closes only with --commit (a sha on main) or "
                         "--ruling (a resolved Q id)")
    if commit is not None and ruling is not None:
        raise WriteError("two_proofs", "give --commit or --ruling, not both")
    root = target.parents[2]
    by = _commit_proof(root, commit) if commit is not None else _ruling_proof(root, ruling)
    if commit is not None:      # before the lock: pytest takes seconds, and an id is its content
        text = target.read_text(encoding="utf-8")
        for i in open_items(_next_items(text, _now().date())[1]):
            fix = parse_lesson_fix(i) if item_id(i) == item else None
            if fix:
                _check_lesson_fix(main_checkout(root), fix, by.split()[1])
    seen = {}

    def transform(text: str) -> str:
        today = _now().date()
        items = _next_items(text, today)[1]
        hit = [i for i in open_items(items) if item_id(i) == item]
        if not hit:
            known = any(not is_close(i) and item_id(i) == item for i in items)
            raise WriteError("already_closed" if known else "no_such_item",
                             f"item {item} is already closed" if known else
                             f"no next item in {target} has the id {item!r}; `done {target} "
                             "--list` prints the ids")
        seen["item"] = hit[0]
        seen["entry"] = {"date": today.isoformat(), "closes": item, "by": by}
        return _insert_item(text, seen["entry"], today)

    try:
        res = atomic_update(target, transform, timeout=LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise WriteError("concurrent_modification", str(e)) from None
    return {"status": "ok", "file": str(target), "item": seen["item"], "entry": seen["entry"],
            "attempts": res["attempts"]}


def list_open(path: Path) -> dict:
    """The open next items with their ids. Reads only."""
    target = check_target(path)
    items = _next_items(target.read_text(encoding="utf-8"), _now().date())[1]
    return {"status": "ok", "file": str(target),
            "open": [{"id": item_id(i), **i} for i in open_items(items)]}


def _set_row(text: str, field: str, value: str) -> tuple[str, str]:
    """(new text, old value) with header row `field` set to `value`, or WriteError. Pure."""
    header = _ws.read_header(text)
    if not header["table"]:
        raise WriteError("no_header", "the file has no | Field | Value | header table")
    if field in header["duplicates"]:
        raise WriteError("duplicate_field", f"the header has more than one {field!r} row; "
                         "fix the table by hand first")
    if field not in header["rows"]:
        raise WriteError("unknown_field", f"the header has no {field!r} row (rows: "
                         f"{', '.join(header['rows'])}); adding a row is a registry decision")
    raw = text.splitlines(keepends=True)
    i = header["line"][field] - 1
    eol = "\n" if raw[i].endswith("\n") else ""
    cell = value.replace("|", "\\|")
    raw[i] = f"| **{field}** | {cell} |{eol}"
    new = "".join(raw)
    old_lines, new_lines = text.splitlines(), new.splitlines()
    changed = [k for k, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
    after = _ws.read_header(new)
    if (len(old_lines) != len(new_lines) or changed not in ([], [i])
            or after["rows"].get(field) != value or after["duplicates"]
            or set(after["rows"]) != set(header["rows"])):
        raise WriteError("set_unverified", "the edited table did not re-parse to the old rows "
                         "with only this value changed; nothing was written")
    return new, header["rows"][field]


def set_field(path: Path, field: str, value: str) -> dict:
    target = check_target(path)
    field = (field or "").strip()
    value = (value or "").strip()
    if not field:
        raise WriteError("empty_field", "--field is empty")
    if not value:
        raise WriteError("empty_value", "--value is empty")
    if "\n" in value or "\r" in value:
        raise WriteError("multiline_value", "a header value is one line")
    seen = {}

    def transform(text: str) -> str:
        new, old = _set_row(text, field, value)
        seen["old"] = old
        return new

    try:
        res = atomic_update(target, transform, timeout=LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise WriteError("concurrent_modification", str(e)) from None
    return {"status": "ok", "file": str(target), "field": field, "old": seen["old"],
            "new": value, "attempts": res["attempts"]}


SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ARCHIVE_DIR = "archive"
ARCHIVE_LOG = "_archived.jsonl"
CLOSED_STATUSES = ("TERMINAL", "PARKED")


def _one_line(name: str, value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise WriteError("empty_value", f"--{name} is empty")
    if "\n" in value or "\r" in value:
        raise WriteError("multiline_value", f"--{name} must be one line")
    return value


def _registry_dir(path: Path) -> Path:
    resolved = path.resolve()
    if resolved.name != "workstreams" or resolved.parent.name != "data":
        raise WriteError("not_a_registry", f"{path} is not a data/workstreams/ directory")
    if not resolved.is_dir():
        raise WriteError("no_such_registry", f"{path} does not exist")
    return resolved


def render_new(*, slug: str, title: str, purpose: str, category: str, probe_argv: list,
               probe_desc: str, gated_on: str, terminal: str, value: str, size: str,
               files: list, action: str, done_when: str, owner: str, blocker: str,
               today: str) -> str:
    """The full text of a new workstream file. Pure: no I/O."""
    def cell(s: str) -> str:
        return s.replace("|", "\\|")
    rows = [("Status", "ACTIVE"), ("Category", category), ("Opened", today),
            ("Last verified", today), ("Probe", probe_desc), ("Gated on", gated_on),
            ("Terminal condition", terminal), ("Owner", owner), ("Value", value),
            ("Size", size), ("Blocker", blocker),
            ("Files", ", ".join(f"`{f}`" for f in files))]
    table = "\n".join(f"| **{k}** | {cell(v)} |" for k, v in rows)
    nxt = json.dumps([{"date": today, "action": action, "done_when": done_when}],
                     indent=2, ensure_ascii=False)
    probe = json.dumps({"argv": probe_argv}, ensure_ascii=False)
    return (f"# Workstream: {title}\n\n"
            f"> Opened {today} by `tools/workstream_write.py create`. {purpose}\n\n"
            f"| Field | Value |\n|---|---|\n{table}\n\n"
            f"<!-- PROBE: {probe} -->\n\n"
            f"{_ws.NEXT_FENCE}\n{nxt}\n```\n")


def create(path: Path, *, title: str, purpose: str, category: str, probe_json: str,
           probe_desc: str, gated_on: str, terminal: str, value: str, size: str,
           files: list, action: str, done_when: str, owner: str = "unheld",
           blocker: str = "none") -> dict:
    """Write a NEW workstream file with a complete backlog header, or nothing.

    The rendered text is checked by workstream_state.check_workstream (imported, so the writer
    and the suite cannot disagree) before any byte is written; the file is opened O_EXCL, so an
    existing workstream is never overwritten. A slug already in the archive is refused too:
    reopening an archived workstream means moving it back, not starting a second history."""
    if path.suffix != ".md":
        raise WriteError("not_markdown", f"{path} is not a .md file")
    registry = _registry_dir(path.parent)
    slug = path.stem
    if not SLUG_RE.fullmatch(slug):
        raise WriteError("bad_slug", f"{slug!r} is not lowercase-hyphenated")
    target = registry / path.name
    if target.exists():
        raise WriteError("exists", f"{target} already exists")
    if (registry / ARCHIVE_DIR / path.name).exists():
        raise WriteError("archived", f"{slug} is in {ARCHIVE_DIR}/; move it back to reopen it")
    fields = {k: _one_line(k, v) for k, v in dict(
        title=title, purpose=purpose, category=category, probe_desc=probe_desc,
        gated_on=gated_on, terminal=terminal, value=value, size=size, action=action,
        done_when=done_when, owner=owner, blocker=blocker).items()}
    try:
        argv = json.loads(probe_json)
    except json.JSONDecodeError as e:
        raise WriteError("bad_probe", f"--probe-json is not JSON: {e}") from None
    if (not isinstance(argv, list) or not argv
            or not all(isinstance(a, str) and a for a in argv)):
        raise WriteError("bad_probe", "--probe-json must be a JSON list of non-empty strings")
    files = [_one_line("file", f) for f in files]
    if not files:
        raise WriteError("no_files", "give at least one --file")
    now = _now()
    text = render_new(slug=slug, probe_argv=argv, files=files,
                      today=now.date().isoformat(), **fields)
    check = _ws.check_workstream(slug, text, today=now.date(), root=registry.parent.parent,
                                 question_state=lambda q: None, branch_state=lambda b: None)
    if check["reasons"]:
        raise WriteError("invalid_workstream", "the registry check refuses the new file: "
                         + "; ".join(check["reasons"]))
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        raise WriteError("exists", f"{target} already exists") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return {"status": "ok", "file": str(target), "slug": slug, "bytes": len(text.encode())}


def _write_exempt(ef: Path, data: dict) -> None:
    """Replace backlog-exempt.json with `data` via a unique temp file in the same directory, so
    two writers never share a temp path. The caller holds the registry lock."""
    fd, tmp = tempfile.mkstemp(dir=ef.parent, prefix=ef.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, ef)


def archive(path: Path, reason: str, folded_into: str | None = None) -> dict:
    """Move a closed workstream to data/workstreams/archive/ and log why. Never deletes.

    Refused unless the header Status is TERMINAL or PARKED (set it with set-field first), or
    --folded-into names another workstream that is still live (not TERMINAL or PARKED) and now
    carries this one's work. The whole operation holds ONE registry lock (on backlog-exempt.json),
    so two archives serialize. Everything that can fail is done first: the exempt list is parsed
    and the log is opened before anything moves. The move is os.link (refuses an existing
    destination, so an archived file is never replaced) then unlink of the source; a crash
    between the two leaves a duplicate, never a loss. Then the slug leaves backlog-exempt.json
    (shrink-only) and the reason is appended to archive/_archived.jsonl.
    Codex review 2026-12-04 (output/analysis/120426-codex-verify-workstream-create-archive.md,
    F1-F4) found the earlier version's gaps: a closed fold target, log failure after the move,
    a shared temp path, and a check-then-rename race. Round 2 (…-r2.md) found two partial
    fixes: a headerless fold target, and an exempt list checked only as JSON. The list is now
    checked by workstream_state.load_exemptions itself."""
    target = check_target(path)
    reason = _one_line("reason", reason)
    registry = target.parent
    text = target.read_text(encoding="utf-8")
    status = _ws._header_status(_ws.read_header(text), text)
    if folded_into is not None:
        folded_into = _one_line("folded-into", folded_into)
        into = registry / f"{folded_into}.md"
        if folded_into == target.stem or not into.is_file():
            raise WriteError("no_such_workstream",
                             f"--folded-into {folded_into!r} is not another live workstream")
        into_text = into.read_text(encoding="utf-8")
        into_header = _ws.read_header(into_text)
        if not into_header["table"] or "Status" not in into_header["rows"]:
            raise WriteError("fold_target_invalid",
                             f"--folded-into {folded_into!r} has no header table with a Status "
                             "row, so it is not a registry workstream")
        if _ws._header_status(into_header, into_text) in CLOSED_STATUSES:
            raise WriteError("fold_target_closed",
                             f"--folded-into {folded_into!r} is TERMINAL or PARKED, not live")
    elif status not in CLOSED_STATUSES:
        raise WriteError("not_closed", f"{target.stem} has Status {status}; set it to TERMINAL "
                         "or PARKED with set-field first, or pass --folded-into")
    dest_dir = registry / ARCHIVE_DIR
    dest = dest_dir / target.name
    ef = registry / _ws.EXEMPT_FILE
    try:
        with file_lock(ef, timeout=LOCK_TIMEOUT_S):
            data = None
            try:
                _ws.load_exemptions(registry)   # the registry's own validator, not a copy
            except _ws.ExemptFileError as e:
                raise WriteError("exempt_file_invalid", f"{e}; fix it before archiving") from None
            if ef.is_file():
                data = json.loads(ef.read_text(encoding="utf-8"))
                listed = list(data["exempt"])
            dest_dir.mkdir(exist_ok=True)
            try:
                log = (dest_dir / ARCHIVE_LOG).open("a", encoding="utf-8")
            except OSError as e:
                raise WriteError("log_unwritable", f"cannot open {ARCHIVE_LOG}: {e}") from None
            with log:
                with file_lock(target, timeout=LOCK_TIMEOUT_S):
                    try:
                        os.link(target, dest)
                    except FileExistsError:
                        raise WriteError("exists", f"{dest} already exists") from None
                    os.unlink(target)
                dropped = data is not None and target.stem in listed
                if dropped:
                    data["exempt"] = [s for s in listed if s != target.stem]
                    _write_exempt(ef, data)
                entry = {"slug": target.stem, "archived_at": _now().strftime(STAMP_FMT),
                         "status": status, "reason": reason, "folded_into": folded_into}
                log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    return {"status": "ok", "file": str(dest), "entry": entry, "exemption_dropped": dropped}


DATED_ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2})")
RULING_LINE = re.compile(r"^RULING Q\d+ \|")


def _split_entries(text: str, cut: str, ruling_lines: set) -> list[tuple[bool, str]]:
    """[(stays, text)] in file order; the texts joined are `text`. The first one is everything
    before the first dated heading. An undated heading after it takes the date of the entry
    before it."""
    lines = text.splitlines(keepends=True)
    entries, date, start = [], None, 0
    for i, line in enumerate(lines):
        if line.startswith("## "):
            m = DATED_ENTRY.match(line)
            if m or date:
                entries.append((start, i, date))
                start = i
                if m:
                    date = m.group(1)
    entries.append((start, len(lines), date))
    return [(d is None or d >= cut or any(n in ruling_lines for n in range(a + 1, b + 1))
             or any(RULING_LINE.match(x) or x.strip() == _ws.BEGIN for x in lines[a:b]),
             "".join(lines[a:b]))
            for a, b, d in entries]


def _registry_parts(text: str, today) -> tuple:
    """What the registry reads from a workstream file: header rows, next items, STATE-BLOCK."""
    header = _ws.read_header(text)
    items = (_ws._read_next(_ws._visible_lines(text), header["end"], today)[0]
             if header["table"] else [])
    state = text[text.find(_ws.BEGIN):text.rfind(_ws.END)] if _ws.BEGIN in text else ""
    return header["rows"], items, state


def _write_once(path: Path, data: bytes) -> None:
    """Create `path` with `data`, complete or not at all. A file already there is never replaced;
    one that holds exactly `data` (a run stopped after this step) is accepted."""
    path.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, path)
    except FileExistsError:
        pass
    finally:
        os.unlink(tmp)
    if path.read_bytes() != data:
        raise WriteError("exists", f"{path} already exists with other content; nothing was moved")


def archive_before(path: Path, before: str) -> dict:
    """Move the entries dated before `before` to archive/<slug>-before-<before>.md.

    Entries move byte for byte and in order. These stay: the text before the first dated entry,
    entries dated `before` or later, an older entry holding the generated STATE-BLOCK (it is
    rewritten in place), and older entries holding a ruling that a tool looks up in the live
    folder (a RULING Q<n> line, or an owner ruling as ruling_action_probe reads it).
    One pointer line per run goes just above the first dated entry, in the part that never
    moves, so a later run with a later date leaves it in place. The archive file is written
    first; a stop between the two writes leaves a second copy, never a loss. Nothing old enough:
    nothing is written and `moved` is 0."""
    import ruling_action_probe as rap
    target = check_target(path)
    today = _now().date()
    try:
        valid = datetime.strptime(before, "%Y-%m-%d").strftime("%Y-%m-%d") == before
    except ValueError:
        valid = False
    if not valid or before > today.isoformat():
        raise WriteError("bad_date", f"--before {before!r} is not a YYYY-MM-DD date up to today")
    dest = target.parent / ARCHIVE_DIR / f"{target.stem}-before-{before}.md"
    rel = (rap.WORKSTREAMS_REL / target.name).as_posix()
    seen = {}

    def transform(text: str) -> str:
        if b"\r" in target.read_bytes():
            raise WriteError("carriage_return", f"{target} holds carriage returns, which a "
                             "rewrite would change; nothing was moved")
        ruling_lines = {r["line"] for r in rap.workstream_rulings(target.parents[2])
                        if r["file"] == rel}
        parts = _split_entries(text, before, ruling_lines)
        moved = "".join(t for stays, t in parts if not stays)
        count = sum(not stays for stays, _ in parts)
        seen.update(moved=count, stayed=len(parts) - count)
        if not count:
            return text
        sha = hashlib.sha256(moved.encode("utf-8")).hexdigest()
        head = parts[0][1]
        kept = "".join(t for stays, t in parts if stays)
        pointer = (f"> {count} entries dated before {before} moved unchanged to "
                   f"`{(rap.WORKSTREAMS_REL / ARCHIVE_DIR / dest.name).as_posix()}` (sha256 of "
                   f"the moved text: {sha[:16]}). Older entries that hold a ruling stayed here.\n\n")
        new = head + pointer + kept[len(head):]
        # Replay: the two results, taken in the old order, give the old text back with nothing
        # left over.
        left = {True: new[:len(head)] + new[len(head) + len(pointer):], False: moved}
        at, back = {True: 0, False: 0}, []
        for stays, t in parts:
            back.append(left[stays][at[stays]:at[stays] + len(t)])
            at[stays] += len(t)
        if ("".join(back) != text or any(at[k] != len(left[k]) for k in left)
                or _registry_parts(new, today) != _registry_parts(text, today)):
            raise WriteError("archive_unverified", "the split does not give the old file back, "
                             "or would change its header, next list or STATE-BLOCK; nothing "
                             "was moved")
        _write_once(dest, f"# Archive of {target.name}: entries dated before {before}\n\n"
                          f"{moved}".encode("utf-8"))
        return new

    try:
        atomic_update(target, transform, timeout=LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise WriteError("concurrent_modification", str(e)) from None
    if not seen["moved"]:
        return {"status": "ok", "file": str(target), **seen,
                "message": f"no entry dated before {before} can move; nothing was changed"}
    return {"status": "ok", "file": str(target), **seen, "archive": str(dest)}


def _ends_with_newline(path: Path) -> bool:
    with path.open("rb") as f:
        f.seek(-1, os.SEEK_END)
        return f.read(1) == b"\n"


def _read_body(args) -> str:
    if args.body is not None:
        return args.body
    if args.body_file == "-":
        return sys.stdin.read()
    try:
        return Path(args.body_file).read_text(encoding="utf-8")
    except OSError as e:
        raise WriteError("body_unreadable", f"cannot read --body-file: {e}") from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Append a clock-stamped section to a workstream.")
    sub = ap.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add-section")
    add.add_argument("file")
    add.add_argument("--title", required=True)
    src = add.add_mutually_exclusive_group(required=True)
    src.add_argument("--body-file")
    src.add_argument("--body")
    add.add_argument("--blank-line", action="store_true",
                     help="one blank line between heading and body (land_branch's record layout)")
    nxt = sub.add_parser("add-next")
    nxt.add_argument("file")
    nxt.add_argument("--action", required=True)
    nxt.add_argument("--done-when", required=True)
    dn = sub.add_parser("done")
    dn.add_argument("file")
    which = dn.add_mutually_exclusive_group(required=True)
    which.add_argument("--item", help="the id --list prints")
    which.add_argument("--list", action="store_true", help="print the open items; write nothing")
    dn.add_argument("--commit", help="a sha on local main")
    dn.add_argument("--ruling", help="a resolved decision, Q<n>")
    sf = sub.add_parser("set-field")
    sf.add_argument("file")
    sf.add_argument("--field", required=True)
    sf.add_argument("--value", required=True)
    cr = sub.add_parser("create")
    cr.add_argument("file")
    for name in ("title", "purpose", "category", "probe-json", "probe-desc", "gated-on",
                 "terminal", "value", "size", "action", "done-when"):
        cr.add_argument(f"--{name}", required=True)
    cr.add_argument("--file", dest="files", action="append", required=True)
    cr.add_argument("--owner", default="unheld")
    cr.add_argument("--blocker", default="none")
    ar = sub.add_parser("archive")
    ar.add_argument("file")
    what = ar.add_mutually_exclusive_group(required=True)
    what.add_argument("--reason", help="move the whole closed workstream; why")
    what.add_argument("--before", metavar="YYYY-MM-DD", help="move only the entries dated before")
    ar.add_argument("--folded-into")
    args = ap.parse_args(argv)
    if args.command == "archive" and args.before is not None and args.folded_into is not None:
        ap.error("--folded-into goes with --reason, not with --before")
    try:
        if args.command == "create":
            result = create(Path(args.file), title=args.title, purpose=args.purpose,
                            category=args.category, probe_json=args.probe_json,
                            probe_desc=args.probe_desc, gated_on=args.gated_on,
                            terminal=args.terminal, value=args.value, size=args.size,
                            files=args.files, action=args.action, done_when=args.done_when,
                            owner=args.owner, blocker=args.blocker)
        elif args.command == "archive":
            result = (archive_before(Path(args.file), args.before) if args.before is not None
                      else archive(Path(args.file), args.reason, args.folded_into))
        elif args.command == "set-field":
            result = set_field(Path(args.file), args.field, args.value)
        elif args.command == "done":
            result = list_open(Path(args.file)) if args.list else done(
                Path(args.file), args.item, commit=args.commit, ruling=args.ruling)
        elif args.command == "add-next":
            result = add_next(Path(args.file), args.action, args.done_when)
        else:
            result = add_section(Path(args.file), args.title, _read_body(args),
                                 blank_line=args.blank_line)
    except WriteError as e:
        print(json.dumps({"status": "error", "code": e.code, "message": str(e)},
                         ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
