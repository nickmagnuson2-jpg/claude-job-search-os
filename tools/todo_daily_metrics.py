#!/usr/bin/env python3
"""
todo_daily_metrics.py — Pre-process daily job search metrics for /checkout.

Reads: data/job-todos.md, data/job-todos-daily-log.md, data/job-pipeline.md,
       data/networking.md, data/outreach-log.md, docs/CHANGELOG.md, output/**/*.md

Outputs JSON to stdout with keys:
  completed_today[]      — tasks completed today
  active_remaining[]     — tasks still active (separator rows filtered)
  overdue[]              — tasks past due date
  outreach_sent_today[]  — outreach sent today, under the one rule in tools/outreach_sends.py
                           (Q281 a): outreach-log send rows, then the networking.md sends no
                           row stands for; each entry's `source` says which
  research_completed_today[] — dossiers updated today
  changelog_today[]      — changelog entries for today
  metrics{}              — streak, this_week, last_7, last_30, all_time, avg_per_day, overdue_trend
  pipeline_snapshot{}    — { active_process: [], evaluation_backlog: [], terminal: [] }
                           Active Process = roles actively moving forward
                           Evaluation Backlog = "To Evaluate" / "To Apply" / "Researching"
                           Terminal = Closed / Rejected / Withdrawn / Skipped / Archived
  upcoming_scheduled[]   — time-anchored events (interviews/screens/calls) parsed from
                           the pipeline Next-Action column, within the next 3 days; pin
                           these atop Top-3 (they live in free text, not dated todos)
  networking_activity[]  — contacts with pending follow-up (separator rows filtered)
  substantive_work{}     — artifact volume signal: outputs_today, reflections_today,
                           memories_today, inbox_entries_today, outreach_touches_today
  shipped_today{}        — what landed on origin/main during the logical day, by this
                           checkout's own git user.email(s) only; when origin/main holds
                           none of them, the current branch instead (`note` says so):
                           { available, items: [{sha, time, pr, branch, title}], ref, fresh,
                           as_of, fetch_error, reason }. available=false means git could not
                           be read; never read that as "nothing shipped". fresh=false means
                           no fetch this run: origin/main is as of `as_of`.
  waiting_to_merge{}     — local branches not merged into that same ref with a commit in the
                           last 7 days: { available, items: [{branch, last_commit, ahead}],
                           older_count, ref, reason }. ahead is null when unreadable.

Built 2026-05-13 with separator-row filtering + pipeline bucketing + streak fix for
today-not-yet-in-log + substantive-work signal. Mirrors the /standup → todos_summary.py
data-hygiene fix from earlier same day.

Usage:
  python3 tools/todo_daily_metrics.py [--target-date YYYY-MM-DD] [--repo-root PATH]
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema_guard import assert_schema, find_header_line, SchemaDriftError  # noqa: E402
from hook_runtime import claude_project_dir  # noqa: E402
from stage_vocab import is_closed_todo_status, is_terminal_stage  # noqa: E402
import todo_read  # noqa: E402
# The one "outreach sent" rule (owner ruling Q281 a, 2026-12-17), read by every outreach metric.
from outreach_sends import sends  # noqa: E402

# Canonical schemas (see the writers: tools/todo_write.py, tools/pipe_write.py). The
# cols[N] indices throughout this file's parsers assume these exact column orders.
# See schema_guard.py docstring for the 2026-06-08 incident this guards against.
TODOS_ACTIVE_EXPECTED_COLUMNS = todo_read.ACTIVE_COLUMNS
PIPELINE_EXPECTED_COLUMNS = [
    "Company", "Role", "Stage", "Date Updated",
    "Next Action", "CV Used", "Notes", "URL",
]


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--target-date", default=None,
                   help="Date to evaluate as 'today' (YYYY-MM-DD). Defaults to the logical "
                        "day: before 04:00 local, yesterday (todo_read.logical_today).")
    p.add_argument("--repo-root", default=None,
                   help="Repository root path. Defaults to cwd.")
    p.add_argument("--fetch", action="store_true",
                   help="Fetch origin/main before reading what shipped. Off by default: "
                        "the SSH key prompts for Touch ID.")
    return p.parse_args()


def read_file(path: Path) -> str:
    """Read file contents or return empty string if missing."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError):
        return ""


def _is_separator_row(*values: str) -> bool:
    """Return True if any value is a literal '---' separator (the file's known artifact)."""
    return any(v.strip() in ("---", "—", "") for v in values[:1])


# Section detection lives in todo_read.py (one reader). These names stay importable from
# here because todo_write.py's round-trip guard reads the file through this module.
SECTION_RE = todo_read.SECTION_RE
_section_text = todo_read.section_text
_is_row = todo_read.is_row
section_row_counts = todo_read.section_row_counts


