#!/usr/bin/env python3
"""
pipe_write.py — Atomic mutations for data/job-pipeline.md.

Subcommands:
  add <company> <role> [--url URL] [--stage STAGE] [--notes TEXT] [--next-action TEXT]
  update <company> <new-stage> [--role ROLE] [--new-role ROLE] [--next-action TEXT]
                               [--cv-used TEXT] [--notes TEXT | --notes-append TEXT
                               | --notes-prepend TEXT]
  remove <company> [--role ROLE] [--stage STAGE] [--fit-reason TEXT] [--fit-verdict V]
  note <company> [--append TEXT] [--url URL] [--role ROLE]
                               adds to the Notes cell; a link goes into an empty URL cell, or
                               into Notes when that cell holds another link; Stage and Date Updated stay,
                               so a note is not counted as a pipeline move
  restage <company> --stage {Withdrawn,Rejected,Accepted} [--role ROLE]
                               corrects the stage of an ARCHIVED row; Date Updated stays,
                               and Notes records "[restaged <date>: Old -> New]"

Options (all subcommands):
  --repo-root PATH   Repository root. Defaults to cwd.
  --dry-run          Return JSON contract without writing.

Output: JSON to stdout
  Success: {"status": "ok", "action": "...", "summary": "..."}
           add and note also give "stored": the text of the call is in the file now, read back
           from it. On a duplicate_warning it says whether the known row holds that text.
  Failure: {"status": "error", "message": "...", "code": "..."}
  not_found from update/remove also carries active_candidates (Active rows whose Company
  is a prefix or close spelling of the name given) and archived_matches (the same over
  ## Archived, with stage), plus a hint when either is non-empty. Suggestions only: the
  row a command writes is still chosen by exact Company match.

Usage (--repo-root/--dry-run are top-level flags — they MUST come BEFORE the
subcommand; argparse rejects them after it with "unrecognized arguments"):
  PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . add "Acme" "PM"
  PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update "Acme" "Applied"
  PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . remove "Acme"

Applications (2026-11-18): a move INTO Stage "Applied" (update from another stage, or add
with --stage Applied) appends "Applied <today>" to Notes unless the row already carries an
"Applied <date>". That text is what tools/day_check.py counts as an application; before
this, the documented `update <co> Applied` wrote none, and the row was never counted. An
update of a row that is already Applied stamps nothing, so a follow-up is not counted as a
second application. The rule is shared through stage_vocab.py.
"""
import argparse
import contextlib
import difflib
import re
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings import as `tools.X` too
import md_table  # noqa: E402
from stage_vocab import applied_dates, applied_stamp, is_applied_stage  # noqa: E402
from md_table import JsonArgumentParser, file_holds, find_section, load_lines, is_sep_row, merge_notes, out_error, out_ok, parse_cols, read_file, table_insert_pos, write_atomic  # noqa: E402

# Stages a row may be archived under. Must stay in sync with
# todo_write.py TERMINAL_STAGES, which exact-matches these in ## Archived —
# a row archived under anything else is invisible to every terminal consumer.
ARCHIVABLE_STAGES = {"Withdrawn", "Rejected", "Accepted"}

PIPELINE_FILE   = "data/job-pipeline.md"
PIPELINE_HEADER = "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |"
PIPELINE_SEP    = "| --- | --- | --- | --- | --- | --- | --- | --- |"
EXAMPLE_PIPELINE = "examples/data/job-pipeline.md"


# ---------------------------------------------------------------------------
# I/O helpers (self-contained — no cross-script imports)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Table row helpers
# ---------------------------------------------------------------------------


def is_data_row(line: str) -> bool:
    return (line.startswith("|") and not is_sep_row(line)
            and not re.match(r"^\|\s*Company\s*\|", line))


def fmt_row(company, role, stage, date_updated, next_action, cv_used, notes, url):
    """One pipeline row. Every cell goes through sanitize_cell, so a '|' in any caller's
    value (company, role, URL, notes) cannot add a column, whichever command wrote it."""
    cells = (company, role, stage, date_updated, next_action, cv_used, notes, url)
    return "| " + " | ".join(sanitize_cell(c) for c in cells) + " |"


FIT_VERDICTS = ("fit", "not-fit", "neutral", "unknown")


