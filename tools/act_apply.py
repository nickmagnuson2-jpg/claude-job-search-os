#!/usr/bin/env python3
"""
act_apply.py — Atomic writes for /act Immediate Route buckets.

Subcommands:
  pipeline-add <company>    [--role ROLE] [--url URL] [--notes NOTES]
                            [--source-file FILENAME]
  contact-add <name>        [--company CO] [--role ROLE] [--content TEXT]
                            [--source-file FILENAME]
  notes-add --content TEXT  [--company-slug SLUG] [--source-file FILENAME]
  company-note-add <slug> --content TEXT [--context LABEL]
                            [--source-file FILENAME]

Options (all subcommands):
  --repo-root PATH   Repository root. Defaults to cwd.
  --dry-run          Return JSON contract without writing.

Note: Todo mutations (done/add) are NOT in this script — the /act skill
delegates those to todo_write.py directly. Inbox deletion stays in the
skill body, gated on this script returning stored:true.

Output: JSON to stdout
  Success: {"status": "ok", "action": "...", "summary": "..."}
           plus "stored": the text of the call is in its file now, read back from the file.
           Only stored true allows a caller to delete the source. pipeline-add on a known job
           names in "not_stored" the default next action when the row keeps its own.
  Failure: {"status": "error", "message": "...", "code": "..."}

Usage (--repo-root/--dry-run are top-level flags — they MUST come BEFORE the
subcommand; argparse rejects them after it with "unrecognized arguments"):
  PYTHONIOENCODING=utf-8 python3 tools/act_apply.py --repo-root . pipeline-add "OpenAI" --url https://...
  PYTHONIOENCODING=utf-8 python3 tools/act_apply.py --repo-root . contact-add "Sarah Chen" --company Northwind
  PYTHONIOENCODING=utf-8 python3 tools/act_apply.py --repo-root . notes-add --content "Random note"
  PYTHONIOENCODING=utf-8 python3 tools/act_apply.py --repo-root . company-note-add "acme-ai" --content "..." --context "inbound email"
"""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

# Sibling import: fuzzy name-duplicate guard (stdlib-only module in tools/).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from name_dedup import find_near_duplicates  # noqa: E402
from company_key import KeyIndex, exact as exact_company  # noqa: E402
# Single source of truth for markdown-table cell escaping. Do NOT reimplement: a raw "|"
# in any user-supplied cell silently shifts every later column of the row, and nothing
# downstream complains. See tools/pipe_write.py:sanitize_cell.
from pipe_write import has_text, not_in_row, sanitize_cell  # noqa: E402
from inbox_lock import LockTimeout, file_lock  # noqa: E402
from md_table import file_holds, find_section, is_sep_row, out_error, out_ok, parse_cols, read_file, table_insert_pos, write_atomic  # noqa: E402

PIPELINE_FILE      = "data/job-pipeline.md"
NETWORKING_FILE    = "data/networking.md"
NOTES_FILE         = "data/notes.md"
COMPANY_NOTES_DIR  = "data/company-notes"

PIPELINE_HEADER = "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |"
PIPELINE_SEP    = "| --- | --- | --- | --- | --- | --- | --- | --- |"

NEXT_ACTION = "Run /research-company, then /generate-cv"   # pipeline-add's default for a new row

CONTACTS_HEADER = "| Name | Company | Role | Relationship | Added | Last Interaction | Email |"
CONTACTS_SEP    = "| --- | --- | --- | --- | --- | --- | --- |"


# ---------------------------------------------------------------------------
# I/O helpers (self-contained)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Table row helpers
# ---------------------------------------------------------------------------


def is_data_row(line: str) -> bool:
    if not line.startswith("|"):
        return False
    if is_sep_row(line):
        return False
    # Skip known header rows
    if re.match(r"^\|\s*(Company|Name|---)\s*\|", line):
        return False
    return True


