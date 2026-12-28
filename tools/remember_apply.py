#!/usr/bin/env python3
"""
remember_apply.py — Apply classified routing destinations from remember_classify.py.

Accepts:
  --note TEXT              Note text to write
  --note-file PATH         File containing note text (Windows shell-escaping safety)
  --destinations '[...]'   JSON array of destination dicts from remember_classify.py
  --destinations-file PATH File containing destinations JSON (Windows shell-escaping safety)
  --repo-root PATH         Repository root. Defaults to cwd.
  --dry-run                Return JSON contract without writing.

Destination types handled (11):
  personal_capture → <personal-vault>/data/inbox.md — #personal short-circuit;
                     writes NOTHING into this repo (see remember_classify step 0)
  contact_note    → data/networking.md — logged through networking_write.py log (the only
                    writer of that file; the contact must be in its Contacts table). Needs "direction":
                    in / out / both / none (who reached whom, asked by /remember, never
                    inferred). `in` and `both` also set the contact's newest open
                    outreach-log row to Replied.
  pipeline_note   → data/job-pipeline.md — append to Notes cell
  company_note    → data/company-notes/<slug>.md — prepend entry
  profile_update  → data/profile.md — append under ## Session Notes
  decision        → data/decisions.md — prepend dated entry (newest-first log)
  accomplishment  → data/accomplishments.md — prepend dated entry (newest-first log)
  general_note    → data/notes.md — append under ## Notes
  raw_capture     → inbox/ — create new file
  source_article  → data/source-articles/YYYYMMDD-<slug>.md — voice-pure commonplace-book entry
  deferred_idea   → data/inbox.md — prepend dated ## YYYY-MM-DD | <title> block

Output: JSON to stdout
  Single:  {"status": "ok", "action": "<type>", "summary": "..."}
  Multi:   {"status": "ok", "action": "multi_write", "results": [...]}
           one or more not written: {"status": "error", "code": "partial_write", "results": [...]}, exit 1
  Error:   {"status": "error", "message": "...", "code": "..."}

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/remember_apply.py \\
    --note "Jane asked for a call" \\
    --destinations '[{"type":"contact_note","entity":"Jane Doe","file":"data/networking.md","direction":"in"}]' \\
    --repo-root .
"""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock
import outreach_status  # noqa: E402
from networking_write import check_log_sequence, networking_lock  # noqa: E402
from md_table import find_section, is_sep_row, out_error, out_ok, parse_cols, read_file, write_atomic, writer_lock  # noqa: E402

NOTES_FILE      = "data/notes.md"
DECISIONS_FILE  = "data/decisions.md"
ACCOMPLISHMENTS_FILE = "data/accomplishments.md"
NETWORKING_FILE = "data/networking.md"
PIPELINE_FILE   = "data/job-pipeline.md"
PROFILE_FILE    = "data/profile.md"
OUTREACH_FILE   = "data/outreach-log.md"


# ---------------------------------------------------------------------------
# I/O helpers (self-contained)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Table row helpers
# ---------------------------------------------------------------------------


def is_data_row_generic(line: str) -> bool:
    if not line.startswith("|"):
        return False
    if is_sep_row(line):
        return False
    return True


# ---------------------------------------------------------------------------
# Section helpers
# ---------------------------------------------------------------------------


def ensure_section(lines: list, heading: str) -> int:
    """Ensure a ## heading exists at end of doc. Returns its start index."""
    pattern = r"^##\s+" + re.escape(heading.lstrip("# ").strip())
    start, _ = find_section(lines, pattern)
    if start != -1:
        return start
    lines.append("")
    lines.append(f"## {heading.lstrip('# ').strip()}")
    lines.append("")
    return len(lines) - 3


def section_end(lines: list, start: int) -> int:
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break
    return end


# ---------------------------------------------------------------------------
# Per-destination writers
# ---------------------------------------------------------------------------