def sanitize_cell(text: str) -> str:
    """Collapse whitespace and strip any '|' that would break the 8-column row."""
    return re.sub(r"\s+", " ", str(text).replace("|", "/")).strip()


def has_text(cell: str, text: str) -> bool:
    """Whether the cell holds the text as whole words. A link that starts a longer link, or a
    word inside another word, is not held."""
    return bool(re.search(rf"(?<![^\s(<\[]){re.escape(sanitize_cell(text))}(?![^\s)>\]])",
                          sanitize_cell(cell)))


def not_in_row(cells: list, values: list) -> list:
    """The values that none of the cells holds. A dash means that a field was not given."""
    return [v for v in values if v and v.strip() not in ("", "-", "\u2014")
            and not any(has_text(c, v) for c in cells)]


def stamp_applied(notes: str, other_cells: list, today: str) -> tuple[str, bool]:
    """Append "Applied <today>" to Notes unless some cell of the row already carries an
    applied date. Returns (notes, stamped). Callers decide WHEN (a move into Applied)."""
    if applied_dates([*other_cells, notes]):
        return notes, False
    return merge_notes(notes, append=applied_stamp(today)), True


def compose_fit_note(existing_notes: str, fit_reason: str, fit_verdict, today: str) -> str:
    """Append a structured, greppable [fit-reason ...] tag to the Notes cell.

    Captures the user's one-line fit rationale at a stage change — the input the
    calibration scorer was starving for. The blind machine re-run abstained on 9
    of 52 of the user's fit calls purely because his reasoning lived in his head, not
    in a quotable source (output/analysis/071526-machine-vs-human-agreement.md).
    Storing it in Notes needs no schema change: the extract-verify manifest and
    scorer_eval already read the Notes cell, so a future run can quote it. Format:
    `[fit-reason YYYY-MM-DD <verdict>: <reason>]` (verdict omitted if not given).
    """
    verdict = f" {fit_verdict}" if fit_verdict in FIT_VERDICTS else ""
    tag = f"[fit-reason {today}{verdict}: {sanitize_cell(fit_reason)}]"
    base = (existing_notes or "").strip()
    if base in ("", "—", "–"):
        return tag
    return f"{base} {tag}"


# ---------------------------------------------------------------------------
# Section navigation
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# File load / save
# ---------------------------------------------------------------------------

def save_lines(path: Path, lines: list, original_content: str) -> None:
    content = "\n".join(lines)
    if original_content.endswith("\n"):
        content += "\n"
    md_table.write_atomic_or_exit(path, content)
    # Keep data/companies.yaml in step with any company this write introduced.
    try:
        from company_dim import sync_after_write
    except ImportError as exc:      # PyYAML missing: the write itself is unaffected
        print(f"WARNING: company dimension not updated ({exc})", file=sys.stderr)
    else:
        sync_after_write(path)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def new_pipeline_text() -> str:
    """A new pipeline file: examples/data/job-pipeline.md up to and including its table's
    separator row, without the example's comment line or its fictional rows. Read from the
    example so the two never drift; an absent or changed example is a file_not_found error."""
    example = Path(__file__).resolve().parent.parent / EXAMPLE_PIPELINE
    text = read_file(example)
    out = []
    for line in (text or "").splitlines():
        if line.lstrip().startswith("<!--"):
            continue
        out.append(line)
        if line.strip() == PIPELINE_SEP:
            return "\n".join(out) + "\n"
    out_error(f"File not found or empty: {PIPELINE_FILE}, and no usable header in {example}",
              "file_not_found")