# ---------------------------------------------------------------------------
# Section helpers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _owner(script: str, argv: list, repo_root: Path, dry_run: bool) -> dict:
    """Run a table's owner script (pipe_write.py, networking_write.py) and return its JSON.
    act_apply never writes those tables itself: the owner holds the row format, the cell
    escaping and the duplicate rules, so a second copy cannot drift from them."""
    cmd = [sys.executable, str(Path(__file__).resolve().parent / script), "--repo-root", str(repo_root)]
    cmd += ["--dry-run"] if dry_run else []
    proc = subprocess.run(cmd + [str(a) for a in argv], capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"status": "error", "code": "owner_failed",
                "message": f"{script} returned no JSON (exit {proc.returncode}): "
                           f"{(proc.stderr or proc.stdout).strip()[:300]}"}


def _relay_error(result: dict) -> None:
    extra = {k: v for k, v in result.items() if k not in ("status", "message", "code")}
    out_error(result.get("message", "owner script failed"), result.get("code", "owner_failed"), **extra)


def _not_in_row(pipeline_path: Path, company: str, role: str, values: list) -> list[str]:
    """The values that the Notes and URL cells of no active row of this company and role hold as
    whole words. A dash means the field was not found in the inbox item."""
    lines = read_file(pipeline_path).splitlines()
    start, end = find_section(lines, r"^##\s+Active")
    key = [sanitize_cell(v).strip().lower() for v in (company, role)]
    rows = [c for c in (parse_cols(l) for l in lines[start:end] if l.startswith("|"))
            if [x.strip().lower() for x in c[:2]] == key]
    return not_in_row([cell for c in rows for cell in c[6:8]], values)


def cmd_pipeline_add(args, pipeline_path: Path, dry_run: bool) -> None:
    """Add an inbox job ad to the pipeline, through pipe_write.py add."""
    role   = args.role if args.role else "—"
    source = sanitize_cell(args.source_file) if args.source_file else ""
    base_notes = sanitize_cell(args.notes) if args.notes else "—"
    # Separator is " - ", NOT " | ": a literal pipe is a column separator (2026-08-31).
    notes = f"{base_notes} - Added from inbox/{source}" if source else base_notes
    argv = ["add", args.company, role, "--notes", notes,
            "--next-action", NEXT_ACTION]
    if args.url:
        argv += ["--url", args.url]
    result = _owner("pipe_write.py", argv, pipeline_path.parent.parent, dry_run)
    if result.get("status") != "ok":
        _relay_error(result)
    if result.get("action") == "duplicate_warning":
        # No row was written. The known row gets the link, the notes and the file mark that it does
        # not hold. It keeps its own next action; the default one is named in not_stored.
        mark = f"Added from inbox/{source}" if source else None
        lost = _not_in_row(pipeline_path, args.company, role, [args.url, args.notes, mark])
        unset = [v for v in result.get("not_stored") or [] if v == NEXT_ACTION]
        kept = f"; the row keeps its next action, not set: {NEXT_ACTION}" if unset else ""
        if lost:
            note = ["note", args.company, "--role", role]
            text = " - ".join(v for v in (args.notes, mark) if v in lost)
            note += [f"--append={text}"] if text else []
            note += [f"--url={args.url}"] if args.url in lost else []
            added = _owner("pipe_write.py", note, pipeline_path.parent.parent, dry_run)
            if added.get("status") != "ok":
                _relay_error(added)
            out_ok("duplicate_warning", f"{result.get('summary', '')}; "
                   f"{'would add' if dry_run else 'added'} to its row: {'; '.join(lost)}{kept}",
                   stored=added.get("stored") is True, not_stored=unset,
                   existing_roles=result.get("existing_roles"),
                   **({"dry_run": True, "would_mutate": added.get("would_mutate")} if dry_run else {}))
            return
        out_ok("duplicate_warning", result.get("summary", "") + kept, stored=not dry_run,
               not_stored=unset, existing_roles=result.get("existing_roles"))
        return
    if dry_run:
        out_ok("pipeline_add", f"Would add pipeline entry: {args.company}", dry_run=True, stored=False,
               would_mutate=result.get("would_mutate"))
        return
    out_ok("pipeline_add", f"Added pipeline entry: {args.company} | {role}",
           company=args.company, role=role, stored=result.get("stored") is True)


