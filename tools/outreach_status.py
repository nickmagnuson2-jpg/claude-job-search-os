#!/usr/bin/env python3
"""
outreach_status.py — Derive send-state for a recipient from data/outreach-log.md.

WHY THIS EXISTS (read before changing the semantics)
----------------------------------------------------
An interview prep doc's Logistics block once asserted: "CV already sent, do not
re-offer it." The sole basis was that a draft file existed under output/. The CV had
never been delivered: the address bounced and the recipient later asked for it
again. Three false facts, and the damaging one was SUPPRESSIVE: it instructed the user not
to take the corrective action.

Two corrections to the naive fix are load-bearing, and both are easy to undo by
accident:

  1. TRANSMISSION IS NOT RECEIPT. The log records that recipient as `Sent`. A tool keyed
     on a single `sent` boolean returns true and re-authorizes the identical false
     sentence. `sent` and `delivered` are separate fields here, and only `delivered`
     may unlock suppressive phrasing.

  2. RECEIPT IS PER-ARTIFACT, NOT PER-RECIPIENT. Log rows are per-message and the only
     artifact signal is free text in the Summary cell. The defect recipient had
     `Replied` rows on UNRELATED threads, so a recipient-scoped `delivered` returns true
     and re-authorizes the same sentence a second way. `delivered` is therefore only
     ever computed over rows matching a named artifact token, and a query with no
     --artifact can never report delivered:true.

Everything else is bookkeeping. If a future edit collapses sent/delivered or drops the
artifact scope, the suppressive-claim defect is live again.

Exit codes: 0 clean (including not_found) | 1 unreadable/malformed log or a failed
write-back assertion | 2 ambiguous recipient, ambiguous --set-status target, or a missing
or malformed --append value | 3 unrecognized status | 4 unknown artifact token.

`--append` is the one writer of a NEW row. Since 2026-12-17 (owner ruling Q280 a) one caller
runs it: tools/draft_capture.py, once, when a send is confirmed (`--append --check` first,
which validates and writes nothing). It refuses an unknown status or artifact token and
prints the row's pointer, `<log>:<line>`, for a BUILD-LOG `sent:` line.
"""
import argparse
import json
import os
import tempfile
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_vocab  # noqa: E402
import md_table  # noqa: E402
from outreach_read import LogError, check_structure  # noqa: E402  (structure check only; no row is read here)

DEFAULT_LOG = "data/outreach-log.md"
LOCAL_VALIDATORS = "tools/.local-validators.json"
# Exit code for "there was nothing to validate against". Not 0: until 2026-10-13 a
# missing validators file, or one with no cases for this tool, printed SKIPPED and
# exited as a success, and nothing ran the mode anyway. Not 2: argparse uses it.
NO_CASES_EXIT = 3

# The frozen stamp format. check_prep_doc.py parses this exact string; bumping the
# format means bumping TOOL_VERSION and teaching check_prep_doc the new shape.
TOOL_VERSION = 2
STAMP_TEMPLATE = (
    "<!-- outreach_status: recipient={recipient} artifact={artifact} "
    "delivered={delivered} as_of={as_of} tool_version={version} -->"
)

KNOWN_STATUSES = {
    "Drafted", "Sent", "Replied", "No reply",
    "Bounced", "Delivered", "Delivery unknown",
    # Terminal (2026-10-29, todo #120): the thread is resolved and expects nothing more,
    # so it leaves every awaiting-response list. Before this a "No reply" row sat in
    # /standup's awaiting list and outreach_pending's overdue list forever.
    "Closed",
}
# A bounce is still a transmission — it left the user's outbox. That is exactly why `sent`
# alone must never license a suppressive claim.
#
# `No reply` is here deliberately: it means "sent, and nobody wrote back", which is a
# transmission with no receipt evidence. It contributes to `sent` and never to
# `delivered`, so it can never unlock suppression. (The spec's state-derivation
# bullet omitted it while its OQ1 resolution required it; OQ1 is the decision.)
#
# The set itself lives in tools/outreach_sends.py, the one "outreach sent" rule every metric
# reads (owner ruling Q281 a, 2026-12-17). It added "Delivery unknown", which this copy
# lacked: a message whose delivery is unknown still left the outbox.
import outreach_sends  # noqa: E402  (the one send rule: the QUERY path reads sends(), Q322 a)
from outreach_sends import (OPEN_STATUSES, SENT_STATUSES, canonical_status,  # noqa: E402
                            is_unresolved_read, recipients, same_company)