def cmd_add(args, pipeline_path: Path, dry_run: bool) -> None:
    today = date.today().strftime("%Y-%m-%d")
    stage = args.stage if args.stage else "Researching"
    url   = args.url   if args.url   else "—"
    next_action = getattr(args, "next_action", None) or "—"
    notes = getattr(args, "notes", None) or "—"
    if getattr(args, "fit_reason", None):
        notes = compose_fit_note(notes, args.fit_reason, getattr(args, "fit_verdict", None), today)

    # Absent only: an EXISTING empty file is a truncated pipeline, refused below (1.F2).
    created = not pipeline_path.exists()
    if created:
        # A new user's first add (S3 F50, 2026-11-29): there is no pipeline file yet, and
        # every other command refusing on that is right, but `add` is how the file starts.
        content = new_pipeline_text()
        lines = content.splitlines()
    else:
        content, lines = load_lines(pipeline_path)

    act_start, act_end = find_section(lines, r"^##\s+Active")
    if act_start == -1:
        out_error("Could not find ## Active section in job-pipeline.md", "missing_section")

    # Duplicate check: the same company AND the same role (case-insensitive). Keyed on the
    # company alone until 2026-10-29 (dedup audit, 9d), so a second, different role at a
    # company already in the pipeline could not be added and nothing said it was dropped.
    existing_roles = []
    known = None
    for i in range(act_start, act_end):
        if is_data_row(lines[i]):
            cols = parse_cols(lines[i])
            if cols and cols[0].lower() == args.company.lower():
                existing_roles.append(cols[1] if len(cols) > 1 else "")
                if existing_roles[-1].strip().lower() == args.role.strip().lower():
                    known = known or (cols + [""] * 8)[:8]

    if known:
        lost = (not_in_row(known[6:8], [args.url, args.notes, args.fit_reason])
                + not_in_row(known[4:5], [args.next_action])
                + ([args.stage] if args.stage and args.stage.lower() != known[2].lower() else []))
        out_ok("duplicate_warning",
               f"{args.company} | {args.role} already exists in active pipeline",
               existing_roles=existing_roles, stored=not lost and not dry_run, not_stored=lost)
        return

    stamped = False
    if is_applied_stage(stage):
        notes, stamped = stamp_applied(notes, [args.role, next_action, url], today)
    row = fmt_row(args.company, args.role, stage, today, next_action, "—", notes, url)
    # Dry run after the duplicate check, so its preview matches what a real run does
    # (review 846.F3, 850.F3).
    if dry_run:
        out_ok("add", f"Would add: {args.company} | {args.role}"
               + (f" (would create {PIPELINE_FILE})" if created else ""),
               dry_run=True, stored=False, created_file=created,
               would_mutate=[{"file": str(pipeline_path), "row": row}])
        return
    pos = table_insert_pos(lines, act_start, act_end, is_data_row)
    lines.insert(pos, row)
    save_lines(pipeline_path, lines, content)   # write_atomic makes data/ (md_table.py:54)

    out_ok("add", f"Added: {args.company} | {args.role} | {stage}"
           + (f" (same company, other roles: {', '.join(existing_roles)})" if existing_roles else "")
           + (f" (created {PIPELINE_FILE})" if created else ""),
           stored=file_holds(pipeline_path, row),
           created_file=created, company=args.company, role=args.role, stage=stage,
           fit_reason_logged=bool(getattr(args, "fit_reason", None)),
           applied_stamped=stamped)


NOT_FOUND_HINT_ACTIVE = ("The company name must equal the Company cell: retry with a name "
                          "from active_candidates.")
NOT_FOUND_HINT_ARCHIVED = ("A row in archived_matches is already closed: update and remove read "
                           "## Active only. To correct a closed row's stage, use restage.")
NEAR_MAX = 5


def _near(name: str, company: str) -> bool:
    """A Company cell the caller probably meant: a prefix either way ("Acme" for "Acme
    Labs", friction row 2026-06-16..2026-12-02) or a close spelling."""
    a, b = name.strip().lower(), company.strip().lower()
    if not a or not b:
        return False
    if a == b or b.startswith(a) or a.startswith(b):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def near_company_rows(lines: list, name: str) -> dict:
    """For a not_found error only: Active rows whose Company is near `name`, and Archived
    rows near it with their stage. Never used to choose the row a command writes."""
    out = {"active_candidates": [], "archived_matches": []}
    for heading, key in ((r"^##\s+Active", "active_candidates"),
                         (r"^##\s+Archived", "archived_matches")):
        start, end = find_section(lines, heading)   # missing section: (-1, -1), no rows
        for i in range(start, end):
            cols = parse_cols(lines[i]) if is_data_row(lines[i]) else None
            if not cols or not _near(name, cols[0]):
                continue
            row = {"company": cols[0], "role": cols[1] if len(cols) > 1 else ""}
            if key == "archived_matches":
                row["stage"] = cols[2] if len(cols) > 2 else ""
            if len(out[key]) < NEAR_MAX:
                out[key].append(row)
    return out