def is_closed_status(status: str) -> bool:
    """True when an Active-section Status cell means the todo is closed.

    Not equality: real rows carry a date and reason after the word ("Withdrawn
    2026-05-20 (role dropped)"), and an exact-string test let those rows count as
    overdue forever. The rule is stage_vocab's, shared with todo_write.
    """
    return is_closed_todo_status(status)


def parse_todos(content: str, today: date) -> tuple[list, list, list]:
    """(completed_today, active, overdue) from job-todos.md, through tools/todo_read.py.

    `active` is every Active-section row, closed ones included, because callers such as
    duet_snapshot count the closed rows they skip. `overdue` and the active_remaining
    output use todo_read's one definition of open and overdue. Raises SchemaDriftError
    when the header drifts.
    """
    def shape(r):
        return {"task": r["task"], "priority": r["priority"], "due": r["due"],
                "status": r["status"], "notes": r["notes"]}

    rows = todo_read.active_rows(content)
    active = [shape(r) for r in rows]
    overdue = [shape(r) for r in rows if todo_read.is_overdue(r, today)]
    completed_today = [{"task": r["task"], "priority": r["priority"], "notes": r["notes"]}
                       for r in todo_read.completed_on(content, today)]
    return completed_today, active, overdue


_COMPLETED_TODAY_RE = re.compile(r"^\*\*Completed today:\s*(\d+)", re.MULTILINE)

# Each Progress metric's window, named once here and printed by /checkout (SM-1).
METRIC_LABELS = {
    "streak": "Streak (consecutive days with a completion, ending today)",
    "this_week": "This week (last 7 days incl. today)",
    "last_30": "Last 30 days",
    "all_time": "All-time",
    "avg_per_day": "Velocity (all-time mean per active day)",
}


def parse_daily_log(content: str, today: date, today_completions_from_todos: int = 0,
                    today_overdue_from_todos: int | None = None) -> dict:
    """Parse daily log and compute streak + velocity metrics."""
    today_str = today.strftime("%Y-%m-%d")

    # Extract all dated entries: ### YYYY-MM-DD
    entries = {}
    current_date = None
    current_lines = []

    for line in content.splitlines():
        m = re.match(r"^### (\d{4}-\d{2}-\d{2})", line)
        if m:
            if current_date:
                entries[current_date] = "\n".join(current_lines)
            current_date = m.group(1)
            current_lines = [line]
        elif current_date:
            current_lines.append(line)

    if current_date:
        entries[current_date] = "\n".join(current_lines)

    # One parser for every completion count: the window sums, the all-time
    # numerator and the active-day denominator all read the same lines (SM-1).
    def logged_completions(text: str) -> int:
        m = _COMPLETED_TODAY_RE.search(text)
        return int(m.group(1)) if m else 0

    # Today's log entry may not exist yet (/checkout computes these metrics
    # BEFORE it writes the entry), so today's count is the larger of the log
    # and the todo file. Every window that includes today uses it (SM-1).
    effective_today = max(logged_completions(entries.get(today_str, "")),
                          today_completions_from_todos)
    by_date = {d: logged_completions(t) for d, t in entries.items()}
    by_date[today_str] = effective_today

    def completions_for(date_str: str) -> int:
        return by_date.get(date_str, 0)

    # This week (last 7 days including today)
    this_week = sum(completions_for((today - timedelta(days=i)).strftime("%Y-%m-%d"))
                    for i in range(7))

    # Last 30 days
    last_30 = sum(completions_for((today - timedelta(days=i)).strftime("%Y-%m-%d"))
                  for i in range(30))

    # All-time
    all_time = sum(by_date.values())

    # Streak — consecutive days ending today with >=1 completion
    streak = 0
    check_date = today

    if effective_today >= 1:
        streak = 1
        check_date = today - timedelta(days=1)
        while True:
            ds = check_date.strftime("%Y-%m-%d")
            if completions_for(ds) >= 1:
                streak += 1
                check_date -= timedelta(days=1)
            else:
                break
    # If today is zero, streak stays 0 — that's the correct semantic.

    # Avg per active day
    active_days = sum(1 for n in by_date.values() if n >= 1)
    avg_per_day = round(all_time / active_days, 1) if active_days > 0 else 0.0

    # Overdue trend — compare today vs 7-day rolling average
    def overdue_for(date_str: str) -> int:
        text = entries.get(date_str, "")
        m = re.search(r"Overdue:\s*(\d+)", text)
        return int(m.group(1)) if m else 0

    # Today's overdue comes from the todo file this run read, when the caller has it:
    # /checkout computes this BEFORE it writes today's entry (a log-only read gave 0
    # and a false drop), and on a same-day re-run the older entry is stale (SM-1).
    today_overdue = (today_overdue_from_todos if today_overdue_from_todos is not None
                     else overdue_for(today_str))
    avg_overdue = sum(overdue_for((today - timedelta(days=i)).strftime("%Y-%m-%d"))
                      for i in range(1, 8)) / 7
    if today_overdue > avg_overdue + 0.5:
        overdue_trend = "↑"
    elif today_overdue < avg_overdue - 0.5:
        overdue_trend = "↓"
    else:
        overdue_trend = "→"

    return {
        "streak": streak,
        "this_week": this_week,
        "last_7": this_week,
        "last_30": last_30,
        "all_time": all_time,
        "avg_per_day": avg_per_day,
        "overdue_trend": overdue_trend,
        "entry_count": len(entries),
        "labels": dict(METRIC_LABELS),
    }


