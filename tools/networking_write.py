#!/usr/bin/env python3
"""
networking_write.py — Atomic mutations for data/networking.md.

Subcommands:
  add <name> [--company CO] [--role ROLE] [--relationship TYPE] [--force]
  log <name> --date DATE --type TYPE --summary SUMMARY --direction in|out|both|none
             [--followup TEXT] [--content TEXT] [--no-todo] [--capture ID --artifact CELL]
  mark-sent <name> --date DATE --type TYPE --summary SUMMARY [--undo]
  correct-text <name> --capture ID   (an old entry that still quotes the draft gets the sent text)
  remove <name> [--role ROLE]

A drafted message is logged PLAIN with `log --direction none --capture <id>` (the id that
open_draft.py prints), and becomes `(outbound)` only when `draft_capture.py confirm <id>
unchanged|edited` runs `mark-sent` on it (owner ruling, 2026-11-04; findings 8.F1, 4.F3, 5.F3).
Logging it outbound at draft time closed the contact's open reply before anything was sent.
If the capture is already confirmed sent when it is logged, the entry is written outbound.
`--artifact` (required with --capture: `none` or `<type>:<ref>`, tools/artifact_vocab.py) is
stored on the capture's link; draft_capture.py writes the send's one outreach-log row from the
entry and the roster when the send is confirmed (owner ruling Q280 a, 2026-12-17), here when
the capture was already confirmed sent.

`add` blocks on a fuzzy name match to an existing contact (spelling variants like
"Jordan Sample"/"Jordan Samples", nickname vs full name, accents) with code
"possible_duplicate". Re-run with --force only if it is genuinely a different
person; otherwise `log` to the existing contact. Origin 2026-06-12.
Note: `log --followup` already auto-creates the follow-up todo — do not also add
one manually, or you double-write. That writes data/job-todos.md as well, reported as
`todo_added` in the output; pass `--no-todo` when the todos file is off-limits.

Options (all subcommands):
  --repo-root PATH   Repository root. Defaults to cwd.
  --dry-run          Return JSON contract without writing.

Output: JSON to stdout
  Success: {"status": "ok", "action": "...", "summary": "..."}
  Failure: {"status": "error", "message": "...", "code": "..."}

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . add "Jane Doe" --company Acme
  PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . log "Jane Doe" --date 2026-02-28 --type email --summary "Asked for a call" --direction in
  PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . remove "Jane Doe"
"""
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

# Sibling import: fuzzy name-duplicate guard (stdlib-only module in tools/).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from name_dedup import find_near_duplicates  # noqa: E402
import inbox_lock  # noqa: E402
import outreach_status  # noqa: E402
# The one "did they reply" rule, shared with day_check.py (no local copy here).
from reply_classify import (base_type, contact_line_indices, contact_lines,  # noqa: E402
                            direction, entry_header, open_reply, with_direction)
from pipe_write import sanitize_cell  # noqa: E402
from md_table import file_holds, JsonArgumentParser, find_section, load_lines, is_sep_row, out_error, out_ok, parse_cols, read_file, table_insert_pos, write_atomic  # noqa: E402

NETWORKING_FILE  = "data/networking.md"
TODOS_FILE       = "data/job-todos.md"
OUTREACH_FILE    = "data/outreach-log.md"

CONTACTS_HEADER = "| Name | Company | Role | Relationship | Added | Last Interaction | Email |"
CONTACTS_SEP    = "| --- | --- | --- | --- | --- | --- | --- |"

ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


# ---------------------------------------------------------------------------
# I/O helpers (self-contained — no cross-script imports)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Table row helpers
# ---------------------------------------------------------------------------


def is_data_row(line: str) -> bool:
    if not line.startswith("|"):
        return False
    if is_sep_row(line):
        return False
    if re.match(r"^\|\s*(Name|---)\s*\|", line):
        return False
    return True


def fmt_contact_row(name, company, role, relationship, added, last_interaction, email="—"):
    """One contact row. Every cell goes through pipe_write.sanitize_cell, so a '|' in a
    caller's value cannot add a column, whichever command wrote the row."""
    cells = (name, company, role, relationship, added, last_interaction, email)
    return "| " + " | ".join(sanitize_cell(c) for c in cells) + " |"


def find_contact_row(lines: list, name: str) -> int:
    """Index of the contact's row in the ## Contacts table (case-insensitive name), or -1.
    The one roster rule: `log` refuses a name it does not find here, and remember_apply's
    pre-flight asks the same question before it writes anything. The name is compared the
    way fmt_contact_row stores it (pipe_write.sanitize_cell), so both callers agree."""
    # No Contacts section: find_section gives (-1, -1), so the loop below is empty and the
    # answer is -1 without a separate branch (a redundant early return was an equivalent mutant).
    start, end = find_section(lines, r"^##\s+Contacts")
    want = sanitize_cell(name).lower()
    for i in range(start, end):
        if is_data_row(lines[i]):
            cols = parse_cols(lines[i])
            if cols and cols[0].lower() == want:
                return i
    return -1


# ---------------------------------------------------------------------------
# Section navigation
# ---------------------------------------------------------------------------


def find_contact_log_section(lines: list, name: str) -> tuple:
    """Find `### Name` or `### Name — Company` section in Interaction Log.
    Returns (start_idx, end_idx) or (-1, -1).
    """
    name_lower = name.lower().strip()
    start = -1
    for i, line in enumerate(lines):
        if not line.startswith("### "):
            continue
        # Match "### Name" or "### Name — Company"
        m = re.match(r"^###\s+(.+?)(?:\s+[—–]|$)", line)
        if m and m.group(1).strip().lower() == name_lower:
            start = i
            break
    if start == -1:
        return (-1, -1)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        # End on next ### or ## or EOF
        if lines[i].startswith("## ") or lines[i].startswith("### "):
            end = i
            break
    return (start, end)


def is_date(s: str) -> bool:
    """A real calendar date written YYYY-MM-DD. "2026-13-40" has the shape and is not one, and
    as a string it would outrank every real date (cross-model review 2026-11-06, r2 F1/F2)."""
    if not ISO_DATE.fullmatch(s):
        return False
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def section_entry_dates(lines: list, start: int, end: int) -> list:
    """[(line index, date)] for each interaction heading in lines[start:end] whose date is a
    real date, in file order. Parsed by reply_classify.entry_header, the one parser for
    `#### date | type | summary`. A missing section comes back from find_contact_log_section as
    (-1, -1), an empty range."""
    return [(i, m.group(1)) for i in range(start, end)
            if (m := entry_header(lines[i])) and is_date(m.group(1))]


# Time of day for an interaction, so same-date entries sort by time (friction ledger
# 2026-12-11: backfilling an 8:51 AM email put it above the 9:34 AM one already logged).
# `log --time` writes it as a marker line right under the heading; Obsidian's reading view
# hides it and every header reader ignores it. Entries without one fall back to the first
# "H:MM AM/PM" in the heading's summary; entries with neither have no known time.
TIME_MARK_RE = re.compile(r"^<!--\s*time:\s*(\d{2}:\d{2})\s*-->\s*$")
SUMMARY_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\b")
TIME_ARG_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*(?:([AaPp])\.?[Mm]\.?)?\s*$")


def parse_time_arg(s: str) -> str | None:
    """'14:05', '2:05 PM', '2:05pm' -> '14:05'. None when it is not a real time of day."""
    m = TIME_ARG_RE.match(s or "")
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3)
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap.lower() == "p" else 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return f"{h:02d}:{mi:02d}"


def time_marker(hhmm: str) -> str:
    return f"<!-- time: {hhmm} -->"


def entry_time(lines: list, i: int) -> str | None:
    """The time of the entry whose heading is lines[i] as 'HH:MM': its marker line, else the
    first H:MM AM/PM in its summary, else None."""
    if i + 1 < len(lines) and (m := TIME_MARK_RE.match(lines[i + 1])):
        return m.group(1)
    h = entry_header(lines[i])
    if h and (m := SUMMARY_TIME_RE.search(h.group(3))):
        return parse_time_arg(f"{m.group(1)}:{m.group(2)} {m.group(3)}M")
    return None