def select_active_row(args, lines: list, ambiguous_msg: str, with_stage: bool) -> tuple:
    """Resolve the one Active row a command targets, or exit with the error.

    Shared by update and remove, and run BEFORE the --dry-run early return, so a
    dry run fails exactly where the real run would (2026-09-28: a dry run said
    "ok" for a --role the real run rejected as not_found).
    """
    act_start, act_end = find_section(lines, r"^##\s+Active")
    if act_start == -1:
        out_error("Could not find ## Active section", "missing_section")

    matches = []
    for i in range(act_start, act_end):
        if is_data_row(lines[i]):
            cols = parse_cols(lines[i])
            if cols and cols[0].lower() == args.company.lower():
                matches.append((i, cols))

    if not matches:
        near = near_company_rows(lines, args.company)
        hints = ([NOT_FOUND_HINT_ACTIVE] if near["active_candidates"] else []) + \
                ([NOT_FOUND_HINT_ARCHIVED] if near["archived_matches"] else [])
        if hints:
            near["hint"] = " ".join(hints)
        out_error(f"No active entry found for: {args.company}", "not_found", **near)

    if len(matches) > 1 and not args.role:
        match_list = [
            ({"role": c[1] if len(c) > 1 else "", "stage": c[2] if len(c) > 2 else ""}
             if with_stage else {"role": c[1] if len(c) > 1 else ""})
            for _, c in matches
        ]
        out_error(ambiguous_msg, "ambiguous_match", matches=match_list)

    if args.role:
        role_matches = [
            (i, c) for i, c in matches
            if len(c) > 1 and c[1].lower() == args.role.lower()
        ]
        if not role_matches:
            # --role is an exact match on the whole Role cell; name the cells
            # so the caller can retry with the exact text.
            out_error(f"No entry found for {args.company} / {args.role}", "not_found",
                      roles=[c[1] if len(c) > 1 else "" for _, c in matches])
        matches = role_matches

    return matches[0]


def cmd_update(args, pipeline_path: Path, dry_run: bool) -> None:
    today = date.today().strftime("%Y-%m-%d")

    content, lines = load_lines(pipeline_path)
    row_idx, cols = select_active_row(
        args, lines, f"Multiple roles found for {args.company} — use --role to specify",
        with_stage=True,
    )

    if len(cols) != 8:
        out_error(
            f"Row for {args.company} has {len(cols)} columns, expected 8 — "
            f"a Notes or Next Action cell likely contains an unescaped '|'. "
            f"Fix the row by hand in {PIPELINE_FILE} (replace the stray '|' "
            f"with ' - ' or similar) before retrying, or the rewrite will "
            f"silently truncate Notes and/or destroy the URL.",
            "malformed_row",
            row=row_idx + 1,
            column_count=len(cols),
        )

    adds = getattr(args, "notes_append", None) or getattr(args, "notes_prepend", None)
    if args.notes and adds:
        out_error("--notes replaces the Notes cell; combining it with "
                  "--notes-append/--notes-prepend is ambiguous. Pick one.", "conflicting_flags")

    if dry_run:
        out_ok("update", f"Would update: {args.company} → {args.new_stage}",
               dry_run=True, role=cols[1],
               would_mutate=[{"file": str(pipeline_path), "line": row_idx + 1}])
        return

    new_next_action = args.next_action if args.next_action else (cols[4] if len(cols) > 4 else "—")
    new_cv_used     = args.cv_used     if args.cv_used     else (cols[5] if len(cols) > 5 else "—")
    old_notes       = cols[6] if len(cols) > 6 else "—"
    new_notes       = args.notes       if args.notes       else old_notes
    # --notes replaces prose, never the scorer's [fit-reason ...] tags (2 fires: lost on overwrite).
    # One level of nested [..] is allowed: a reason can quote a bracketed label.
    tags = re.findall(r"\[fit-reason (?:[^\[\]]|\[[^\[\]]*\])*\]", old_notes)
    lost_tags = [t for t in tags if t not in new_notes]
    if lost_tags:
        new_notes = merge_notes(new_notes, append=" ".join(lost_tags))
    if adds:
        new_notes = merge_notes(new_notes,
                                args.notes_prepend and sanitize_cell(args.notes_prepend),
                                args.notes_append and sanitize_cell(args.notes_append))
    if getattr(args, "fit_reason", None):
        new_notes = compose_fit_note(new_notes, args.fit_reason, getattr(args, "fit_verdict", None), today)
    url             = cols[7] if len(cols) > 7 else "—"

    existing_role = cols[1] if len(cols) > 1 else "—"
    new_role = (
        sanitize_cell(args.new_role)
        if getattr(args, "new_role", None)
        else existing_role
    )

    # No update drops the application's date, from Notes (--notes) or from any cell it
    # rewrites (a Stage "Applied <date> via ..." set to bare "Applied"). day_check counts that
    # date, so dropping it loses the application, and on a move into Applied it would be
    # re-stamped today and counted again. Lost dates go to Notes, like fit-reason tags.
    kept = applied_dates([new_role, args.new_stage, new_next_action, new_cv_used, new_notes, url])
    lost = [d for d in dict.fromkeys(applied_dates(cols)) if d not in kept]
    if lost:
        new_notes = merge_notes(new_notes, append=" ".join(applied_stamp(d) for d in lost))

    stamped = False
    if is_applied_stage(args.new_stage) and not is_applied_stage(cols[2]):
        new_notes, stamped = stamp_applied(
            new_notes, [new_role, new_next_action, new_cv_used, url], today)

    updated_row = fmt_row(
        cols[0],
        new_role,
        args.new_stage,
        today,
        new_next_action,
        new_cv_used,
        new_notes,
        url,
    )
    lines[row_idx] = updated_row
    save_lines(pipeline_path, lines, content)

    out_ok("update", f"Updated: {args.company} → {args.new_stage}",
           company=args.company, role=new_role, stage=args.new_stage,
           previous_notes=old_notes,
           role_renamed=bool(getattr(args, "new_role", None)),
           fit_reason_logged=bool(getattr(args, "fit_reason", None)),
           applied_stamped=stamped)