def cmd_contact_add(args, networking_path: Path, dry_run: bool) -> None:
    """Add an inbox contact and its first interaction, through networking_write.py add, then
    networking_write.py log (direction none: a captured contact records no message).
    A name already on the roster gets no new row, but the capture is logged to it: /act deletes
    the inbox file on status ok, so ok must mean the text is stored."""
    company = args.company if args.company else None
    role    = args.role if args.role else None
    source  = sanitize_cell(args.source_file) if args.source_file else ""
    add = ["add", args.name, "--relationship", "other"]
    add += ["--company", company] if company else []
    add += ["--role", role] if role else []
    add += ["--force"] if getattr(args, "force", False) else []
    repo_root = networking_path.parent.parent
    result = _owner("networking_write.py", add, repo_root, dry_run)
    if result.get("status") != "ok":
        _relay_error(result)
    duplicate = result.get("action") == "duplicate_warning"
    existing = result.get("existing_company") or ""
    note = f"Captured from {'inbox/' + source if source else 'inbox'}"
    if duplicate and company and existing.lower() != company.lower():
        note += f" (the capture names the company {company})"
    if duplicate and "role" in (result.get("not_stored") or {}):
        note += f" (the capture names the role {role})"
    log = ["log", args.name, "--type", "other", "--direction", "none", "--no-todo",
           "--summary", note,
           "--followup", "Review and update relationship type, add outreach if appropriate."]
    if args.content:
        log += ["--content", args.content]
    if duplicate:
        if not args.content:
            if source:
                out_error(f"{result.get('summary', '')}, and no --content was given, so nothing "
                          f"from inbox/{source} was stored", "no_content")
            # The relationship "other" is this tool's default, not text of the capture.
            lost = set(result.get("not_stored") or {}) - {"relationship"}
            out_ok("duplicate_warning", result.get("summary", ""), existing_company=existing,
                   stored=not lost and not dry_run)
            return
        logged = _owner("networking_write.py", log, repo_root, dry_run)
        if logged.get("status") != "ok":
            _relay_error(logged)
        out_ok("duplicate_warning", f"{result.get('summary', '')}. {note}", existing_company=existing,
               stored=logged.get("stored") is True,
               **({"dry_run": True, "would_mutate": logged.get("would_mutate")} if dry_run
                  else {"logged": True}))
        return
    if dry_run:
        out_ok("contact_add", f"Would add contact: {args.name}", dry_run=True, stored=False,
               would_mutate=result.get("would_mutate"))
        return
    logged = _owner("networking_write.py", log, repo_root, False)
    if logged.get("status") != "ok":
        out_error(f"Added contact {args.name}, but logging its first interaction failed: "
                  f"{logged.get('message', '')}", "partial_write", contact_added=True)
    out_ok("contact_add", f"Added contact: {args.name} | {company or '—'}",
           name=args.name, company=company or "—",
           stored=result.get("stored") is True and logged.get("stored") is True)