def newest_entry_date(lines: list, name: str) -> str | None:
    """The newest real interaction date across EVERY ### section for the contact, archived ones
    included (reply_classify.contact_lines, the reader the duplicate-reply check uses), or None.
    A re-added contact's archived section can hold the newest interaction (post-commit review
    2026-11-06, Codex F1 / Grok F1)."""
    dates = [m.group(1) for line in contact_lines(lines, name)
             if (m := entry_header(line)) and is_date(m.group(1))]
    return max(dates) if dates else None


# ---------------------------------------------------------------------------
# File load / save
# ---------------------------------------------------------------------------

def save_lines(path: Path, lines: list, original_content: str) -> None:
    content = "\n".join(lines)
    if original_content.endswith("\n"):
        content += "\n"
    write_atomic(path, content)
    # Keep data/companies.yaml in step with any company this write introduced.
    try:
        from company_dim import sync_after_write
    except ImportError as exc:      # PyYAML missing: the write itself is unaffected
        print(f"WARNING: company dimension not updated ({exc})", file=sys.stderr)
    else:
        sync_after_write(path)


def commit_lines(path: Path, lines: list, original_content: str, dry_run: bool) -> None:
    """The one save point for add / update / remove. A dry run returns here, after every
    refusal its command makes, and before both the write and the companies.yaml sync, so a
    preview can never say yes to a write the real command refuses (1478.F1, F2, F4)."""
    if dry_run:
        return
    save_lines(path, lines, original_content)


# ---------------------------------------------------------------------------
# Sent proof (page DP-121326-S7-1 v582 hash b244cac1, G73, G74, G75, G77, G81)
# ---------------------------------------------------------------------------
# An entry becomes (outbound) or (two-way) only in record_sent, below, and only on evidence from
# outside output/draft-captures: a Gmail Sent match on the values the entry's capture marker
# stored (tools/sent_check.py), or the owner's exact line typed at /dev/tty. The marker lines
# sit directly under the entry heading, the time marker first:
#   <!-- time: HH:MM -->
#   <!-- capture ID to ADDR[,ADDR] [subject-sha256 HASH] at ISO-TIME -->
#   <!-- sent-proof: gmail MESSAGE-ID DATE to ADDR[,ADDR] -->
#   <!-- sent-proof: owner DATE TIME [shot SHA256] -->
#   <!-- send: unconfirmed REASON DATE -->      <!-- send: retracted DATE -->
LANDING_DATE = "2026-12-19"     # entries dated on or after it that are outbound without proof
CAPTURE_MARK_RE = re.compile(
    r"^<!--\s*capture\s+(\S+)\s+to\s+(\S+)(?:\s+subject-sha256\s+([0-9a-f]{64}))?"
    r"\s+at\s+(\S+)\s*-->\s*$")
PROOF_MARK_RE = re.compile(r"^<!--\s*sent-proof:\s*(\S+)\s*(.*?)\s*-->\s*$")
SEND_MARK_RE = re.compile(r"^<!--\s*send:\s*(\S+)\s*(.*?)\s*-->\s*$")
ANY_MARK_RE = re.compile(r"^<!--.*-->\s*$")
SEND_REASONS = ("no_match", "ambiguous", "gmail_unreadable", "no_terminal", "owner_line")


def marker_lines(lines: list, i: int) -> list:
    """Indices of the hidden marker lines directly under the entry heading at lines[i]."""
    out, j = [], i + 1
    while j < len(lines) and ANY_MARK_RE.match(lines[j]):
        out.append(j)
        j += 1
    return out


def entry_capture_marker(lines: list, i: int):
    """(index, match) of the capture marker under the heading at lines[i], or (None, None)."""
    for j in marker_lines(lines, i):
        m = CAPTURE_MARK_RE.match(lines[j])
        if m:
            return j, m
    return None, None


def claimed_ids(lines: list) -> set:
    """Every Gmail message id named by a sent-proof line, kept after a retraction, so an id
    proves one entry once."""
    out = set()
    for ln in lines:
        m = PROOF_MARK_RE.match(ln)
        if m and m.group(1) == "gmail" and m.group(2).split():
            out.add(m.group(2).split()[0])
    return out


class _Tty:
    """The owner's terminal as one object: write, flush, readline, close (two handles on
    /dev/tty, because a text-mode read-write open of a terminal is refused)."""

    def __init__(self):
        self._out = open("/dev/tty", "w", encoding="utf-8")
        try:
            self._in = open("/dev/tty", "r", encoding="utf-8")
        except OSError:
            self._out.close()
            raise

    def write(self, text):
        return self._out.write(text)

    def flush(self):
        self._out.flush()

    def readline(self):
        return self._in.readline()

    def close(self):
        self._out.close()
        self._in.close()


def _open_tty():
    """The owner's terminal, or OSError. /dev/tty only, and stdin must be a terminal too."""
    if not os.isatty(0):
        raise OSError("stdin is not a terminal")
    return _Tty()


def owner_line_prompt(shown: str, expected: str, tty=None) -> tuple:
    """Print `shown` and ask for `expected` on the terminal, and nowhere else.

    -> (True, "") when the owner typed exactly `expected`, else (False, reason) where reason is
    no_terminal or owner_line. The prompt, the entry text and the typed line go only through
    the file object opened here (or the in-process `tty` of a test); never stdout or stderr."""
    own = tty is None
    try:
        handle = _open_tty() if own else tty
    except OSError:
        return False, "no_terminal"
    try:
        handle.write(f"\n{shown}\nType exactly this line to confirm: {expected}\n> ")
        handle.flush()
        typed = handle.readline()
    except OSError:
        return False, "no_terminal"
    finally:
        if own:
            handle.close()
    return (typed.rstrip("\r\n") == expected), "owner_line"


def _split_addresses(to_field: str) -> list:
    from email.utils import getaddresses
    return [a.strip() for _, a in getaddresses([to_field or ""]) if a.strip()]


def audit_sent(lines: list) -> dict:
    """Entries marked outbound or two-way with no proof line: the legacy ones (dated before
    LANDING_DATE) and any later one, which is the after-the-fact detector for a direct edit of
    the file. Also proof lines whose address is not the contact's current roster Email."""
    legacy, later, differs = [], [], []
    for i, line in enumerate(lines):
        h = entry_header(line)
        if not h or direction(h.group(2)) not in ("out", "both"):
            continue
        proofs = [lines[j] for j in marker_lines(lines, i) if PROOF_MARK_RE.match(lines[j])]
        if not proofs:
            (later if h.group(1) >= LANDING_DATE else legacy).append(
                {"line": i + 1, "date": h.group(1), "type": h.group(2),
                 "summary": h.group(3).strip()})
    return {"legacy": legacy, "without_proof_after_landing": later, "proof_address_differs": differs}


def _find_entry(lines: list, name: str, entry: dict):
    """(heading index, heading match) of the one entry the call names: by capture id when the
    entry carries one, else by exact date, type and summary. Raises ValueError(code, text)."""
    cap = entry.get("capture")
    if cap:
        hits = []
        for i in contact_line_indices(lines, name):
            if entry_header(lines[i]):
                _, m = entry_capture_marker(lines, i)
                if m and m.group(1) == cap:
                    hits.append((i, entry_header(lines[i])))
        if not hits:
            raise ValueError("capture_has_no_entry",
                             f"capture {cap} has no entry for {name} in data/networking.md")
        if len(hits) > 1:
            raise ValueError("ambiguous_entry",
                             f"{len(hits)} interaction entries of {name} carry the marker of "
                             f"capture {cap}, so none was changed. Remove the duplicate entry, "
                             f"then confirm again")
        return hits[0]
    found = []
    for i in contact_line_indices(lines, name):
        m = entry_header(lines[i])
        if (m and m.group(1) == entry.get("date") and base_type(m.group(2)) == entry.get("type")
                and m.group(3).strip() == (entry.get("summary") or "").strip()):
            found.append((i, m))
    where = f"{name}: {entry.get('date')} | {entry.get('type')} | {entry.get('summary')}"
    if not found:
        raise ValueError("entry_not_found", f"no interaction entry for {where}")
    if len(found) > 1:
        raise ValueError("ambiguous_entry",
                         f"{len(found)} interaction entries match {where}, so none was changed. "
                         f"Remove the duplicate entry, then confirm again")
    return found[0]


def _insert_markers(lines: list, i: int, new: list) -> None:
    at = (marker_lines(lines, i) or [i])[-1] + 1
    for k, text in enumerate(new):
        lines.insert(at + k, text)