def cmd_remove(args, pipeline_path: Path, dry_run: bool) -> None:
    today = date.today().strftime("%Y-%m-%d")

    content, lines = load_lines(pipeline_path)
    row_idx, cols = select_active_row(
        args, lines, f"Multiple roles for {args.company} — use --role to specify",
        with_stage=False,
    )

    if len(cols) != 8:
        out_error(
            f"Row for {args.company} has {len(cols)} columns, expected 8 — "
            f"a Notes or Next Action cell likely contains an unescaped '|'. "
            f"Fix the row by hand in {PIPELINE_FILE} (replace the stray '|' "
            f"with ' - ' or similar) before retrying, or the rewrite will "
            f"silently truncate Notes and/or destroy the URL.",
            "malformed_row",
            row=row_idx + 1,
            column_count=len(cols),
        )

    stage = getattr(args, "stage", "Withdrawn") or "Withdrawn"
    if stage not in ARCHIVABLE_STAGES:
        out_error(
            f"--stage must be one of {sorted(ARCHIVABLE_STAGES)}, got {stage!r}. "
            f"todo_write.py sync exact-matches these in ## Archived; a row "
            f"archived under any other stage is invisible to it.",
            "invalid_stage",
            stage=stage,
        )

    if dry_run:
        out_ok("remove", f"Would soft-delete: {args.company}",
               dry_run=True, role=cols[1],
               would_mutate=[{"file": str(pipeline_path), "line": row_idx + 1}])
        return

    existing_notes = cols[6] if len(cols) > 6 else "—"
    new_notes = (
        f"{existing_notes} - {stage} {today}"
        if existing_notes not in ("—", "", "–")
        else f"{stage} {today}"
    )

    if getattr(args, "fit_reason", None):
        new_notes = compose_fit_note(new_notes, args.fit_reason, getattr(args, "fit_verdict", None), today)

    archived_row = fmt_row(
        cols[0],
        cols[1] if len(cols) > 1 else "—",
        stage,
        today,  # closing a row is a pipeline move: Date Updated is the close date (owner ruling, 2026-11-25)
        cols[4] if len(cols) > 4 else "—",
        cols[5] if len(cols) > 5 else "—",
        new_notes,
        cols[7] if len(cols) > 7 else "—",
    )

    lines.pop(row_idx)

    # Find or create ## Archived section
    arch_start, arch_end = find_section(lines, r"^##\s+Archived")
    if arch_start == -1:
        lines.append("")
        lines.append("## Archived")
        lines.append("")
        lines.append(PIPELINE_HEADER)
        lines.append(PIPELINE_SEP)
        lines.append(archived_row)
    else:
        pos = table_insert_pos(lines, arch_start, arch_end, is_data_row)
        lines.insert(pos, archived_row)

    save_lines(pipeline_path, lines, content)

    out_ok("soft_delete", f"Archived: {args.company} → {stage}",
           company=args.company, stage=stage,
           fit_reason_logged=bool(getattr(args, "fit_reason", None)))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def cmd_note(args, pipeline_path: Path, dry_run: bool) -> None:
    """Add text to one row's Notes cell, or a link to the row, and nothing else. Stage and Date Updated are kept:
    day_check counts a row whose Date Updated is today as a pipeline move, and a note is
    not one. Looks in ## Active first, then ## Archived, so a note about a closed company
    still lands. The owner path for /remember's pipeline notes (remember_apply)."""
    append, url = ((v or "").strip() for v in (args.append, args.url))
    url = "" if url in ("-", "—") else url
    if not append and not url:
        out_error("nothing to add: --append and --url are empty", "empty_note")
    content, lines = load_lines(pipeline_path)
    matches = []
    for heading in (r"^##\s+Active", r"^##\s+Archived"):
        start, end = find_section(lines, heading)   # a missing section is (-1, -1): no rows
        matches =[(i, parse_cols(lines[i])) for i in range(start, end)
                   if is_data_row(lines[i]) and parse_cols(lines[i])
                   and parse_cols(lines[i])[0].lower() == args.company.lower()]
        if args.role:
            matches = [(i, c) for i, c in matches if len(c) > 1 and c[1].lower() == args.role.lower()]
        if matches:
            break
    if not matches:
        out_error(f"No pipeline entry found for: {args.company}"
                  + (f" / {args.role}" if args.role else ""), "not_found")
    if len(matches) > 1:
        out_error(f"{args.company} has more than one row; pass --role.", "ambiguous_match",
                  matches=[{"role": c[1] if len(c) > 1 else ""} for _, c in matches])
    row_idx, cols = matches[0]
    if len(cols) > 8:
        # Refused, as in cmd_update: the slice below would drop every cell past the 8th.
        out_error(f"Row for {args.company} has {len(cols)} columns, expected 8 — a cell likely "
                  f"contains an unescaped '|'. Fix the row by hand in {PIPELINE_FILE} before "
                  f"retrying, or the note would drop the cells after the 8th.",
                  "malformed_row", row=row_idx + 1, column_count=len(cols))
    cols = (cols + ["—"] * 8)[:8]   # a short row is padded, as fmt_row expects 8 cells
    if append:
        cols[6] = merge_notes(cols[6], append=sanitize_cell(append))
    if url and not_in_row(cols[6:8], [url]):
        if cols[7] in ("", "-", "—"):
            cols[7] = url
        else:
            cols[6] = merge_notes(cols[6], append=sanitize_cell(url))
    row = fmt_row(*cols)
    if dry_run:
        out_ok("note", f"Would add a note to {args.company} | {cols[1]}", dry_run=True,
               stored=False, role=cols[1],
               would_mutate=[{"file": str(pipeline_path), "line": row_idx + 1, "row": row}])
        return
    lines[row_idx] = row
    save_lines(pipeline_path, lines, content)
    out_ok("note", f"Added a note to {args.company} | {cols[1]}", company=cols[0], role=cols[1],
           stored=file_holds(pipeline_path, row))