# Statuses that carry information about whether the message actually ARRIVED.
RECEIPT_STATUSES = {"Replied", "Delivered", "Bounced"}
POSITIVE_RECEIPT = {"Replied", "Delivered"}

COLUMNS = ("date", "skill", "channel", "recipient", "company", "summary", "status")


# ---------------------------------------------------------------- normalization


def normalize(text: str) -> str:
    """Casefold, strip accents, collapse whitespace, strip surrounding punctuation."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    collapsed = re.sub(r"\s+", " ", stripped.casefold()).strip()
    return collapsed.strip(" .,;:!?\"'`()[]")


# ---------------------------------------------------------------- log parsing


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LogError(f"cannot read log: {exc}") from exc


def _is_separator(line: str) -> bool:
    """A table separator row: a '|' line whose cells hold only '-' and spaces (check_structure's test)."""
    if not line.lstrip().startswith("|"):
        return False
    cells = [c.strip() for c in line.strip().split("|")][1:-1]
    return bool(cells) and set("".join(cells)) <= set("- ") and "-" in "".join(cells)


def log_records(text: str) -> list[dict]:
    """Every outreach-log row, in file order, as the WRITERS address it: through
    outreach_sends.sends() (a send row) and unsent_rows() (Drafted, unknown status), each
    carrying its physical `_line`. No row of the file is parsed in this module (Q325 b).
    sends() is given no networking text, so no row is changed by an absorbed entry, and the
    record's `status` is the Status cell as written (status_cell)."""
    recs = outreach_sends.sends(text, "") + outreach_sends.unsent_rows(text)
    recs = [r for r in recs if r["source"] == "outreach-log"]
    recs.sort(key=lambda r: r["_line"])
    return [{**r, "summary": r["subject"], "status": r["status_cell"],
             "artifact": r.get("artifact", "")} for r in recs]


# ---------------------------------------------------------------- resolution


def resolve_recipient(rows: list[dict], query: str, company: str | None) -> tuple[str, list[dict], list[str]]:
    """Resolve `query` to rows via the ladder. Returns (resolution, rows, candidates).

    Ladder — the FIRST step yielding exactly one distinct person wins:
      1. exact normalized full-name match
      2. last-token (surname) match
      3. single-token candidate matched against a single-token query

    Steps 2 and 3 yielding more than one distinct person is `ambiguous`, never a guess.
    """
    pool = rows
    if company:
        # The one company matcher; a blank company on either side matches nothing.
        pool = [r for r in pool if same_company(company, r["company"])]

    nquery = normalize(query)
    qtokens = nquery.split()

    # person-key -> rows, built once and reused by every ladder step
    exact: dict[str, list[dict]] = {}
    surname: dict[str, list[dict]] = {}
    single: dict[str, list[dict]] = {}

    for row in pool:
        for cand in recipients(row["recipient"]):
            ncand = normalize(cand)
            if not ncand:
                continue
            ctokens = ncand.split()
            if ncand == nquery:
                exact.setdefault(ncand, []).append(row)
            if len(qtokens) > 0 and ctokens and ctokens[-1] == qtokens[-1]:
                surname.setdefault(ncand, []).append(row)
            if len(ctokens) == 1 and len(qtokens) == 1 and ctokens[0] == qtokens[0]:
                single.setdefault(ncand, []).append(row)

    for resolution, bucket in (("exact", exact), ("surname", surname), ("single_token", single)):
        if not bucket:
            continue
        if len(bucket) == 1:
            only = next(iter(bucket.values()))
            # de-dup rows while preserving file order (a row can match twice)
            seen, uniq = set(), []
            for r in only:
                if id(r) not in seen:
                    seen.add(id(r))
                    uniq.append(r)
            return resolution, uniq, sorted(bucket)
        return "ambiguous", [], sorted(bucket)

    return "not_found", [], []


# ---------------------------------------------------------------- state


def derive_state(matched: list[dict], artifact: str | None) -> dict:
    """Compute sent / delivered / awaiting_reply. Monotonic over rows, not latest-wins."""
    # Every status is read through the one classifier, so "Sent 11:39 AM + resume attached"
    # is a Sent row here as in every other reader (7.F3). The cell is kept for display.
    matched = [{**r, "_cell": r["status"], "status": canonical_status(r["status"]) or r["status"]}
               for r in matched]
    statuses = [r["status"] for r in matched]
    unrecognized = sorted({s for s in statuses if s not in KNOWN_STATUSES})
    known = [r for r in matched if r["status"] in KNOWN_STATUSES]

    # TRANSMISSION sense, not mention sense. A Summary cell that merely NAMES the
    # artifact (a CV merely offered, a deck promised for later, a thread whose SUBJECT is
    # about a resume) is not receipt evidence -- and on the live log such rows carry
    # `Replied`, so scoping
    # on mentions returns delivered:true for a CV that was never sent. That is the
    # 2026-08-10 defect wearing a different hat. See artifact_vocab.find_transmitted_in_text.
    # A filled Artifact cell is the record and wins over the Summary text; a row with an
    # empty cell (not recorded, the pre-column history) falls back to the Summary reading.
    # Without the cell the new types (page, takehome, note) were invisible to this query,
    # which reads only words like "CV" or "deck" out of the Summary (review, 2026-10-26).
    artifact_rows = []
    if artifact:
        artifact_rows = [
            r for r in known
            if (r.get("artifact", "").split(":", 1)[0] == artifact if r.get("artifact")
                else artifact in artifact_vocab.find_transmitted_in_text(r["summary"]))
        ]

    sent = any(canonical_status(r["status"]) in SENT_STATUSES for r in known)

    # Tri-state, and ONLY over artifact-scoped rows. With no --artifact this is always
    # "unknown" -- a recipient-level query must never be able to license suppression.
    delivered: object = "unknown"
    if artifact_rows:
        if any(r["status"] in POSITIVE_RECEIPT for r in artifact_rows):
            delivered = True
        else:
            receipts = [r for r in artifact_rows if r["status"] in RECEIPT_STATUSES]
            if receipts and _latest(receipts)["status"] == "Bounced":
                delivered = False

    latest = _latest(known) if known else None
    # Only rows NEWER than the last Replied or Closed row decide: a Replied or Closed
    # ends that loop, and a later send opens a new one (10a, 849.F1, 856.F1; review
    # 2026-10-29: "a Replied anywhere" kept a recipient who answered once in May from
    # ever awaiting a reply again).
    closers = [r for r in known if r["status"] in ("Replied", "Closed")]
    cut = _latest(closers) if closers else None
    after = [r for r in known
             if cut is None or (r["date"], r["_line"]) > (cut["date"], cut["_line"])]
    awaiting = any(canonical_status(r["status"]) in SENT_STATUSES and r["status"] != "Replied"
                   for r in after)

    return {
        "matched_rows": [_public(r) for r in matched],
        "artifact_rows": [_public(r) for r in artifact_rows],
        "latest_status": latest["status"] if latest else "",
        "sent": sent,
        "delivered": delivered,
        "awaiting_reply": awaiting,
        "unrecognized_statuses": unrecognized,
    }


def _latest(rows: list[dict]) -> dict:
    """Latest by date; same-date ties resolve to the last-occurring row in file order."""
    return max(rows, key=lambda r: (r["date"], r["_line"]))


def _real_date(value: str) -> bool:
    """YYYY-MM-DD and a date that exists: 2026-13-40 and 2026-02-30 are refused (694.F1)."""
    import datetime as _dt
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        _dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _row_has_artifact(row: dict, artifact: str) -> bool:
    """The Artifact cell names this type; an empty cell (pre-column history) falls back to
    the Summary text. One rule for set-status and the queries (review round 12, 705.F2)."""
    cell = row.get("artifact", "")
    if cell:
        return cell.split(":", 1)[0] == artifact
    return artifact in artifact_vocab.find_in_text(row["summary"])


def _public(row: dict) -> dict:
    out = {k: row[k] for k in COLUMNS}
    if "_cell" in row:          # derive_state classified the status; show the cell as written
        out["status"] = row["_cell"]
    return {**out, "artifact": row.get("artifact", "")}


# ---------------------------------------------------------------- writer


def set_status(path: Path, recipient: str, date: str, artifact: str | None,
               new_status: str, only_open: bool = False) -> tuple[int, dict]:
    """Set one row's Status cell, addressed by (recipient AND date [AND artifact]).

    `artifact` is optional, for messages that carry none; then two rows on the date refuse.
    `only_open`: a row that is no longer Drafted, Sent or Delivered (a reply came in, it
    bounced) is not written. The answer is ok, with its own status as `after`.
    """
    def select(rows):
        resolution, matched, candidates = resolve_recipient(rows, recipient, None)
        if resolution == "ambiguous":
            return _refuse("ambiguous recipient", candidates)
        targets = [
            r for r in matched
            if r["date"] == date
            and (artifact is None or _row_has_artifact(r, artifact))
        ]
        if len(targets) != 1:
            reason = f"expected exactly 1 matching row, found {len(targets)}"
            if len(targets) > 1:
                reason += "; narrow it with --artifact"
            return _refuse(reason, [_public(r) for r in targets])
        now = targets[0]["status"]
        if only_open and canonical_status(now) not in OPEN_STATUSES:
            return 0, {"action": "set-status", "row": _public(targets[0]),
                       "before": now, "after": now, "ok": True}
        return targets[0]

    return write_status(path, select, new_status)


def set_latest_open(path: Path, recipient: str, new_status: str) -> tuple[int, dict]:
    """Set the status of the recipient's newest open (Drafted/Sent/Delivered) row.

    The log is chronological, so on a same-date tie the later row is the later message.
    This is the one entry point for "they replied" from other tools.
    """
    def select(rows):
        resolution, matched, candidates = resolve_recipient(rows, recipient, None)
        if resolution == "ambiguous":
            return _refuse("ambiguous recipient", candidates)
        open_rows = [r for r in matched if canonical_status(r["status"]) in OPEN_STATUSES]
        if not open_rows:
            return _refuse("no open row for recipient", [])
        return _latest(open_rows)

    return write_status(path, select, new_status)


def _refuse(reason: str, candidates: list) -> tuple[int, dict]:
    return 2, {"action": "set-status", "ok": False, "reason": reason, "candidates": candidates}


WRITE_ATTEMPTS = 3


def write_status(path: Path, select, new_status: str) -> tuple[int, dict]:
    """The only code that writes a Status cell. Same status = no-op.

    `select(rows)` returns the target row, or a `(code, payload)` refusal. Selection and
    the write use the same read of the file, and the file is re-read just before the
    atomic replace: if anything changed in between, the attempt is discarded and redone
    from a fresh read, so a concurrent edit to another row is kept rather than overwritten.
    Residual: a write landing between that last re-read and the replace itself.
    """
    for _ in range(WRITE_ATTEMPTS):
        text = _read(path)
        check_structure(text)
        target = select(log_records(text))
        if isinstance(target, tuple):
            return target

        lines = text.splitlines(keepends=True)
        idx = target["_line"] - 1
        cells = lines[idx].rstrip("\n").split("|")
        result = {"action": "set-status", "row": _public(target),
                  "before": cells[7].strip(), "after": new_status, "ok": True}
        if result["before"] == new_status:
            return 0, result
        cells[7] = f" {new_status} "
        lines[idx] = "|".join(cells) + ("\n" if lines[idx].endswith("\n") else "")

        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("".join(lines))
            if _read(path) != text:
                continue  # someone else wrote; redo from their version
            os.replace(tmp, path)
            return 0, result
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return 1, {"action": "set-status", "ok": False,
               "reason": f"the log changed during each of {WRITE_ATTEMPTS} attempts; re-run"}


# ---------------------------------------------------------------- sent, on proof only
# The status Sent is never taken from the command line (G73, RULING Q334 a): --set-status and
# --append refuse it with send_unproven. The two functions below are the only writers of Sent.
# Each reads data/networking.md and writes only when the contact's entry for that date is marked
# outbound and carries a sent-proof line, so no argument supplies the proof.

SENT_REFUSAL = {"ok": False, "code": "send_unproven",
                "reason": "send_unproven: the status Sent is written only by draft_capture.py "
                          "confirm, from a proof recorded in data/networking.md"}
_ENTRY_HEAD = re.compile(r"^####\s+(\d{4}-\d{2}-\d{2})\s*\|\s*([^|]*?)\s*\|")
_PROOF_LINE = re.compile(r"^<!--\s*sent-proof:\s*(gmail|owner)\b")


def entry_has_proof(networking_path: Path, name: str, date: str) -> bool:
    """True when the contact's section holds an entry dated `date`, marked outbound or
    two-way, with a sent-proof marker line directly under its heading."""
    try:
        lines = Path(networking_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    inside, want = False, " ".join(name.split()).casefold()
    for i, line in enumerate(lines):
        if line.startswith("## ") or line.startswith("### "):
            m = re.match(r"^###\s+(?:\[ARCHIVED\]\s+)?(.+?)(?:\s+[\u2014\u2013]|$)", line)
            inside = bool(m) and " ".join(m.group(1).split()).casefold() == want
            continue
        h = _ENTRY_HEAD.match(line) if inside else None
        if h and h.group(1) == date and re.search(r"\((outbound|two-way)\)", h.group(2)):
            j = i + 1
            while j < len(lines) and lines[j].startswith("<!--"):
                if _PROOF_LINE.match(lines[j]):
                    return True
                j += 1
    return False


def set_sent_with_proof(path: Path, networking_path: Path, recipient: str, date: str,
                        kind: str = "") -> tuple[int, dict]:
    """Set the recipient's open row dated `date` to Sent, when the entry holds a proof line."""
    if not entry_has_proof(networking_path, recipient, date):
        return 2, {"action": "set-status", **SENT_REFUSAL}
    return set_status(path, recipient, date, None, "Sent", True)


def append_sent_row(path: Path, networking_path: Path, values: dict) -> tuple[int, dict]:
    """append_row for a Sent row, written only when the entry holds a proof line."""
    if not entry_has_proof(networking_path, values.get("recipient", ""), values.get("date", "")):
        return 2, {"action": "append", **SENT_REFUSAL}
    return append_row(path, values)


# ---------------------------------------------------------------- row writer


# Cell order of a migrated (8-column) log. `--append` takes each as a flag of the same name.
APPEND_FIELDS = ("date", "skill", "channel", "recipient", "company", "summary", "status",
                 "artifact")
WIDE_LOG_PARTS = 10  # ['', 8 cells, '']


def _table_width(text: str) -> int:
    """Split-part count of the first table row (the header), 0 if there is no table."""
    first = next((ln for ln in text.splitlines() if ln.lstrip().startswith("|")), "")
    return len(first.split("|")) if first else 0


def _clean(value: str) -> str:
    """One line, no stray '|': a value can neither break its row nor add a column."""
    return md_table.safe_cell(" ".join(value.split()))


def check_append(values: dict) -> tuple[int, dict] | None:
    """None if `values` can be written as a row, else the (code, payload) refusal."""
    missing = [f for f in APPEND_FIELDS if not _clean(values.get(f) or "")]
    if missing:
        return 2, {"action": "append", "ok": False,
                   "reason": f"--append requires: {', '.join('--' + m for m in missing)}"
                             " (pass --artifact none when nothing rode along)"}
    if not _real_date(values["date"]):
        return 2, {"action": "append", "ok": False,
                   "reason": f"--date must be YYYY-MM-DD, got {values['date']!r}"}
    if values["status"] not in KNOWN_STATUSES:
        return 3, {"action": "append", "ok": False,
                   "reason": f"unrecognized status: {values['status']}",
                   "valid_statuses": sorted(KNOWN_STATUSES)}
    problem = artifact_vocab.check_cell(_clean(values["artifact"]))
    if problem:
        return 4, {"action": "append", "ok": False, "reason": problem,
                   "valid_tokens": artifact_vocab.valid_tokens()}
    return None


def insert_row(text: str, values: dict) -> tuple[str, int]:
    """The log text with one row inserted in date order, and that row's 1-based line.

    The row goes after the last row dated on or before it, so a same-day send lands
    after the day's earlier ones and a backdated send lands among its own dates. Raises
    LogError on a malformed log, or on a 7-column log (run the Artifact migration first).
    """
    check_structure(text, allow_empty=True)
    rows = log_records(text)
    if _table_width(text) != WIDE_LOG_PARTS:
        raise LogError("the log has no Artifact column; run the Artifact migration first")
    lines = text.splitlines(keepends=True)
    earlier = [r["_line"] for r in rows if r["date"] <= values["date"]]
    if earlier:
        idx = max(earlier)
    elif rows:
        idx = rows[0]["_line"] - 1
    else:   # a header-only log (a new user's first send): the row goes under the separator,
        # found with check_structure's separator test, whatever its spacing (`| --- |` or `|---|`)
        idx = max(i for i, ln in enumerate(lines, start=1) if _is_separator(ln))
    if not lines[idx - 1].endswith("\n"):
        lines[idx - 1] += "\n"
    lines.insert(idx, "| " + " | ".join(_clean(values[f]) for f in APPEND_FIELDS) + " |\n")
    return "".join(lines), idx + 1


NEW_LOG_TEXT = """# Outreach Log

> Appended by `tools/draft_capture.py confirm` when a send is confirmed (one row per send).
> Chronological order — newest entries at the bottom.
> Manual edits are fine. Status values: `Drafted` | `Sent` | `Replied` | `No reply` | `Bounced` | `Delivered` | `Delivery unknown`

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""


def check_row(path: Path, values: dict) -> tuple[int, dict]:
    """append_row's checks, writing nothing: the refusal, or (0, ok). Raises LogError when
    the log exists and cannot take a row (unreadable, malformed, no Artifact column). A
    missing log is fine: the first --append starts it."""
    refusal = check_append(values)
    if refusal:
        return refusal
    if path.exists():
        insert_row(_read(path), values)
    return 0, {"action": "append", "ok": True, "checked": True}


def append_row(path: Path, values: dict) -> tuple[int, dict]:
    """Validate, insert and write one row atomically. Payload carries `pointer`.

    The file is re-read just before the write; if it changed since the insert was
    computed, the attempt is redone from the fresh read, as write_status does.
    """
    refusal = check_append(values)
    if refusal:
        return refusal
    # A new user's first send (SU-8, 2026-11-29): there is no log yet, so start it with its
    # header. Only --append creates it; every reader still treats it as absent.
    created = not path.exists()
    if created:
        md_table.write_atomic(path, NEW_LOG_TEXT)   # makes data/ too (md_table.py:54)
    for _ in range(WRITE_ATTEMPTS):
        text = _read(path)
        new_text, line = insert_row(text, values)
        if _read(path) != text:
            continue  # someone else wrote; redo from their version
        md_table.write_atomic(path, new_text)
        row = {f: _clean(values[f]) for f in APPEND_FIELDS}
        return 0, {"action": "append", "ok": True, "row": row, "line": line,
                   "pointer": f"{path}:{line}", "created_file": created}
    return 1, {"action": "append", "ok": False,
               "reason": f"the log changed during each of {WRITE_ATTEMPTS} attempts; re-run"}


# ---------------------------------------------------------------- query


def query_records(log_text: str, networking_text: str) -> list[dict]:
    """What a query reads: every send of tools/outreach_sends.py (log rows and the networking
    entries no row stands for, a two-way entry a row absorbed already making it Replied), plus
    the log rows that are not sends (Drafted, unknown status), which the state reports but
    never counts as sent. Networking entries carry no Artifact or log line."""
    out = []
    for r in outreach_sends.sends(log_text, networking_text) + outreach_sends.unsent_rows(log_text):
        out.append({**r, "summary": r["subject"], "artifact": r.get("artifact", ""),
                    "_line": r.get("_line", 0)})
    return out


def query_status(log_path: Path, recipient: str, company: str | None,
                 artifact: str | None, as_of: str | None,
                 networking_path: Path | None = None) -> tuple[int, dict]:
    log_text = _read(log_path)
    check_structure(log_text)   # LogError on a malformed table; the rows come from sends()
    networking_path = networking_path or log_path.with_name("networking.md")
    try:
        networking_text = networking_path.read_text(encoding="utf-8")
    except OSError:
        networking_text = ""
    rows = query_records(log_text, networking_text)
    if as_of:
        rows = [r for r in rows if r["date"] <= as_of]

    resolution, matched, candidates = resolve_recipient(rows, recipient, company)

    result = {
        "recipient": recipient,
        "artifact": artifact or "none",
        "resolution": resolution,
        "candidates": candidates if resolution == "ambiguous" else [],
        "matched_rows": [],
        "artifact_rows": [],
        "latest_status": "",
        "sent": False,
        "delivered": "unknown",
        "awaiting_reply": False,
        "unrecognized_statuses": [],
        "as_of": as_of or "",
        "tool_version": TOOL_VERSION,
    }

    if resolution == "ambiguous":
        return 2, result
    if resolution == "not_found":
        return 0, result

    result.update(derive_state(matched, artifact))
    return (3 if result["unrecognized_statuses"] else 0), result


def render_stamp(result: dict) -> str:
    delivered = result["delivered"]
    rendered = delivered if isinstance(delivered, str) else ("true" if delivered else "false")
    return STAMP_TEMPLATE.format(
        recipient=normalize(result["recipient"]),
        artifact=result["artifact"],
        delivered=rendered,
        as_of=result["as_of"] or "",
        version=TOOL_VERSION,
    )


# ---------------------------------------------------------------- validate-local


def validate_local(log_path: Path) -> tuple[int, dict]:
    """Tier 2: assert real-data expectations from the gitignored validators file.

    Absent file, or no cases for this tool -> NO_CASES on stdout and exit 3. A validator
    that returns success when its expectations are missing is worse than no validator.
    """
    vpath = Path(LOCAL_VALIDATORS)
    if not vpath.exists():
        return NO_CASES_EXIT, {"status": "NO_CASES", "reason": f"{LOCAL_VALIDATORS} absent"}

    cases = json.loads(vpath.read_text(encoding="utf-8")).get("w1", [])
    if not cases:
        return NO_CASES_EXIT, {"status": "NO_CASES",
                               "reason": f"no 'w1' cases in {LOCAL_VALIDATORS}"}

    results, failed = [], 0
    for case in cases:
        code, actual = query_status(
            log_path, case["recipient"], case.get("company"),
            case.get("artifact"), case.get("as_of"),
        )
        mismatches = {
            k: {"expected": v, "actual": actual.get(k)}
            for k, v in case.get("expect", {}).items() if actual.get(k) != v
        }
        failed += bool(mismatches)
        results.append({
            "recipient": case["recipient"], "artifact": case.get("artifact"),
            "as_of": case.get("as_of"), "exit_code": code,
            "resolution": actual["resolution"], "sent": actual["sent"],
            "delivered": actual["delivered"],
            "pass": not mismatches, "mismatches": mismatches,
        })

    return (1 if failed else 0), {
        "status": "FAIL" if failed else "PASS",
        "cases": len(results), "failed": failed, "results": results,
    }


# ---------------------------------------------------------------- CLI


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    # --recipient is NOT required at the parser level: --validate-local is a valid
    # zero-argument invocation and argparse must not SystemExit(2) on it.
    parser.add_argument("--recipient")
    parser.add_argument("--company")
    parser.add_argument("--artifact")
    parser.add_argument("--as-of", dest="as_of")
    parser.add_argument("--log", default=DEFAULT_LOG)
    parser.add_argument("--networking", help="networking.md, read with the log through "
                                             "outreach_sends.sends (default: beside the log)")
    parser.add_argument("--stamp", action="store_true",
                        help="emit the frozen provenance comment instead of JSON")
    parser.add_argument("--set-status", action="store_true")
    parser.add_argument("--latest", action="store_true",
                        help="with --set-status: target the newest open row instead of --date")
    parser.add_argument("--date", help="required with --set-status")
    parser.add_argument("--status", help="required with --set-status")
    parser.add_argument("--validate-local", action="store_true", dest="validate_local")
    parser.add_argument("--append", action="store_true",
                        help="write one new row; needs --date --skill --channel --recipient "
                             "--company --summary --status --artifact (cell order), where "
                             "--artifact is <type>:<ref> or none")
    parser.add_argument("--check", action="store_true",
                        help="with --append: validate the row and that the log can take it "
                             "(readable, with an Artifact column), and write nothing")
    parser.add_argument("--skill")
    parser.add_argument("--channel")
    parser.add_argument("--summary")
    args = parser.parse_args()

    log_path = Path(args.log)

    if args.validate_local:
        code, payload = validate_local(log_path)
        print(json.dumps(payload, ensure_ascii=False))
        return code

    if (args.append or args.set_status) and args.status == "Sent":
        print(json.dumps({"action": "append" if args.append else "set-status", **SENT_REFUSAL}))
        return 2

    if args.append:
        if args.set_status:
            print(json.dumps({"error": "--append and --set-status are mutually exclusive"}))
            return 2
        values = {f: getattr(args, f) for f in APPEND_FIELDS}
        try:
            code, payload = (check_row(log_path, values) if args.check
                             else append_row(log_path, values))
        except LogError as exc:
            code, payload = 1, {"action": "append", "ok": False, "reason": str(exc)}
        print(json.dumps(payload, ensure_ascii=False))
        return code

    if args.artifact:
        canon = artifact_vocab.canonicalize(args.artifact)
        if canon is None:
            print(json.dumps({"error": f"unknown artifact token: {args.artifact}",
                              "valid_tokens": artifact_vocab.valid_tokens()}))
            return 4
        args.artifact = canon

    try:
        if args.set_status:
            if args.latest and args.date:
                print(json.dumps({"error": "--latest and --date are mutually exclusive"}))
                return 2
            required = ("recipient", "status") if args.latest else ("recipient", "date", "status")
            missing = [f for f in required if not getattr(args, f)]
            if missing:
                print(json.dumps({"error": f"--set-status requires: {', '.join('--' + m for m in missing)}"}))
                return 2
            if args.status not in KNOWN_STATUSES:
                print(json.dumps({"error": f"unrecognized status: {args.status}",
                                  "valid_statuses": sorted(KNOWN_STATUSES)}))
                return 3
            if args.latest:
                code, payload = set_latest_open(log_path, args.recipient, args.status)
            else:
                code, payload = set_status(log_path, args.recipient, args.date,
                                           args.artifact, args.status)
            print(json.dumps(payload, ensure_ascii=False))
            return code

        if not args.recipient:
            print(json.dumps({"error": "--recipient is required (or use --validate-local)"}))
            return 2

        code, result = query_status(log_path, args.recipient, args.company,
                                    args.artifact, args.as_of,
                                    Path(args.networking) if args.networking else None)
    except LogError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1

    print(render_stamp(result) if args.stamp else json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