def quoted_block(content: str) -> list:
    """The `> ` lines an entry holds for a message text. Written by log and by record_sent."""
    return [f"> {ln}" if ln else ">" for ln in (content or "").splitlines()]


def swap_quoted_text(lines: list, i: int, text: dict) -> tuple:
    """Put text["new"] into the quoted block of the entry at lines[i]; (state, previous text).

    Only a block that still equals one of text["known"] (the stored draft, or the sent text an
    earlier confirm put there) is replaced, so a note made by hand is never lost. States:
    replaced | already (it holds the new text) | left (it holds something else, or no text)."""
    start = (marker_lines(lines, i) or [i])[-1] + 1
    while start < len(lines) and not lines[start].strip():
        start += 1
    end = start
    while end < len(lines) and lines[end].startswith(">"):
        end += 1
    have = [ln.rstrip() for ln in lines[start:end]]

    def same(content):
        return have == [ln.rstrip() for ln in quoted_block(content)]
    if not have or "<!--" in text["new"]:         # log refuses a marker in an entry's text too
        return "left", None
    if same(text["new"]):
        return "already", None
    for known in text["known"]:
        if same(known):
            lines[start:end] = quoted_block(text["new"])
            return "replaced", known
    return "left", None


def _err(code: str, message: str, **extra) -> dict:
    return {"status": "error", "code": code, "message": message, **extra}


def record_sent(name: str, entry: dict, *, repo_root, service=None, tty=None,
                sent_message_id: str | None = None, outcome: str = "unchanged",
                screenshot: str | None = None, undo: bool = False,
                dry_run: bool = False, locked: bool = False,
                draft_body: str | None = None, text: dict | None = None) -> dict:
    """The only code that writes (outbound) or (two-way) on an entry (G73).

    `entry`: {"capture"} or {"date", "type", "summary"}. Evidence is a Gmail Sent match on the
    values the entry's capture marker stored (an entry with no stored address is never matched,
    and an explicit message id is ignored for it), or the owner's exact line at the terminal.
    `service` and `tty` are for in-process tests; no flag, variable or file sets them.
    Returns {"status": "ok", "proof": "gmail"|"owner"|None, "changed": bool, ...} or
    {"status": "error", "code": send_unconfirmed|..., "reason": ...}. Without proof the entry
    stays plain and gets an unconfirmed line (unless dry_run).

    `draft_body` (outcome unchanged): the body of the matched Gmail message is compared with it,
    and a difference is the error sent_text_differs, with nothing written. `text`: what the
    entry's quoted block should hold now, see swap_quoted_text; the result then carries
    `entry_text` (the state) and `text_before`."""
    path = Path(repo_root) / NETWORKING_FILE
    if locked or dry_run:
        return _record_sent(name, entry, path, service, tty, sent_message_id, outcome,
                            screenshot, undo, dry_run, draft_body, text)
    with networking_lock(path, False):
        return _record_sent(name, entry, path, service, tty, sent_message_id, outcome,
                            screenshot, undo, False, draft_body, text)


def _record_sent(name, entry, path, service, tty, sent_message_id, outcome, screenshot, undo,
                 dry_run, draft_body=None, text=None) -> dict:
    import sent_check
    content, lines = load_lines(path)
    try:
        i, m = _find_entry(lines, name, entry)
    except ValueError as e:
        return _err(e.args[0], e.args[1])
    have = direction(m.group(2))
    where = f"{name}: {m.group(1)} | {base_type(m.group(2))} | {m.group(3).strip()}"
    if have not in (None, "out"):
        return _err("direction_conflict", f"the entry for {where} records {m.group(2)!r}, a "
                    f"reply, so it is not changed")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    base = base_type(m.group(2))

    def done(**result):
        """Swap the text if asked, save if anything changed, and give the result."""
        if text:
            result["entry_text"], result["text_before"] = swap_quoted_text(lines, i, text)
        if not dry_run and (result["changed"] or result.get("entry_text") == "replaced"):
            save_lines(path, lines, content)
        return {"status": "ok", "line": i + 1, **result}

    def compare(message_id):
        """(error or None, what the result says) for a message confirmed as sent unchanged."""
        if draft_body is None or outcome != "unchanged":
            return None, {}
        state, detail = "not_compared", "no message in Gmail Sent is matched to this entry"
        if message_id:
            state, detail = sent_check.body_difference(message_id, draft_body, service)
        if state == "differs":
            return _err("sent_text_differs", f"the message in Gmail Sent ({message_id}) does not "
                        f"say what the draft for {where} says", sent_text=detail), {}
        return None, {"body": state, **({"body_note": detail} if detail else {})}

    if undo:
        if have != "out":
            return done(changed=False, proof=None)
        lines[i] = lines[i][:m.start(2)] + base + lines[i][m.end(2):]
        _insert_markers(lines, i, [f"<!-- send: retracted {today} -->"])
        return done(changed=True, proof=None, type=base)

    markers = [lines[j] for j in marker_lines(lines, i)]
    proofs = [m2 for m2 in map(PROOF_MARK_RE.match, markers) if m2]
    if have == "out" and proofs:
        how, rest = proofs[-1].group(1), proofs[-1].group(2).split()
        error, body = compare(rest[0] if how == "gmail" and rest else None)
        return error or done(changed=False, proof="recorded", **body)

    _, cap = entry_capture_marker(lines, i)
    stored = [] if not cap or cap.group(2) == "-" else cap.group(2).split(",")
    gmail_reason, proof, matched_id = None, None, None
    if stored:
        res = sent_check.match_sent(
            stored, cap.group(4), subject_sha=cap.group(3), outcome=outcome,
            message_id=sent_message_id, claimed=claimed_ids(lines), service=service)
        if res["result"] == "found":
            matched_id = res["id"]
            proof = (f"<!-- sent-proof: gmail {res['id']} {res['date']} to "
                     f"{','.join(res['addresses'])} -->")
        else:
            gmail_reason = res["result"]
    error, body = compare(matched_id)
    if error:
        return error
    if proof is None:
        shot_sha = None
        if screenshot:
            try:
                shot_sha = hashlib.sha256(Path(screenshot).read_bytes()).hexdigest()
            except OSError:
                return _err("screenshot_unreadable", f"cannot read --screenshot {screenshot!r}")
        shown = (f"Entry: {m.group(1)} | {base} | {m.group(3).strip()}\n"
                 f"Contact: {name}\nthis records a send with no Gmail proof")
        ok, why = owner_line_prompt(shown, f"SENT {name} {m.group(1)}", tty)
        if ok:
            proof = f"<!-- sent-proof: owner {today} {datetime.now(timezone.utc):%H:%M}" \
                    + (f" shot {shot_sha}" if shot_sha else "") + " -->"
        else:
            reason = gmail_reason or why
            if not dry_run and not any(x.startswith(f"<!-- send: unconfirmed {reason} ")
                                       for x in markers):
                _insert_markers(lines, i, [f"<!-- send: unconfirmed {reason} {today} -->"])
                save_lines(path, lines, content)
            return _err("send_unconfirmed", f"no proof that {where} was sent ({reason}); the "
                        f"entry stays plain", reason=reason)
    new_kind = with_direction(base, "out")
    lines[i] = lines[i][:m.start(2)] + new_kind + lines[i][m.end(2):]
    _insert_markers(lines, i, [proof])
    return done(changed=True, proof=proof.split()[2], type=new_kind, proof_line=proof,
                date=m.group(1), name=name, **body)


def confirm_email_change(name: str, old: str, new: str, dry_run: bool = False) -> None:
    """The owner's typed line for changing an Email cell that holds an address (G81, RULING
    Q341 b: only this case; add with an address, filling a blank and remove take no prompt).
    Exits email_change_unconfirmed unless the exact `EMAIL <name> <address>` line is typed at
    the terminal (`none` for a cleared one). The one place that decides which changes ask."""
    def blank(v):
        return (v or "").strip() in ("", "—", "-")
    if blank(old):
        return
    if not blank(new) and old.strip().lower() == new.strip().lower():
        return
    expected = f"EMAIL {name} {'none' if blank(new) else new.strip()}"
    shown = (f"Change the roster Email of {name}?\n  from: {old}\n"
             f"  to:   {'none' if blank(new) else new}")
    ok, why = owner_line_prompt(shown, expected)
    if not ok:
        out_error(f"the Email cell of {name} was not changed: it needs the owner's typed line "
                  f"at a terminal ({why})", "email_change_unconfirmed")