def cmd_restage(args, pipeline_path: Path, dry_run: bool) -> None:
    """Correct the terminal stage of a row already in ## Archived. `remove` reads ## Active
    only, and `update` with a terminal stage is blocked by check_pipe_close_via_update, so
    before this a row archived under the wrong outcome could only be fixed by hand-editing
    (2026-11-16: a row archived as Withdrawn whose own note said the company passed).

    Date Updated is kept, as in cmd_note: a correction is not a pipeline move. The change is
    recorded in Notes so the row still shows what it said before."""
    stage = args.stage
    if stage not in ARCHIVABLE_STAGES:
        out_error(f"--stage must be one of {sorted(ARCHIVABLE_STAGES)}, got {stage!r}.",
                  "invalid_stage", stage=stage)
    content, lines = load_lines(pipeline_path)
    start, end = find_section(lines, r"^##\s+Archived")   # missing section: (-1, -1), no rows
    matches = [(i, parse_cols(lines[i])) for i in range(start, end)
               if is_data_row(lines[i]) and parse_cols(lines[i])
               and parse_cols(lines[i])[0].lower() == args.company.lower()]
    if args.role:
        matches = [(i, c) for i, c in matches if len(c) > 1 and c[1].lower() == args.role.lower()]
    if not matches:
        out_error(f"No archived pipeline entry for: {args.company}"
                  + (f" / {args.role}" if args.role else "")
                  + ". To close an active row, use `remove --stage`.", "not_found")
    if len(matches) > 1:
        out_error(f"{args.company} has more than one archived row; pass --role.",
                  "ambiguous_match",
                  matches=[{"role": c[1] if len(c) > 1 else ""} for _, c in matches])
    row_idx, cols = matches[0]
    if len(cols) > 8:
        out_error(f"Row for {args.company} has {len(cols)} columns, expected 8 — a cell likely "
                  f"contains an unescaped '|'. Fix the row by hand in {PIPELINE_FILE} before "
                  f"retrying, or the rewrite would drop the cells after the 8th.",
                  "malformed_row", row=row_idx + 1, column_count=len(cols))
    cols = (cols + ["—"] * 8)[:8]
    previous = cols[2]
    if previous == stage:
        out_error(f"{args.company} | {cols[1]} is already {stage}.", "unchanged_stage")
    today = date.today().strftime("%Y-%m-%d")
    new_notes = merge_notes(cols[6], append=f"[restaged {today}: {previous} -> {stage}]")
    row = fmt_row(cols[0], cols[1], stage, cols[3], cols[4], cols[5], new_notes, cols[7])
    if dry_run:
        out_ok("restage", f"Would restage {args.company} | {cols[1]}: {previous} -> {stage}",
               dry_run=True, role=cols[1], previous_stage=previous, stage=stage,
               would_mutate=[{"file": str(pipeline_path), "line": row_idx + 1, "row": row}])
        return
    lines[row_idx] = row
    save_lines(pipeline_path, lines, content)
    out_ok("restage", f"Restaged {args.company} | {cols[1]}: {previous} -> {stage}",
           company=cols[0], role=cols[1], previous_stage=previous, stage=stage)