def contact_note_refusal(note: str, destinations: list, net_content: str) -> dict | None:
    """The refusal for this call's contact notes, or None. Checked once, by apply_destinations'
    pre-flight, BEFORE any destination is written, so a refusal writes nothing at all
    (review round 2; round 5, 9.F1 and 11.F1).

      file_not_found            networking.md is missing or empty.
      not_found                 a contact is not in the Contacts table.
      possible_duplicate_reply  a reply note (in/both) for a contact whose newest
                                directional entry is already an unanswered reply, counting
                                this call's earlier notes; only a literal "new_reply": true
                                passes.

    The rule is NOT reimplemented here: networking_write.check_log_sequence runs the writer's
    own apply_log over the call's notes, in order, on a copy (round 7: two copies of the rule
    drifted twice). The returned refusal names the note's `index` and its normalised `name`.
    """
    notes = [d for d in destinations if d.get("type") == "contact_note"]
    if not notes:
        return None
    if not net_content:
        return {"code": "file_not_found",
                "message": "networking.md not found or empty, so no contact note can be logged."}
    refusal = check_log_sequence(
        net_content.splitlines(),
        [{"name": d.get("entity") or "", "direction": d.get("direction"),
          "new_reply": d.get("new_reply") is True} for d in notes],
        log_date=datetime.now().strftime("%Y-%m-%d"), entry_type="remember",
        summary=" ".join(note.split()))
    if refusal and refusal["code"] == "not_found":
        refusal["message"] = (f"{refusal['name'] or '(no name)'} is not in the Contacts table "
                              f"of data/networking.md, so the note cannot be logged there.")
    elif refusal and refusal["code"] == "possible_duplicate_reply":
        e = refusal["existing"]
        refusal["message"] = (f"{refusal['name']} already has a reply logged with no message "
                              f"from the user after it ({e['date']} | {e['type']}). If this note is "
                              f"that reply, it is already counted. If it is a new message from "
                              f"them, rerun this destination with \"new_reply\": true.")
    return refusal