def outreach_sent_on(outreach_content: str, networking_content: str, today: date) -> list:
    """The sends dated `today` (tools/outreach_sends.py), shaped as /checkout reads them:
    date, type (the skill), channel, name, company, subject, source ("outreach-log" or
    "networking.md"). A Drafted row and a plain networking entry are not sends."""
    today_str = today.strftime("%Y-%m-%d")
    return [{"date": s["date"], "type": s["skill"], "channel": s["channel"],
             "name": s["recipient"], "company": s["company"],
             "subject": s["subject"][:120], "source": s["source"]}
            for s in sends(outreach_content, networking_content) if s["date"] == today_str]


def find_research_today(output_dir: Path, today: date) -> list:
    """Find dossier files updated today (output/<slug>/<slug>.md pattern)."""
    today_str = today.strftime("%Y-%m-%d")
    results = []

    for md_file in output_dir.rglob("*.md"):
        # Dossier = file where stem matches parent directory name
        if md_file.stem == md_file.parent.name:
            try:
                # Read only first 15 lines for efficiency
                lines = []
                with open(md_file, encoding="utf-8") as f:
                    for i, line in enumerate(f):
                        if i >= 15:
                            break
                        lines.append(line)
                header = "".join(lines)
                if f"Last updated: {today_str}" in header:
                    results.append({
                        "name": md_file.parent.name,
                        "path": str(md_file.relative_to(output_dir.parent)),
                    })
            except (IOError, UnicodeDecodeError):
                pass

    return results


def parse_changelog_today(content: str, today: date) -> list:
    """Extract changelog entries for today."""
    today_str = today.strftime("%Y-%m-%d")
    results = []

    for line in content.splitlines():
        m = re.match(rf"^## {re.escape(today_str)}\s*[—-]?\s*(.*)", line)
        if m:
            results.append({"title": m.group(1).strip(), "date": today_str})

    return results


EVALUATION_BACKLOG_STAGES = {"to evaluate", "to apply", "researching"}


def _bucket_for_stage(stage: str) -> str:
    s = stage.strip().lower()
    if s in EVALUATION_BACKLOG_STAGES:
        return "evaluation_backlog"
    if is_terminal_stage(stage):
        return "terminal"
    # Active stages (applied, interviewing, offer, ...) and any unknown stage
    # are active (don't lose real entries)
    return "active_process"


def parse_pipeline(content: str) -> dict:
    """Parse pipeline entries from job-pipeline.md and bucket by stage category.

    Returns:
      { "active_process": [...], "evaluation_backlog": [...], "terminal": [...] }
    """
    # Fail loudly (not silently) if the live file's header has drifted from what
    # the cols[N] indices below (and in parse_upcoming_scheduled, which shares this
    # content) assume — see schema_guard.py.
    assert_schema(find_header_line(content, "| Company |"), PIPELINE_EXPECTED_COLUMNS)

    buckets = {"active_process": [], "evaluation_backlog": [], "terminal": []}

    # Find the Active section (or fall back to whole file)
    active_match = re.search(r"^## Active.*?\n(.*?)(?=^## |\Z)", content, re.DOTALL | re.MULTILINE)
    if not active_match:
        active_match = re.search(r"\n(.*)", content, re.DOTALL)
    if not active_match:
        return buckets

    for line in active_match.group(1).splitlines():
        if not line.startswith("|") or line.startswith("| Company") or line.startswith("|---"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 3 or not cols[0]:
            continue
        # Skip in-table separator rows
        if _is_separator_row(cols[0]):
            continue
        entry = {
            "company": cols[0],
            "role": cols[1] if len(cols) > 1 else "",
            "stage": cols[2] if len(cols) > 2 else "",
        }
        bucket = _bucket_for_stage(entry["stage"])
        buckets[bucket].append(entry)

    return buckets


# Keywords that mark a pipeline row's Stage/Next-Action text as a true
# time-anchored event (interview, screen, call, etc.) versus a generic dated
# follow-up. Used to set is_event so the Top-3 ranker can pin real events above
# routine follow-ups. "interviewing" and "screening" cover Stage values (627.F1).
SCHEDULED_EVENT_RE = re.compile(
    r"\b(interview(?:ing|s)?|screen(?:ing|s)?|call|onsite|debrief|panel|meet|meeting)\b",
    re.IGNORECASE,
)

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MD_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")


# The dates of a cell that are not its call's: a closed list of exact forms, each with its
# own test row. Any other wording keeps the earliest date. A general reading of the words
# around a date was tried three times, and each version took the date from a call.
_DAY = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
_DATE = r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2})\b"
_CLOCK = r"(?:\s+\d{1,2}(?::\d{2})?(?:\s*[ap]m)?(?:\s+[pmce][sd]?t)?\b)?"
_CLAUSE_START = r"(?:^|[;,(]|\.\s|\s[-\u2013\u2014]\s)\s*"
# The clause ends after the date, or a comma or dash leads to a clause with its own date.
_CLAUSE_END = (r"(?=\s*(?:$|[;()]|\.(?:\s|$)"
               r"|(?:,|\s[-\u2013\u2014])\s(?:(?!\s-\s)[^;,.()\u2013\u2014])*" + _DATE + "))")