# ---------------------------------------------------------------------------
# Outreach-log cross-update
# ---------------------------------------------------------------------------

def update_outreach_status(repo_root: Path, contact_name: str) -> bool:
    """Mark the contact's newest open outreach-log row Replied. True if a row was set.

    Delegates to outreach_status.set_latest_open, the only writer of that cell.
    """
    try:
        code, _ = outreach_status.set_latest_open(repo_root / OUTREACH_FILE, contact_name, "Replied")
    except outreach_status.LogError:
        return False
    return code == 0


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_add(args, networking_path: Path, dry_run: bool) -> None:
    today     = date.today().strftime("%Y-%m-%d")
    company   = sanitize_cell(args.company) if args.company else "—"
    role      = sanitize_cell(args.role)    if args.role    else "—"
    rel       = args.relationship if args.relationship else "peer"
    email     = (args.email or "").strip()
    if email:
        # A pipe would split the markdown row and silently shift every later
        # column; a missing @ is almost always a typo worth failing loudly on.
        if "|" in email or "@" not in email:
            out_error(f"invalid email {email!r}: must contain '@' and must not "
                      f"contain '|' (a pipe breaks the table row)",
                      "invalid_email")
    else:
        email = "—"

    stub_heading = (
        f"### {args.name} — {company}"
        if company != "—"
        else f"### {args.name}"
    )

    # Load the file up front so the duplicate checks run in BOTH real and dry-run
    # mode — a --dry-run must report the SAME possible_duplicate / duplicate_warning
    # the real run would, not a blind "Would add" (fable-audit Theme 2). A missing or
    # empty file is refused in both modes too (1478.F4).
    content = read_file(networking_path)
    lines = [ln.rstrip("\n").rstrip("\r") for ln in content.splitlines(keepends=True)] if content else []

    # Collect existing contact names once (for exact + fuzzy dup checks).
    contacts_start, contacts_end = find_section(lines, r"^##\s+Contacts")
    existing_names, rows = [], {}
    if contacts_start != -1:
        for i in range(contacts_start, contacts_end):
            if is_data_row(lines[i]):
                cols = parse_cols(lines[i])
                if cols and cols[0]:
                    existing_names.append((cols[0], cols[1] if len(cols) > 1 else ""))
                    rows.setdefault(cols[0].lower(), (cols + [""] * 7)[:7])

    # Exact duplicate check (case-insensitive name).
    for nm, co in existing_names:
        if nm.lower() == args.name.lower():
            cells = rows[nm.lower()]
            lost = {field: given for field, given, i in (
                        ("company", company, 1), ("role", role, 2),
                        ("relationship", args.relationship, 3), ("email", email, 6))
                    if given and given != "—" and given.lower() != cells[i].lower()}
            out_ok("duplicate_warning",
                   f"{args.name} already exists in contacts",
                   existing_company=co, stored=not lost and not dry_run, not_stored=lost)
            return

    # Fuzzy duplicate guard: catch spelling variants of the SAME person
    # (e.g. dropped/transposed letters, nickname vs full name, accents) that the
    # exact check above misses. Blocks unless --force. Origin 2026-06-12.
    if not getattr(args, "force", False):
        near = find_near_duplicates(args.name, [nm for nm, _ in existing_names])
        if near:
            co_by_name = {nm: co for nm, co in existing_names}
            candidates = [
                {"name": nm, "company": co_by_name.get(nm, ""), "similarity": ratio}
                for nm, ratio in near
            ]
            out_error(
                f"Possible duplicate of existing contact(s): "
                + ", ".join(f"{c['name']} ({c['similarity']})" for c in candidates)
                + f". If {args.name} is genuinely a different person, re-run with --force. "
                  f"Otherwise log to the existing contact instead of adding a new one.",
                code="possible_duplicate",
                candidates=candidates,
            )

    if not content:
        out_error(f"File not found or empty: {networking_path}", "file_not_found")

    # Append to Contacts table
    if contacts_start == -1:
        # Create Contacts section
        lines.append("")
        lines.append("## Contacts")
        lines.append("")
        lines.append(CONTACTS_HEADER)
        lines.append(CONTACTS_SEP)
        contacts_start = len(lines) - 3
        contacts_end   = len(lines)

    row = fmt_contact_row(args.name, company, role, rel, today, "—", email)
    pos = table_insert_pos(lines, contacts_start, contacts_end, is_data_row)
    lines.insert(pos, row)

    # Create Interaction Log stub
    log_start, log_end = find_section(lines, r"^##\s+Interaction\s+Log")
    if log_start == -1:
        lines.append("")
        lines.append("## Interaction Log")
        lines.append("")
        lines.append(stub_heading)
        lines.append("")
    else:
        # Insert stub at end of Interaction Log section
        insert_at = log_end
        lines.insert(insert_at, "")
        lines.insert(insert_at + 1, stub_heading)
        lines.insert(insert_at + 2, "")

    commit_lines(networking_path, lines, content, dry_run)
    if dry_run:
        out_ok("add", f"Would add contact: {args.name}",
               dry_run=True, stored=False,
               would_mutate=[{"file": str(networking_path), "row": row}])
        return
    out_ok("add", f"Added contact: {args.name}",
           name=args.name, company=company, stored=file_holds(networking_path, row))