def apply_contact_note(note: str, dest: dict, repo_root: Path) -> dict:
    """Log the note as a `#### YYYY-MM-DD | remember<suffix> | <note>` interaction for the
    contact, through `networking_write.py log`, the only writer of data/networking.md
    (finding 4.F1, 2026-11-04). That writer picks the contact's live section (creating it
    when missing), writes the canonical entry block, updates Last Interaction, and on
    direction in or both sets the newest open outreach-log row Replied. A contact who is not
    in the Contacts table is refused (`not_found`); apply_destinations' pre-flight refuses
    that, a missing networking.md and a duplicate reply before anything in the call is written.

    Duplicate replies are checked twice, on purpose. apply_destinations' pre-flight refuses
    the whole call before anything is written, including a second reply note for one contact
    in the same call. The writer then checks again under its lock, which catches a reply that
    another call logged after this pre-flight. Only a literal "new_reply": true skips both.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    entity = dest.get("entity", "").strip()
    path = repo_root / NETWORKING_FILE
    d = dest.get("direction")
    if d not in ("in", "out", "both", "none"):
        return {"status": "error", "type": "contact_note", "code": "direction_required",
                "message": "contact_note needs direction in, out, both or none: did they "
                           "reach the user (in), did the user reach them (out), both in this note "
                           "(both), or neither (none)?"}
    summary = " ".join(note.split())  # one header line
    cmd = [_sys.executable, str(Path(__file__).resolve().parent / "networking_write.py"),
           "--repo-root", str(repo_root), "log", entity, f"--date={today}",
           "--type=remember", f"--summary={summary}", f"--direction={d}", "--no-todo"]
    # Only the user's literal "new_reply": true reaches the writer as --new-reply. Every other
    # reply note keeps the writer's live open-reply check, so a reply that landed after this
    # call's pre-flight (an overlapping /remember, round 7 F1) is refused, not logged twice.
    # The pre-flight already refuses a second reply note for one contact in this call unless
    # it says new_reply: true, so the writer cannot refuse one of this call's own notes.
    if d in ("in", "both") and dest.get("new_reply") is True:
        cmd.append("--new-reply")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        out = {"status": "error", "code": "writer_failed",
               "message": (proc.stderr or "").strip()[-300:] or "networking_write.py gave no output"}
    if proc.returncode != 0 or out.get("status") != "ok":
        return {"status": "error", "type": "contact_note",
                "code": out.get("code") or "writer_failed",
                "message": f"networking_write.py log refused: {out.get('message')}"}
    result = {"status": "ok", "type": "contact_note", "file": str(path), "entity": entity,
              "direction": d}
    # A backdated log records history: the writer skipped the outreach step on purpose, so
    # the fallback below must not run it (review of e644b586, Codex F1, 2026-11-06).
    if d in ("in", "both") and not out.get("backdated"):
        if out.get("outreach_log_updated"):
            result.update({"outreach_log_updated": True,
                           "outreach_file": str(repo_root / OUTREACH_FILE)})
        else:
            # The writer set no row. Asking outreach_status the same question again gives
            # the reason (no open row, an ambiguous name, no log) for the warning; it cannot
            # set a row the writer could not.
            result.update(apply_outreach_reply(entity, repo_root))
    return result


def apply_outreach_reply(entity: str, repo_root: Path) -> dict:
    """Mark the entity's newest open outreach-log row Replied, via outreach_status (the
    only writer of that cell). -> {"outreach_log_updated": bool, plus "warning" (and
    "candidates" for an ambiguous name) when no row was updated}."""
    path = repo_root / OUTREACH_FILE
    if not path.exists():
        return {"outreach_log_updated": False,
                "warning": "No outreach-log.md found — logged to networking.md"}
    try:
        code, payload = outreach_status.set_latest_open(path, entity, "Replied")
    except outreach_status.LogError as exc:
        code, payload = 1, {"reason": str(exc)}
    if code == 0:
        return {"outreach_log_updated": True, "outreach_file": str(path)}
    reason = payload.get("reason", "unknown")
    out = {"outreach_log_updated": False}
    if reason == "no open row for recipient":
        out["warning"] = f"No open outreach row found for {entity} — logged to networking.md"
    else:
        out["warning"] = f"Outreach row not updated for {entity} ({reason}) — logged to networking.md"
        if payload.get("candidates"):
            out["candidates"] = payload["candidates"]
    return out


def apply_pipeline_note(note: str, dest: dict, repo_root: Path) -> dict:
    """Append `[date]: note` to the matching company's Notes cell, through
    `pipe_write.py note` (the pipeline's owner). It changes Notes only, so the note is not
    counted as a pipeline move, and its cell escaping replaces the old " | " join, which
    split the row whenever Notes was already non-empty (table-writers audit, 2026-10-25).
    A company with several active rows needs `role` in dest; pipe_write refuses to guess."""
    today = datetime.now().strftime("%Y-%m-%d")
    entity = dest.get("entity", "")
    if not read_file(repo_root / PIPELINE_FILE):
        return {"status": "error", "type": "pipeline_note",
                "message": "job-pipeline.md not found or empty"}
    cmd = [_sys.executable, str(Path(__file__).resolve().parent / "pipe_write.py"),
           "--repo-root", str(repo_root), "note", entity, "--append", f"[{today}]: {note}"]
    if dest.get("role"):
        cmd += ["--role", dest["role"]]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"status": "error", "type": "pipeline_note", "code": "owner_failed",
                "message": f"pipe_write.py returned no JSON (exit {proc.returncode})"}
    if result.get("status") != "ok":   # not_found reads "No pipeline entry found for: <company>"
        return {"status": "error", "type": "pipeline_note", "code": result.get("code"),
                "message": result.get("message", "pipe_write.py note failed"),
                **({"matches": result["matches"]} if "matches" in result else {})}
    return {"status": "ok", "type": "pipeline_note", "file": str(repo_root / PIPELINE_FILE),
            "entity": entity}


def apply_company_note(note: str, dest: dict, repo_root: Path) -> dict:
    """Prepend ## YYYY-MM-DD | [context] entry to data/company-notes/<slug>.md."""
    today = datetime.now().strftime("%Y-%m-%d")
    slug = dest.get("slug", "")
    entity = dest.get("entity", slug)
    if not slug:
        return {"status": "error", "type": "company_note", "message": "No slug in destination"}

    path = repo_root / "data" / "company-notes" / f"{slug}.md"
    content = read_file(path)

    entry = f"## {today} | General\n{note}\n"

    if not content:
        new_content = (
            f"# {entity} — Notes\n\n"
            "> Running log of raw notes, call prep, and observations.\n"
            "> Newest entries at the top. One section per date + context.\n\n"
            "---\n\n"
            + entry
        )
    else:
        # Prepend after the header block (before first ## entry if present, else at end)
        # Find first "## " line that is not the title
        lines = content.splitlines()
        insert_at = len(lines)
        for i, line in enumerate(lines):
            if re.match(r"^##\s+\d{4}", line):
                insert_at = i
                break
        lines.insert(insert_at, "")
        lines.insert(insert_at + 1, entry.rstrip("\n"))
        new_content = "\n".join(lines) + "\n"

    write_atomic(path, new_content)
    return {"status": "ok", "type": "company_note", "file": str(path), "entity": entity}


def apply_profile_update(note: str, dest: dict, repo_root: Path) -> dict:
    """Append note under ## Session Notes in data/profile.md."""
    today = datetime.now().strftime("%Y-%m-%d")
    path = repo_root / PROFILE_FILE

    content = read_file(path)
    if not content:
        content = "# Profile\n\n"

    lines = [ln.rstrip("\n").rstrip("\r") for ln in content.splitlines(keepends=True)]
    session_start, session_end = find_section(lines, r"^##\s+Session\s+Notes")
    if session_start == -1:
        lines.append("")
        lines.append("## Session Notes")
        lines.append("")
        session_end = len(lines)

    lines.insert(session_end, f"**{today}:** {note}")
    lines.insert(session_end + 1, "")

    new_content = "\n".join(lines) + "\n"
    write_atomic(path, new_content)
    return {"status": "ok", "type": "profile_update", "file": str(path)}


def apply_notes_md(note: str, dest_type: str, repo_root: Path) -> dict:
    """Append under ## Decisions or ## Notes in data/notes.md."""
    today = datetime.now().strftime("%Y-%m-%d")
    path = repo_root / NOTES_FILE

    content = read_file(path)
    if not content:
        content = (
            "# Job Search Notes\n\n"
            "> Captured by `/remember`. Raw notes and decisions from sessions.\n\n"
            "## Decisions\n\n## Notes\n"
        )

    lines = [ln.rstrip("\n").rstrip("\r") for ln in content.splitlines(keepends=True)]

    heading = "Decisions" if dest_type == "decision" else "Notes"
    sec_start, sec_end = find_section(lines, r"^##\s+" + heading)
    if sec_start == -1:
        lines.append("")
        lines.append(f"## {heading}")
        lines.append("")
        sec_end = len(lines)

    lines.insert(sec_end, f"**{today}:** {note}")
    lines.insert(sec_end + 1, "")

    new_content = "\n".join(lines) + "\n"
    write_atomic(path, new_content)
    return {"status": "ok", "type": dest_type, "file": str(path)}


# ---------------------------------------------------------------------------
# Dated chronological logs (decisions.md / accomplishments.md), newest-first
# ---------------------------------------------------------------------------

LOG_MARKER = "<!-- NEW ENTRIES BELOW"

LOG_HEADERS = {
    "decision": (
        DECISIONS_FILE,
        "# Job-Search Decisions Log\n\n"
        "> Chronological record of strategic search decisions, newest first. "
        "Companion to goals.md. Each entry: what I decided, what drove it, what changes if it's wrong. "
        "Captured via `/remember` or appended directly. Gitignored (personal).\n\n"
        "<!-- NEW ENTRIES BELOW (newest first) -->\n",
    ),
    "accomplishment": (
        ACCOMPLISHMENTS_FILE,
        "# Job-Search Accomplishments Log\n\n"
        "> Job-search-process wins, newest first. NOT career-history bullets (those live in data/projects/). "
        "Substrate for retros. Captured via `/remember` or appended directly. Gitignored (personal).\n\n"
        "<!-- NEW ENTRIES BELOW (newest first) -->\n",
    ),
}


def apply_dated_log(note: str, dest_type: str, repo_root: Path) -> dict:
    """Prepend a dated entry (newest-first) to a chronological log file.

    The note may be multi-line (the /remember skill assembles the structured
    body before calling this); it is written verbatim under a `## YYYY-MM-DD`
    header inserted right after the NEW-ENTRIES marker.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    rel_path, header = LOG_HEADERS[dest_type]
    path = repo_root / rel_path

    content = read_file(path)
    if not content:
        content = header

    lines = content.splitlines()
    insert_at = None
    for i, ln in enumerate(lines):
        if ln.startswith(LOG_MARKER):
            insert_at = i + 1
            break

    entry = ["", f"## {today}", "", note]
    if insert_at is None:
        lines.extend(entry)
    else:
        lines[insert_at:insert_at] = entry

    new_content = "\n".join(lines).rstrip("\n") + "\n"
    write_atomic(path, new_content)
    return {"status": "ok", "type": dest_type, "file": str(path)}


def apply_raw_capture(note: str, dest: dict, repo_root: Path) -> dict:
    """Create inbox/YYYYMMDD-HHMMSS-<slug>.md."""
    now = datetime.now()
    date_str = now.strftime("%Y%m%d-%H%M%S")
    # Slug: first 4 words, lowercase, hyphenated
    words = re.sub(r"[^\w\s]", "", note.lower()).split()[:4]
    slug = "-".join(words) if words else "note"
    filename = f"{date_str}-{slug}.md"
    path = repo_root / "inbox" / filename
    path.parent.mkdir(parents=True, exist_ok=True)

    file_content = (
        f"# {note[:80]}\n\n"
        f"Captured: {now.strftime('%Y-%m-%d %H:%M')}\n\n"
        f"{note}\n\n---\n*Route with `/act` when ready.*\n"
    )
    write_atomic(path, file_content)
    return {"status": "ok", "type": "raw_capture", "file": str(path)}


def _title_from_note(note: str, max_words: int = 8, max_chars: int = 70) -> str:
    """First N words of the note, cleaned up, for use as a heading/title."""
    stripped = note.strip()
    # Drop a leading "interesting:" / "later:" style label if present.
    stripped = re.sub(
        r"^\s*(save( this)?\s+as\s+interesting|interesting|later|park this)\s*[:\-]\s*",
        "", stripped, flags=re.I,
    )
    words = stripped.split()
    title = " ".join(words[:max_words])
    if len(words) > max_words or len(title) > max_chars:
        title = title[:max_chars].rstrip()
        title += "..."
    return title or "Untitled"


def _slug_from_note(note: str, max_words: int = 6) -> str:
    """Lowercase-hyphenated slug from the first few words of the note."""
    stripped = re.sub(
        r"^\s*(save( this)?\s+as\s+interesting|interesting|later|park this)\s*[:\-]\s*",
        "", note.strip(), flags=re.I,
    )
    stripped = re.sub(r"https?://\S+", "", stripped)  # drop URLs from the slug
    words = re.sub(r"[^\w\s]", "", stripped.lower()).split()[:max_words]
    return "-".join(words) if words else "note"


def apply_source_article(note: str, dest: dict, repo_root: Path) -> dict:
    """Create a voice-pure commonplace-book entry in data/source-articles/.

    Matches the entry structure in data/commonplace-book.md: BLUF, an empty
    'My take (voice-pure)' section (never authored by Claude), a separate
    'Claude's read' section, and a Connections stub.
    """
    today = datetime.now()
    date_str = today.strftime("%Y%m%d")
    slug = _slug_from_note(note)
    title = _title_from_note(note)

    dest_dir = repo_root / "data" / "source-articles"
    dest_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{date_str}-{slug}.md"
    path = dest_dir / filename
    # Avoid clobbering same-day duplicate slugs.
    n = 2
    while path.exists():
        path = dest_dir / f"{date_str}-{slug}-{n}.md"
        n += 1

    url_match = re.search(r"https?://\S+", note)
    url = url_match.group(0) if url_match else "TODO"

    file_content = (
        f"# {title}\n\n"
        f"> **Source:** TODO\n"
        f"> **Author:** TODO\n"
        f"> **Published:** TODO\n"
        f"> **URL:** {url}\n"
        f"> **Fetched:** {today.strftime('%Y-%m-%d')} (via `/remember`)\n"
        f"> **Evidence tier:** TODO\n\n"
        f"## BLUF\n\n"
        f"{note}\n\n"
        f"## My take (voice-pure)\n\n"
        f"<!-- voice: pure-voice, my words only, not Claude's -->\n\n"
        f"_(unfilled, backlog signal)_\n\n"
        f"## Claude's read\n\n"
        f"_(pending)_\n\n"
        f"## Connections\n\n"
    )
    write_atomic(path, file_content)
    return {"status": "ok", "type": "source_article", "file": str(path)}


def apply_deferred_idea(note: str, dest: dict, repo_root: Path) -> dict:
    """Prepend a dated ## YYYY-MM-DD | <title> block to data/inbox.md.

    Deferred ideas ("come back to this later") route to the inbox rather
    than the general_note fallback to data/notes.md — see global CLAUDE.md
    "The /remember Skill" and feedback_remember_deferred_goes_to_inbox.md.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    path = repo_root / "data" / "inbox.md"

    title = _title_from_note(note)
    block = f"## {today} | {title}\n\n{note}"

    # Locked + atomic via the shared inbox writer. This used to hand-roll the
    # header scan and finish with a fixed-temp-name write_atomic: atomic against a
    # crash, but two skills already pointed at this function as THE "lock-safe"
    # inbox path when no lock existed anywhere in the repo. Now that claim is true.
    try:
        inbox_lock.prepend_entries(path, block)
    except (inbox_lock.LockTimeout, inbox_lock.ConcurrentModification) as exc:
        return {"status": "error", "type": "deferred_idea", "file": str(path),
                "message": f"inbox busy, nothing written ({exc}) — retry"}
    return {"status": "ok", "type": "deferred_idea", "file": str(path)}


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def apply_personal_capture(note: str, dest: dict, repo_root: Path) -> dict:
    """Append a #personal capture to the personal-OS vault inbox.

    Deliberately does NOT write anywhere in this repo. The destination resolves
    through tools/vault_paths.py, so the private vault location never appears in
    this public file, and an unconfigured vault is a LOUD failure rather than a
    fallback: silently writing personal content into the job-search repo is the
    exact outcome this routing exists to prevent, so failing is strictly better
    than guessing. (todo #10, built 2026-08-19)
    """
    try:
        from vault_paths import personal_inbox, VaultRootMissing
    except ModuleNotFoundError:
        from tools.vault_paths import personal_inbox, VaultRootMissing

    try:
        target = personal_inbox()
    except VaultRootMissing as e:
        return {"status": "error", "type": "personal_capture",
                "code": "vault_unconfigured",
                "message": f"#personal capture not written: {e}"}

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = f"- {stamp} — {note.strip()}\n"

    target.parent.mkdir(parents=True, exist_ok=True)
    # The Granola job writes this inbox too, under the same lock. The message leaves the path
    # out (see below).
    with writer_lock(target, lambda _: OSError(
            "the personal inbox is locked, nothing was written; run the command again")):
        existing = read_file(target)
        if not existing.strip():
            existing = "# Inbox\n\n<!-- Personal captures. Review and route periodically. -->\n\n"
        if not existing.endswith("\n"):
            existing += "\n"
        write_atomic(target, existing + entry)

    # The absolute path is NOT returned: this JSON is echoed into the session
    # transcript, and the vault location is the private fact vault_paths exists
    # to keep out of it.
    return {"status": "ok", "type": "personal_capture",
            "file": "<personal-vault>/data/inbox.md"}


HANDLERS = {
    "personal_capture": apply_personal_capture,
    "contact_note":   apply_contact_note,
    "pipeline_note":  apply_pipeline_note,
    "company_note":   apply_company_note,
    "profile_update": apply_profile_update,
    "decision":       lambda n, d, r: apply_dated_log(n, "decision", r),
    "accomplishment": lambda n, d, r: apply_dated_log(n, "accomplishment", r),
    "general_note":   lambda n, d, r: apply_notes_md(n, "general_note", r),
    "raw_capture":    apply_raw_capture,
    "source_article": apply_source_article,
    "deferred_idea":  apply_deferred_idea,
}


def apply_destinations(note: str, destinations: list, repo_root: Path, dry_run: bool) -> None:
    if dry_run:
        out_ok("dry_run", f"Would write to {len(destinations)} destination(s)",
               dry_run=True,
               would_mutate=[d.get("file", d.get("type", "unknown")) for d in destinations])
        return

    if not destinations:
        out_error("No destinations provided", "no_destinations")

    # The networking lock is held from the pre-flight to the last destination (round 8), so no
    # other writer can log a reply in between: the writer then runs the same checks on the same
    # file the pre-flight saw, and a refusal can no longer arrive after this call's earlier
    # destinations were written. The pre-flight runs the writer's own checks; a refusal writes
    # nothing (review round 2; round 5). The writer runs as a child and is told, through
    # NETWORKING_LOCK_HELD_BY, that its parent holds the lock.
    networking_path = repo_root / NETWORKING_FILE
    with networking_lock(networking_path, False):
        os.environ["NETWORKING_LOCK_HELD_BY"] = str(os.getpid())
        try:
            refusal = contact_note_refusal(note, destinations, read_file(networking_path) or "")
            if refusal:
                extra = {"existing": refusal["existing"]} if "existing" in refusal else {}
                out_error(refusal["message"] + " Nothing was written.", refusal["code"],
                          refused=1, written=0, **extra)

            results = []
            for dest in destinations:
                dtype = dest.get("type", "general_note")
                handler = HANDLERS.get(dtype)
                if handler is None:
                    results.append({"status": "error", "type": dtype,
                                    "message": f"Unknown destination type: {dtype}"})
                    continue
                try:
                    result = handler(note, dest, repo_root)
                    results.append(result)
                except Exception as e:
                    results.append({"status": "error", "type": dtype, "message": str(e)})
        finally:
            os.environ.pop("NETWORKING_LOCK_HELD_BY", None)

    if len(results) == 1:
        r = results[0]
        if r["status"] == "error":
            out_error(r["message"], r.get("code", "handler_error"), **{
                k: v for k, v in r.items() if k not in ("status", "type", "message", "code")
            })
        else:
            out_ok(r["type"], f"Written to {r.get('file', r['type'])}", **{
                k: v for k, v in r.items() if k not in ("status", "type")
            })
    else:
        failed = [f"{n} {r['type']}" for n, r in enumerate(results, 1) if r["status"] == "error"]
        summary = f"Written to {len(results) - len(failed)} of {len(results)} destinations"
        if failed:
            # Place and type only: a personal capture's path and text stay out of the message.
            out_error(f"{summary}. Not written: {', '.join(failed)}. Repeat only these; a repeat "
                      "of the whole call stores the others twice.", "partial_write",
                      action="multi_write", summary=summary, results=results, has_errors=True)
        out_ok("multi_write", summary, results=results, has_errors=False)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(description="Apply remember_classify destinations to data files.")
    p.add_argument("--note",               default=None, help="Note text")
    p.add_argument("--note-file",          default=None, help="File containing note text")
    p.add_argument("--destinations",       default=None, help="JSON destinations array")
    p.add_argument("--destinations-file",  default=None, help="File containing destinations JSON")
    p.add_argument("--repo-root",          default=None)
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    # Resolve note text
    if args.note_file:
        note = Path(args.note_file).read_text(encoding="utf-8").strip()
    elif args.note:
        note = args.note
    else:
        out_error("Provide --note or --note-file", "missing_note")

    # Resolve destinations
    if args.destinations_file:
        raw = Path(args.destinations_file).read_text(encoding="utf-8").strip()
    elif args.destinations:
        raw = args.destinations
    else:
        out_error("Provide --destinations or --destinations-file", "missing_destinations")

    try:
        destinations = json.loads(raw)
    except json.JSONDecodeError as e:
        out_error(f"Invalid destinations JSON: {e}", "invalid_json")

    if not isinstance(destinations, list):
        out_error("Destinations must be a JSON array", "invalid_destinations")

    repo_root = Path(args.repo_root) if args.repo_root else Path.cwd()
    apply_destinations(note, destinations, repo_root, args.dry_run)


if __name__ == "__main__":
    main()