_OTHER_DATE_RE = re.compile("|".join((
    rf"{_CLAUSE_START}prep(?:\s+by)?\s+{_DAY}({_DATE}){_CLOCK}{_CLAUSE_END}",
    rf"{_CLAUSE_START}(?:\w+\s+)?/prep-interview\s+by\s+{_DAY}({_DATE}){_CLAUSE_END}",
    rf"{_CLAUSE_START}review\s+{_DAY}({_DATE})(?=,\s+run\s+/debrief\b)",
    rf"\b(?:moved|rescheduled)\s+from\s+{_DAY}({_DATE}){_CLOCK}"
    rf"(?:,\s+per\s+\w+\s+({_DATE})(?=\))|(?=\s+to\b)|{_CLAUSE_END})",
    rf"\bdossier\s+done\s+{_DAY}({_DATE}){_CLAUSE_END}",
    rf"\b(?:brief|email(?:\s+to(?:\s+\w+){{1,2}})?)\s+sent\s+{_DAY}({_DATE}){_CLOCK}"
    rf"(?:(?=\s+to\b)|{_CLAUSE_END})",
    rf"\bapplication\s+submitted\s+{_DAY}({_DATE}){_CLAUSE_END}",
    rf"\bnudge\s+\w+\s+if\s+nothing\s+by\s+{_DAY}({_DATE}){_CLAUSE_END}",
)), re.IGNORECASE)


def _other_dates(text: str) -> set:
    """Where the dates of _OTHER_DATE_RE start in text."""
    return {m.start(i) for m in _OTHER_DATE_RE.finditer(text) for i in range(1, m.re.groups + 1)}


def _extract_dates(text: str, today: date) -> list:
    """The dates of _dated_positions, without their positions."""
    return [d for d, _ in _dated_positions(text, today)]


def _dated_positions(text: str, today: date) -> list:
    """Pull candidate dates, each with its position, from free text. Handles ISO
    (YYYY-MM-DD) and bare M/D (year inferred relative to `today`, with Dec->Jan rollover). Times like
    "12:30" use a colon and are never matched by the slash-based M/D regex."""
    found = []
    for m in _ISO_DATE_RE.finditer(text):
        try:
            found.append((date(int(m.group(1)), int(m.group(2)), int(m.group(3))), m.start()))
        except ValueError:
            continue
    for m in _MD_DATE_RE.finditer(text):
        month, day = int(m.group(1)), int(m.group(2))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        try:
            cand = date(today.year, month, day)
        except ValueError:
            continue
        # A bare M/D landing far in the past most likely means next year.
        if cand < today - timedelta(days=180):
            try:
                cand = date(today.year + 1, month, day)
            except ValueError:
                pass
        found.append((cand, m.start()))
    return found