def apply_log(lines: list, name: str, log_date: str, entry_lines: list, direction: str,
              new_reply: bool, log_time: str | None = None,
              capture_id: str | None = None) -> dict | None:
    """The writer's whole in-memory decision for one `log`, shared by every caller.

    Returns the refusal ({"code", "message", ...}) and leaves `lines` untouched, or returns None
    after inserting the entry into `lines` (Last Interaction updated; the contact's section
    created if missing). Nothing is saved here. cmd_log saves the result; check_log_sequence
    runs it on a copy for /remember's pre-flight, so the two cannot disagree (round 7: two
    copies of the duplicate rule drifted twice, by name form and by timing).

    The duplicate-reply check reads every section for the contact, archived or not, BEFORE a
    section is looked up or created. It used to run only when a live section existed, so a
    reply still open in an archived section was logged again (found by the parity test).
    """
    contact_row_idx = find_contact_row(lines, name)
    if contact_row_idx == -1:
        return {"code": "not_found", "message": f"Contact not found: {name}"}
    # G77 b: a contact with a pending draft takes no log of any direction until that draft is
    # confirmed (RULING Q293 a). Advisory: it reads the capture store and fails open if the
    # store is deleted, but it fails CLOSED on a store directory it cannot read.
    import draft_capture
    try:
        pending = draft_capture.pending_for(name, exclude=capture_id)
    except draft_capture.CaptureError as e:
        return {"code": "capture_store_unreadable", "message": str(e)}
    if pending:
        ids = ", ".join(m["id"] for m in pending)
        return {"code": "pending_draft",
                "message": (f"{name} has a pending draft ({ids}); log nothing for {name} until "
                            f"it is confirmed: draft_capture.py confirm {pending[0]['id']} "
                            f"unchanged, edited or not-sent")}
    # G73: a log never records a send. (outbound) and (two-way) are written by record_sent only.
    if direction in ("out", "both"):
        return {"code": "send_unproven",
                "message": (f"a log cannot record {name}'s message as sent: with --direction "
                            f"{direction} it has no proof. Log the draft plain "
                            f"(open_draft.py does) and confirm the send with "
                            f"draft_capture.py confirm <id> unchanged|edited")}
    # A reply when the newest directional entry is already an unanswered reply is usually the
    # same reply logged a second time (reply_classify.open_reply).
    if direction in ("in", "both") and not new_reply:
        prev = open_reply(contact_lines(lines, name))
        if prev:
            return {"code": "possible_duplicate_reply",
                    "existing": {"date": prev[0], "type": prev[1], "summary": prev[2]},
                    "message": (f"{name} already has a reply logged with no message from the user "
                                f"after it ({prev[0]} | {prev[1]} | {prev[2][:80]}). If this is "
                                f"that reply, do not log it again. If it is a new message from "
                                f"them, rerun with --new-reply.")}

    # Find the contact's section in Interaction Log
    log_sec_start, log_sec_end = find_contact_log_section(lines, name)
    dated = section_entry_dates(lines, log_sec_start, log_sec_end)

    # Last Interaction is the newest interaction, not the latest write (friction ledger
    # 2026-11-06: a backdated --date rewound it): the newest of the logged date, the contact's
    # entry dates in every section, and the cell itself when it holds a date ("—" does not).
    cols = (parse_cols(lines[contact_row_idx]) + ["—"] * 7)[:7]
    newest = newest_entry_date(lines, name)
    cols[5] = max([log_date] + ([newest] if newest else [])
                  + ([cols[5]] if is_date(cols[5]) else []))
    lines[contact_row_idx] = fmt_contact_row(*cols)

    if log_sec_start == -1:
        # Section missing — create it
        log_section_start, log_section_end = find_section(lines, r"^##\s+Interaction\s+Log")
        if log_section_start == -1:
            lines.append("")
            lines.append("## Interaction Log")
            lines.append("")
            company_part = cols[1] if len(cols) > 1 and cols[1] not in ("—", "") else None
            heading = f"### {cols[0]} — {company_part}" if company_part else f"### {cols[0]}"
            lines.append(heading)
            lines.append("")
            insert_at = len(lines)
        else:
            insert_at = log_section_end
            company_part = cols[1] if len(cols) > 1 and cols[1] not in ("—", "") else None
            heading = f"### {cols[0]} — {company_part}" if company_part else f"### {cols[0]}"
            lines.insert(insert_at, "")
            lines.insert(insert_at + 1, heading)
            lines.insert(insert_at + 2, "")
            insert_at = insert_at + 3
    else:
        # Newest first. The entry goes directly below the LAST entry newer than it, so it sits
        # below every newer entry even in a section that is already out of order (11 of 190 on
        # 2026-11-06). With no newer entry it goes on top, right after the heading (+ blank
        # line), so a same-day entry still lands above that day's earlier ones.
        # With log_time and entries already on that date, placement is decided inside that
        # day's entries only: directly below the last one with a known LATER time, else on top
        # of the first one. Other dates are never the boundary, so a section that is already
        # out of order cannot pull the entry away from its day (Codex review 2026-12-11, F1).
        # Same-date entries with no known time are not compared. Without log_time, or with no
        # entry on that date yet, the date-only rule below applies, as before.
        same = [k for k, (_, d) in enumerate(dated) if d == log_date] if log_time else []
        later = [k for k in same
                 if (t := entry_time(lines, dated[k][0])) is not None and t > log_time]
        newer = [k for k, (_, d) in enumerate(dated) if d > log_date]
        if later:
            k = later[-1] + 1
            insert_at = dated[k][0] if k < len(dated) else log_sec_end
        elif same:
            insert_at = dated[same[0]][0]
        elif newer:
            k = newer[-1] + 1
            insert_at = dated[k][0] if k < len(dated) else log_sec_end
        else:
            insert_at = log_sec_start + 1
            # Skip a blank line if present right after heading
            if insert_at < log_sec_end and lines[insert_at].strip() == "":
                insert_at += 1

    # Insert entry lines in order
    for j, eline in enumerate(entry_lines):
        lines.insert(insert_at + j, eline)
    return None


def check_log_sequence(lines: list, notes: list, log_date: str, entry_type: str,
                       summary: str) -> dict | None:
    """/remember's pre-flight, run through the writer's own code: apply_log for each note in
    call order on a copy of `lines`. Returns the first refusal with the note's `index` and
    normalised `name`, or None. Writes nothing.

    notes: [{"name", "direction", "new_reply"}]. Names go through sanitize_cell, as main()
    does for every command. A note whose direction is not one of in/out/both/none is checked
    for roster membership only; remember refuses it later as direction_required.
    """
    work = list(lines)
    for i, n in enumerate(notes):
        name = sanitize_cell(n.get("name") or "")
        d = n.get("direction")
        if d not in ("in", "out", "both", "none"):
            if find_contact_row(work, name) == -1:
                return {"code": "not_found", "message": f"Contact not found: {name}",
                        "index": i, "name": name}
            continue
        entry = [f"#### {log_date} | {with_direction(entry_type, d)} | {summary}", "",
                 "**Follow-up:** —", ""]
        refusal = apply_log(work, name, log_date, entry, d, n.get("new_reply") is True)
        if refusal:
            return {**refusal, "index": i, "name": name}
    return None