def parse_args():
    p = JsonArgumentParser(description="Atomic mutations for data/job-pipeline.md.")
    p.add_argument("--repo-root", default=None, help="Repository root. Defaults to cwd.")
    p.add_argument("--dry-run", action="store_true", help="Return JSON without writing.")

    sub = p.add_subparsers(dest="command")

    add_p = sub.add_parser("add")
    add_p.add_argument("company")
    add_p.add_argument("role")
    add_p.add_argument("--url", default=None)
    add_p.add_argument("--stage", default=None)
    add_p.add_argument("--notes", default=None, help="Initial Notes cell.")
    add_p.add_argument("--next-action", dest="next_action", default=None,
                       help="Initial Next Action cell.")
    add_p.add_argument("--fit-reason", dest="fit_reason", default=None,
                       help="One-line fit rationale; appended to Notes as a [fit-reason ...] tag.")
    add_p.add_argument("--fit-verdict", dest="fit_verdict", default=None, choices=list(FIT_VERDICTS),
                       help="Optional fit_verdict class for the fit-reason tag (feeds the scorer target).")

    upd_p = sub.add_parser("update")
    upd_p.add_argument("company")
    upd_p.add_argument("new_stage")
    upd_p.add_argument("--role", default=None,
                       help="Select WHICH row to update when a company has several.")
    upd_p.add_argument("--new-role", default=None,
                       help="Rewrite the Role cell. --role selects, --new-role sets; "
                            "without this the Role cell is preserved.")
    upd_p.add_argument("--next-action", dest="next_action", default=None)
    upd_p.add_argument("--cv-used",     dest="cv_used",     default=None)
    upd_p.add_argument("--notes",                           default=None,
                       help="Replaces the Notes cell. Use --notes-append/--notes-prepend to add.")
    upd_p.add_argument("--notes-append", dest="notes_append", default=None)
    upd_p.add_argument("--notes-prepend", dest="notes_prepend", default=None)
    upd_p.add_argument("--fit-reason", dest="fit_reason", default=None,
                       help="One-line fit rationale for this stage change; appended to Notes as a [fit-reason ...] tag.")
    upd_p.add_argument("--fit-verdict", dest="fit_verdict", default=None, choices=list(FIT_VERDICTS),
                       help="Optional fit_verdict class for the fit-reason tag (feeds the scorer target).")

    note_p = sub.add_parser("note")
    note_p.add_argument("company")
    note_p.add_argument("--role", default=None,
                        help="Select WHICH row when a company has several.")
    note_p.add_argument("--append", default=None, help="Text added to the end of Notes.")
    note_p.add_argument("--url", default=None,
                        help="A link for the row: the URL cell when it is empty, else Notes.")

    rem_p = sub.add_parser("remove")
    rem_p.add_argument("company")
    rem_p.add_argument("--role", default=None)
    rem_p.add_argument(
        # Validated in cmd_remove, not by argparse `choices`, so an invalid
        # stage returns the tool's JSON error contract instead of argparse's
        # exit-2 plain text.
        "--stage", default="Withdrawn",
        help="Terminal stage to archive under. Default Withdrawn. Use Rejected "
             "when the company passed, Accepted when an offer was taken — "
             "archiving a rejection as a withdrawal inverts the fact.",
    )
    # The fit read is most often given when a row closes (a decline or a pass), so
    # remove takes it too, as /pipe SKILL.md documents (SM-2, 2026-12-01).
    rem_p.add_argument("--fit-reason", dest="fit_reason", default=None,
                       help="One-line fit rationale for this close; appended to Notes as a [fit-reason ...] tag.")
    rem_p.add_argument("--fit-verdict", dest="fit_verdict", default=None, choices=list(FIT_VERDICTS),
                       help="Optional fit_verdict class for the fit-reason tag (feeds the scorer target).")

    rs_p = sub.add_parser("restage")
    rs_p.add_argument("company")
    rs_p.add_argument("--role", default=None,
                      help="Select WHICH archived row when a company has several.")
    rs_p.add_argument(
        # Validated in cmd_restage, as in remove, so a bad stage returns the JSON contract.
        "--stage", required=True,
        help="The correct terminal stage: Rejected when the company passed, Withdrawn when "
             "the user passed, Accepted when an offer was taken.",
    )

    # --dry-run is also accepted after the subcommand. SUPPRESS leaves the top-level
    # value in place when the flag is absent here (friction row: "unrecognized
    # arguments: --dry-run").
    for sp in (add_p, upd_p, note_p, rem_p, rs_p):
        sp.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                        help="Same as the top-level --dry-run.")

    return p.parse_args()


def main() -> None:
    args = parse_args()
    if not args.command:
        out_error("Usage: pipe_write.py <add|update|remove|note|restage> [args...]")

    repo_root     = Path(args.repo_root) if args.repo_root else Path.cwd()
    pipeline_path = repo_root / PIPELINE_FILE
    # Company and role are escaped the way fmt_row stores them, once, for every command, so
    # a duplicate check or a row lookup compares the same text that was written.
    for field in ("company", "role"):
        if getattr(args, field, None):
            setattr(args, field, sanitize_cell(getattr(args, field)))

    with contextlib.nullcontext() if args.dry_run else md_table.writer_lock(pipeline_path):
        if args.command == "add":
            cmd_add(args, pipeline_path, args.dry_run)
        elif args.command == "update":
            cmd_update(args, pipeline_path, args.dry_run)
        elif args.command == "remove":
            cmd_remove(args, pipeline_path, args.dry_run)
        elif args.command == "note":
            cmd_note(args, pipeline_path, args.dry_run)
        elif args.command == "restage":
            cmd_restage(args, pipeline_path, args.dry_run)
        else:
            out_error(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