def parse_upcoming_scheduled(pipeline_content: str, today: date,
                             window_days: int = 3) -> list:
    """Surface time-anchored events from the pipeline Stage and Next-Action
    columns that fall within [today, today + window_days].

    Interviews/screens/calls are routinely written into the Next-Action free
    text (e.g. "Interview w/ Casey Doe Thu 3/5 2pm PT") rather than as dated
    todos, so the Top-3 ranker never sees them. This parses those dates out so
    /checkout and /standup can pin imminent events above undated todos.

    Returns a list sorted by date ascending, then events before follow-ups:
      [{ company, role, date: "YYYY-MM-DD", days_until, is_event, stage,
         next_action }]

    Next-Action is read first. Stage is read only when it names a scheduled event
    on an open row, and an event in either column beats a generic follow-up date. Scheduling detail moves between the two when rows are
    edited by hand (2026-08-23: a next-day loop lived only in Stage,
    "Interviewing - full loop confirmed Mon 8/24 ...", while Next-Action held a
    past prep date, so it never surfaced). Stage is not merged into the scan
    because it also logs same-day actions ("emailed X 10/22"), and that date
    would displace the row's real upcoming Next-Action date.

    A cell can hold a prep date, a deadline or the old date of a moved call beside the
    interview. Those lose to any other date (_OTHER_DATE_RE); of the others the earliest wins.
    When only such a date is in the window and another one is later, the row is a follow-up
    (is_event false), not the event.

    Origin: a next-day interview written into the pipeline
    Next-Action was invisible to /standup and /checkout because both rank only
    from todo due-dates + pipeline stage. See
    feedback_surface_scheduled_events_in_ranking.
    """
    window_end = today + timedelta(days=window_days)
    results = []

    active_match = re.search(r"^## Active.*?\n(.*?)(?=^## |\Z)",
                             pipeline_content, re.DOTALL | re.MULTILINE)
    if not active_match:
        active_match = re.search(r"\n(.*)", pipeline_content, re.DOTALL)
    if not active_match:
        return results

    for line in active_match.group(1).splitlines():
        if (not line.startswith("|") or line.startswith("| Company")
                or line.startswith("|---")):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 5 or not cols[0]:
            continue
        if _is_separator_row(cols[0]):
            continue
        stage, next_action = cols[2], cols[4]
        # Stage counts only when it describes a scheduled event on an open row: it
        # also logs past actions ("Emailed X 10/22") and closed-row history, which
        # are not upcoming (final review 584/585/586). An event beats a generic
        # follow-up date, so a Next-Action date cannot hide a Stage interview.
        stage_is_event = (not is_terminal_stage(stage)
                          and bool(SCHEDULED_EVENT_RE.search(stage)))
        candidates = []
        for text in (next_action, stage if stage_is_event else ""):
            others = _other_dates(text)
            ranked = [(pos in others, d) for d, pos in _dated_positions(text, today)
                      if d >= today]
            in_window = [(r, d) for r, d in ranked if d <= window_end]
            if in_window:
                other, event_date = min(in_window)
                event_is_later = other and not min(ranked)[0]
                candidates.append((event_date, bool(SCHEDULED_EVENT_RE.search(text))
                                   and not event_is_later))
        if not candidates:
            continue
        event_date, is_event = next((c for c in candidates if c[1]), candidates[0])
        results.append({
            "company": cols[0],
            "role": cols[1] if len(cols) > 1 else "",
            "date": event_date.strftime("%Y-%m-%d"),
            "days_until": (event_date - today).days,
            "is_event": is_event,
            "stage": stage,
            "next_action": next_action,
        })

    # Sort by date ascending; within a date, true events before follow-ups.
    results.sort(key=lambda e: (e["date"], not e["is_event"]))
    return results


def parse_networking_activity(networking_content: str, todos_content: str) -> list:
    """Find contacts with pending follow-up to-dos.

    The Contacts table is read by networking_read.parse_contacts, the one parser for it.
    This module used to keep its own, which read "last_interaction" from the Added column
    (found 2026-10-30; /checkout Step 5b relies on that date as the most recent touch).
    """
    from networking_read import parse_contacts
    results = []
    # A '—' name is the file's known separator artifact, which parse_contacts keeps.
    contacts = [c for c in parse_contacts(networking_content) if not _is_separator_row(c["name"])]

    # Cross-reference with active todos (full name matching)
    for contact in contacts:
        name = contact["name"]
        if name and name in todos_content:
            # Count pending todos mentioning this contact
            count = todos_content.count(name)
            results.append({
                "name": name,
                "company": contact["company"],
                "last_interaction": contact["last_interaction"],
                "pending_todos": count,
            })

    return results


def day_window(day: date) -> tuple[float, float]:
    """[local midnight of `day`, local midnight of the next day) as epoch seconds.
    Built from the next calendar date, not +86400, so a DST day is 23 or 25 hours."""
    start = datetime(day.year, day.month, day.day).timestamp()
    nxt = day + timedelta(days=1)
    return start, datetime(nxt.year, nxt.month, nxt.day).timestamp()