def cmd_notes_add(args, repo_root: Path, dry_run: bool) -> None:
    today = date.today().strftime("%Y-%m-%d")
    source = args.source_file if args.source_file else ""

    if dry_run:
        target = (
            f"data/company-notes/{args.company_slug}.md"
            if args.company_slug else NOTES_FILE
        )
        out_ok("notes_add", "Would write note",
               dry_run=True, stored=False, would_mutate=[{"file": target}])
        return

    if args.company_slug:
        # Write to data/company-notes/<slug>.md
        slug = args.company_slug
        path = repo_root / "data" / "company-notes" / f"{slug}.md"
        content = read_file(path)
        source_tag = f"From inbox/{source}" if source else "From inbox"
        entry = f"## {today} | {source_tag}\n{args.content}\n"

        if not content:
            new_content = (
                f"# {slug} — Notes\n\n"
                "> Running log of raw notes, call prep, and observations.\n"
                "> Newest entries at the top.\n\n"
                "---\n\n"
                + entry
            )
        else:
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
        out_ok("notes_add", f"Written to company-notes/{slug}.md",
               file=str(path), stored=file_holds(path, entry))
    else:
        # Write to data/notes.md under ## From Inbox
        path = repo_root / NOTES_FILE
        content = read_file(path)
        if not content:
            content = (
                "# Notes\n\n"
                "> General notes, decisions, and unroutable captures.\n\n"
                "## Decisions\n\n## Notes\n\n## From Inbox\n"
            )

        lines = [ln.rstrip("\n").rstrip("\r") for ln in content.splitlines(keepends=True)]
        sec_start, sec_end = find_section(lines, r"^##\s+From\s+Inbox")
        if sec_start == -1:
            lines.append("")
            lines.append("## From Inbox")
            lines.append("")
            sec_end = len(lines)

        source_tag = f"from inbox/{source}" if source else "from inbox"
        entry = f"**{today} — {source_tag}:**\n{args.content}"
        lines.insert(sec_end, entry)
        lines.insert(sec_end + 1, "")

        new_content = "\n".join(lines) + "\n"
        write_atomic(path, new_content)
        out_ok("notes_add", f"Written to {NOTES_FILE} (## From Inbox)",
               file=str(path), stored=file_holds(path, entry))


def cmd_company_note_add(args, repo_root: Path, dry_run: bool) -> None:
    """Prepend a dated entry to data/company-notes/<slug>.md.

    Used by /act Gmail triage to route inbound emails into company context so
    /follow-up and /draft-email can read them automatically.

    Header format: ## YYYY-MM-DD | <context>
    Entries are prepended (newest first) per the company-notes convention.
    """
    today   = date.today().strftime("%Y-%m-%d")
    slug    = args.slug
    context = args.context if args.context else "inbound email"
    source  = args.source_file if args.source_file else ""

    header_label = f"{context} — {source}" if source else context
    entry = f"## {today} | {header_label}\n\n{args.content}\n"

    path = repo_root / COMPANY_NOTES_DIR / f"{slug}.md"

    if dry_run:
        out_ok("company_note_add", f"Would prepend note to company-notes/{slug}.md",
               dry_run=True, stored=False, would_mutate=[{"file": str(path)}])
        return

    content = read_file(path)
    if not content:
        new_content = (
            f"# {slug} — Notes\n\n"
            "> Running log of raw notes, call prep, and observations.\n"
            "> Newest entries at the top.\n\n"
            "---\n\n"
            + entry
        )
    else:
        lines = content.splitlines()
        # Find the first ## YYYY-* heading to prepend before it (newest first)
        insert_at = len(lines)
        for i, line in enumerate(lines):
            if re.match(r"^##\s+\d{4}", line):
                insert_at = i
                break
        lines.insert(insert_at, "")
        for j, el in enumerate(entry.rstrip("\n").splitlines()):
            lines.insert(insert_at + 1 + j, el)
        new_content = "\n".join(lines) + "\n"

    write_atomic(path, new_content)
    out_ok("company_note_add", f"Prepended note to company-notes/{slug}.md",
           slug=slug, file=str(path), stored=file_holds(path, entry))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _load_targets_doc(path: Path) -> dict:
    """Read scan-targets.yaml as a dict, tolerating a missing/empty file."""
    import yaml
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        out_error(f"scan-targets.yaml is not valid YAML: {e}", "invalid_yaml")