def cmd_log(args, networking_path: Path, repo_root: Path, dry_run: bool) -> None:
    # The follow-up becomes a todo through todo_write.py, which refuses a wrong weekday.
    # Refuse here first: below, the old follow-up is superseded before the add, and the
    # add's exit code is ignored, so a refused add would silently lose the follow-up.
    from todo_write import refuse_wrong_weekdays
    refuse_wrong_weekdays(args.followup or "")
    today = date.today().strftime("%Y-%m-%d")
    log_date = args.date if args.date else today
    if not is_date(log_date):
        out_error(f"--date {log_date!r} is not a real date written YYYY-MM-DD; nothing was "
                  f"logged", "invalid_date")
    check_artifact_arg(args)
    for field in ("summary", "content", "followup"):
        if "<!--" in (getattr(args, field) or ""):
            out_error(f"--{field} may not contain '<!--': an entry's text cannot carry a marker, "
                      f"send or proof line", "comment_in_text")
    send_direction = args.direction
    if args.capture:
        send_direction = capture_direction(args, log_date)
    try:
        kind = with_direction(args.type, send_direction)
    except ValueError as e:
        out_error(str(e), "direction_conflict")

    log_time = None
    if args.time is not None:
        log_time = parse_time_arg(args.time)
        if log_time is None:
            out_error(f"--time {args.time!r} is not a time of day (use 14:05 or 2:05 PM); "
                      f"nothing was logged", "invalid_time")

    # Build the entry block
    header = f"#### {log_date} | {kind} | {args.summary}"
    followup = args.followup if args.followup else "—"
    entry_lines = [header] + ([time_marker(log_time)] if log_time else []) + [""]
    if args.content:
        entry_lines += quoted_block(args.content) + [""]
    entry_lines.append(f"**Follow-up:** {followup}")
    entry_lines.append("")

    content, lines = load_lines(networking_path)
    if args.capture:
        # G77 a: the stored values come from the roster and the capture, never an argument.
        marker = capture_marker(args, lines)
        entry_lines.insert(1 + (1 if log_time else 0), marker)
    # A log older than the contact's newest entry records history. It must not act on the
    # present: the live follow-up to-do and the newest outreach row belong to the newer
    # interaction (cross-model review 2026-11-06, Codex F1 and Grok F2/F3).
    prior_newest = newest_entry_date(lines, args.name)
    backdated = prior_newest is not None and log_date < prior_newest

    # The same text already logged to this contact on this date is a repeated run, not a second
    # contact (3520.F2). Replies have their own rule in apply_log.
    entry = "\n".join(entry_lines)
    if (args.direction == "none" and not args.capture and find_contact_row(lines, args.name) != -1
            and f"\n{entry}" in "\n".join(["", *contact_lines(lines, args.name), ""])):
        out_ok("log", f"Already logged for {args.name} on {log_date}, nothing written",
               name=args.name, date=log_date, already_logged=True,
               stored=not dry_run and not args.check)
        return

    refusal = apply_log(lines, args.name, log_date, entry_lines, args.direction, args.new_reply,
                        log_time, capture_id=args.capture)
    if refusal:
        out_error(refusal["message"], refusal["code"],
                  **({"existing": refusal["existing"]} if "existing" in refusal else {}))
    if args.check:
        out_ok("log", f"Would log interaction for {args.name}: nothing refuses it",
               checked=True, stored=False, name=args.name, date=log_date)
        return
    # The dry run returns only after the refusals above, so it refuses what the log would
    # (friction row: a dry run said "Would log" for a contact the log refuses). apply_log
    # changed only the in-memory lines; nothing is saved.
    if dry_run:
        out_ok("log", f"Would log interaction for {args.name}",
               dry_run=True, stored=False,
               would_mutate=[{"file": str(networking_path), "entry": header}])
        return

    # The link this log makes. A capture already confirmed sent writes its outreach-log row
    # with this log, so the row is checked here, before anything is written (Q280 a).
    link = None
    if args.capture:
        import draft_capture
        # The roster row gives the outreach-log row its recipient and company (Q280 a):
        # `log` has already refused a name the roster does not hold.
        row = find_contact_row(lines, args.name)
        roster = parse_cols(lines[row]) if row >= 0 else [args.name, ""]
        link = {"name": args.name, "date": log_date, "type": args.type,
                "summary": args.summary, "repo_root": str(repo_root.resolve()),
                "artifact": args.artifact, "recipient": roster[0],
                "company": roster[1] if len(roster) > 1 else ""}

    # A draft is linked to its capture BEFORE the entry is saved, and the link is removed if
    # the save fails: all or nothing, so a retry can never log the same draft twice (round 5,
    # 9.F2). Every refusal above has already run, so nothing after this point refuses.
    if args.capture:
        try:
            draft_capture.link_networking(args.capture, link)
        except (draft_capture.CaptureError, OSError, ValueError) as e:
            out_error(f"capture {args.capture} could not be linked ({e}), so nothing was "
                      f"written", "link_failed")
    try:
        save_lines(networking_path, lines, content)
    except OSError as e:
        if args.capture:
            draft_capture.unlink_networking(args.capture)
        out_error(f"{networking_path} could not be written ({e}); nothing was logged",
                  "write_failed")

    # Follow-up todo via subprocess (non-fatal if todos file missing).
    # Supersede this contact's prior AUTO-generated follow-up first so repeated
    # logging keeps a single live "Follow up: <name> — ..." row instead of stacking
    # duplicates (bug origin 2026-06-18). The "— " prefix matches only the auto
    # format, so a manually-curated variant (e.g. "Follow up: <name> (Acme) — ...")
    # is left untouched.
    # The todo is a write to a SECOND file, so its outcome is reported in the output
    # (todo_added), and --no-todo turns it off for a caller barred from that file.
    todo_added = False
    # Whether the to-do and outreach steps would run without the backdate guard. One value
    # each, read by the step and by the backdated report, so the two cannot disagree (r3 F1).
    # The report names STEPS not run, not effects: the outreach step only looks for an open row
    # and may change nothing, which is not knowable without running it (r4 F1).
    todos_path = repo_root / TODOS_FILE
    would_todo = (bool(args.followup) and not getattr(args, "no_todo", False)
                  and todos_path.exists())
    would_flip = args.direction in ("in", "both")
    if would_todo and not backdated:
        todo_write = str(Path(__file__).parent / "todo_write.py")
        todo_env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        try:
            subprocess.run(
                [sys.executable, todo_write, "--repo-root", str(repo_root),
                 "supersede", f"Follow up: {args.name} —"],
                capture_output=True, text=True, encoding="utf-8", env=todo_env,
                cwd=str(repo_root),
            )
            todo_task = f"Follow up: {args.name} — {args.followup}"
            from datetime import timedelta
            due = (date.today() + timedelta(days=7)).strftime("%Y-%m-%d")
            added = subprocess.run(
                [sys.executable, todo_write,
                 "add", todo_task, "Med", due, f"From networking log on {log_date}"],
                capture_output=True, text=True, encoding="utf-8", env=todo_env,
                cwd=str(repo_root),
            )
            try:
                todo_added = (added.returncode == 0
                              and json.loads(added.stdout).get("status") == "ok")
            except ValueError:
                todo_added = False
        except Exception:
            pass  # todo creation is best-effort

    # Auto-update outreach-log.md only when the caller said the contact reached the user
    # (--direction in or both). The summary is never read for this.
    outreach_updated = False
    if would_flip and not backdated:
        outreach_updated = update_outreach_status(repo_root, args.name)

    extra = {}
    if backdated:
        extra = {"backdated": True, "newest_entry": prior_newest,
                 "skipped": [s for s, on in (("follow-up to-do", would_todo),
                                             ("outreach status check", would_flip)) if on]}
    out_ok("log", f"Logged interaction for {args.name}: {args.summary}",
           name=args.name, date=log_date, stored=file_holds(networking_path, entry),
           outreach_log_updated=outreach_updated,
           todo_added=todo_added, todos_file=TODOS_FILE, **extra)


def check_artifact_arg(args) -> None:
    """--artifact belongs to --capture, and --capture needs it: the send's outreach-log row
    is written from the link, and the Artifact cell is the one fact only this step knows."""
    artifact = getattr(args, "artifact", None)
    if artifact is not None and not args.capture:
        out_error("--artifact is stored on a draft capture; it needs --capture",
                  "artifact_needs_capture")
    if args.capture and artifact is None:
        out_error("--capture needs --artifact (`none`, or <type>:<ref> for what rode along): "
                  "the send's outreach-log row is written from it", "artifact_required")
    if args.capture:
        import artifact_vocab
        problem = artifact_vocab.check_cell(artifact) if artifact.strip() else "empty"
        if problem:
            out_error(f"--artifact {artifact!r}: {problem}", "invalid_artifact",
                      valid_tokens=artifact_vocab.valid_tokens())


def capture_direction(args, log_date: str | None = None) -> str:
    """Check the capture a draft is logged with (G77 a) and return the direction: always none.

    The call is accepted only when the capture's meta names a contact equal to the log name and
    a channel equal to --type, the capture's date is today, and the date, type, summary, content
    and followup equal what open_draft.py --log rebuilds from the stored draft. A capture folder
    never decides that a send happened (G73): the entry is always written plain."""
    if args.direction != "none":
        out_error("--capture logs a draft, which is not yet a send: pass --direction none. "
                  "The entry is marked outbound when the send is confirmed "
                  "(draft_capture.py confirm <id> unchanged|edited).", "capture_needs_plain")
    import draft_capture
    try:
        meta = draft_capture.read_meta(args.capture)
    except (OSError, ValueError):
        out_error(f"no draft capture with id {args.capture!r} "
                  f"(draft_capture.py pending lists them)", "capture_not_found")
    if meta.get("networking"):
        out_error(f"capture {args.capture} is already logged as {meta['networking']}; "
                  f"do not log the same draft twice", "capture_already_linked",
                  existing=meta["networking"])
    if meta.get("status") == "not-sent":
        out_error(f"capture {args.capture} is confirmed not sent, so there is nothing to log",
                  "capture_not_sent")
    if not meta.get("contact"):
        out_error(f"capture {args.capture} names no contact (it was made before this rule, or "
                  f"is a draft to a personal address)", "capture_has_no_contact")
    if sanitize_cell(meta["contact"]).lower() != sanitize_cell(args.name).lower():
        out_error(f"capture {args.capture} is for {meta['contact']}, not {args.name}",
                  "capture_contact_mismatch")
    if (meta.get("channel") or "") != args.type:
        out_error(f"capture {args.capture} is a {meta.get('channel')} draft but --type is "
                  f"{args.type}", "capture_contact_mismatch")
    want = draft_capture.rebuild_log_values(args.capture)
    if want["date"] != date.today().strftime("%Y-%m-%d"):
        out_error(f"capture {args.capture} was opened on {want['date']}, not today; confirm it "
                  f"or open the draft again", "capture_date_not_today")
    got = {"date": log_date, "type": args.type, "summary": args.summary,
           "content": args.content or "", "followup": args.followup or ""}
    if any(got[k] != want[k] for k in got):
        out_error(f"the log text differs from the stored draft of capture {args.capture}; use "
                  f"open_draft.py --log {args.capture}", "capture_text_mismatch")
    return "none"


def capture_marker(args, lines: list) -> str:
    """The marker line `log --capture` writes (G77 a, G74):
    `<!-- capture ID to ADDR[,CC...] [subject-sha256 HASH] at ISO-TIME -->`. ADDR is the roster
    Email read now, written only when the capture's stored `to` equals it (case folded), else
    capture_address_mismatch; a blank `to` writes `-`. The time is the tool's clock as an aware
    UTC instant; no argument sets it."""
    import draft_capture
    import sent_check
    meta = draft_capture.read_meta(args.capture)
    row = find_contact_row(lines, args.name)
    cols = (parse_cols(lines[row]) + ["—"] * 7)[:7]
    roster = cols[6].strip()
    roster = "" if roster in ("—", "-") else roster
    stored_to = _split_addresses(meta.get("to") or "")
    if stored_to and (len(stored_to) != 1 or stored_to[0].lower() != roster.lower()):
        out_error(f"capture {args.capture} was drafted to {meta.get('to')!r}, which is not "
                  f"{args.name}'s roster Email; nothing was logged", "capture_address_mismatch")
    cc = _split_addresses(meta.get("cc") or "")
    parts = [roster if stored_to else "-", *cc] if stored_to else ["-"]
    out = f"<!-- capture {args.capture} to {','.join(parts)}"
    if (meta.get("subject") or "").strip():
        out += f" subject-sha256 {sent_check.subject_hash(meta['subject'])}"
    return out + f" at {sent_check.now_instant()} -->"