def scan_substantive_work(repo_root: Path, today: date) -> dict:
    """Scan filesystem for artifacts produced today. Mirrors /checkout Step 1b.

    Returns counts by bucket. Heavy work-up days surface as 'really happened'
    even when todo completion count is low.
    """
    today_str = today.strftime("%Y-%m-%d")
    # The target day's window, [local midnight, next local midnight). Lower bound only
    # (before 2026-10-29, todo #113) made a past-date /checkout count every file touched
    # since that day, so a run for yesterday reported today's work too.
    start, end = day_window(today)

    def count_modified_after(globpath: str) -> tuple[int, list]:
        n = 0
        paths = []
        for p in glob.glob(globpath, recursive=True):
            try:
                if start <= os.path.getmtime(p) < end:
                    n += 1
                    paths.append(p)
            except OSError:
                pass
        return n, paths

    outputs_n, outputs_paths = count_modified_after(str(repo_root / "output" / "**" / "*.md"))
    reflections_n, reflections_paths = count_modified_after(
        str(repo_root / "data" / "reflections" / "*.md")
    )

    # The live memory tier. A relative --repo-root (e.g. `.`) once produced the key
    # "-." here and silently reported memories_today: 0 instead of 23 (2026-08-19).
    # .resolve() (follow symlinks) is this tool's behaviour since then and is kept;
    # claude_project_dir itself uses abspath, which differs only for a symlinked root.
    memory_dir = claude_project_dir(Path(repo_root).resolve()) / "memory"
    # A missing memory dir globs to nothing, so the counts are 0.
    _, memories_paths = count_modified_after(str(memory_dir / "*.md"))
    # Exclude MEMORY.md and the index-<topic>.md shards (2026-07-08 7-shard
    # restructure) — these are router/index containers, not memory entries.
    memories_paths = [
        p for p in memories_paths
        if not p.endswith("MEMORY.md") and "/index-" not in p
    ]
    memories_n = len(memories_paths)

    # Inbox entries today (count of '## YYYY-MM-DD' headers matching today)
    inbox = read_file(repo_root / "data" / "inbox.md")
    inbox_today_count = len(re.findall(rf"^##\s+{re.escape(today_str)}\b", inbox, re.MULTILINE))

    # Group outputs by entity (immediate parent dir)
    outputs_by_entity = {}
    for p in outputs_paths:
        rel = os.path.relpath(p, repo_root / "output")
        parts = rel.split(os.sep)
        entity = parts[0] if len(parts) > 1 else "_flat"
        outputs_by_entity.setdefault(entity, []).append(rel)

    return {
        "outputs_today": outputs_n,
        "outputs_by_entity": {k: len(v) for k, v in outputs_by_entity.items()},
        "outputs_paths_by_entity": outputs_by_entity,
        "reflections_today": reflections_n,
        "reflections_paths": [os.path.relpath(p, repo_root) for p in reflections_paths],
        "memories_today": memories_n,
        "memories_names": [os.path.basename(p).replace(".md", "") for p in memories_paths],
        "inbox_entries_today": inbox_today_count,
    }



_GIT_TIME = "%Y-%m-%d %H:%M:%S"
_MERGE_RE = re.compile(r"^Merge pull request #(\d+) from [^/\s]+/(\S+)")


def _git(repo_root: Path, *args, timeout: int = 20):
    """Run one git command. Returns (ok, stdout, reason); never raises.

    Every git call in this module goes through here, so none can be left outside the
    error handling (r1 review 2026-11-04: the per-branch rev-list was, and a timeout
    there killed the whole metrics script).
    """
    try:
        proc = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True,
                              encoding="utf-8", errors="replace",
                              text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "", f"git not runnable: {e}"
    if proc.returncode != 0:
        msg = (proc.stderr or "").strip().splitlines()
        return False, "", f"git {args[0]} failed: {msg[-1] if msg else proc.returncode}"
    return True, proc.stdout, None


def resolve_main(repo_root: Path, fetch: bool = False, branch: str = "main") -> dict:
    """Pick the ref that records what shipped: `origin/main`, with its age.

    PRs merge on GitHub. Local `main` moves only when the user pulls in the checkout that has
    it, so reading it reported a merged PR as not shipped and its branch as still waiting
    (r1 review 2026-11-04, both reviewers). `origin/main` moves on any fetch or pull from
    any worktree, so it is the better record, and `as_of` (when that ref last changed)
    lets the reader see how stale it can be.

    No fetch by default: fetching here goes over SSH through a hardware-backed key, which
    prompts for Touch ID or fails unattended (measured 2026-11-04). `fetch=True` tries one;
    `fresh` is True only when it succeeded. With no remote at all, local `main`.
    """
    fetch_error = "fetch skipped"
    if fetch:
        # _git returns reason None on success, so fetch_error is None exactly when it worked.
        _, _, fetch_error = _git(repo_root, "fetch", "--quiet", "origin", branch, timeout=30)
    remote = f"refs/remotes/origin/{branch}"
    ok, _, _ = _git(repo_root, "rev-parse", "--verify", "--quiet", remote)
    if not ok:
        return {"ref": branch, "fresh": False, "as_of": None, "fetch_error": fetch_error}
    _, out, _ = _git(repo_root, "log", "-g", "-1", "--date=format-local:%Y-%m-%d %H:%M",
                     "--format=%gd", remote)
    m = re.search(r"@\{(.+)\}", out)
    return {"ref": f"origin/{branch}", "fresh": fetch_error is None,
            "as_of": m.group(1) if m else None, "fetch_error": fetch_error}