def _render_entry(row: dict, indent: str = "  ") -> str:
    """Serialise one list entry as YAML text, indented for nesting under a key.

    Dumped as a one-item list so PyYAML handles quoting/escaping, then re-indented.
    """
    import yaml
    body = yaml.safe_dump([row], sort_keys=False, allow_unicode=True,
                          default_flow_style=False).rstrip("\n")
    return "\n".join(indent + line for line in body.splitlines())


def _append_entry(path: Path, key: str, row: dict) -> None:
    """Append an entry under a top-level list key, editing the file as TEXT.

    Never re-serialises the whole document. scan-targets.yaml is hand-maintained
    and carries comments that document how to find ATS slugs and why individual
    targets are disabled; yaml.safe_dump silently strips every one of them.
    Round-tripping via ruamel would also work but is not a dependency here.

    Layout invariant: `companies:` comes first, `rejected:` (if present) last, so
    a companies entry is inserted just before `rejected:` and a rejected entry is
    appended at EOF.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    text = read_file(path) if path.exists() else ""
    lines = text.splitlines()
    block = _render_entry(row).splitlines()

    key_idx = next((i for i, l in enumerate(lines)
                    if re.match(rf"^{re.escape(key)}\s*:", l)), -1)
    if key_idx == -1:
        # Key absent — create it at EOF.
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{key}:")
        lines.extend(block)
    else:
        # End of this key's block = next top-level key, or EOF.
        end = len(lines)
        for i in range(key_idx + 1, len(lines)):
            if lines[i] and not lines[i][0].isspace() and not lines[i].startswith("#"):
                end = i
                break
        # Back off trailing blank lines so the entry lands inside the block.
        while end > key_idx + 1 and not lines[end - 1].strip():
            end -= 1
        lines[end:end] = block

    write_atomic(path, "\n".join(lines) + "\n")


def _target_names(doc: dict) -> set:
    out = set()
    for key in ("companies", "rejected"):
        for c in (doc.get(key) or []):
            if isinstance(c, dict) and c.get("name"):
                out.add(str(c["name"]).strip().lower())
    return out


def _comment_count(text: str) -> int:
    return sum(1 for line in text.splitlines() if "#" in line)


def _write_validated(path: Path, key: str, row: dict, label: str) -> None:
    """Append an entry, then VERIFY the result and roll back if it is wrong.

    The writer appends raw text rather than re-serialising, which is what keeps
    hand-written comments alive. Nothing checked the file afterwards, so a
    malformed append would have landed silently on a file this tool had just
    written 44 entries into.

    Three post-conditions, each tied to a real failure already seen here:
      1. The document still parses            (a bad render corrupts the file)
      2. Comment count did not drop           (the yaml.safe_dump bug, 14 lost)
      3. Every pre-existing name is still present, plus the new one
         (a clobbering writer instead of an appending one)

    On any failure the pre-write bytes are restored and the command aborts.
    """
    import yaml

    before_text = read_file(path) if path.exists() else ""
    before_doc = _load_targets_doc(path)
    before_names = _target_names(before_doc)
    before_comments = _comment_count(before_text)

    _append_entry(path, key, row)

    after_text = read_file(path)
    failure = None
    try:
        after_doc = yaml.safe_load(after_text) or {}
    except yaml.YAMLError as e:
        after_doc, failure = None, f"result is not valid YAML: {e}"

    if failure is None:
        if _comment_count(after_text) < before_comments:
            failure = (f"comment lines dropped from {before_comments} to "
                       f"{_comment_count(after_text)}")
        else:
            after_names = _target_names(after_doc)
            lost = before_names - after_names
            if lost:
                failure = f"pre-existing entries disappeared: {sorted(lost)}"
            elif str(row.get("name", "")).strip().lower() not in after_names:
                failure = f"the appended entry {row.get('name')!r} is not readable back"

    if failure:
        if before_text:
            write_atomic(path, before_text)
        else:
            path.unlink(missing_ok=True)
        out_error(
            f"{label} aborted and rolled back: {failure}. Offending entry: "
            f"{json.dumps(row, ensure_ascii=False)}",
            "write_validation_failed", entry=row, reason=failure,
        )


def _target_exists(doc: dict, name: str) -> bool:
    """True if `name` already appears under companies: or rejected:.

    Checked across BOTH keys so a triage pass cannot add a company to the target
    list that was previously rejected, or re-reject one already targeted.

    Known means exact normalize_name equality (tools/company_key.exact), the
    2026-09-14 identity. A looser key match is never treated as known here: this is a
    discovery path, so it is kept and tagged (_possible_duplicates), never dropped
    (company-key-1121 ruling).
    """
    return any(exact_company(name, n) for n in _target_display_names(doc))


def _target_display_names(doc: dict) -> list:
    return [str(c.get("name", "")) for key in ("companies", "rejected")
            for c in (doc.get(key) or []) if isinstance(c, dict) and c.get("name")]


def _possible_duplicates(doc: dict, name: str) -> list:
    """Targets the loose company key matches: shown to the user, never acted on."""
    return KeyIndex(_target_display_names(doc)).possible(name)


def _known_target(doc: dict, key: str, row: dict, dry_run: bool) -> None:
    """Answer for a company already in the file, whose row is never edited here: ok when its row
    under `key` holds every given value, else not_stored with the values that it does not hold
    (item of 2026-12-23: ok, and the note was dropped)."""
    name = row["name"]
    rows = {k: [c for c in (doc.get(k) or []) if isinstance(c, dict) and c.get("name")
                and exact_company(name, str(c["name"]))] for k in ("companies", "rejected")}
    known = rows[key][0] if rows[key] else {}
    lost = [] if known else [f"the decision itself (it is listed under "
                             f"{'rejected' if key == 'companies' else 'companies'})"]
    for field, given in row.items():
        held = known.get(field)
        if field in ("name", "active", "date") or given is False:
            continue
        if isinstance(given, list):
            lost += [f"{field}: {v}" for v in given if v not in (held or [])]
        elif not (has_text(str(held or ""), given) if field in ("notes", "reason") else held == given):
            lost.append(f"{field}: {given}")
    action = "target-add" if key == "companies" else "target-reject"
    if lost:
        out_error(f"{name} is already in scan-targets.yaml and nothing was written. Not stored: "
                  f"{'; '.join(lost)}. Keep the text with act_apply.py company-note-add, or "
                  f"change the row by hand.", "not_stored", company=name, added=False, stored=False)
    out_ok(action, f"Already known, no change: {name}", company=name, added=False,
           stored=not dry_run)


def _target_stored(targets_path: Path, key: str, row: dict) -> bool:
    return row in (_load_targets_doc(targets_path).get(key) or [])


def cmd_target_add(args, targets_path: Path, dry_run: bool) -> None:
    """Add a company to data/scan-targets.yaml.

    `ats` is optional. Omitting it makes an outreach-only target: the nightly
    career scan skips it (nothing to fetch) but the discovery collector still
    dedups against it. See tools/career_scanner/scanner.py load_targets.
    """
    row: dict = {"name": args.company, "active": True}
    if args.ats:
        row["ats"] = args.ats
        if args.slug:
            row["slug"] = args.slug
    if args.careers_url:
        row["careers_url"] = args.careers_url
    if args.lane:
        row["lane"] = args.lane
    row["outreach"] = bool(args.outreach)
    if args.role_filters:
        row["role_filters"] = [f.strip() for f in args.role_filters.split(",") if f.strip()]
    if args.notes:
        row["notes"] = args.notes

    doc = _load_targets_doc(targets_path)
    if _target_exists(doc, args.company):
        _known_target(doc, "companies", row, dry_run)
        return
    if dry_run:
        out_ok("target-add", f"Would add target: {args.company}", dry_run=True, stored=False,
               would_mutate=[{"file": str(targets_path)}])
        return

    dupes = _possible_duplicates(doc, args.company)
    _write_validated(targets_path, "companies", row, "target-add")
    out_ok("target-add", f"Added target: {args.company}",
           company=args.company, added=True, outreach=row["outreach"],
           stored=_target_stored(targets_path, "companies", row),
           lane=row.get("lane"), **({"possible_duplicate": dupes} if dupes else {}))


def cmd_target_reject(args, targets_path: Path, dry_run: bool) -> None:
    """Record a company as reviewed-and-declined.

    Recorded rather than discarded on purpose: agent_core.load_known_names reads
    `rejected:` as known, so the weekly collector stops re-proposing it. A
    discarded rejection returns to the inbox every week forever.
    """
    row = {"name": args.company, "date": date.today().strftime("%Y-%m-%d")}
    if args.reason:
        row["reason"] = args.reason
    if args.lane:
        row["lane"] = args.lane

    doc = _load_targets_doc(targets_path)
    if _target_exists(doc, args.company):
        _known_target(doc, "rejected", row, dry_run)
        return
    if dry_run:
        out_ok("target-reject", f"Would reject: {args.company}", dry_run=True, stored=False,
               would_mutate=[{"file": str(targets_path)}])
        return

    dupes = _possible_duplicates(doc, args.company)
    _write_validated(targets_path, "rejected", row, "target-reject")
    out_ok("target-reject", f"Recorded rejection: {args.company}",
           company=args.company, added=True, reason=args.reason,
           stored=_target_stored(targets_path, "rejected", row),
           **({"possible_duplicate": dupes} if dupes else {}))


def parse_args():
    # --repo-root/--dry-run MUST be given BEFORE the subcommand (this is a
    # top-level-only optional; argparse does not recognize it after a
    # subparser token). See SKILL.md's invocation examples, corrected
    # 2026-07-08 to match this — they previously showed --repo-root AFTER the
    # subcommand args, which argparse rejects with "unrecognized arguments"
    # (10 friction-log occurrences of exactly that usage error).
    #
    # A `parents=[common]` shared-parser approach (registering the same flags
    # on every subparser so both orderings work) was tried and REVERTED: when
    # a subparser also defines a flag already set by the top-level parser, the
    # subparser's own default SILENTLY OVERWRITES the value already in the
    # namespace — `--dry-run` given before the subcommand gets silently
    # dropped back to False. That is a correctness bug worse than the original
    # loud usage error (a dropped --dry-run could cause an unintended real
    # write). Confirmed live: `python3 repro.py --dry-run foo bar` ->
    # `dry_run=False` with that pattern. Do not reintroduce it.
    p = argparse.ArgumentParser(description="Atomic writes for /act Immediate Route buckets.")
    p.add_argument("--repo-root", default=None)
    p.add_argument("--dry-run", action="store_true")

    sub = p.add_subparsers(dest="command")

    pa = sub.add_parser("pipeline-add")
    pa.add_argument("company")
    pa.add_argument("--role",        default=None)
    pa.add_argument("--url",         default=None)
    pa.add_argument("--notes",       default=None)
    pa.add_argument("--source-file", dest="source_file", default=None)

    ca = sub.add_parser("contact-add")
    ca.add_argument("name")
    ca.add_argument("--company",     default=None)
    ca.add_argument("--role",        default=None)
    ca.add_argument("--content",     default=None)
    ca.add_argument("--source-file", dest="source_file", default=None)
    ca.add_argument("--force", action="store_true",
                    help="Add even if a fuzzy name match to an existing contact is found.")

    na = sub.add_parser("notes-add")
    na.add_argument("--content",      required=True)
    na.add_argument("--company-slug", dest="company_slug", default=None)
    na.add_argument("--source-file",  dest="source_file",  default=None)

    ta = sub.add_parser("target-add")
    ta.add_argument("company")
    ta.add_argument("--lane",         default=None,
                    help="Free-form lane label, e.g. 'lane-b v5'.")
    ta.add_argument("--outreach",     action="store_true",
                    help="Mark as an outreach target.")
    ta.add_argument("--ats",          default=None,
                    help="greenhouse|lever|ashby|generic. Omit for outreach-only "
                         "targets with no job board — the nightly scan skips them.")
    ta.add_argument("--slug",         default=None)
    ta.add_argument("--careers-url",  dest="careers_url", default=None)
    ta.add_argument("--role-filters", dest="role_filters", default=None,
                    help="Comma-separated role filters.")
    ta.add_argument("--notes",        default=None)

    tr = sub.add_parser("target-reject")
    tr.add_argument("company")
    tr.add_argument("--reason", default=None)
    tr.add_argument("--lane",   default=None)

    cna = sub.add_parser("company-note-add")
    cna.add_argument("slug")
    cna.add_argument("--content",     required=True)
    cna.add_argument("--context",     default=None)
    cna.add_argument("--source-file", dest="source_file", default=None)

    return p.parse_args()


# Seconds a target write waits for scan-targets.yaml's lock (held by title_cut_ruling.accept
# while it rebuilds its list from this file; S3c, 2026-11-25).
TARGETS_LOCK_TIMEOUT = 30.0


@contextlib.contextmanager
def _targets_locked(targets_path: Path, dry_run: bool):
    """Hold scan-targets.yaml's file_lock across a target command's read-check-write.

    act_apply is this file's only writer (company_queue reaches it through an act_apply
    subprocess), and it holds no other lock while holding this one, so it cannot deadlock
    against accept's fixed lock order (see title_cut_ruling.accept). A dry run writes
    nothing and takes no lock. A lock held past the timeout, or one that cannot be made
    at all, refuses with code "locked"; the file is unchanged."""
    if dry_run:
        yield
        return
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(file_lock(targets_path, timeout=TARGETS_LOCK_TIMEOUT))
        except LockTimeout as e:
            out_error(f"scan-targets.yaml is locked by another writer or an accept; "
                      f"nothing written, retry: {e}", "locked")
        except OSError as e:
            # The lock cannot be made at all (an unwritable lock dir): refuse the same way,
            # nothing written (Codex s3c rebased F1 = Grok s3c last-round F1). LockTimeout is
            # an OSError, so it is caught above.
            out_error(f"the scan-targets.yaml lock could not be made; nothing written: {e}",
                      "locked")
        yield


def main() -> None:
    args = parse_args()
    if not args.command:
        out_error("Usage: act_apply.py <pipeline-add|contact-add|notes-add|"
                  "company-note-add|target-add|target-reject> [args...]")

    repo_root       = Path(args.repo_root) if args.repo_root else Path.cwd()
    pipeline_path   = repo_root / PIPELINE_FILE
    networking_path = repo_root / NETWORKING_FILE
    targets_path    = repo_root / "data" / "scan-targets.yaml"

    if args.command == "pipeline-add":
        cmd_pipeline_add(args, pipeline_path, args.dry_run)
    elif args.command == "contact-add":
        cmd_contact_add(args, networking_path, args.dry_run)
    elif args.command == "notes-add":
        cmd_notes_add(args, repo_root, args.dry_run)
    elif args.command == "company-note-add":
        cmd_company_note_add(args, repo_root, args.dry_run)
    elif args.command == "target-add":
        with _targets_locked(targets_path, args.dry_run):
            cmd_target_add(args, targets_path, args.dry_run)
    elif args.command == "target-reject":
        with _targets_locked(targets_path, args.dry_run):
            cmd_target_reject(args, targets_path, args.dry_run)
    else:
        out_error(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