def cmd_mark_sent(args, networking_path: Path, dry_run: bool) -> None:
    """Mark one plain entry `(outbound)` on proof, or with --undo put an outbound one back to
    plain. The entry is found by --capture ID (its marker line) or by exact date, type and
    summary. Without proof (a Gmail match on the stored values, or the owner's line at the
    terminal) it writes nothing but an unconfirmed line and exits 1 with send_unconfirmed.

    Run by draft_capture.py confirm in process, and by the owner for a paste-mode send."""
    if args.capture:
        entry = {"capture": args.capture}
    else:
        missing = [f for f in ("date", "type", "summary") if not getattr(args, f)]
        if missing:
            out_error("mark-sent needs --capture ID, or --date, --type and --summary: missing "
                      + ", ".join("--" + m for m in missing), "missing_entry")
        entry = {"date": args.date, "type": args.type, "summary": args.summary}
    res = _record_sent(args.name, entry, networking_path, None, None, args.sent_message_id,
                       args.outcome, args.screenshot, args.undo, dry_run)
    if res["status"] != "ok":
        extra = {k: v for k, v in res.items() if k not in ("status", "message", "code")}
        out_error(res["message"], res["code"], **extra)
    out_ok("mark-sent", f"{'Would mark' if dry_run else 'Marked'} {args.name} entry "
           f"(line {res['line']}) as {res.get('type') or 'plain'}",
           name=args.name, line=res["line"], type=res.get("type"), changed=res["changed"],
           proof=res.get("proof"), dry_run=dry_run)