def parse_shipped_log(raw: str) -> list:
    """Parse `git log --first-parent --reverse` records into shipped items, in input order.

    Each record is `sha \x1f HH:MM \x1f subject \x1f body`, records separated by \x1e.
    A GitHub merge commit carries the PR number and branch in its subject and the PR title
    on the first body line; any other first-parent commit is a direct push to main.
    Order is the order git emits, which with --reverse is landing order on the
    first-parent chain; sorting the date-less HH:MM put 01:10 before 22:40 (r1 review).
    """
    items = []
    for rec in raw.split("\x1e"):
        # A blank or truncated record (git output ends with the separator) has fewer
        # than three fields; skip it rather than index past the end.
        parts = rec.strip("\n").split("\x1f")
        if len(parts) < 3:
            continue
        sha, when, subject = parts[0].strip(), parts[1].strip(), parts[2].strip()
        body = parts[3].strip() if len(parts) > 3 else ""
        m = _MERGE_RE.match(subject)
        if m:
            title = body.splitlines()[0].strip() if body else ""
            items.append({"sha": sha[:8], "time": when, "pr": int(m.group(1)),
                          "branch": m.group(2), "title": title or subject})
        else:
            items.append({"sha": sha[:8], "time": when, "pr": None, "branch": None,
                          "title": subject})
    return items


def own_identities(repo_root: Path) -> tuple:
    """Every user.email git sees for this checkout (local, global and system), in order.

    All of them, not only the effective one: one person's history can carry more than one
    address (a repo-local one and a global one), and the effective address alone can miss
    commits made under another address. Empty when none is set or git cannot be read.
    """
    ok, out, _ = _git(repo_root, "config", "--get-all", "user.email")
    if not ok:
        return ()
    return tuple(dict.fromkeys(line.strip() for line in out.splitlines() if line.strip()))


def _author_args(authors) -> list:
    """`--author` per identity (git ORs repeated --author patterns), matched as fixed
    strings: as a regex a '.' matches any character and, in git's basic regex, '\\+' is a
    quantifier, so an escaped address could still match someone else's."""
    if not authors:
        return []
    return ["--fixed-strings", *(f"--author=<{a}>" for a in authors)]


def own_ref(repo_root: Path, ref: str, authors) -> tuple:
    """(ref, note): `ref` when it holds any commit by `authors`, else the current branch.

    In a clone of someone else's repository origin/main is THEIR history, so reading it
    showed the upstream owner's merges as what this user shipped (SU-22, 2026-11-29).
    A ref with none of her commits is not hers; her current branch is where her work is.
    """
    ok, out, _ = _git(repo_root, "log", "-1", "--format=%H", *_author_args(authors), ref)
    if ok and out.strip():
        return ref, None
    ok, head, _ = _git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    head = head.strip()
    if not ok or not head or head == "HEAD":
        return ref, None
    return head, (f"{ref} holds no commit by this checkout's git user.email, so it is "
                  f"someone else's history; reading the current branch {head}")


def shipped_today(repo_root: Path, today: date, ref: str = "main",
                  authors: tuple = ()) -> dict:
    """What landed on `ref` during the logical day (04:00 to 04:00 local), from git.

    /checkout's System Changes reads docs/CHANGELOG.md only, so a day of merged PRs with
    no changelog entry rendered as an empty section (2026-11-03: five PRs merged, the
    checkout showed none). This reads the record git already keeps. `_run` passes the
    ref from resolve_main (normally origin/main).

    The window is [04:00:00, next 03:59:59], so a commit at 04:00 counts once. Time is the
    committer date (what the window filters on) shown in local time.

    Returns {"available": False, "reason": ...} when git cannot be read, so a missing
    source is never rendered as "nothing shipped".
    """
    start = datetime(today.year, today.month, today.day, todo_read.ROLLOVER_HOUR)
    end = start + timedelta(days=1) - timedelta(seconds=1)
    ok, out, reason = _git(repo_root, "log", ref, "--first-parent", "--reverse",
                           *_author_args(authors),
                           "--since=" + start.strftime(_GIT_TIME),
                           "--until=" + end.strftime(_GIT_TIME),
                           "--date=format-local:%H:%M",
                           "--pretty=format:%H%x1f%cd%x1f%s%x1f%b%x1e")
    if not ok:
        return {"available": False, "items": [], "ref": ref, "reason": reason}
    return {"available": True, "items": parse_shipped_log(out), "ref": ref, "reason": None}


