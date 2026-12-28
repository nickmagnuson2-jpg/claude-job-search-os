#!/usr/bin/env python3
"""standup_collect.py — run every /standup Step 1 preprocessing script and return one JSON.

Why it exists. /standup Step 1 used to have the model start nine scripts by hand. In zsh the
obvious loop (`for c in "x.py --flag" ...; do python3 tools/$c; done`) passes each quoted
string as ONE argument, so python looks for a file named "x.py --flag": every script fails
(fired 2026-09-30, 10-05, 10-13, 10-21, 10-22). Piping `2>&1` into a JSON parser also broke
when a script printed progress on stderr. Here every command is an argv list run without a
shell, stdout and stderr are kept apart, and a script that fails is reported, never dropped.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/standup_collect.py [--repo-root .] [--target-date YYYY-MM-DD]
      [--read-only]

--read-only writes nothing: workstream_state runs without --render (which rewrites the
STATE-BLOCKs in data/workstreams/), sent_artifact_check runs with --no-state (no state file,
no Gmail token rewrite, no auth-failure alert), and every child runs with
PYTHONDONTWRITEBYTECODE=1 so no __pycache__ is written. The morning page renders from this
mode every 15 minutes, so a render must never change the tree it reads. /standup keeps the
default mode.

Limit: workstream_state still RUNS each workstream's declared PROBE command, and nothing
sandboxes it. Read-only covers what this collector and its scripts write; a probe that
writes a file is that probe's defect.

Output (stdout, one JSON object):
  {"calls_without_prep": {"calls": [...], "prepared": [...], "undated": [...],
                           "unreadable": {file: reason}},
   "target_date": "...", "ok": [names], "partial": [names], "failed": [names],
   "results": {name: {"rc": int, "data": <parsed JSON> | null, "text": <stdout if not JSON>,
                      "stderr": <last 2000 chars, only when rc != 0>}}}

`calls_without_prep` is every call of the target date and the day after that has no prep file,
soonest first (calls_without_prep below). It is read from the pipeline, the open to-dos and the
contacts' newest follow-up lines; Google Calendar is not read here. `undated` is every text there
with a call word and a clock time whose date the script cannot read ("Interview Friday 2pm").

`partial` is a script that exited nonzero but printed parseable JSON (workstream_state exits 1
when one of its probes errored): use its data and say what its stderr reports. `failed` is a
script with no usable output.

`skipped` maps a source to a one-line note when this user lacks its input (no
data/source-checks.json, no Gmail token, no memory folder, no installed tools/launchd job):
the source is not run and does not count as failed (skip_reasons).

Exit codes: 0 nothing failed; 1 at least one script produced no usable output.
A failed script never stops the others: /standup degrades per source, it does not abort.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import networking_followup  # noqa: E402
import todo_daily_metrics as tdm  # noqa: E402
import todo_read  # noqa: E402
from hook_runtime import claude_project_dir  # noqa: E402
from pipe_read import parse_all_rows  # noqa: E402
from prep_doc_parse import prep_docs  # noqa: E402
from schema_guard import assert_schema, find_header_line  # noqa: E402
from slug import slugify  # noqa: E402
from stage_vocab import is_terminal_stage  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
TIMEOUT = 300
STDERR_TAIL = 2000


def commands(target_date: str, read_only: bool = False,
             root: Path | None = None) -> dict[str, list[str]]:
    """The Step 1 scripts, in the order /standup reads them. Argv lists, never strings.

    read_only drops the two writes the default mode makes (see the module docstring)."""
    d = ["--target-date", target_date]
    r = ["--repo-root", "."]
    render = [] if read_only else ["--render"]
    no_state = ["--no-state"] if read_only else []
    # The live memory tier sits outside the repo, in Claude Code's per-project folder.
    memory = str(_memory_dir(root or REPO_ROOT))
    return {
        "pipeline_staleness": ["tools/pipeline_staleness.py", *d],
        "outreach_pending": ["tools/outreach_pending.py", *d],
        "networking_followup": ["tools/networking_followup.py", *d],
        "todos_summary": ["tools/todos_summary.py", *d, "--top-n", "6"],
        "automation_health": ["tools/check_automation_health.py", *r],
        "attention": ["tools/attention.py", *r, "--json", "--today", target_date],
        "conversations_metric": ["tools/conversations_metric.py", *r, *d],
        "source_check": ["tools/source_check.py", "due", *r, *d, "--json"],
        "workstream_state": ["tools/workstream_state.py", *render, "--json"],
        "role_queue": ["tools/role_queue_read.py", *r, "--top", "5"],
        # funnel-intake decision 3 (Nick, 2026-11-06): discovery output waits in a queue
        # /standup reads, not in the inbox. Read only; Nick decides with company_queue.py decide.
        "company_queue": ["tools/company_queue.py", *r, "read", "--top", "4"],
        "sent_artifacts": ["tools/sent_artifact_check.py", *r, "--json", *no_state],
        "build_check": ["tools/build_check.py", *r, "--json"],
        # S7 (2026-10-28, "Merge into the collector"): the five capture lanes' due count,
        # which no surface printed. Summary only; the full record list stays in the tool.
        "learning_ledger": ["tools/learning_ledger.py", "--memory-dir", memory, *r,
                            "--json", "--summary"],
        # S6 (2026-11-29, Fable r2 3.F1): the decision queue's check. unwritten_next is a ruling
        # whose next item no workstream accepted, and rule_candidates_open a correction whose
        # why has not become a rule; nothing else reads either. `check` writes nothing.
        "decision_check": ["tools/decision_write.py", *r, "check"],
        # L3 unit 0 (swarm 120226; Nick 2026-12-02 14:30, item 4): owner rulings older than
        # 24 hours that no to-do or pipeline row cites. Read-only, exit 0.
        "ruling_action": ["tools/ruling_action_probe.py", *r, "--json"],
        # B4 (2026-11-22): the nightly memory_usage scan's one-line freshness summary. Reads
        # the file the scan wrote; never runs the scan itself.
        "memory_freshness": ["tools/memory_usage.py", "--project-dir",
                             str(claude_project_dir(root or REPO_ROOT)), "--standup"],
        # S12 (2026-11-29, org 11 grant): typed claims pinned to a probe, and staged
        # INSTALL.md hashes, re-measured. Report-only (Q24 ruling a); exit 1 means drift.
        "doc_probe": ["tools/doc_probe.py", "all", *r, "--memory-dir", memory, "--json"],
        # RULING Q298 b (2026-12-18): design-page review findings that named one input, not
        # the class (example_only), still undispositioned. Read-only, exit 0.
        "example_only": ["tools/finding_write.py", *r, "example-only"],
    }


# Where launchd reads per-user jobs. A module constant so tests can point it elsewhere.
LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"


def _memory_dir(root: Path) -> Path:
    return claude_project_dir(root) / "memory"


def skip_reasons(root: Path) -> dict[str, str]:
    """Sources whose input this user does not have, each with the one-line note /standup
    shows. A second user starts with none of them (B4, 2026-11-29: a fresh clone exited 1 on
    the first two and read another machine's launchd jobs into her brief). Not running a
    source is not a failure; running one whose input is absent is noise."""
    skips = {}
    if not (root / "data" / "source-checks.json").exists():
        skips["source_check"] = ("no data/source-checks.json: no recurring lead-source "
                                 "checks are set up")
    if not (root / "tools" / "gmail_token.json").exists():
        skips["sent_artifacts"] = ("no Gmail connection (tools/gmail_token.json): sent mail "
                                   "was not checked")
    if not _memory_dir(root).is_dir():
        note = "no Claude Code memory folder for this project yet"
        skips["learning_ledger"] = note
        skips["memory_freshness"] = note
    # This repo's own scheduled jobs: tools/launchd/*.plist, checked only once one of them
    # is installed for this user.
    plists = {p.name for p in (root / "tools" / "launchd").glob("*.plist")}
    if not any((LAUNCH_AGENTS / name).exists() for name in plists):
        skips["automation_health"] = "no scheduled jobs from tools/launchd/ are installed"
    return skips


def run_one(argv: list[str], root: Path, read_only: bool = False) -> dict:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if read_only:
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run([sys.executable, *argv], cwd=str(root), capture_output=True,
                              text=True, timeout=TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return {"rc": -1, "data": None, "text": "", "stderr": f"timed out after {TIMEOUT}s"}
    except OSError as e:
        return {"rc": -1, "data": None, "text": "", "stderr": f"could not start: {e}"}
    out: dict = {"rc": proc.returncode, "data": None, "text": ""}
    try:
        out["data"] = json.loads(proc.stdout)
    except ValueError:
        out["text"] = proc.stdout
    if proc.returncode != 0:
        out["stderr"] = proc.stderr[-STDERR_TAIL:]
    return out


def collect(root: Path, target_date: str, read_only: bool = False) -> dict:
    skipped = skip_reasons(root)
    cmds = {n: a for n, a in commands(target_date, read_only, root).items() if n not in skipped}
    with ThreadPoolExecutor(max_workers=len(cmds)) as pool:
        futures = {name: pool.submit(run_one, argv, root, read_only)
                   for name, argv in cmds.items()}
        results = {name: f.result() for name, f in futures.items()}
    # A nonzero exit WITH parsed output is not a dead script: workstream_state exits 1
    # when a probe errored, and its JSON says which (588.F5). Only no usable output fails.
    failed = [n for n, r in results.items()
              if r["data"] is None and (r["rc"] != 0 or not r["text"].strip())]
    partial = [n for n, r in results.items() if r["rc"] != 0 and r["data"] is not None]
    try:
        calls = calls_without_prep(root, target_date)
    except Exception as e:  # noqa: BLE001 -- named in the output; it must not cost the brief
        calls = {"calls": [], "prepared": [], "undated": [],
                 "unreadable": {"calls_without_prep": f"{type(e).__name__}: {e}"}}
    return {"calls_without_prep": calls, "target_date": target_date, "read_only": read_only,
            "ok": [n for n in results if n not in failed and n not in partial],
            "partial": partial, "failed": failed, "skipped": skipped, "results": results}


# --- calls with no prep file (a call could be minutes away with no prep) -----------------

PREP_MAX_AGE_DAYS = 14      # an older prep file belongs to an earlier process
UNDATED_MAX_AGE_DAYS = 7    # "Friday" and "today" in an older entry are over
_CLAUSE_RE = re.compile(r";|\.\s|\n")
# "/prep-interview", "data/notes/interview.md" and "[ws:interview-x]" name no interview, and
# todo_write's '[rev DATE: task was "..."]' keeps the old time of a call that moved.
_NAME_RE = re.compile(r"\[rev .*?\"\]|(?<!\w)/[a-z][\w-]*|\b[a-z][\w.-]*/[\w.-]+/\S+|\[ws:[^\]]*\]", re.I)
_DATE_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2})\b")
_TIME_RE = re.compile(
    r"\b(?P<h>\d{1,2})(?::(?P<m>\d{2})(?:\s*(?P<ap>[ap]m)\b)?|\s*(?P<ap2>[ap]m)\b"
    r"|(?=\s*[-\u2013]\s*\d{1,2}(?::\d{2})?\s*[ap]m\b))"
    r"(?:\s*[-\u2013]\s*(?P<eh>\d{1,2})(?::\d{2})?(?:\s*(?P<eap>[ap]m)\b)?)?"
    r"(?:\s*[PMCE][SD]?T\b)?", re.I)
# A date right after one of these is a deadline or a past action, not a call.
_NOT_A_CALL_DATE_RE = re.compile(
    r"(?:\b(?:by|before|until|after|since|from|sent|done|held|happened|was|due)|~)\s*(?:on\s+)?"
    r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?$", re.I)
# One of these between the call word and the date gives the date to something else.
_OTHER_ACTION_RE = re.compile(
    r"\b(?:done|held|completed|sent|nudge|follow[- ]?up|check|reply)\b", re.I)
# "after the Fri 1/9 Lee call", "after the call 1/9": the date of a call that is only referred to.
_AFTER_RE = re.compile(r"\bafter\b(?P<what>[^,:;(]*)$", re.I)
_THE_DAY_RE = re.compile(r"\s+the\s+(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s+)?$", re.I)
# These name a call only in a clause that also has a clock time: "round 1/9" is often a note.
_TIMED_CALL_RE = re.compile(r"\b(?:round|chat|coffee|zoom|video)\b", re.I)
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_MONTH_DATE_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|(?-i:May)|June?|July?|Aug(?:ust)?"
    r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?![\d:]|\s*[ap]m\b)", re.I)
# A day's name right before or right after a clock time, with no date between them.
_DAY_NAME = (r"\b(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
             r"|today|tonight|tomorrow)\b")
_DAY_BEFORE_RE = re.compile(_DAY_NAME + r"[\s.,:()@]*(?:at\s+)?$", re.I)
_DAY_AFTER_RE = re.compile(r"[\s,(]*(?:on\s+)?" + _DAY_NAME, re.I)


def _event_ends(text: str) -> list[int]:
    """Where each call word of `text` ends. "debrief" is the shared list's one non-call."""
    return [m.end() for m in tdm.SCHEDULED_EVENT_RE.finditer(text)
            if m.group(0).lower() != "debrief"]


def _start_minutes(m: re.Match) -> int:
    """The start of a clock time in minutes after midnight, for sorting and comparing."""
    hour, end = int(m["h"]) % 12, m["eap"]
    half = (m["ap"] or m["ap2"] or "").lower()
    if not half and end:
        half = end.lower()
        if hour > int(m["eh"]) % 12:            # 11:45-12:15 PM starts in the morning
            half = "am" if half == "pm" else "pm"
    if not half:                                # "2:30": a call is in working hours
        half = "pm" if hour < 7 else "am"
    return hour * 60 + int(m["m"] or 0) + (720 if half == "pm" else 0)


def _undated_clock(clause: str, dates: list[re.Match]) -> bool:
    """Has `clause` a clock time without a date: no date at all, or a day's name beside the time
    and no date beside the two ("sent 1/5, interview Friday 2pm")?"""
    for clock in _TIME_RE.finditer(clause):
        if not dates:
            return True
        before = _DAY_BEFORE_RE.search(clause[:clock.start()])
        after = _DAY_AFTER_RE.match(clause, clock.end())
        if not (before or after):
            continue
        start = before.start() if before else clock.start()
        end = after.end() if after else clock.end()
        gaps = [clause[d.end():start] if d.end() <= start else clause[end:d.start()] for d in dates]
        if not any(re.fullmatch(r"[\s.,(]*(?:on\s+)?", gap) for gap in gaps):
            return True
    return False


def _refers_to_a_past_call(before: str) -> bool:
    """Does `before`, the clause up to a date, say "after" that date's call? Not when a call word
    comes first: "Panel after the screen Fri 1/9" is the panel's date."""
    m = _AFTER_RE.search(before)
    return bool(m and not _event_ends(before[:m.start()])
                and (_event_ends(m["what"]) or _THE_DAY_RE.fullmatch(m["what"])))


def _calls_in(text: str, days: list[date]) -> list[dict]:
    """Every call that `text` places on one of `days`: {date, time, minutes}. A clause with a call's
    clock time but no date this can read gives {date: None, time, text}, so no call is dropped
    without a word. A call only named after "after" also has {after: its clause}.

    A date is a call's when its clause also has a call word, or when it has a clock time and
    the text has a call word elsewhere or the clause has one of _TIMED_CALL_RE."""
    text = _MONTH_DATE_RE.sub(lambda m: str(_MONTHS.index(m[1][:3].title()) + 1) + "/" + m[2],
                              _NAME_RE.sub(" ", text))
    text = re.sub(r"\bnoon\b", "12pm", re.sub(r"(\d\s*[ap])\.m\b\.?", r"\1m", text, flags=re.I),
                  flags=re.I)
    found = []
    for clause in _CLAUSE_RE.split(text):
        if re.search(r"\bcancel", clause, re.I):
            continue
        dates = [m for m in _DATE_RE.finditer(clause) if tdm._extract_dates(m.group(0), days[0])]
        if _undated_clock(clause, dates) and (_event_ends(text) or _TIMED_CALL_RE.search(clause)):
            found.append({"date": None, "time": True, "text": " ".join(clause.split())})
        for i, m in enumerate(dates):
            day = next((d for d in tdm._extract_dates(m.group(0), days[0]) if d in days), None)
            before = clause[:m.start()]
            if day is None or _NOT_A_CALL_DATE_RE.search(before):
                continue
            stop = dates[i + 1].start() if i + 1 < len(dates) else len(clause)
            clock = _TIME_RE.search(clause, m.end(), stop)
            if clock is None and _refers_to_a_past_call(before):
                found.append({"date": day, "time": None, "minutes": None, "after": clause})
                continue
            clock = clock or (
                _TIME_RE.search(before) if i == 0 else None)
            ends = _event_ends(before)
            if ends and _OTHER_ACTION_RE.search(before, ends[-1]):
                continue
            if _event_ends(clause) or (clock and (_event_ends(text) or _TIMED_CALL_RE.search(clause))):
                found.append({"date": day, "time": clock.group(0).strip() if clock else None,
                              "minutes": _start_minutes(clock) if clock else None})
    return found


def _name_slugs(name: str) -> set[str]:
    """The output/ folder names a company or person may have: the name without its bracketed
    part, and each bracketed alias ("Acme (formerly Beta)" is acme or beta)."""
    parts = [re.sub(r"\([^()]*\)", " ", name)]
    parts += [re.sub(r"^\s*(?:formerly|aka|dba|via)\s+", "", a, flags=re.I)
              for a in re.findall(r"\(([^()]*)\)", name)]
    return {s for s in map(slugify, parts) if len(s) > 2}


def _named_in(slug: str, hay: str) -> bool:
    """Is the name `slug` in `hay` ("-word-word-"), whole or with its last word cut to four or
    more letters ("Acme Widg" is Acme Widgets)? A name of one word must be whole."""
    head, _, last = slug.rpartition("-")
    return f"-{slug}-" in hay or bool(head) and any(
        f"-{head}-{last[:n]}-" in hay for n in range(4, len(last)))


def _prep_file(root: Path, slugs: set[str], call_day: date, nth: int = 0) -> tuple[bool, str | None]:
    """(is there a prep file for the nth call on call_day, that file or else the newest other one).

    One file counts for one call: two calls with a company on one day need two files.

    It is for this call when its name is dated 0 to PREP_MAX_AGE_DAYS before it, and after
    the last call held with that company (coaching/progress/), whose prep it would be. A file
    dated after call_day is for a later call: a prep file often has the day of its call."""
    fresh, older = [], []
    for slug in sorted(slugs):
        held = max((p.name[:10] for p in (root / "coaching" / "progress").glob("*.md")
                    if f"-{slug}-" in f"-{p.stem}-" and not p.stem.endswith("-outcome")
                    and p.name[:10] < call_day.isoformat()), default="")
        for doc in prep_docs(slug, root):
            try:
                made = datetime.strptime(Path(doc).name[:6], "%m%d%y").date()
            except ValueError:
                older.append(doc)
                continue
            if made > call_day:
                continue
            if (call_day - made).days <= PREP_MAX_AGE_DAYS and made.isoformat() > held:
                fresh.append(doc)
            else:
                older.append(doc)
    if nth < len(fresh):
        return True, fresh[nth]
    return False, next(iter(fresh + older), None)


def _pipeline_rows(text: str, today: date) -> list[dict]:
    assert_schema(find_header_line(text, "| Company |"), tdm.PIPELINE_EXPECTED_COLUMNS)
    return parse_all_rows(text, today)


# Each source: its file, the start of its table's header, its shared reader. The readers
# return no rows for a file with no table, so the header is checked first.
_CALL_SOURCES = (
    ("data/job-pipeline.md", "| Company |", _pipeline_rows),
    ("data/job-todos.md", "| Task |", lambda text, _: todo_read.open_rows(text)),
    ("data/networking.md", "| Name |",
     lambda text, _: networking_followup.parse_contacts_table(text)),
)


def calls_without_prep(root: Path, target_date: str) -> dict:
    """The calls of target_date and the day after, split by whether a prep file exists.

    Sources: the pipeline's Next Action and Stage, open to-dos, and each contact's newest
    follow-up line. A call whose date cannot be read is in `undated`, with a prep file or not.
    A source that cannot be read is named in `unreadable`, so an empty list is
    never taken for "no calls". A call whose company is not known counts as having no prep."""
    today = datetime.strptime(target_date, "%Y-%m-%d").date()
    days = [today, today + timedelta(days=1)]
    text, rows, unreadable = {}, {}, {}
    for name, header, parse in _CALL_SOURCES:
        rows[name] = []
        try:
            text[name] = (root / name).read_text(encoding="utf-8")
            if not find_header_line(text[name], header):
                raise ValueError(f"no table that starts with '{header}'")
            rows[name] = parse(text[name], today)
        except Exception as e:  # noqa: BLE001 -- one bad file must not hide the other two
            unreadable[name] = f"{type(e).__name__}: {e}"

    pipeline, todos, contacts = rows.values()
    known = [_name_slugs(r["company"]) for r in pipeline]
    known += [_name_slugs(c["company"]) | _name_slugs(c["name"]) for c in contacts]

    def slugs_in(task: str) -> set[str]:
        hay = f"-{slugify(task)}-"
        return set().union(*(k for k in known if any(_named_in(s, hay) for s in k)))

    def slugs_after(clause: str) -> set[str]:
        """Whose call "after the 1/9 Lee call" is: the companies and contacts it names."""
        return slugs_in(clause).union(*(
            _name_slugs(c["company"]) | _name_slugs(c["name"]) for c in contacts
            if c["name"].split() and re.search(rf"\b{re.escape(c['name'].split()[0])}\b", clause)))

    def written(todo: dict) -> date | None:
        """A to-do's due date, or without one the newest date up to today in its notes."""
        return todo["due_date"] or max(
            (d for d in tdm._extract_dates(todo["notes"], today) if d <= today), default=None)

    def still_near(calls: list[dict], written: date | None) -> list[dict]:
        old = written and (today - written).days > UNDATED_MAX_AGE_DAYS
        return [c for c in calls if c["date"] or not old]

    found = []      # (who, slugs, source, calls)
    for r in pipeline:
        if not (r["archived"] or is_terminal_stage(r["stage"])):
            found.append((r["company"], _name_slugs(r["company"]), "data/job-pipeline.md",
                          _calls_in(r["next_action"], days) + _calls_in(r["stage"], days)))
    for t in todos:
        # Notes are a log, so a date there is a call's only when it has a clock time.
        calls = _calls_in(t["task"], days) + [c for c in _calls_in(t["notes"], days) if c["time"]]
        found.append((t["task"], slugs_in(t["task"]), "data/job-todos.md",
                      still_near(calls, written(t))))
    for c in contacts:
        line, entry_day = networking_followup.extract_followup_from_interaction_log(
            text["data/networking.md"], c["name"])
        found.append((f"{c['name']} ({c['company']})",
                      _name_slugs(c["company"]) | _name_slugs(c["name"]),
                      "data/networking.md", still_near(_calls_in(line, days), entry_day)))

    merged: list[dict] = []
    undated, referred = [], []
    for who, slugs, source, calls in found:
        slugs = slugs or {slugify(who)}
        for call in calls:
            if call["date"] is None:
                undated.append({"who": who, "source": source, "text": call["text"]})
                continue
            if "after" in call:
                referred.append((who, slugs, source, call))
                continue
            same = next((m for m in merged if m["date"] == call["date"] and m["slugs"] & slugs
                         and (None in (m["minutes"], call["minutes"])
                              or m["minutes"] == call["minutes"])), None)
            if same is None:
                merged.append({"who": who, "slugs": set(slugs), "source": source, **call})
                continue
            same["slugs"] |= slugs
            if same["minutes"] is None:
                same.update(time=call["time"], minutes=call["minutes"])

    # A call that is only referred to goes when it has a line of its own; else it stays, because
    # a missed call costs more than an extra line.
    for who, slugs, source, call in referred:
        whose = slugs | slugs_after(call["after"])
        if not any(m["date"] == call["date"] and m["slugs"] & whose for m in merged):
            merged.append({"who": who, "slugs": set(slugs), "source": source, **call})

    out: dict = {"calls": [], "prepared": [], "undated": undated, "unreadable": unreadable}
    merged.sort(key=lambda m: (m["date"], m["minutes"] is None, m["minutes"] or 0))
    for i, m in enumerate(merged):
        nth = sum(e["date"] == m["date"] and bool(e["slugs"] & m["slugs"]) for e in merged[:i])
        ready, doc = _prep_file(root, m["slugs"], m["date"], nth)
        out["prepared" if ready else "calls"].append({
            "who": m["who"], "date": m["date"].isoformat(),
            "day": "today" if m["date"] == today else "tomorrow", "time": m["time"],
            "source": m["source"], "newest_prep": doc})
    return out


def exit_code(out: dict) -> int:
    """1 when a source that ran gave no usable output; skipped sources never fail the run."""
    return 1 if out["failed"] else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    # Before 04:00 local the run is about the day that just ended (todo #31).
    ap.add_argument("--target-date", default=None)
    ap.add_argument("--read-only", action="store_true",
                    help="write nothing: no STATE-BLOCK render, no sent-check state update")
    args = ap.parse_args(argv)
    target = args.target_date or todo_read.logical_today().isoformat()
    out = collect(Path(args.repo_root).resolve(), target, args.read_only)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return exit_code(out)


if __name__ == "__main__":
    sys.exit(main())