def cmd_correct_text(args, networking_path: Path, dry_run: bool) -> None:
    """Put the sent text into an entry that still quotes the draft (Q416 a, 2026-12-27: sends
    confirmed as edited before confirm did this itself). Only the quoted block changes, and only
    when it is exactly the stored draft; the capture, the heading and the markers stay."""
    import draft_capture
    try:
        meta = draft_capture.read_meta(args.capture)
        sent = draft_capture.body_of((draft_capture.store_dir() / args.capture
                                      / draft_capture.SENT_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out_error(f"capture {args.capture!r} does not exist or holds no sent text",
                  "no_sent_text")
    if meta.get("status") != "edited" or not meta.get("networking"):
        out_error(f"capture {args.capture} is not an edited send that is linked to an entry",
                  "not_an_edited_send")
    linked = meta["networking"]["name"]
    if args.name.strip().lower() != linked.strip().lower():      # as contact_line_indices does
        out_error(f"capture {args.capture} is for {linked}, not {args.name}",
                  "capture_contact_mismatch")
    content, lines = load_lines(networking_path)
    try:
        try:
            i, _ = _find_entry(lines, args.name, {"capture": args.capture})
        except ValueError as e:
            if e.args[0] != "capture_has_no_entry":
                raise
            # An entry logged before the capture marker: the link holds its date, type, summary.
            i, _ = _find_entry(lines, args.name, meta["networking"])
    except ValueError as e:
        out_error(e.args[1], e.args[0])
    draft = draft_capture._body_of_capture(args.capture)
    state, _ = swap_quoted_text(lines, i, {"new": sent, "known": [draft]})
    if state == "left":
        out_error(f"the quoted text of the entry at line {i + 1} is not exactly the draft of "
                  f"capture {args.capture} (or the sent text holds a comment mark), so nothing "
                  f"was changed", "text_not_draft")
    if state == "replaced":
        commit_lines(networking_path, lines, content, dry_run)
    out_ok("correct-text", f"entry of {args.name} at line {i + 1}: {state}", name=args.name,
           line=i + 1, entry_text=state, dry_run=dry_run)


def cmd_audit_sent(networking_path: Path) -> None:
    """Read-only: outbound entries with no proof line (legacy, and any after the landing)."""
    content, lines = load_lines(networking_path)
    out_ok("audit-sent", "outbound entries with no sent-proof line", **audit_sent(lines))


def cmd_update(args, networking_path: Path, dry_run: bool) -> None:
    """Update fields on an existing contact row, leaving the rest untouched.

    Exists because backfilling a single field previously meant remove + re-add,
    which archived the contact's Interaction Log section behind an "[ARCHIVED]"
    header and created a second one, leaving residue to clean up by hand.

    `Added` is never updated: it records when the contact entered the roster.
    """
    fields = {
        1: ("company", args.company),
        2: ("role", args.role),
        3: ("relationship", args.relationship),
        5: ("last_interaction", args.last_interaction),
        6: ("email", args.email),
    }
    given = {idx: (name, val) for idx, (name, val) in fields.items() if val is not None}
    if not given:
        out_error(
            "no fields given: pass at least one of --company / --role / "
            "--relationship / --last-interaction / --email. An update that "
            "changes nothing but reports ok is a silent no-op.",
            "no_fields",
        )

    for idx, (fname, val) in given.items():
        # A pipe splits the markdown row and silently shifts every later column.
        if "|" in val:
            out_error(f"--{fname.replace('_','-')} may not contain '|' "
                      f"(it would break the table row): {val!r}", "invalid_field")
    if args.email is not None and args.email.strip() and "@" not in args.email:
        out_error(f"invalid email {args.email!r}: must contain '@'", "invalid_email")

    content, lines = load_lines(networking_path)

    contacts_start, contacts_end = find_section(lines, r"^##\s+Contacts")
    if contacts_start == -1:
        out_error("Could not find ## Contacts section", "missing_section")

    row_idx, cols = -1, None
    for i in range(contacts_start, contacts_end):
        if is_data_row(lines[i]):
            c = parse_cols(lines[i])
            if c and c[0].lower() == args.name.lower():
                row_idx, cols = i, c
                break
    if row_idx == -1:
        out_error(f"No contact found for: {args.name}", "not_found")

    if len(cols) != 7:
        out_error(f"Row for {args.name} has {len(cols)} columns, expected 7 - "
                  f"fix the stray '|' by hand before retrying", "malformed_row",
                  row=row_idx + 1, column_count=len(cols))

    if 6 in given:
        confirm_email_change(args.name, cols[6], args.email, dry_run)
    old_company = cols[1]
    for idx, (_, val) in given.items():
        cols[idx] = val.strip() if val.strip() else "\u2014"

    lines[row_idx] = fmt_contact_row(*cols[:7])

    # The Interaction Log header embeds the company. Leaving it stale silently
    # desyncs the roster from the log.
    if args.company is not None and args.company.strip() != old_company:
        log_start, _ = find_contact_log_section(lines, args.name)
        if log_start != -1:
            new_company = args.company.strip()
            lines[log_start] = (f"### {args.name} \u2014 {new_company}"
                                if new_company and new_company != "\u2014"
                                else f"### {args.name}")

    commit_lines(networking_path, lines, content, dry_run)
    if dry_run:
        out_ok("update", f"Would update contact: {args.name}",
               dry_run=True, name=args.name,
               fields={n: v for _, (n, v) in given.items()},
               would_mutate=[{"file": str(networking_path)}])
        return
    out_ok("update", f"Updated contact: {args.name}", name=args.name,
           fields={n: v for _, (n, v) in given.items()})


def cmd_remove(args, networking_path: Path, dry_run: bool) -> None:
    content, lines = load_lines(networking_path)

    # Remove from Contacts table
    contacts_start, contacts_end = find_section(lines, r"^##\s+Contacts")
    removed, removed_email = False, ""
    if contacts_start != -1:
        for i in range(contacts_start, contacts_end):
            if is_data_row(lines[i]):
                cols = parse_cols(lines[i])
                if cols and cols[0].lower() == args.name.lower():
                    removed_email = cols[6] if len(cols) > 6 else ""
                    lines.pop(i)
                    removed = True
                    break

    if not removed:
        out_error(f"Contact not found: {args.name}", "not_found")

    # Prepend [ARCHIVED] to interaction log section heading
    log_sec_start, _ = find_contact_log_section(lines, args.name)
    if log_sec_start != -1:
        lines[log_sec_start] = lines[log_sec_start].replace("### ", "### [ARCHIVED] ", 1)

    commit_lines(networking_path, lines, content, dry_run)
    if dry_run:
        out_ok("remove", f"Would archive contact: {args.name}",
               dry_run=True,
               would_mutate=[{"file": str(networking_path)}])
        return
    out_ok("remove", f"Archived contact: {args.name}", name=args.name)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def parse_args():
    p = JsonArgumentParser(description="Atomic mutations for data/networking.md.")
    p.add_argument("--repo-root", default=None)
    p.add_argument("--dry-run", action="store_true")

    sub = p.add_subparsers(dest="command")

    add_p = sub.add_parser("add")
    add_p.add_argument("name")
    add_p.add_argument("--company",      default=None)
    add_p.add_argument("--role",         default=None)
    add_p.add_argument("--relationship", default=None)
    add_p.add_argument("--email",        default=None,
                       help="Contact email. The Email column already exists in the "
                            "schema; without this flag it could only ever be filled "
                            "by hand.")
    add_p.add_argument("--force", action="store_true",
                       help="Add even if a fuzzy name match to an existing contact is found.")

    upd_p = sub.add_parser("update")
    upd_p.add_argument("name")
    upd_p.add_argument("--company",          default=None)
    upd_p.add_argument("--role",             default=None)
    upd_p.add_argument("--relationship",     default=None)
    upd_p.add_argument("--email",            default=None)
    upd_p.add_argument("--last-interaction", dest="last_interaction", default=None)

    log_p = sub.add_parser("log")
    log_p.add_argument("name")
    log_p.add_argument("--date",     default=None)
    log_p.add_argument("--time",     default=None,
                       help="Time of day (14:05 or 2:05 PM). Sorts the entry among same-date "
                            "entries and is stored as a hidden marker under the heading.")
    log_p.add_argument("--type",     default="other")
    log_p.add_argument("--summary",  required=True)
    log_p.add_argument("--followup", default=None)
    log_p.add_argument("--content",  default=None)
    log_p.add_argument("--direction", required=True, choices=("in", "out", "both", "none"),
                       help="in: the contact reached the user (type gets ' (inbound)', and the "
                            "outreach-log row flips to Replied). out: the user reached them "
                            "(' (outbound)', no flip). both: one note records a message "
                            "each way (' (two-way)', flips). none: neither, e.g. a note or "
                            "a meeting (type unchanged, no flip).")
    log_p.add_argument("--check", action="store_true",
                       help="Run every check the log would run (roster, duplicate reply, "
                            "capture) under the networking.md lock and write nothing: exit 0 "
                            "with checked=true, or the refusal the log would give.")
    log_p.add_argument("--new-reply", dest="new_reply", action="store_true",
                       help="Log a reply even though the contact's newest directional entry "
                            "is already a reply with no message from the user after it. Use "
                            "only for a genuinely new message from them; without it the "
                            "log refuses with code possible_duplicate_reply.")
    log_p.add_argument("--no-todo", action="store_true",
                       help="Do not write the follow-up todo to data/job-todos.md. The "
                            "Follow-up line is still logged. Use when a session must "
                            "not touch the todos file.")

    log_p.add_argument("--artifact", default=None,
                       help="With --capture (required there): `none`, or <type>:<ref> for what "
                            "rode along (tools/artifact_vocab.py). The send's outreach-log row "
                            "takes it as its Artifact cell.")
    log_p.add_argument("--capture", default=None,
                       help="The draft_capture id open_draft.py printed for this draft. "
                            "Requires --direction none: the entry is logged plain and linked "
                            "to the capture, and draft_capture.py confirm marks it outbound "
                            "when the send is confirmed.")

    mark_p = sub.add_parser("mark-sent")
    mark_p.add_argument("name")
    mark_p.add_argument("--capture", default=None,
                        help="Find the entry by its capture marker (--date, --type and "
                             "--summary are then not needed).")
    mark_p.add_argument("--date", default=None)
    mark_p.add_argument("--type", default=None, help="The entry's type without a suffix.")
    mark_p.add_argument("--summary", default=None)
    mark_p.add_argument("--sent-message-id", dest="sent_message_id", default=None,
                        help="A Gmail message id to test against the entry's stored values "
                             "(ignored for an entry with no stored address).")
    mark_p.add_argument("--outcome", choices=("unchanged", "edited"), default="unchanged")
    mark_p.add_argument("--screenshot", default=None,
                        help="With the owner's typed line: record the file's sha256.")
    mark_p.add_argument("--undo", action="store_true",
                        help="Put an outbound entry back to plain (a send re-confirmed as "
                             "not sent).")
    cor_p = sub.add_parser("correct-text")
    cor_p.add_argument("name")
    cor_p.add_argument("--capture", required=True,
                       help="A capture confirmed as edited. Refuses when the entry's quoted text "
                            "is not exactly its draft.")
    sub.add_parser("audit-sent")

    rem_p = sub.add_parser("remove")
    rem_p.add_argument("name")

    return p.parse_args()


@contextmanager
def networking_lock(networking_path: Path, dry_run: bool):
    """Hold the advisory lock on networking.md from the read to the save (round 7 F1).

    `log` checks for an open reply and then saves; without a lock two writers could both
    pass the check before either saved, and the reply was logged twice. Under the lock the
    second writer reads the file only after the first has saved, sees the reply, and
    refuses it. `mark-sent` takes the same lock so a confirm cannot overwrite a concurrent
    log. A lock still held elsewhere after NETWORKING_LOCK_TIMEOUT seconds (default 30)
    is refused with code `locked` and nothing is written. A dry run reads only."""
    if dry_run:
        yield
        return
    # remember_apply holds this lock for a whole call and runs `log` as its child; the child
    # must not wait for its own parent (round 8). Only the real parent's pid counts, so the
    # variable cannot open the file to an unrelated process.
    if os.environ.get("NETWORKING_LOCK_HELD_BY") == str(os.getppid()):
        yield
        return
    timeout = float(os.environ.get("NETWORKING_LOCK_TIMEOUT", "30"))
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(inbox_lock.file_lock(networking_path, timeout=timeout))
        except inbox_lock.LockTimeout:
            out_error(f"{networking_path} is locked by another writer (waited {timeout:g} s); "
                      f"nothing was written, rerun the command", "locked")
        yield


def main() -> None:
    args = parse_args()
    if not args.command:
        out_error("Usage: networking_write.py <add|log|remove> [args...]")

    repo_root       = Path(args.repo_root) if args.repo_root else Path.cwd()
    networking_path = repo_root / NETWORKING_FILE
    # The name is escaped the way fmt_contact_row stores it, once, for every command, so
    # the row it writes and the row a later log or update looks up are the same text.
    # Every subcommand takes a positional name.
    if hasattr(args, "name"):
        args.name = sanitize_cell(args.name)

    # Every command that reads networking.md and replaces it whole holds the lock from the
    # read to the save (Codex 11-27 1655.F1: add, update and remove ran without it, so a
    # concurrent writer's save in between was erased while both reported success).
    if args.command == "add":
        with networking_lock(networking_path, args.dry_run):
            cmd_add(args, networking_path, args.dry_run)
    elif args.command == "update":
        with networking_lock(networking_path, args.dry_run):
            cmd_update(args, networking_path, args.dry_run)
    elif args.command == "log":
        with networking_lock(networking_path, args.dry_run):
            cmd_log(args, networking_path, repo_root, args.dry_run)
    elif args.command == "mark-sent":
        with networking_lock(networking_path, args.dry_run):
            cmd_mark_sent(args, networking_path, args.dry_run)
    elif args.command == "correct-text":
        with networking_lock(networking_path, args.dry_run):
            cmd_correct_text(args, networking_path, args.dry_run)
    elif args.command == "audit-sent":
        cmd_audit_sent(networking_path)
    elif args.command == "remove":
        with networking_lock(networking_path, args.dry_run):
            cmd_remove(args, networking_path, args.dry_run)
    else:
        out_error(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