def waiting_to_merge(repo_root: Path, today: date, ref: str = "main",
                     days: int = 7) -> dict:
    """Local branches not merged into `ref` with a commit in the last `days` days.

    The window is `days` calendar dates ending today (7 days: 10-28 through 11-03).
    Work held for review lives on unpushed branches, not open PRs, so the open-PR list
    reads empty while a day's work is still queued (2026-11-03: zero open PRs, five
    branches from that day waiting on next-day reviews). Older unmerged branches are
    mostly snapshots and pre-merge copies, so they are counted, not listed.
    `ahead` is None when its count could not be read.

    Returns {"available": False, ...} when git cannot be read.
    """
    ok, out, reason = _git(repo_root, "for-each-ref", "refs/heads/", f"--no-merged={ref}",
                           "--format=%(refname:short)%09%(committerdate:short)")
    if not ok:
        return {"available": False, "items": [], "older_count": 0, "ref": ref,
                "reason": reason}
    cutoff = today - timedelta(days=days - 1)
    items, older = [], 0
    for line in out.splitlines():
        name, _, day = line.partition("\t")
        try:
            last = datetime.strptime(day.strip(), "%Y-%m-%d").date()
        except ValueError:
            continue
        if last < cutoff:
            older += 1
            continue
        a_ok, a_out, _ = _git(repo_root, "rev-list", "--count", f"{ref}..{name}")
        ahead = int(a_out.strip()) if a_ok and a_out.strip().isdigit() else None
        items.append({"branch": name, "last_commit": last.isoformat(), "ahead": ahead})
    items.sort(key=lambda i: (i["last_commit"], i["branch"]), reverse=True)
    return {"available": True, "items": items, "older_count": older, "ref": ref,
            "reason": None}


def main():
    args = parse_args()

    today = (datetime.strptime(args.target_date, "%Y-%m-%d").date()
             if args.target_date else todo_read.logical_today())

    repo_root = Path(args.repo_root) if args.repo_root else Path.cwd()

    # Read all source files
    todos_content = read_file(repo_root / "data" / "job-todos.md")
    daily_log_content = read_file(repo_root / "data" / "job-todos-daily-log.md")
    pipeline_content = read_file(repo_root / "data" / "job-pipeline.md")
    networking_content = read_file(repo_root / "data" / "networking.md")
    outreach_content = read_file(repo_root / "data" / "outreach-log.md")
    changelog_content = read_file(repo_root / "docs" / "CHANGELOG.md")

    output_dir = repo_root / "output"

    try:
        _run(todos_content, daily_log_content, pipeline_content, networking_content,
             outreach_content, changelog_content, output_dir, repo_root, today,
             fetch=args.fetch)
    except SchemaDriftError as e:
        print(json.dumps({"status": "error", "code": "schema_drift", "message": str(e)},
                          indent=2, ensure_ascii=False))
        sys.exit(1)


def _run(todos_content, daily_log_content, pipeline_content, networking_content,
         outreach_content, changelog_content, output_dir, repo_root, today, fetch=False):
    # Process each source
    completed_today, active, overdue = parse_todos(todos_content, today)
    metrics = parse_daily_log(daily_log_content, today, today_completions_from_todos=len(completed_today),
                              today_overdue_from_todos=len(overdue))
    outreach_today = outreach_sent_on(outreach_content, networking_content, today)
    networking_touches_today = [o for o in outreach_today if o["source"] == "networking.md"]

    research_today = find_research_today(output_dir, today) if output_dir.exists() else []
    changelog_today = parse_changelog_today(changelog_content, today)
    pipeline = parse_pipeline(pipeline_content)
    upcoming_scheduled = parse_upcoming_scheduled(pipeline_content, today)
    networking = parse_networking_activity(networking_content, todos_content)
    substantive_work = scan_substantive_work(repo_root, today)
    base = resolve_main(repo_root, fetch=fetch)
    # Only this checkout's own commits count as shipped (SU-22): with no identity there is
    # no way to tell them from upstream's, which is "unavailable", never "nothing shipped".
    ids = own_identities(repo_root)
    if ids:
        ref, note = own_ref(repo_root, base["ref"], ids)
        shipped = shipped_today(repo_root, today, ref=ref, authors=ids)
        if note:
            shipped["note"] = note
    else:
        ref = base["ref"]
        shipped = {"available": False, "items": [], "ref": ref,
                   "reason": "no git user.email is set, so this checkout's own commits "
                             "cannot be told apart from upstream's"}
    shipped.update({k: base[k] for k in ("fresh", "as_of", "fetch_error")})
    # Unmerged work is measured against the base ref, not the fallback branch: against a
    # feature branch, main and every sibling read as "waiting" (Fable r1 F7).
    waiting = waiting_to_merge(repo_root, today, ref=base["ref"])

    result = {
        "target_date": today.strftime("%Y-%m-%d"),
        "completed_today": completed_today,
        # Open rows only: a Withdrawn or Done row left in the Active section is not
        # remaining work (it made this count 5 higher than todos_summary's; S5).
        "active_remaining": [r for r in active if not is_closed_status(r["status"])],
        "overdue": overdue,
        "outreach_sent_today": outreach_today,
        "outreach_touches_today_from_networking": networking_touches_today,
        "research_completed_today": research_today,
        "changelog_today": changelog_today,
        "metrics": metrics,
        "pipeline_snapshot": pipeline,
        "upcoming_scheduled": upcoming_scheduled,
        "networking_activity": networking,
        "substantive_work": substantive_work,
        "shipped_today": shipped,
        "waiting_to_merge": waiting,
    }

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
