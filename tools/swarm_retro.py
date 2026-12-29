#!/usr/bin/env python3
"""swarm_retro.py: the evidence half of an overnight-swarm retro, the check that a retro exists,
and the launch gate that reads it.

WHY IT EXISTS (owner, 2026-12-04: "a codified retro template: we do the proper analysis of the
transcripts and the logs of what actually happened, and we then have a path forward to correcting
it. It's wired in correctly into the knowledge base."). A retro written from recollection repeats
what the session already told the owner; the transcripts and ledgers say what happened. This tool does
the deterministic part (parsing, counting, the timeline, checking the morning package's shas and
paths) so the retro's judgment rests on counts with denominators. framework/templates/swarm-retro.md
is the shape of the record; `check` reads it; `gate` refuses a new swarm while one is missing.

Subcommands:
  evidence --swarm ID --since ISO --until ISO --transcript ORG.jsonl [--project-dir DIR]
           [--no-discover] [--repo ROOT] --out DIR
      Reads the org transcript and, unless --no-discover, every headless session in the project
      dir (default: the org transcript's folder) modified since --since (a `derived-from` record
      naming the org session, or entrypoint sdk-cli; the owner's other interactive sessions are
      not read), with each session's
      subagents/agent-*.jsonl and subagents/workflows/*/agent-*.jsonl. Only records inside the
      window count; a tool call made before the window keeps its identity for a result inside it.
      Sidechain records inside a top-level transcript are skipped, and a tool_use id is counted
      once across all sources. Refuses a window under MIN_WINDOW_S or a run that read no org
      record. Writes DIR/counts.json (with the arguments, so `check` can recount), events.jsonl,
      timeline.md and said.jsonl. Owner messages are run_metrics.is_owner_message records. Every text
      field (owner text, commands, tool output, replies) goes through run_metrics' sealed markers;
      without markers all text is withheld. counts.json also holds outside_files: path and sha256 of
      the owned files of each section that owes an outside check and has no branch.
  claims --swarm ID --package FILE [--package FILE ...] [--repo ROOT] [--ref main] --out DIR
      Every commit sha and repo path the morning package names: sha exists? reachable from --ref?
      path exists? A path is a token whose first part is a top-level entry of --repo (default:
      the main checkout). Each package must be a non-empty regular file inside --repo; its sha256
      is recorded so `check` can tell when it changed.
  plan-claims --swarm ID [--root ROOT]
      The stubs of the plan review: one row per Outcome, Target and Done when of each section, per
      ranked backlog row, per ruling id on a section's Rulings line, per owner-ruling clause and
      approved proposal of the "Owner rulings this run builds" block, and per LEARNINGS-MAP.tsv row sent to a section, written to
      analysis/plan-review.jsonl beside the brief. A rerun keeps the rows already filled in.
      Reviewers fill the rows per framework/templates/swarm-plan-review.md.
  outside-check --swarm ID --section S1 --result pass|fail --line-file LINE.txt --output FILE [--branch B]
      The one writer of an outside check's result (launch_swarm.OUTSIDE_FORM), run by the reviewer's
      own session: LINE.txt holds the reviewer's line, FILE is the saved output, inside the repo and
      new for each check. Without a branch the row saves the sha256 of the section's owned files, which
      `check` compares with outside_files of the retro's evidence. Without a row that counts the
      branch does not land (land_branch) and the swarm's retro fails `check`, so the next swarm does
      not start.
  check --swarm ID [--root ROOT] [--memory-dir DIR]
      Validates output/swarm-MMDDYY[x]/RETRO.md (or any folder of that swarm). See check_text and,
      for swarms dated PLAN_REVIEW_FROM or later, plan_review. `cited` in its output pairs each
      follow_up with the first words of the item it names.
  gate --stem MMDDYY[x] [--via NAME] [--record] [--root ROOT]
      The launch decision for a swarm named swarm-<stem>. Refuses when the stem is not a valid
      date of today or yesterday (a stale or reused name), when any OTHER swarm since
      RETRO_REQUIRED_FROM has no passing retro, or when launch_swarm.lesson_problems reports
      undisposed lessons. With --record and no problems, writes a gate event through
      swarm_events (record_launch), which `due` reads, so a swarm that writes no folder is still due.
  log-check --swarm ID [--since ISO] [--until ISO] [--transcript ORG.jsonl ...] [--root ROOT]
      The organizer's log (the ORG entries of ORG_LOG) against the records, with no model call: each
      gap over LOG_GAP_MIN minutes, and each launch, grant, question, push line and park that no
      entry within LOG_GAP_MIN minutes names; with --transcript also Agent calls and handovers.
      Default window: the first section launch to now, or to the swarm's end once it has passed.
      Prints nothing and exits 0 when clean. Not checked: LOG_NOT_CHECKED. `check` refuses a retro,
      for swarms dated learning_ledger.SWEEP_REQUIRED_FROM or later, while a gap has no row in its
      '## Log gaps' table. An action with no entry is reported only: it rests on a name match.
  due [--root ROOT]
      Every LAUNCHED swarm since RETRO_REQUIRED_FROM whose retro fails `check`. Exit 1 if any.

A swarm happened when: output/swarm-<date>[x][-anything]/ exists; output/overnight-<date>.../brief.md
exists; or a launch record names it. <date> is MMDDYY or MMDD (MMDD takes the latest year that is not
in the future). A swarm owes a retro once it has launched (the owner, 2026-12-06: "retros should be
done post build"): a gate event, a launch event (swarm_events; launch_swarm writes one per section),
or a row of the old LAUNCH_LEDGER, which nothing writes now. A retro whose Window ends before the
swarm's last launch event no longer counts. Exit 0 ok, 1 problems, 2 usage. check/due/gate print one
JSON object.

STATED SCOPE (what this does not cover, red team 2026-12-04):
  - Launch paths. launch_swarm.brief_check and the Workflow hook tools/check_swarm_retro.py call
    `gate`. A swarm started another way (Agent tool fan-out, headless `claude -p`, Terminal windows
    opened by hand) is not seen at launch; it is seen only if it leaves a swarm- folder or a ledger
    row. The hook is wired only where .claude/settings.json carries it (owner applies
    settings.patch; existing worktrees keep their own settings until rebased). A Workflow
    launched by its saved name (`Workflow({name: ...})` with no script or scriptPath) is not read
    by the hook and passes it as not a swarm (Fable fix-round F1, parked 2026-12-04: the hook edit
    was not permitted in the landing session). The hook reads `name:` keys anywhere in the script,
    not only inside `meta`, so a prompt that quotes a swarm name is classified as that swarm, and
    an object literal like {name: lane.key} blocks a non-swarm workflow that says "swarm"
    (Fable fix-round F3, F4, parked the same way).
  - Same-stem reuse. A second swarm named with the stem of today's first swarm is treated as part
    of it; name a second swarm with a letter (swarm-120426b). Before noon, yesterday's stem is
    also accepted (a swarm runs past midnight), so until noon the swarm that owes a retro can be
    relaunched under its own name without one (Fable fix-round F5).
  - Records at PreToolUse. The hook records a launch before the Workflow runs, so a launch that
    then fails is still recorded and owes a retro (Fable fix-round F2).
  - Provenance. An org transcript must sit under ~/.claude/projects, be named <uuid>.jsonl and
    carry only that sessionId; a file written there by hand to look like a session is not caught.
    Nor is a real session that is not the swarm's org session (the retro author's own, or a
    one-hour slice) when its window starts within a day of the swarm date (Fable fix-round F6).
  - Truth of the analysis. `check` verifies that the evidence is a recount of real transcripts,
    that every rule, file and lesson it cites exists and agrees, and that counts carry a
    denominator; it cannot verify that the findings are right or complete.
  - The plan review. `check` proves that each claim of the brief has a verdict, evidence and a
    reviewer session other than the one on the Author line; it cannot prove that the verdict is
    right or that the Author line is true. NOT TESTABLE NOW needs a result, not a follow_up. A
    proposal counts as approved when its clause of the rulings block says "approved"; a ruling
    the brief does not list has no row. A swarm launched only from a frame (launch_swarm
    --frame) has no brief and owes no plan review.
  - Lesson dispositions. A correction reaches the memory tier when the owner disposes its lesson row
    (swarm_lessons_write.py dispose; bump goes through memory_write.py bump-from-lessons). The
    retro does not create rule files, and the disposition detail is not checked here.
  - Swarm ids have no year (lessons-MMDD); the swarm folder carries the year.
  - The recount. `check` recounts sources, tool calls and tool results from the transcripts named in
    counts.json while the window ended under RECOUNT_DAYS ago; after that the transcripts may be
    gone and only the recorded fields are checked. Event labels are not recounted, so a later
    improvement to the classifier does not invalidate an earlier retro.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from outside_text import Raw, render_command  # noqa: E402
import friction_surface as fs  # noqa: E402  hook-block / harness classification: one definition
# Swarm folder names and stems: one parser, in swarm_events (Grok 2586.F1 = Codex 2585.F1).
import swarm_events  # noqa: E402
from swarm_events import folder_key as _folder_key, parse_stem, stem_of  # noqa: E402

# The result of a section's outside check (launch_swarm.OUTSIDE_FORM names it in the brief). The
# kind is defined here, its only writer; branch and checked_tree are absent without a branch, and
# files (path -> sha256 of the section's owned files) is absent with one.
swarm_events.KINDS["outside_check"] = {
    "required": ("stem", "section", "result", "line", "reviewer", "output", "sha256"),
    "optional": ("branch", "checked_tree", "files"),
    "by": {"result": {"pass": ((), ()), "fail": ((), ())}},
}

REPO_ROOT = Path(__file__).resolve().parents[1]
RETRO_REQUIRED_FROM = "2026-12-03"   # swarm-120326 is the first swarm the gate covers
RETRO_FILE = "RETRO.md"
LAUNCH_LEDGER = Path("output") / "swarm-launches.jsonl"
MIN_WINDOW_S = 3600
TRANSCRIPT_ROOT = Path.home() / ".claude" / "projects"   # where Claude Code writes transcripts
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
RECOUNT_DAYS = 21    # Claude Code removes old transcripts (cleanupPeriodDays, default 30)
ROOT_CAUSES = ("brief-gap", "rule-unenforced", "gate-bypassed", "tool-defect",
               "verification-skipped", "contention", "report-inaccurate", "harness-limit",
               "owner-input")
TIERS = ("gate", "schema", "record", "import", "none")
FAILURE_COLUMNS = ("ID", "What happened", "Count", "Root cause", "Rule broken",
                   "Correction", "Tier", "Where it lives", "Ledger")
# The plan review: the one definition of its row fields and verdicts.
PLAN_REVIEW_FROM = "2026-12-23"   # the first swarm date that owes one; swarm-122226 launched before it
PLAN_FILE = Path("analysis") / "plan-review.jsonl"
PLAN_MAP = "LEARNINGS-MAP.tsv"
PLAN_UNFILLED = "`PATH_TO_PLAN_REVIEW_JSONL`"   # the template's own line; it opts no swarm in
PLAN_FIELDS = ("id", "source", "claim", "evidence", "result", "verdict", "follow_up", "reviewer",
               "main_sha")
PLAN_VERDICTS = ("MET", "PARTLY", "NOT MET", "NOT TESTABLE NOW")
PLAN_OPEN = ("PARTLY", "NOT MET")   # verdicts that need a follow_up
PLAN_SECTION_FIELDS = (("outcome", "Outcome"), ("target", "Target"), ("done_when", "Done when"))
_RULINGS_RE = re.compile(r"^\*\*Owner rulings this run builds[^\n]*?:\*\*[ \t]*(.*)$", re.M)
_NESTED_RE = re.compile(r'"[^"\n]*"|`[^`\n]*`|\([^()\n]*\)')
_PROPOSAL_RE = re.compile(r"\bP(\d+)(?:\s*(?:to|-)\s*P(\d+))?\b")
_NEXT_REF_RE = re.compile(r"(data/workstreams/[\w.\-]+\.md) next: (\S.{14,})")
_LESSON_REF_RE = re.compile(r"lessons-(\d{4}[a-z]?)/lessons\.jsonl:(\d+)")
_RULING_REF_RE = re.compile(r"RULING (Q\d+)(?: \S+)?")
HOLDS = ("Yes", "No", "Partly", "Not tested")
ORG_LOG = Path("data") / "workstreams" / "orchestration.md"
LOG_GAP_MIN = 30        # rule 12 of the brief: never more than 30 minutes between entries
LOG_GAPS = "Log gaps"   # the retro's table: Start | Why
LOG_NOT_CHECKED = ("guard install", "section stop", "end-of-window action")   # nothing records these
AMENDMENTS = "amendments.jsonl"   # beside the brief; brief_write.py amend is its one writer
AMEND_REF_RE = re.compile(r"RULING Q\d+|data/workstreams/[\w.\-]+\.md \d{4}-\d\d-\d\d \d\d:\d\d")
_HOLDS_RE = re.compile(r"^(?:Yes|No|Partly|Not tested)(?:$|[ ,.;:(])")
KILL_CODES = {"130", "137", "143", "144"}
HEAVY = (("mutation", re.compile(r"mutation_check\.py|mutation_sweep\.py")),
         ("suite", re.compile(r"suite_record\.py|(?:^|[\s;&|(])(?:python3 -m )?pytest\b")),
         ("review", re.compile(r"codex_verify\.py|grok_verify\.py|fable_verify\.py|reader_review\.py")),
         ("pii", re.compile(r"audit_pii|check_public_pii\.py")),
         ("land", re.compile(r"land_branch\.py")))
LONG_CALL_S = 600
_NOTE_RE = re.compile(r"<task-notification>(.*?)</task-notification>", re.S)
_NOTE_ID_RE = re.compile(r"<task-id>([^<]+)</task-id>")
_NOTE_STATUS_RE = re.compile(r"<status>([a-z_]+)</status>")
_NOTE_SUMMARY_RE = re.compile(r"<summary>(.*?)</summary>", re.S)
_BG_RE = re.compile(r"running in background with ID: (\w+)")
_EXIT_RE = re.compile(r"^\s*Exit code (\d+)")
# pytest's summary line: "==== 3 failed, 40 passed in 2.1s ====" or "3 failed, 40 passed in 2.10s".
_PYTEST_FAILED_RE = re.compile(r"^=*\s*(?:\d+ \w+, )*[1-9]\d* (?:failed|errors?)\b[^\n]*\bin [\d.]+s\b"
                               r"|^(?:FAILED|ERROR)\b", re.M)
_TOOL_ERROR_RE = re.compile(r'^\{\s*"status":\s*"(?:error|refused)"')
_SHA_RE = re.compile(r"(?<![0-9a-zA-Z])([0-9a-f]{8,40})(?![0-9a-zA-Z])")
_TOKEN_RE = re.compile(r"[\w.\-/~]+")
_LEDGER_REF_RE = re.compile(r"lessons-(\d{4}[a-z]?)/lessons\.jsonl:(\d+)")
_DENOM_RE = re.compile(r"\b\d[\d,]*\b.*?\b(?:of|in)\s+\d")
_REOPEN_RE = re.compile(r"^REOPEN when .*\b\d+\w*\b.*->\s*(gate|schema|record|import)\b.*?"
                        r"[\w\-/]+\.(?:py|md|json|js|sh)\b")
_MEMORY_NAME_RE = re.compile(r"^(?:feedback|reference|project|user)_[\w\-]+\.md$")
# A hook block whose header names no tools/ path ("[command hook 27]"), which
# friction_surface._HOOK_HEADER_RE does not match: the label comes from the BLOCKED message.
_HOOK_ANY_RE = re.compile(r"^(?:Exit code \S+\s*)?PreToolUse:\w+ hook error: \[[^\]\n]*\]:?\s*"
                          r"BLOCKED(?: by (\w+))?[:\s]*(.{0,60}?)(?:\. |\(|\n|$)")


# ---------------------------------------------------------------- time and parsing helpers
def to_utc(s: str) -> datetime:
    """A CLI time: an offset is required."""
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError(f"time {s!r} has no UTC offset; give one (e.g. -08:00)")
    return d.astimezone(timezone.utc)


def record_time(s) -> datetime | None:
    """A transcript timestamp: an offset-less one is read as UTC; an unreadable one is None."""
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _iter_jsonl(path: Path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(d, dict):
                yield n, line, d


def _heavy_kind(cmd: str) -> str:
    for kind, rx in HEAVY:
        if rx.search(cmd or ""):
            return kind
    return ""


def classify_result(text: str, is_error, cmd: str | None = None) -> str:
    """One label for a tool result: '' when it is not a notable event. `cmd` is the Bash command
    when known: 'test-failed' needs a pytest summary line from a call that ran pytest."""
    text = text or ""
    if fs.hook_block(text):
        return "hook-block:" + fs.hook_block(text)
    if fs.hook_crash(text):
        return "hook-crash:" + fs.hook_crash(text)
    m = _HOOK_ANY_RE.match(text.lstrip())
    if m:
        name = m.group(1) or re.sub(r"[^a-z0-9]+", "-", m.group(2).strip().lower()).strip("-")
        return "hook-block:" + (name or "unnamed")
    h = fs.harness_kind(text)
    if h:
        return "harness:" + h
    m = _EXIT_RE.match(text)
    if m and m.group(1) in KILL_CODES:
        return "killed"
    if "Command timed out" in text[:400]:
        return "timeout"
    # A test run that prints "N failed" inside an rc-0 pipeline is still a failed run (red team
    # P1 3: 40 cases read as ok); so is a tool's own error JSON.
    if (cmd is None or _heavy_kind(cmd) == "suite") and _PYTEST_FAILED_RE.search(text[-3000:]):
        return "test-failed"
    if _TOOL_ERROR_RE.search(text.lstrip()[:200]):
        return "tool-error"
    if is_error:
        return "error"
    return ""


def lane_labels(workflow_dir: Path) -> dict:
    """agentId -> lane label from the workflow's journal.jsonl."""
    labels = {}
    j = workflow_dir / "journal.jsonl"
    if j.is_file():
        for _, _, d in _iter_jsonl(j):
            if d.get("type") == "started" and d.get("agentId"):
                labels[d["agentId"]] = d.get("label") or d["agentId"]
    return labels


_WITHHELD = "[text withheld: sealed markers could not be loaded]"


def load_markers():
    """run_metrics' sealed markers (one definition), or None: then every text is withheld."""
    try:
        import run_metrics as rm
        return rm.sealed_markers(rm.DEFAULT_SEALED_CONFIG)
    except Exception:   # noqa: BLE001  fail closed: no markers means no text
        return None


def redact(text: str, markers) -> str:
    if markers is None:
        return _WITHHELD
    import run_metrics as rm
    hits = rm.marker_hits((text or "").lower(), markers)
    return f"[text withheld: touches sealed marker class {','.join(hits)}]" if hits else (text or "")


def is_owner_message(d: dict) -> bool:
    """run_metrics.is_owner_message: the one rule for what counts as the owner typing (Fable F5),
    a typed line or one queued while the session was busy (swarm 120926b RETRO.md F20)."""
    import run_metrics as rm
    return rm.is_owner_message(d)


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def scan_source(path: Path, label: str, since: datetime, until: datetime, top_level: bool,
                markers=None, seen_ids: set | None = None, owner: bool = False) -> dict:
    """Counts and events of one transcript, records inside [since, until] only."""
    seen_ids = set() if seen_ids is None else seen_ids
    calls, events, said = {}, [], []
    src = {"label": label, "path": str(path), "first": None, "last": None, "calls": 0,
           "by_tool": Counter(), "results": 0, "labels": Counter(), "long_calls": [],
           "heavy": [], "owner_messages": 0}
    bg = {}          # background task id -> call id
    notes_seen = set()
    mine = set()     # tool_use ids this source counts (first source to see an id owns it)
    for _, line, d in _iter_jsonl(path):
        # A sidechain copy in a top-level transcript is counted only when no subagent transcript
        # counted that call first (collect scans subagents first): Grok P0, then Grok fix-round F4.
        side = top_level and bool(d.get("isSidechain"))
        t = record_time(d.get("timestamp"))
        if t is None:
            continue
        ts = t.isoformat()
        inside = since <= t <= until
        typ = d.get("type")
        msg = d.get("message") or {}
        content = msg.get("content")
        # Calls are remembered from any time, so a result inside the window keeps its call.
        if typ == "assistant" and isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    inp = b.get("input") or {}
                    cmd = inp.get("command") or ""
                    tid = b.get("id")
                    calls[tid] = {"ts": ts, "name": b.get("name"), "desc": inp.get("description") or "",
                                  "cmd": cmd[:400], "bg": bool(inp.get("run_in_background")),
                                  "heavy": _heavy_kind(cmd) if b.get("name") == "Bash" else ""}
                    if inside and tid not in seen_ids:
                        seen_ids.add(tid)
                        mine.add(tid)
                        src["calls"] += 1
                        src["by_tool"][calls[tid]["name"]] += 1
                        if calls[tid]["name"] == "TaskStop":
                            events.append({"ts": ts, "source": label, "kind": "task-stop",
                                           "tool": "TaskStop", "detail": redact(json.dumps(inp)[:200], markers)})
                elif isinstance(b, dict) and b.get("type") == "text" and owner and inside \
                        and not side and b.get("text", "").strip():
                    said.append({"ts": ts, "text": redact(b["text"][:4000], markers)})
        if not inside:
            continue
        src["first"] = src["first"] or ts
        src["last"] = ts
        if "<task-notification>" in line:
            raw = json.dumps(content if content is not None else d.get("content", ""))
            raw = raw.replace("\\n", "\n").replace('\\"', '"')
            for block in _NOTE_RE.findall(raw):
                tid_m, st_m = _NOTE_ID_RE.search(block), _NOTE_STATUS_RE.search(block)
                if not tid_m or not st_m:
                    continue
                tid, status = tid_m.group(1), st_m.group(1)
                sm = _NOTE_SUMMARY_RE.search(block)
                summary = sm.group(1) if sm else ""
                if (tid, status) in notes_seen:
                    continue
                notes_seen.add((tid, status))
                c = calls.get(bg.get(tid), {})
                if status != "completed":
                    events.append({"ts": ts, "source": label, "kind": f"bg-{status}", "tool": "Bash",
                                   "detail": redact(summary[:300], markers), "heavy": c.get("heavy", ""),
                                   "task": tid})
                if c.get("heavy"):
                    src["heavy"].append({"ts": ts, "kind": c["heavy"], "outcome": status,
                                         "desc": redact(c.get("desc", "")[:160], markers)})
        owner_msg = owner and is_owner_message(d)
        if owner_msg:
            # A typed line's text is message.content; a message queued while busy, attachment.prompt.
            text = (str(d["attachment"].get("prompt") or "") if typ == "attachment"
                    else _text_of(content)).strip()
            if text:
                src["owner_messages"] += 1
                events.append({"ts": ts, "source": label, "kind": "owner-message", "tool": "",
                               "detail": redact(text[:600], markers)})
        if typ == "user":
            if not owner_msg and owner and not side and isinstance(content, str) \
                    and content.lstrip().startswith("<bash-input>"):
                events.append({"ts": ts, "source": label, "kind": "owner-shell", "tool": "",
                               "detail": redact(content.strip()[:600], markers)})
            if isinstance(content, list):
                for b in content:
                    if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                        continue
                    tid = b.get("tool_use_id")
                    if tid not in mine and tid in seen_ids:
                        continue          # another source owns this call
                    if tid not in mine:   # a call from before the window: own its result here
                        seen_ids.add(tid)
                        mine.add(tid)
                    src["results"] += 1
                    text = fs.extract_text(b.get("content"))
                    c = calls.get(tid, {})
                    m = _BG_RE.search(text or "")
                    if m and c:
                        bg[m.group(1)] = tid
                    lab = classify_result(text, b.get("is_error"),
                                          c.get("cmd", "") if c.get("name") == "Bash" else "")
                    ct = record_time(c.get("ts")) if c else None
                    dur = (t - ct).total_seconds() if ct else None
                    if dur is not None and dur >= LONG_CALL_S and not c.get("bg"):
                        src["long_calls"].append({"ts": c["ts"], "seconds": int(dur),
                                                  "desc": redact(c.get("desc", "")[:160], markers),
                                                  "outcome": lab or "ok"})
                    if c.get("heavy") and not m:
                        src["heavy"].append({"ts": ts, "kind": c["heavy"], "outcome": lab or "ok",
                                             "desc": redact(c.get("desc", "")[:160], markers)})
                    if lab:
                        src["labels"][lab.split(":")[0]] += 1
                        events.append({"ts": ts, "source": label, "kind": lab, "tool": c.get("name", "?"),
                                       "detail": redact((c.get("desc") or c.get("cmd") or "")[:200], markers),
                                       "result": redact((text or "")[:300], markers),
                                       "heavy": c.get("heavy", "")})
    src["by_tool"] = dict(src["by_tool"].most_common())
    src["labels"] = dict(src["labels"].most_common())
    if src["first"]:
        src["span_min"] = round((record_time(src["last"]) - record_time(src["first"])).total_seconds() / 60, 1)
    return {"source": src, "events": events, "said": said}


def ledger_rows(repo: Path, since: datetime, until: datetime) -> dict:
    """Rows of the cross-model and suite ledgers recorded inside the window."""
    out = {"cross_model": {"rows": 0, "by_family": {}, "findings": {}, "undisposed": {}},
           "suite": {"rows": 0, "by_verdict": {}}}
    fam, sev, und, ver = Counter(), Counter(), Counter(), Counter()
    cm = repo / "tools" / ".cross-model-ledger.jsonl"
    if cm.is_file():
        for _, _, r in _iter_jsonl(cm):
            t = record_time(r.get("recorded", ""))
            if t and since <= t <= until:
                out["cross_model"]["rows"] += 1
                fam[r.get("family") or r.get("model") or "?"] += 1
                for f in r.get("findings") or []:
                    sev[f.get("severity", "?")] += 1
                    if not f.get("disposition"):
                        und[f.get("severity", "?")] += 1
    out["cross_model"].update(by_family=dict(fam), findings=dict(sev), undisposed=dict(und))
    sl = repo / "tools" / ".suite-ledger.jsonl"
    if sl.is_file():
        for _, _, r in _iter_jsonl(sl):
            t = record_time(r.get("recorded_at", ""))
            if t and since <= t <= until:
                out["suite"]["rows"] += 1
                ver[r.get("verdict", "?")] += 1
    out["suite"]["by_verdict"] = dict(ver)
    return out


def transcript_problems(paths: list) -> list:
    """Why a named org transcript is not a Claude Code session transcript (Codex fix-round F1:
    a JSONL written under output/ was accepted and then recounted as itself). It must sit under
    TRANSCRIPT_ROOT, be named <session uuid>.jsonl, and its records must carry that sessionId."""
    probs = []
    root = Path(TRANSCRIPT_ROOT).resolve()
    for t in paths or []:
        p = Path(t).resolve()
        if not p.is_relative_to(root):
            probs.append(f"transcript {t} is not under {root} (a Claude Code session transcript)")
            continue
        if not _UUID_RE.match(p.stem):
            probs.append(f"transcript {t} is not named <session uuid>.jsonl")
            continue
        ids = {d.get("sessionId") for _, _, d in _iter_jsonl(p) if d.get("sessionId")} if p.is_file() else set()
        if ids != {p.stem}:
            probs.append(f"transcript {t} does not carry only its own sessionId ({sorted(ids)[:3]})")
    return probs


def discover(transcripts: list, project_dir: Path | None, since: datetime, discover_all: bool,
             workflows: list = (), agents: list = (), markers=()) -> list:
    """(path, label, top_level, owner) for every transcript to read, each path once."""
    out, seen = [], set()

    def add(p: Path, label: str, top: bool, owner: bool) -> None:
        rp = Path(p).resolve()
        if rp not in seen and rp.is_file():
            seen.add(rp)
            out.append((rp, label, top, owner))

    def add_session_dir(sdir: Path, prefix: str) -> None:
        sub = sdir / "subagents"
        for a in sorted(sub.glob("agent-*.jsonl")):
            try:
                desc = json.loads(a.with_suffix(".meta.json").read_text()).get("description") or a.stem
            except (OSError, json.JSONDecodeError):
                desc = a.stem
            add(a, f"{prefix}agent:{redact(desc[:40], markers)}", False, False)
        for w in sorted((sub / "workflows").glob("*")):
            add_workflow(w, prefix)

    def add_workflow(w: Path, prefix: str = "") -> None:
        labels = lane_labels(w)
        for a in sorted(Path(w).glob("agent-*.jsonl")):
            aid = a.stem.replace("agent-", "")
            add(a, f"{prefix}{Path(w).name}:{redact(labels.get(aid, aid)[:40], markers)}", False, False)

    for t in transcripts:
        t = Path(t)
        add(t, "org", True, True)
        add_session_dir(t.with_suffix(""), "")
    for w in workflows:
        add_workflow(Path(w))
    for adir in agents:
        for a in sorted(Path(adir).glob("agent-*.jsonl")):
            add(a, f"agent:{a.stem[:40]}", False, False)
    if discover_all and project_dir and Path(project_dir).is_dir():
        floor = since.timestamp()
        org_ids = {Path(t).stem for t in transcripts}
        for p in sorted(Path(project_dir).glob("*.jsonl")):
            if p.stat().st_mtime < floor or p.resolve() in seen or not is_headless_of(p, org_ids):
                continue
            sid = p.stem[:8]
            add(p, f"session:{sid}", True, False)
            add_session_dir(p.with_suffix(""), f"session:{sid}/")
    return out


def is_headless_of(path: Path, org_ids: set) -> bool:
    """A session the swarm started: a `derived-from` record naming an org session, or a headless
    (entrypoint sdk-cli) session. The owner's other interactive sessions are not swarm evidence
    and are not read (their text is not the retro's to copy)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i >= 40:
                    break
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("type") == "derived-from" and any(
                        x.get("id") in org_ids for x in d.get("sessions") or [] if isinstance(x, dict)):
                    return True
                if d.get("entrypoint") == "sdk-cli":
                    return True
                if d.get("entrypoint"):
                    return False
    except OSError:
        return False
    return False


def collect(swarm: str, since: datetime, until: datetime, transcripts: list,
            project_dir: Path | None, discover_all: bool, workflows: list = (),
            agents: list = (), markers=None) -> dict:
    """The recountable part of the evidence: what `check` recomputes."""
    seen_ids: set = set()
    found = discover(transcripts, project_dir, since, discover_all, workflows, agents, markers)
    # Subagent and workflow transcripts first, so a call is owned by the lane that made it and a
    # top-level sidechain copy only fills in for a subagent transcript that is missing.
    order = sorted(range(len(found)), key=lambda i: found[i][2])
    by_i = {i: scan_source(found[i][0], found[i][1], since, until, found[i][2], markers, seen_ids,
                           found[i][3]) for i in order}
    scans = [by_i[i] for i in range(len(found))]
    events = sorted((e for s in scans for e in s["events"]), key=lambda e: e["ts"])
    seen, kept = {}, []
    for e in events:   # a background task's notification can reach the lane and the org
        if "task" in e:
            k = (e["task"], e["kind"])
            if k in seen:
                if seen[k]["source"] == "org" and e["source"] != "org":
                    seen[k]["source"] = e["source"]
                continue
            seen[k] = e
        kept.append(e)
    sources = [s["source"] for s in scans if s["source"]["first"]]
    tot = Counter(e["kind"].split(":")[0] for e in kept)
    return {"events": kept, "said": sorted((x for s in scans for x in s["said"]), key=lambda x: x["ts"]),
            "sources": sources,
            "summary": {"sources": len(sources),
                        "org_sources": sum(1 for s in sources if s["label"] == "org"),
                        "tool_calls": sum(s["calls"] for s in sources),
                        "tool_results": sum(s["results"] for s in sources),
                        "events_by_kind": dict(sorted(tot.items()))}}


def window_problems(since: datetime, until: datetime) -> list:
    if (until - since).total_seconds() < MIN_WINDOW_S:
        return [f"window is under {MIN_WINDOW_S // 60} minutes"]
    return []


def evidence(swarm: str, since: datetime, until: datetime, org: list, workflows: list,
             repo: Path, out: Path, agents: list = (), with_run_metrics: bool = True,
             project_dir: Path | None = None, discover_all: bool = True) -> dict:
    probs = window_problems(since, until) + transcript_problems(org)
    if probs:
        raise ValueError(probs[0])
    project_dir = project_dir or (Path(org[0]).resolve().parent if org else None)
    markers = load_markers()
    col = collect(swarm, since, until, org, project_dir, discover_all, workflows, agents, markers)
    if not col["summary"]["org_sources"]:
        raise ValueError("no org transcript record inside the window")
    events, sources = col["events"], col["sources"]
    blocks = Counter(e["kind"].split(":", 1)[1] for e in events if e["kind"].startswith("hook-block:"))
    heavy = Counter((h["kind"], h["outcome"]) for s in sources for h in s["heavy"])
    counts = {
        "tool": "swarm_retro", "kind": "evidence", "swarm": swarm,
        "window": [since.isoformat(), until.isoformat()],
        "args": {"transcript": [str(Path(p).resolve()) for p in org], "workflow": [str(w) for w in workflows],
                 "agents": [str(a) for a in agents], "project_dir": str(project_dir) if project_dir else None,
                 "discover": discover_all},
        "how": ("records with a timestamp inside the window, from the org transcript, every headless "
                "session in the project dir (derived from the org session, or entrypoint sdk-cli) "
                "modified since the window start (unless --no-discover), "
                "and their subagent and workflow agents; sidechain records in a top-level transcript "
                "skipped; each tool_use id counted once; a result is labelled by "
                "friction_surface.hook_block/hook_crash/harness_kind, exit codes "
                f"{sorted(KILL_CODES)} are 'killed', 'N failed' is 'test-failed', a status error JSON is "
                "'tool-error', is_error otherwise 'error'; background tasks by task-notification "
                "status, deduped by (task id, status); owner messages by run_metrics.is_owner_message"),
        **col["summary"],
        "hook_blocks_by_hook": dict(blocks.most_common()),
        "heavy_runs": {f"{k}:{o}": n for (k, o), n in sorted(heavy.items())},
        "owner_messages": sum(s["owner_messages"] for s in sources),
        "per_source": sources,
        "ledgers": ledger_rows(repo, since, until),
        "outside_files": _outside_files(repo, _swarm_key(swarm, swarm_folders(repo))),
        "sealed_markers_loaded": markers is not None,
        "run_metrics": _run_metrics(org, repo, since, until, swarm) if with_run_metrics else None,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "counts.json").write_text(json.dumps(counts, indent=1, default=str))
    with open(out / "events.jsonl", "w") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")
    with open(out / "said.jsonl", "w") as f:
        for x in col["said"]:
            f.write(json.dumps(x) + "\n")
    (out / "timeline.md").write_text(render_timeline(counts, events))
    return counts


def _run_metrics(org: list, repo: Path, since: datetime, until: datetime, swarm: str):
    """run_metrics.build_report over the org transcript's folder. PROJECT-WIDE: every session in
    that folder with records in the window, not only this swarm's (Grok F6)."""
    if not org:
        return None
    try:
        import run_metrics as rm
        rep = rm.build_report(Path(org[0]).parent, repo, since.isoformat(), until.isoformat(),
                              set(), f"swarm-{swarm}")
    except Exception as exc:  # noqa: BLE001  reported, not hidden
        return {"error": f"{type(exc).__name__}: {exc}"}
    # The *_total fields of run_metrics.RUN_FIELDS, read from that tuple (one definition).
    keep = [k for k in rm.RUN_FIELDS if k.endswith("_total")]
    return {"scope": "project-wide", **{k: rep[k] for k in (
        "sessions_count", *keep, "branches", "candidates_by_catcher_class")}}


def _pst(ts: str) -> str:
    from zoneinfo import ZoneInfo
    return record_time(ts).astimezone(ZoneInfo("America/Los_Angeles")).strftime("%m-%d %H:%M")


def suite_line(suite: dict) -> str:
    """Passed runs apart from the rest: the suite ledger holds failed and stopped runs too."""
    passed = suite["by_verdict"].get("pass", 0)
    return (f"- Suite runs in window: {passed} passed, {suite['rows'] - passed} not passed "
            f"{suite['by_verdict']}")


def render_timeline(c: dict, events: list) -> str:
    led = c["ledgers"]
    lines = [f"# Swarm {c['swarm']} evidence timeline", "",
             f"Generated by tools/swarm_retro.py evidence. Window (UTC): {c['window'][0]} to {c['window'][1]}.",
             f"How counted: {c['how']}.", "",
             f"- Sources with records in the window: {c['sources']} (org {c['org_sources']})",
             f"- Tool calls: {c['tool_calls']}; tool results: {c['tool_results']}",
             f"- Owner messages (run_metrics.is_owner_message, org transcript): {c['owner_messages']}",
             "- Notable events by kind: " + ", ".join(f"{k} {n}" for k, n in c["events_by_kind"].items()),
             "- Hook blocks by hook: " + (", ".join(f"{k} {n}" for k, n in c["hook_blocks_by_hook"].items()) or "none"),
             "- Bash calls naming a heavy tool, by kind:outcome (a call is one launch, poll or read; not one run): "
             + (", ".join(f"{k} {n}" for k, n in c["heavy_runs"].items()) or "none"),
             f"- Cross-model ledger rows in window: {led['cross_model']['rows']} (by family "
             f"{led['cross_model']['by_family']}; findings {led['cross_model']['findings']}; undisposed now "
             f"{led['cross_model']['undisposed']})",
             suite_line(led["suite"]),
             "", "## Per source", "",
             "| Source | First (PT) | Last (PT) | Span min | Calls | Errors | Test failed | Hook blocks | Killed | Long calls (>=10 min) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for s in c["per_source"]:
        lab = s["labels"]
        lines.append(f"| {s['label']} | {_pst(s['first'])} | {_pst(s['last'])} | {s.get('span_min', 0)} | "
                     f"{s['calls']} | {lab.get('error', 0)} | {lab.get('test-failed', 0)} | "
                     f"{lab.get('hook-block', 0)} | {lab.get('killed', 0)} | {len(s['long_calls'])} |")
    lines += ["", "## Events (chronological, PT)", ""]
    for e in events:
        d = e["detail"].replace("\n", " ").replace("|", "/")
        lines.append(f"- {_pst(e['ts'])} [{e['source']}] {e['kind']}"
                     f"{' (' + e['heavy'] + ')' if e.get('heavy') else ''}: {d[:220]}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- claims
def _git(repo: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def extract_claims(text: str, top: set) -> tuple[set, set]:
    shas, paths = set(), set()
    for m in _SHA_RE.finditer(text):
        s = m.group(1)
        if not s.isdigit() and re.search(r"\d", s):
            shas.add(s)
    for tok in _TOKEN_RE.findall(text):
        tok = tok.rstrip(".,;:")
        if "/" in tok and tok.split("/", 1)[0] in top and not tok.endswith("/"):
            paths.add(tok)
    return shas, paths


def package_problems(p: Path, repo: Path) -> list:
    p = Path(p)
    try:
        rp = p.resolve()
        inside = rp.is_relative_to(Path(repo).resolve())
    except OSError:
        return [f"package {p} cannot be read"]
    if not rp.is_file():
        return [f"package {p} is not a regular file"]
    if not inside:
        return [f"package {p} is not inside {repo}"]
    if rp.stat().st_size == 0:
        return [f"package {p} is empty"]
    return []


def claims(swarm: str, packages: list, repo: Path, ref: str, out: Path) -> dict:
    probs = [x for p in packages for x in package_problems(Path(p), repo)]
    if not packages or probs:
        raise ValueError("; ".join(probs) or "no --package given")
    top = {e.name for e in Path(repo).iterdir()}
    shas, paths, pk = {}, {}, []
    for p in packages:
        rp = Path(p).resolve()
        s, ps = extract_claims(rp.read_text(errors="replace"), top)
        for x in s:
            shas.setdefault(x, set()).add(rp.name)
        for x in ps:
            paths.setdefault(x, set()).add(rp.name)
        pk.append({"path": str(rp), "sha256": _sha256(rp), "bytes": rp.stat().st_size})
    if not shas and not paths:
        raise ValueError("the packages name no sha and no repo path; nothing to check")
    sha_rows = []
    for s, where in sorted(shas.items()):
        kind = _git(repo, "cat-file", "-t", s).stdout.strip()
        reach = _git(repo, "merge-base", "--is-ancestor", s, ref).returncode == 0 if kind == "commit" else None
        sha_rows.append({"sha": s, "in": sorted(where), "object": kind or "missing",
                         f"reachable_from_{ref}": reach})
    path_rows = [{"path": p, "in": sorted(w), "exists": (Path(repo) / p).exists()}
                 for p, w in sorted(paths.items())]
    res = {"tool": "swarm_retro", "kind": "claims", "swarm": swarm, "ref": ref, "repo": str(repo),
           "ref_sha": _git(repo, "rev-parse", ref).stdout.strip(),
           "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "packages": pk, "shas": sha_rows, "paths": path_rows,
           "summary": {"shas": len(sha_rows),
                       "sha_missing": sum(r["object"] == "missing" for r in sha_rows),
                       "commits": sum(r["object"] == "commit" for r in sha_rows),
                       "commits_on_ref": sum(bool(r.get(f"reachable_from_{ref}")) for r in sha_rows),
                       "paths": len(path_rows),
                       "paths_missing": sum(not r["exists"] for r in path_rows)}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "claims.json").write_text(json.dumps(res, indent=1))
    md = [f"# Swarm {swarm} package claims checked", "",
          f"Checked {res['checked_at']} against {ref} = {res['ref_sha'][:8]} in {repo}. Packages: "
          + ", ".join(x["path"] for x in pk), "", f"Summary: {res['summary']}", "",
          "| sha | object | on " + ref + " | named in |", "|---|---|---|---|"]
    md += [f"| {r['sha']} | {r['object']} | {r.get(f'reachable_from_{ref}')} | {', '.join(r['in'])} |"
           for r in sha_rows]
    md += ["", "| path | exists | named in |", "|---|---|---|"]
    md += [f"| {r['path']} | {r['exists']} | {', '.join(r['in'])} |" for r in path_rows]
    (out / "claims.md").write_text("\n".join(md) + "\n")
    return res


# ---------------------------------------------------------------- which swarms happened
def _now() -> datetime:
    """Local time, offset-aware (one clock for the gate and the recount age; tests replace it)."""
    return datetime.now().astimezone()


def _today() -> date:
    return _now().date()


LATE_CUTOFF_HOUR = 12   # before noon, yesterday's stem is still the night's swarm
SWARM_MAX_HOURS = 48
"""How long after its FIRST launch row a swarm still counts as running, so it is excused from its
own retro at reopen (RULING Q368 a, 2026-12-21). 48 h is the owner's "48 h scope" for a swarm
(ruling of 2026-12-20 15:26). Measured from the first row, not the last: every reopen writes a
newer row, and a bound on the last would never expire."""


def swarm_id(key: tuple) -> str:
    iso, letter = key
    return iso[5:7] + iso[8:10] + letter


def swarm_folders(root: Path, today: date | None = None) -> dict:
    """swarm key (iso date, letter) -> folders and ledger rows that show the swarm ran."""
    today = today or _today()
    found = defaultdict(list)
    out = Path(root) / "output"
    if out.is_dir():
        for d in out.iterdir():
            if not d.is_dir():
                continue
            k = _folder_key(d.name, today)
            if k is None:
                continue
            if d.name.lower().startswith("overnight") and not (d / "brief.md").is_file():
                continue    # a working folder (retro files, staging), not a swarm
            found[k].append(d)
    for row in read_launches(root):
        k = parse_stem(row.get("stem"))
        if k:
            found.setdefault(k, [])
    return dict(found)


def read_launches(root: Path) -> list:
    """Every launch record: gate and launch events (swarm_events), then rows of the old
    LAUNCH_LEDGER written before the events existed, which nothing writes again."""
    rows = [d for d in swarm_events.read(root) if d.get("kind") in ("gate", "launch")]
    p = Path(root) / LAUNCH_LEDGER
    return rows + ([d for _, _, d in _iter_jsonl(p)] if p.is_file() else [])


def record_launch(root: Path, stem: str, via: str) -> dict:
    """A gate event: the Workflow hook's launch record (launch_swarm writes launch events)."""
    return swarm_events.append(root, "gate", stem=stem, via=via)


def launched(root: Path) -> set:
    """Swarm keys with a launch record of any kind (a gate event, a launch event, an old row)."""
    return {k for k in (parse_stem(r.get("stem")) for r in read_launches(root)) if k}


def _launch_times(root: Path, key: tuple) -> list:
    """The times of the swarm's launch events: `at` for source launch, `at_source` for backfill,
    so backfilled history is dated by its transcript."""
    times = [record_time(swarm_events.launch_time(r)) for r in swarm_events.read(root, "launch")
             if parse_stem(r.get("stem")) == key]
    return [t for t in times if t is not None]


def last_launch(root: Path, key: tuple) -> datetime | None:
    """The time of the swarm's newest launch event."""
    times = _launch_times(root, key)
    return max(times) if times else None


def first_launch(root: Path, key: tuple) -> datetime | None:
    """The time of the swarm's oldest launch event."""
    times = _launch_times(root, key)
    return min(times) if times else None


def launched_within_window(key: tuple, root: Path, now: datetime) -> bool:
    """True while the swarm has a launch event and `now` is before its first launch plus
    SWARM_MAX_HOURS. A naive `now` is read as local time, as _now gives it."""
    first = first_launch(root, key)
    return first is not None and now.astimezone() < first + timedelta(hours=SWARM_MAX_HOURS)


def retro_path(root: Path, key: tuple, folders: list = (), name: str = RETRO_FILE) -> Path | None:
    """The swarm's RETRO.md, or its file `name`, in the first of its folders that holds one."""
    stem = stem_of(key)
    cands = [Path(root) / "output" / f"{k}-{stem}" / name for k in ("swarm", "overnight")]
    cands += [Path(f) / name for f in folders]
    for p in cands:
        if p.is_file():
            return p
    return None


# ---------------------------------------------------------------- the record and its check
def _field(text: str, name: str) -> str | None:
    """The value of a RETRO.md header line 'Name: value' (not memory frontmatter). A line in a fenced
    example is not the header (3745.F1); a found line is never fenced, so its text is the original's."""
    from launch_swarm import _blank_fenced   # it imports this module
    for line in _blank_fenced(text).splitlines():
        if line.startswith(name + ":"):
            return line[len(name) + 1:].strip() or None
    return None


def _section(text: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def _table_rows(section: str) -> list:
    t = [ln for ln in section.splitlines() if ln.strip().startswith("|")]
    return [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in t[2:]] if len(t) >= 2 else []


def _hashed_file(text: str, field: str, root: Path) -> tuple[list, Path | None]:
    """The file a '<field>: `<path>` sha256:<hex>' header line names, when its hash holds."""
    v = _field(text, field)
    if not v:
        return [f"no '{field}: `<path>` sha256:<hex>' line"], None
    m = re.match(r"`([^`]+)`\s+sha256:([0-9a-f]{64})$", v)
    if not m:
        return [f"{field} line is not '`<path>` sha256:<64 hex>': {v[:120]}"], None
    p = Path(m.group(1))
    p = p if p.is_absolute() else Path(root) / p
    if not p.is_file():
        return [f"{field} file {m.group(1)} does not exist"], None
    if _sha256(p) != m.group(2):
        return [f"{field} file {m.group(1)} does not match its recorded sha256"], None
    return [], p


def _artifact(text: str, field: str, kind: str, sid: str, root: Path) -> tuple[list, dict | None]:
    probs, p = _hashed_file(text, field, root)
    if p is None:
        return probs, None
    name = re.match(r"`([^`]+)`", _field(text, field)).group(1)
    try:
        d = json.loads(p.read_text())
    except json.JSONDecodeError:
        return [f"{field} file {name} is not JSON written by swarm_retro.py"], None
    if d.get("tool") != "swarm_retro" or d.get("kind") != kind or d.get("swarm") != sid:
        return [f"{field} file {name} is not swarm_retro {kind} output for swarm {sid}"], None
    return [], d


def evidence_problems(d: dict, key: tuple, recount: bool = True) -> list:
    """Evidence is accepted only as a recount of real transcripts (Codex F1, Grok F2, red team P0 2-3)."""
    probs = []
    try:
        since, until = to_utc(d["window"][0]), to_utc(d["window"][1])
        args = d["args"]
    except (KeyError, IndexError, TypeError, ValueError):
        return ["evidence has no window or args (run swarm_retro.py evidence)"]
    probs += [f"evidence {x}" for x in window_problems(since, until)]
    sdate = date.fromisoformat(key[0])
    if not (sdate - timedelta(days=1) <= since.date() <= sdate + timedelta(days=1)):
        probs.append(f"evidence window starts {since.date()}, not within a day of the swarm date {key[0]}")
    if not d.get("org_sources") or not d.get("tool_calls"):
        probs.append("evidence read no org transcript record or no tool call")
    if probs or not recount:
        return probs
    if _now().astimezone(timezone.utc) - until > timedelta(days=RECOUNT_DAYS):
        return probs   # transcripts may be cleaned up by now; the recount ran while it could
    tr = args.get("transcript") or []
    missing = [t for t in tr if not Path(t).is_file()]
    if missing or not tr:
        return [f"evidence transcript(s) no longer on disk: {missing or 'none named'}"]
    bad = transcript_problems(tr)
    if bad:
        return [f"evidence {x}" for x in bad]
    col = collect(d["swarm"], since, until, tr, Path(args["project_dir"]) if args.get("project_dir") else None,
                  bool(args.get("discover")), args.get("workflow") or [], args.get("agents") or [], ())
    # Classification can improve after a retro is written; the counts it does not touch must hold.
    want = {k: d.get(k) for k in ("sources", "org_sources", "tool_calls", "tool_results")}
    got = {k: col["summary"][k] for k in want}
    if got != want:
        diff = {k: (want[k], got[k]) for k in want if want[k] != got[k]}
        probs.append(f"evidence does not match a recount of its own transcripts and window: {diff}")
    return probs


def claims_problems(d: dict) -> list:
    pk = d.get("packages") or []
    if not pk or not isinstance(pk, list):
        return ["claims names no package"]
    probs = []
    for x in pk:
        p = Path(x.get("path", "")) if isinstance(x, dict) else Path(str(x))
        if not p.is_file() or p.stat().st_size == 0:
            probs.append(f"claims package {p} is missing or empty")
        elif isinstance(x, dict) and _sha256(p) != x.get("sha256"):
            probs.append(f"claims package {p} changed since claims ran; rerun claims")
    if not (d.get("summary") or {}).get("shas") and not (d.get("summary") or {}).get("paths"):
        probs.append("claims found no sha and no path")
    return probs


def unnamed_claim_problems(d: dict, text: str) -> list:
    """Every sha the claims run found to be no git object, and every path it found missing, must
    be named somewhere in the RETRO.md besides its Claims line (a failure row, or 'Where the
    morning package points'). A wrong package is a finding the retro records, not a reason to
    refuse the retro (Codex retro-1204 ab8e012e F1). A commit off the ref is not required: a
    morning package names READY branch tips and land-gate commits, which are off main until
    they land (the 1203 package: 9 of 16 commits). A ref that did not resolve is a problem."""
    ref = d.get("ref") or "main"
    probs = [] if d.get("ref_sha") else [f"claims ref {ref!r} did not resolve; rerun claims"]
    bad = [r.get("sha", "") for r in d.get("shas") or []
           if isinstance(r, dict) and r.get("object") == "missing"]
    bad += [r.get("path", "") for r in d.get("paths") or [] if isinstance(r, dict) and not r.get("exists")]
    body = "\n".join(ln for ln in text.splitlines() if not ln.startswith("Claims:"))
    return probs + [f"claims found {x} missing; name it in the retro" for x in bad if x and x not in body]


def _rule_ok(cell: str, root: Path, memory_dir: Path) -> str | None:
    """'memory' or 'repo' when the cell names one existing rule file, else None."""
    c = cell.strip().strip("`").strip()
    if _MEMORY_NAME_RE.match(c):
        return "memory" if (Path(memory_dir) / c).is_file() else None
    if c.startswith("/") or ".." in c.split("/") or c.endswith("/"):
        return None
    if ("/" in c or c == "CLAUDE.md") and (Path(root) / c).is_file():
        return "repo"
    return None


def _where_ok(cell: str, root: Path) -> bool:
    """Some token names an existing repo file: a path, or a root-level file such as README.md."""
    for tok in re.findall(r"[\w.\-/]+", cell):
        tok = tok.rstrip(".")
        if (("/" in tok or "." in tok) and ".." not in tok.split("/") and not tok.startswith("/")
                and (Path(root) / tok).is_file()):
            return True
    return False


def _lesson(root: Path, sid: str, n: int) -> dict | None:
    f = Path(root) / "output" / f"lessons-{sid}" / "lessons.jsonl"
    if not f.is_file():
        return None
    lines = f.read_text().splitlines()
    if n < 1 or n > len(lines):
        return None
    try:
        row = json.loads(lines[n - 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(row, dict) or row.get("type") == "dispose":
        return None
    try:
        import swarm_lessons_write as sw
        if sw.validate(row):
            return None
    except ImportError:
        return None
    return row if row.get("swarm") == sid else None


def carries_count(text: str, n: int) -> bool:
    """`text` states the number n, as 2076 or 2,076, not as part of a larger number."""
    return bool(re.search(rf"(?<![\d,])(?:{n:,}|{n})(?!\d|,\d)", text))


# ---------------------------------------------------------------- the plan review
def _ruling_clauses(text: str) -> list:
    """The clauses of the brief's "Owner rulings this run builds" block, split at ';' and at a
    sentence end, never inside quotes, backticks or parentheses. None when it has no such block."""
    m = _RULINGS_RE.search(text)
    if not m:
        return None
    lines = [m.group(1)] if m.group(1).strip() else []
    rest = text[m.end():].split("\n")[1:]
    if not lines and len(rest) > 1 and not rest[0].strip() and rest[1].startswith("- "):
        rest = rest[1:]     # a blank line between the heading and its list
    for line in rest:
        if not line.strip():
            break
        lines.append(line)
    out = []
    for line in lines:
        line = re.sub(r"^\s*- ", "", line)
        plain = _blank_nested(line)
        start = 0
        for cut in [c.start() for c in re.finditer(r";|\.(?=\s)", plain)] + [len(line)]:
            clause = line[start:cut].strip().rstrip(".")
            if clause:
                out.append(clause)
            start = cut + 1
    return out


def _blank_nested(line: str) -> str:
    """`line`, same length, with quoted, backticked and parenthesized text blanked."""
    prev = None
    while prev != line:
        prev, line = line, _NESTED_RE.sub(lambda m: " " * len(m.group(0)), line)
    return line


def _approved(clause: str) -> list:
    """The proposal ids a clause calls approved; 'P4 to P6' is three."""
    plain = _blank_nested(clause)
    if "approved" not in plain:
        return []
    ids = [n for a, b in _PROPOSAL_RE.findall(plain) for n in range(int(a), int(b or a) + 1)]
    return [f"P{n}" for n in dict.fromkeys(ids)]


def amendments(brief: Path) -> dict:
    """{(section id, field name): (text now in force, reference)} from the brief's AMENDMENTS file.
    ValueError on a row that does not continue the text before it or cites no ruling or entry."""
    import launch_swarm
    p = brief.parent / AMENDMENTS
    if not p.is_file():
        return {}
    now = {(s.id, name): launch_swarm._field(s.body, name)
           for s in launch_swarm.parse_brief(brief.read_text()).sections for _, name in PLAN_SECTION_FIELDS}
    out = {}
    for n, line in enumerate(p.read_text().splitlines(), 1):
        try:
            d = json.loads(line)
            key, old, new, ref = (d["section"], d["field"]), d["old"], d["new"], d["ref"]
        except (ValueError, KeyError, TypeError):
            raise ValueError(f"{AMENDMENTS}:{n} is not a row of brief_write.py amend") from None
        if now.get(key) != old or not AMEND_REF_RE.fullmatch(ref):
            raise ValueError(f"{AMENDMENTS}:{n} does not hold: its old text is not the text it "
                             f"replaces, or its reference names no ruling or log entry")
        now[key], out[key] = new, (new, ref)
    return out


def amended_text(new: str, ref: str) -> str:
    return f"{new} [amended, {ref}]"


def plan_stubs(brief: Path) -> list:
    """One empty row per claim of the brief, in the brief's order. ValueError when the brief has a
    part that cannot be read as claims."""
    import launch_swarm
    raw = brief.read_text()
    lines = raw.split("\n")
    b = launch_swarm.parse_brief(raw)
    if not b.sections:
        raise ValueError(f"{brief} has no section to review")
    rows = []

    def line_of(needle: str, start: int = 0) -> int:
        return next((n for n, ln in enumerate(lines[start:], start + 1) if needle in ln), 0)

    def add(rid: str, claim: str, source: str) -> None:
        rows.append({**dict.fromkeys(PLAN_FIELDS, ""), "id": rid, "source": source, "claim": claim,
                     "follow_up": []})

    changed = amendments(brief)
    for s in b.sections:
        at = line_of(f"### {s.id}:")
        for slug, name in PLAN_SECTION_FIELDS:
            claim = launch_swarm._field(s.body, name)
            if not claim:
                raise ValueError(f"section {s.id} has no {name} line")
            if (s.id, name) in changed:
                claim = amended_text(*changed[s.id, name])
            add(f"{s.id}.{slug}", claim, f"{brief.name}:{line_of(f'- **{name}:**', at)}")
        for qid in launch_swarm.launch_fields(s)[1]:    # the ids the launch event is stamped with
            add(f"{s.id}.{qid}", f"{s.id} builds RULING {qid}",
                f"{brief.name}:{line_of('- **Rulings:**', at)}")
    for n, cells in enumerate(_table_rows(launch_swarm._h2_block(b.text, "Ranked backlog")), 1):
        claim = cells[1] if len(cells) > 1 else ""
        add(f"B{n}", claim, f"{brief.name}:{line_of(claim, line_of('## Ranked backlog'))}")
    clauses = _ruling_clauses(b.text)
    if clauses == []:
        raise ValueError("the 'Owner rulings this run builds' block holds no ruling")
    approved = {}
    for n, clause in enumerate(clauses or [], 1):
        add(f"R{n}", clause, f"{brief.name}:{line_of(clause)}")
        for pid in _approved(clause):
            approved.setdefault(pid, clause)
    for pid, clause in approved.items():
        add(pid, f"{clause} [{pid}]", f"{brief.name}:{line_of(clause)}")
    for n, cells in _map_rows(brief, raw):
        add(f"M.{cells['id']}", cells["learning"], f"{PLAN_MAP}:{n}")
    return rows


def _map_rows(brief: Path, raw: str) -> list:
    """(line, row) of each learnings-map row sent to a section."""
    import csv
    p = brief.parent / PLAN_MAP
    if not p.is_file():
        if f"{brief.parent.name}/{PLAN_MAP}" in raw:
            raise ValueError(f"the brief names {PLAN_MAP}, and {p} does not exist")
        return []
    with open(p, encoding="utf-8", newline="") as f:
        rows = list(enumerate(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE), 2))
    return [(n, r) for n, r in rows if (r["destination"] or "").startswith("BRIEF-SECTION:")]


def _kind(rid: str) -> str:
    if re.match(r"[SL]\d+\.Q", rid):
        return "ruling"
    return "map" if rid.startswith("M.") else {"S": "section", "L": "section", "B": "backlog",
                                                "R": "ruling", "P": "proposal"}[rid[0]]


def _swarm_brief(key: tuple, root: Path) -> Path | None:
    return retro_path(root, key, swarm_folders(root).get(key, []), "brief.md")


def _brief_launched(root: Path, key: tuple) -> bool:
    """True when a section of the swarm was launched from something other than a frame plan. A
    Workflow swarm has no section launch, and a --frame launch reads a generated frame-plan-*.md
    that states no outcome or target; neither has a brief to review."""
    import launch_swarm
    return any(not Path(r.get("brief_path") or "").match(launch_swarm.FRAME_PLAN_GLOB)
               for r in swarm_events.read(root, "launch") if parse_stem(r.get("stem")) == key)


def plan_claims(swarm: str, root: Path) -> dict:
    """Write the stubs beside the brief. A filled row whose claim is unchanged is kept; one whose
    claim changed becomes a new stub that carries the old row under `previous`."""
    key = _swarm_key(swarm, swarm_folders(root))
    if key is None:
        raise ValueError(f"no swarm {swarm} under output/")
    brief = _swarm_brief(key, root)
    if brief is None:
        raise ValueError(f"swarm {swarm} has no brief.md")
    stubs = plan_stubs(brief)
    p = brief.parent / PLAN_FILE
    old = {d.get("id"): d for _, _, d in _iter_jsonl(p)} if p.is_file() else {}
    rows = []
    for s in stubs:
        o = old.pop(s["id"], None)
        if o and o.get("claim") == s["claim"]:
            s = o
        elif o and o.get("verdict"):
            s = {**s, "previous": o}
        rows.append(s)
    rows += [o for o in old.values() if o.get("verdict")]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    counts = dict.fromkeys(("section", "backlog", "ruling", "proposal", "map"), 0)
    for s in stubs:
        counts[_kind(s["id"])] += 1
    return {"out": str(p), "rows": len(stubs), "counts": counts}


def _next_actions(p: Path) -> list:
    """The action text of every next item in a workstream file (workstream_state's own reader)."""
    import workstream_state as ws
    text = p.read_text()
    items, _ = ws._read_next(ws._visible_lines(text), ws.read_header(text)["end"], _today())
    return [i["action"] for i in items if isinstance(i, dict) and isinstance(i.get("action"), str)]


def _cited(ref, root: Path) -> str | None:
    """The text of the next item, lesson row or ruling a follow_up names, or None."""
    if not isinstance(ref, str):
        return None
    m = _NEXT_REF_RE.fullmatch(ref)
    if m:
        p = Path(root) / m.group(1)
        return next((a for a in _next_actions(p) if a.startswith(m.group(2))), None) if p.is_file() else None
    m = _LESSON_REF_RE.fullmatch(ref)
    if m:
        return (_lesson(root, m.group(1), int(m.group(2))) or {}).get("lesson")
    m = _RULING_REF_RE.fullmatch(ref)
    if m:
        from decision_write import RULING_RE
        for p in sorted((Path(root) / "data" / "workstreams").glob("*.md")):
            for line in p.read_text().splitlines():
                r = RULING_RE.match(line)
                if r and r.group(1) == m.group(1):
                    return r.group(3)
    return None


def _sha_problem(sha: str, last: str, root: Path) -> str | None:
    if not re.fullmatch(r"[0-9a-f]{8,40}", sha) or \
            _git(root, "merge-base", "--is-ancestor", sha, "main").returncode != 0:
        return f"main_sha {sha!r} is not a commit on main"
    if last and _git(root, "merge-base", "--is-ancestor", last, sha).returncode != 0:
        return f"main_sha {sha[:8]} is older than the swarm's last landing {last[:8]}"
    return None


def plan_review(text: str, sid: str, key: tuple, root: Path) -> tuple[list, list]:
    """(problems, cited): every reason the plan review of swarm `sid` does not count, and each
    follow_up with the first words of the item it names, for the reader to compare."""
    if key[0] < PLAN_REVIEW_FROM and \
            (_field(text, "Plan review") or PLAN_UNFILLED).startswith(PLAN_UNFILLED):
        return [], []
    brief = _swarm_brief(key, root)
    if brief is None:
        if not _brief_launched(root, key):
            return [], []
        return ["the swarm launched sections and has no brief.md to review"], []
    author = (_field(text, "Author") or "").strip("`* ").lower()
    probs = [] if _UUID_RE.match(author) else ["no 'Author: <session uuid>' line"]
    found, p = _hashed_file(text, "Plan review", root)
    probs += found
    if p is None:
        return probs, []
    try:
        stubs = plan_stubs(brief)
    except ValueError as exc:
        return probs + [str(exc)], []
    rows = defaultdict(list)
    parsed = [d for _, _, d in _iter_jsonl(p)]
    for d in parsed:
        rows[d.get("id")].append(d)
    if len(parsed) != sum(bool(ln.strip()) for ln in p.read_text().splitlines()):
        probs.append(f"{p.name} has a line that is not a JSON object")
    w = re.match(r"(\S+)\s+to\s+(\S+)", _field(text, "Window") or "")
    until = record_time(w.group(2)) if w else None
    last = _git(root, "rev-list", "-1", "--first-parent", f"--before={until.isoformat()}",
                "main").stdout.strip() if until else ""
    if not last:
        probs.append("the swarm's last landing could not be read from the Window line and main")
    cited, shas = [], {}
    for s in stubs:
        rid, mine = s["id"], rows[s["id"]]
        if len(mine) != 1:
            probs.append(f"{rid}: {len(mine)} rows; one is needed" if mine else f"{rid}: no row")
            continue
        r = mine[0]
        if r.get("claim") != s["claim"]:
            probs.append(f"{rid}: the claim is not the brief's; rerun plan-claims")
        if r.get("verdict") not in PLAN_VERDICTS:
            probs.append(f"{rid}: verdict {r.get('verdict')!r} is not one of {', '.join(PLAN_VERDICTS)}")
        for f in ("evidence", "result"):
            if not str(r.get(f) or "").strip():
                probs.append(f"{rid}: no {f}")
        reviewer = str(r.get("reviewer") or "").lower()
        if not _UUID_RE.match(reviewer):
            probs.append(f"{rid}: reviewer {r.get('reviewer')!r} is not a session uuid")
        elif reviewer == author:
            probs.append(f"{rid}: the reviewer is the retro author's session")
        sha = str(r.get("main_sha") or "")
        if sha not in shas:
            shas[sha] = _sha_problem(sha, last, root)
        if shas[sha]:
            probs.append(f"{rid}: {shas[sha]}")
        refs = r.get("follow_up") or []
        if not isinstance(refs, list):
            probs.append(f"{rid}: follow_up must be a list")
            continue
        if r.get("verdict") in PLAN_OPEN and not refs:
            probs.append(f"{rid}: {r['verdict']} needs a follow_up")
        for ref in refs:
            says = _cited(ref, root)
            if says is None:
                probs.append(f"{rid}: follow_up {ref!r} names no existing next item, lesson row or ruling")
            else:
                cited.append({"id": rid, "claim": s["claim"][:100], "follow_up": ref, "says": says[:100]})
    ev = _artifact(text, "Evidence", "evidence", sid, root)[1] or {}
    probs += outside_problems(key, root, ev.get("outside_files") or {}, _not_met(parsed))[0]
    return probs, cited


# ---------------------------------------------------------------- the outside check's rows
# Ruling Q393: without a row that counts, the branch does not land and the next swarm does not
# start. LIMITS: the row proves which output was saved for which tree, not who wrote the output or
# that the reviewer read it. Without a branch the row saves the sha256 of each file on the Owns line,
# the retro's evidence saves it again, and the two are compared; the files of today are not, or a
# file that lives on would void the row of every past swarm. So a record changed through a shared
# writer, whose file is not on Owns, is not seen, nor a change after the evidence was written, nor
# one in a subfolder that is a link (a linked subfolder is not entered).
def _launch_rows(root: Path, key: tuple) -> list:
    return [r for r in swarm_events.read(root, "launch")
            if parse_stem(r.get("stem")) == key and r.get("source") == "launch"]


def _outside_owed(root: Path, key: tuple, branch: str | None = None) -> dict:
    """Section id -> (its newest launch row, its Section), for each section whose brief, as it was
    launched, has the Outside check line. A swarm launched before the line existed owes nothing. With
    `branch` only the rows that declare it count, and a later one without the line does not end the
    duty of an earlier one: a section launched again may name another branch or have lost its line."""
    import launch_swarm
    out = {}
    for row in _launch_rows(root, key):
        sid = row["section"]
        if branch is None:
            out.pop(sid, None)       # the newest launch decides
        elif branch not in swarm_events.declared_branches(row.get("branch")):
            continue
        copy = Path(root) / (row.get("brief_path") or "")
        brief = copy if copy.is_file() else _swarm_brief(key, root)
        if brief is None:
            continue
        s = next((s for s in launch_swarm.parse_brief(brief.read_text()).sections if s.id == sid), None)
        if s is not None and launch_swarm.has_outside_line(s):
            out[sid] = (row, s)
    return out


def _built_by(root: Path, key: tuple, section: str) -> set:
    """The sessions that built the section: its launch rows and the successors opened for it."""
    name = re.compile(rf"{re.escape(stem_of(key))}-{re.escape(section)}[a-z]*")
    return {str(r["session"]).lower() for r in _launch_rows(root, key) if r["section"] == section} | {
        str(r["session"]).lower() for r in swarm_events.read(root, "opening")
        if name.fullmatch(str(r.get("successor")))}


def _owned_files(s, root: Path) -> dict:
    """Path -> sha256 of each file on the Owns line. Not opened and left out: .env files, .pyc and
    .DS_Store (a program rewrites them), and what lies outside the repo. A link to a file in the
    repo counts under its own path with the content it points at; a linked subfolder is not entered."""
    import glob
    import launch_swarm
    root, out = Path(root).resolve(), {}
    for place in launch_swarm._owned_places(s.owns):
        for hit in map(Path, glob.glob(str(root / place), recursive=True)):
            if not hit.resolve().is_relative_to(root):
                continue             # a folder outside the repo is not even listed
            for f in [hit] if hit.is_file() else hit.rglob("*"):
                real = f.resolve()
                if f.is_file() and real.is_relative_to(root) and not any(
                        n.startswith(".env") or n.endswith((".pyc", ".DS_Store")) for n in (f.name, real.name)):
                    out[str(f.relative_to(root))] = _sha256(f)
    return out


def _outside_files(root: Path, key: tuple | None) -> dict:
    """Section id -> its owned files now, for each section that owes a check and has no branch."""
    return {sid: _owned_files(s, root) for sid, (launch, s) in (_outside_owed(root, key) if key else {}).items()
            if not swarm_events.declared_branches(launch.get("branch"))}


def _files_problem(checked: dict | None, closed: dict | None) -> str | None:
    """What differs between the files of the check and those of the retro's evidence."""
    if checked is None:
        return "no fingerprints saved, run the check again"
    if closed is None:
        return "the retro's evidence has no files of this section; run swarm_retro.py evidence again"
    diff = [f"{f} " + ("is gone" if f not in closed else "is new" if f not in checked else "changed")
            for f in sorted({*checked, *closed}) if checked.get(f) != closed.get(f)]
    return (f"{', '.join(diff)} since the check; run the check again, then swarm_retro.py evidence"
            if diff else None)


def _row_problem(row: dict, earlier: list, root: Path, key: tuple) -> str | None:
    """Why this row counts for nothing, whatever tree it names. `earlier`: the rows before it."""
    p = Path(root) / row["output"]
    if not p.is_file() or not p.read_bytes().strip():
        return f"output {row['output']} is missing or empty"
    if _sha256(p) != row["sha256"]:
        return f"output {row['output']} has another checksum than the row"
    for e in earlier:
        for f, what in (("output", "path"), ("sha256", "checksum")):
            if e.get(f) == row[f]:
                return (f"the {what} of its output already stands in the earlier row of "
                        f"{e.get('stem')} {e.get('section')}; save a new output")
    if str(row["reviewer"]).lower() in _built_by(root, key, row["section"]):
        return f"the reviewer {row['reviewer']} is a session that built the section"
    return None


def _outside_result(root: Path, key: tuple, section: str, branch: str | None = None,
                    tree: str | None = None) -> tuple:
    """(problem or None, row) of the newest row for the section, its branch and `tree` (None: any)."""
    rows = swarm_events.read(root, "outside_check")
    mine = [i for i, r in enumerate(rows) if parse_stem(r.get("stem")) == key
            and r.get("section") == section and r.get("branch") == branch
            and tree in (None, r.get("checked_tree"))]
    if not mine:
        return "no row" + (f" for branch {branch} at its tip's tree" if branch else ""), None
    row = rows[mine[-1]]
    why = _row_problem(row, rows[:mine[-1]], root, key)
    return why or (f"the check failed: {row['line']}" if row["result"] == "fail" else None), row


def _tree(root: Path, ref: str) -> str | None:
    p = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}")
    return p.stdout.strip() if p.returncode == 0 else None


def _landed_tip(root: Path, branch: str) -> str | None:
    """The branch's tip in the newest landed or pushed row, None when it never landed."""
    tips = [b["tip"] for r in swarm_events.read(root) if r.get("kind") in ("landed", "pushed")
            for b in r.get("branches") or [] if b.get("branch") == branch]
    return tips[-1] if tips else None


def _on_main(root: Path, branch: str) -> bool:
    return bool(_landed_tip(root, branch)) or         _git(root, "merge-base", "--is-ancestor", f"refs/heads/{branch}", "main").returncode == 0


def _not_met(rows: list) -> set:
    """The sections whose Done when the plan review marks NOT MET."""
    return {str(r["id"]).partition(".")[0] for r in rows
            if str(r.get("id")).endswith(".done_when") and r.get("verdict") == "NOT MET"}


def outside_problems(key: tuple, root: Path, closed: dict, not_met: set) -> tuple[list, list]:
    """(problems, exempt sections) of swarm `key`: one problem per section that owes an outside check
    and has none that counts. Exempt is a section in `not_met` whose branches are not on main:
    nobody accepted its result (organizer, 2026-12-27). The launcher prints each (outside_exempt).
    `closed`: the outside_files of the retro's evidence."""
    probs, exempt = [], []
    for sid, (launch, _) in _outside_owed(root, key).items():
        branches = sorted(swarm_events.declared_branches(launch.get("branch")))
        if sid in not_met and branches and not any(_on_main(root, b) for b in branches):
            exempt.append(sid)
            continue
        whys = []
        for b in branches:
            whys.append(_outside_result(root, key, sid, b, _tree(root, _landed_tip(root, b) or f"refs/heads/{b}"))[0])
        if not branches:
            why, row = _outside_result(root, key, sid)
            whys.append(why or _files_problem(row.get("files"), closed.get(sid)))
        probs += [f"{sid}: outside check: {w}" for w in whys if w]
    return probs, exempt


def outside_exempt(root: Path) -> list:
    """One visible note per section, of any swarm with a retro, that owes no outside check because its
    Done when is NOT MET and its branch is not on main."""
    out = []
    folders = swarm_folders(root)
    for key in sorted(folders):
        p = retro_path(root, key, folders[key])
        if p is None or not _outside_owed(root, key):
            continue
        plan = _hashed_file(p.read_text(), "Plan review", root)[1]
        rows = [d for _, _, d in _iter_jsonl(plan)] if plan else []
        out += [f"swarm {swarm_id(key)} {sid} has no outside check: its Done when is NOT MET and its "
                "branch is not on main" for sid in outside_problems(key, root, {}, _not_met(rows))[1]]
    return out


def outside_landing(root: Path, branch: str, tip: str) -> tuple[list, str | None]:
    """(problems, note) for landing `branch` at `tip`: the sections of the newest swarm whose launch
    rows declare the branch. A branch that no launch row names is noted, not refused."""
    from vault_paths import main_checkout
    root, tree = main_checkout(Path(root)), _tree(root, tip)   # the rows and outputs are main's
    launches = [r for r in swarm_events.read(root, "launch") if r.get("source") == "launch"]
    if not launches:
        return [], None
    keys = [parse_stem(r.get("stem")) for r in launches
            if branch in swarm_events.declared_branches(r.get("branch"))]
    if not any(keys):
        return [], (f"outside check: no launch row names {branch}, so it is not known whether a "
                    "section owes one")
    key = max(k for k in keys if k)
    whys = {sid: _outside_result(root, key, sid, branch, tree)[0]
            for sid in _outside_owed(root, key, branch)}
    return [f"{sid}: outside check: {w}" for sid, w in whys.items() if w], None


def outside_check(swarm: str, section: str, result: str, line: str, output: str, branch: str | None,
                  root: Path) -> dict:
    """Write one outside_check row; ValueError with the reason when it would not count."""
    import os
    key = _swarm_key(swarm, swarm_folders(root))
    if key is None:
        raise ValueError(f"no swarm {swarm} under output/")
    launches = [r for r in _launch_rows(root, key) if r["section"] == section]
    if not launches:
        raise ValueError(f"swarm {swarm} launched no section {section}")
    # Of every launch of the section: the landing asks for a row of an earlier launch's branch too.
    named = set().union(*(swarm_events.declared_branches(r.get("branch")) or {None} for r in launches))
    if branch not in named:
        branches = sorted(named - {None})
        raise ValueError(f"{section} builds on {', '.join(branches)}; name it with --branch" if branches
                         else f"{section} has no branch; leave --branch out")
    line = " ".join(line.split())
    if not line:
        raise ValueError("the reviewer's line is empty")
    reviewer = os.environ.get(swarm_events.SESSION_ENV, "")
    if not _UUID_RE.match(reviewer.lower()):
        raise ValueError(f"no session id of the reviewer in {swarm_events.SESSION_ENV}")
    p = (Path(root) / output).resolve()
    if not p.is_relative_to(Path(root).resolve()):
        raise ValueError(f"output {output} is outside the repo; save it under output/")
    row = {"stem": stem_of(key), "section": section, "result": result, "line": line,
           "reviewer": reviewer, "output": str(p.relative_to(Path(root).resolve())),
           "sha256": _sha256(p) if p.is_file() else ""}
    if branch:
        row.update(branch=branch, checked_tree=_tree(root, f"refs/heads/{branch}"))
        if row["checked_tree"] is None:
            raise ValueError(f"branch {branch} does not exist")
    else:
        row["files"] = _outside_files(root, key).get(section, {})
    why = _row_problem(row, swarm_events.read(root, "outside_check"), root, key)
    if why:
        raise ValueError(why)
    return swarm_events.append(root, "outside_check", **row)


def sweep_problems(text: str, key: tuple, root: Path) -> list:
    """A swarm dated learning_ledger.SWEEP_REQUIRED_FROM or later names an evidence sweep made
    after its last launch (RULING Q371); the file's form is learning_ledger.read_sweep's."""
    import learning_ledger as ll
    if key[0] < ll.SWEEP_REQUIRED_FROM:
        return []
    probs, p = _hashed_file(text, "Evidence sweep", root)
    if p is None:
        return [f"{x}; write the file with learning_ledger.py sweep" for x in probs]
    try:
        made = datetime.fromisoformat(ll.read_sweep(p)["made_at"])
    except ll.SweepError as exc:
        return [f"Evidence sweep: {exc}"]
    last = last_launch(root, key)
    if last is not None and made < last:
        return [f"Evidence sweep was made at {made.isoformat(timespec='seconds')}, before the swarm's "
                f"last launch ({last.isoformat(timespec='seconds')}); run learning_ledger.py sweep again"]
    return []


def org_entries(root: Path) -> list:
    """(time, title and body) of each ORG entry of the log, oldest first."""
    import swarm_watch
    from workstream_write import STAMP_FMT
    p, head, out, mine = Path(root) / ORG_LOG, swarm_watch.heading_regex(["ORG"]), [], False
    for line in p.read_text(encoding="utf-8").splitlines() if p.is_file() else ():
        if line.startswith("## "):
            m = head.match(line)
            mine = m is not None
            if mine:
                out.append([datetime.strptime(m.group(1), STAMP_FMT).astimezone(), m.group(2)])
        elif mine:
            out[-1][1] += "\n" + line
    return sorted(out)


def _org_actions(key: tuple, root: Path, transcripts: list) -> list:
    """(time, action, what, words of which an entry needs one) of each recorded organizer action."""
    import heavy_grant
    import launch_swarm
    from decision_write import QUESTIONS_REL
    from swarm_watch import PARKED
    stem, brief = stem_of(key), _swarm_brief(key, root)
    named = launch_swarm.parse_brief(brief.read_text()).org if brief else None

    def is_org(who) -> bool:
        return bool(who) and (who == named or re.search(rf"\borg-{stem}\b", str(who)) is not None)

    launches = [r for r in swarm_events.read(root, "launch") if parse_stem(r.get("stem")) == key]
    out = [(swarm_events.launch_time(r), "launch", r["section"], [r["section"]]) for r in launches]
    for r in heavy_grant.read_grants(root):
        if r.get("granted_at") and is_org(r.get("by")):
            name = Path(r["worktree"]).name
            out.append((r["granted_at"], f"{r['kind']} grant", name, [name] + [
                x["section"] for x in launches if name in swarm_events.declared_branches(x.get("branch"))]))
    for r in swarm_events.read(root, "push_line_shown"):
        names = [b["branch"] for b in r["branches"]]
        out.append((r["at"], "push line", ", ".join(names), names + [r["tip"][:8]]))
    q = Path(root) / QUESTIONS_REL
    for _, _, r in _iter_jsonl(q) if q.is_file() else ():
        if r.get("type") in ("asked", "resolved") and is_org(r.get("by") or r.get("window")):
            out.append((r["at"], f"question {r['type']}", r["id"], [r["id"]]))
    parked = brief.parent / PARKED if brief else Path(root) / "output" / f"swarm-{stem}" / PARKED
    for _, _, r in _iter_jsonl(parked) if parked.is_file() else ():
        out.append((r["at"], "park", r["section"], [r["section"]]))
    for t in transcripts:
        for _, _, d in _iter_jsonl(Path(t)):
            content = (d.get("message") or {}).get("content")
            for b in content if d.get("type") == "assistant" and isinstance(content, list) else ():
                if b.get("type") != "tool_use":
                    continue
                what = b.get("input") or {}
                if b.get("name") == "Agent":
                    out.append((d.get("timestamp"), "child agent", "Agent", ["agent", "agents"]))
                elif re.search(r"python3 tools/open_successor\.py\b", str(what.get("command"))):
                    out.append((d.get("timestamp"), "handover", "open_successor.py",
                                ["hands over", "handover", "takes over"]))
    return [(record_time(at), *rest) for at, *rest in out]


def org_log(key: tuple, root: Path, since: datetime, until: datetime, transcripts: list = ()) -> dict:
    """{gaps, unlogged} of the organizer's log between `since` and `until`; see log-check above."""
    near = timedelta(minutes=LOG_GAP_MIN)
    since = since.replace(second=0, microsecond=0)      # headings are stamped to the minute
    entries = org_entries(root)
    stamps = [since, *(t for t, _ in entries if since <= t <= until), until]
    show = lambda t: t.astimezone().strftime("%Y-%m-%d %H:%M")  # noqa: E731
    gaps = [{"start": show(a), "end": show(b), "minutes": int((b - a).total_seconds() // 60)}
            for a, b in zip(stamps, stamps[1:]) if b - a > near]
    unlogged = []
    for at, action, what, words in _org_actions(key, root, transcripts):
        if at is None or not since <= at <= until:
            continue
        rx = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, words)) + r")(?![\w-])", re.I)
        at = at.replace(second=0, microsecond=0)
        if not any(abs(t - at) <= near and rx.search(text) for t, text in entries):
            unlogged.append({"at": show(at), "action": action, "what": what})
    return {"gaps": gaps, "unlogged": sorted(unlogged, key=lambda u: u["at"])}


def log_check(swarm: str, root: Path, since: str | None, until: str | None, transcripts: list) -> dict:
    """org_log over the asked window; ValueError when there is no swarm or no launch to start from."""
    import swarm_watch
    key = _swarm_key(swarm, swarm_folders(root))
    first = to_utc(since) if since else first_launch(root, key) if key else None
    if first is None:
        raise ValueError(f"swarm {swarm} has no folder or no section launch; there is no log to check")
    last = to_utc(until) if until else _now()
    if not until:
        end = swarm_watch.swarm_end([r for r in swarm_events.read(root, "launch")
                                     if parse_stem(r.get("stem")) == key])[1]
        last = min(last, end) if end else last
    return org_log(key, root, first, last, transcripts)


def log_gap_problems(text: str, key: tuple, root: Path) -> list:
    """Each gap of the organizer's log, first launch to the end of the retro's Window, that the
    retro's LOG_GAPS table does not explain. No section launch, or no readable Window (check_text
    refuses that itself): nothing to check here."""
    import learning_ledger as ll
    first = first_launch(root, key)
    w = re.match(r"(\S+)\s+to\s+(\S+)", _field(text, "Window") or "")
    until = record_time(w.group(2)) if w else None
    if key[0] < ll.SWEEP_REQUIRED_FROM or first is None or until is None:
        return []
    why = {r[0]: r[1] for r in _table_rows(_section(text, LOG_GAPS)) if len(r) == 2}
    return [f"the organizer's log has a gap of {g['minutes']} minutes from {g['start']}; add the row "
            f"'| {g['start']} | why, in 20 or more characters |' under '## {LOG_GAPS}'"
            for g in org_log(key, root, first, until)["gaps"]
            if not re.fullmatch(r"[^<>]{20,}", why.get(g["start"], ""))]


def plan_review_problems(text: str, sid: str, key: tuple, root: Path) -> list:
    return [f"plan review: {x}" for x in plan_review(text, sid, key, root)[0]]


def check_text(text: str, sid: str, root: Path, memory_dir: Path, key: tuple | None = None,
               recount: bool = True) -> list:
    """Every reason this RETRO.md text does not count as a retro of swarm `sid`."""
    problems = []
    key = key or (f"{date.today().year}-{sid[:2]}-{sid[2:4]}", sid[4:])
    if (_field(text, "Swarm") or "").strip("`* ") != sid:
        problems.append(f"no 'Swarm: {sid}' line")
    p, ev = _artifact(text, "Evidence", "evidence", sid, root)
    problems += p
    if ev is not None:
        problems += evidence_problems(ev, key, recount)
    p, cl = _artifact(text, "Claims", "claims", sid, root)
    problems += p
    if cl is not None:
        problems += claims_problems(cl)
        problems += unnamed_claim_problems(cl, text)
    problems += sweep_problems(text, key, root)
    problems += log_gap_problems(text, key, root)
    problems += plan_review_problems(text, sid, key, root)
    last = last_launch(root, key)
    if last is not None:
        w = re.match(r"(\S+)\s+to\s+(\S+)", _field(text, "Window") or "")
        until = record_time(w.group(2)) if w else None
        if until is None:
            problems.append("no readable 'Window: <since> to <until>' line, and the swarm has launched")
        elif until < last:
            problems.append(f"Window ends {w.group(2)}, before the swarm's last launch "
                            f"({last.isoformat(timespec='seconds')}); the run's retro is owed")
    for h in ("Timeline", "Promised vs true", "Failures", "Corrections not built"):
        if not re.search(rf"^## {re.escape(h)}\s*$", text, re.M):
            problems.append(f"missing heading '## {h}'")
    if ev is not None:
        n = ev.get("tool_calls")
        tl = _section(text, "Timeline")
        if n is None or not carries_count(tl, n):
            problems.append(f"'## Timeline' does not carry the evidence's tool call count ({n})")
    rows = _table_rows(_section(text, "Promised vs true"))
    if not rows or not all(r and _HOLDS_RE.match(r[-1]) for r in rows):
        problems.append(f"'## Promised vs true' needs at least one row whose last cell starts with "
                        f"{' | '.join(HOLDS)}")
    fs_text = _section(text, "Failures")
    table = [ln for ln in fs_text.splitlines() if ln.strip().startswith("|")]
    if len(table) < 2:
        problems.append("'## Failures' has no table")
        return problems
    header = [c.strip() for c in table[0].strip().strip("|").split("|")]
    if tuple(header) != FAILURE_COLUMNS:
        problems.append(f"'## Failures' header must be | {' | '.join(FAILURE_COLUMNS)} |")
        return problems
    body = table[2:]
    if not body:
        m = re.search(r"^None found:\s*(.{20,})$", fs_text, re.M)
        if not m:
            problems.append("'## Failures' has no rows; write 'None found: <why, 20+ chars>' if so")
        return problems
    refs_used = {}
    for line in body:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != len(FAILURE_COLUMNS):
            problems.append(f"failure row has {len(cells)} cells, not {len(FAILURE_COLUMNS)}: {line[:80]}")
            continue
        row = dict(zip(FAILURE_COLUMNS, cells))
        rid = row["ID"] or "?"
        if re.search(r"<[^<>]+>", line):
            problems.append(f"{rid}: unfilled placeholder")
        if not _DENOM_RE.search(row["Count"]):
            problems.append(f"{rid}: Count needs a number and its denominator ('N of M')")
        if row["Root cause"] not in ROOT_CAUSES:
            problems.append(f"{rid}: root cause {row['Root cause']!r} is not one of {', '.join(ROOT_CAUSES)}")
        rule_kind = None
        if row["Rule broken"] != "GAP":
            rule_kind = _rule_ok(row["Rule broken"], root, memory_dir)
            if rule_kind is None:
                problems.append(f"{rid}: rule {row['Rule broken'][:60]!r} is not one existing memory "
                                f"file name or repo file; name one or write GAP")
        if row["Tier"] not in TIERS:
            problems.append(f"{rid}: tier {row['Tier']!r} is not one of {', '.join(TIERS)}")
        elif row["Tier"] == "none":
            if not _REOPEN_RE.match(row["Where it lives"]):
                problems.append(f"{rid}: tier none needs 'REOPEN when <condition with a number> -> "
                                f"<gate|schema|record|import> <file>' under Where it lives")
        elif not _where_ok(row["Where it lives"], root):
            problems.append(f"{rid}: Where it lives names no existing file for a {row['Tier']} correction")
        refs = _LEDGER_REF_RE.findall(row["Ledger"])
        if not refs:
            problems.append(f"{rid}: Ledger names no lessons-{sid}/lessons.jsonl:<line>")
        for lsid, n in refs:
            if lsid != sid:
                problems.append(f"{rid}: lessons-{lsid} is another swarm's file; cite lessons-{sid}")
                continue
            if (lsid, n) in refs_used:
                problems.append(f"{rid}: lessons-{lsid}/lessons.jsonl:{n} is already cited by {refs_used[(lsid, n)]}")
            refs_used[(lsid, n)] = rid
            lr = _lesson(root, lsid, int(n))
            if lr is None:
                problems.append(f"{rid}: lessons-{lsid}/lessons.jsonl:{n} is not a valid lesson row of swarm {sid}")
                continue
            if rule_kind == "memory" and lr.get("rule") != row["Rule broken"].strip("` "):
                problems.append(f"{rid}: lesson :{n} does not carry rule {row['Rule broken']} (so no bump would follow)")
            if row["Rule broken"] == "GAP" and not lr.get("new_rule"):
                problems.append(f"{rid}: a GAP needs a lesson row with --new-rule; :{n} has none")
    return problems


def _swarm_key(swarm: str, folders: dict) -> tuple | None:
    """The newest swarm key an id (1203) or stem (120326) names."""
    return max((k for k in folders if swarm in (swarm_id(k), stem_of(k))), default=None)


def cited_items(swarm: str, root: Path) -> list:
    """What each follow_up of the swarm's plan review names, for `check` to print."""
    folders = swarm_folders(root)
    key = _swarm_key(swarm, folders)
    p = retro_path(root, key, folders[key]) if key else None
    return plan_review(p.read_text(), swarm_id(key), key, root)[1] if p else []


def check(sid_or_key, root: Path, memory_dir: Path, today: date | None = None,
          recount: bool = True) -> list:
    folders = swarm_folders(root, today)
    key = sid_or_key
    if isinstance(key, str):
        key = _swarm_key(key, folders)
        if key is None:
            return [f"no swarm {sid_or_key} under output/ or in {LAUNCH_LEDGER}"]
    p = retro_path(root, key, folders.get(key, []))
    sid = swarm_id(key)
    if p is None:
        return [f"swarm {sid} has no retro: write output/swarm-{stem_of(key)}/{RETRO_FILE} from "
                f"framework/templates/swarm-retro.md"]
    rel = p.relative_to(root) if p.is_relative_to(root) else p
    return [f"{rel}: {x}" for x in check_text(p.read_text(), sid, root, memory_dir, key, recount)]


def default_memory_dir() -> Path:
    """The live memory tier, as memory_write derives it (one definition)."""
    import memory_write
    return memory_write.default_memory_dir()


def due(root: Path, memory_dir: Path, exclude: tuple | None = None, today: date | None = None) -> dict:
    """Swarm id -> problems, for every LAUNCHED swarm since RETRO_REQUIRED_FROM except `exclude`.
    A folder with no launch record owes no retro yet (the owner, 2026-12-06: "retros should be
    done post build")."""
    out = {}
    done = launched(root)
    for key in sorted(swarm_folders(root, today)):
        if key[0] < RETRO_REQUIRED_FROM or key == exclude or key not in done:
            continue
        probs = check(key, root, memory_dir, today)
        if probs:
            out[swarm_id(key)] = probs
    return out


def gate_problems(stem: str | None, root: Path, memory_dir: Path | None = None,
                  now: datetime | None = None, lessons: bool = True, name_rule: bool = True) -> list:
    """Every reason a swarm named swarm-<stem> may not start now; [] lets it start.

    The stem must be a real date: today, or yesterday before LATE_CUTOFF_HOUR local (a swarm runs
    past midnight), or a stem whose swarm is launched and inside its window (launched_within_window,
    RULING Q368 a). Only that swarm's own retro is excused; every other swarm since
    RETRO_REQUIRED_FROM must have one, whatever date it carries (red team P0 1: older, impossible
    or reused names). stem None (an undated brief) excuses nothing. name_rule False (brief_check,
    which also validates old briefs): a stale stem excuses nothing but is not itself a problem."""
    now = now or _now()
    today = now.date()
    memory_dir = memory_dir or default_memory_dir()
    probs, key = [], None
    if stem is not None:
        key = parse_stem(str(stem).strip().lower())
        allowed = {today} | ({today - timedelta(days=1)} if now.hour < LATE_CUTOFF_HOUR else set())
        if key is None:
            if name_rule:
                probs.append(f"swarm name {stem!r} has no valid MMDDYY[x] date; name it swarm-"
                             f"{today:%m%d%y} (with a letter for a second swarm today)")
        elif date.fromisoformat(key[0]) not in allowed:
            if name_rule:
                probs.append(f"swarm name carries {key[0]}; a swarm started now is named with "
                             f"today's date ({today:%m%d%y})")
            if not launched_within_window(key, root, now):
                key = None
    for sid, ps in due(root, memory_dir, key, today).items():
        probs.append(f"swarm {sid} has no passing retro ({len(ps)} problem(s); first: {ps[0]}). Run "
                     + render_command(["PYTHONIOENCODING=utf-8", "python3", "tools/swarm_retro.py",
                                       "check", Raw("--swarm"), sid]) +
                     " and follow framework/templates/swarm-retro.md")
    if lessons:
        import launch_swarm
        brief = Path(root) / "output" / f"swarm-{stem_of(key) if key else f'{today:%m%d%y}'}" / "brief.md"
        probs += launch_swarm.lesson_problems(brief, Path(root))
    return probs


def launch_problems(key: tuple | None, root: Path, memory_dir: Path | None = None,
                    now: datetime | None = None) -> list:
    """For launch_swarm.brief_check: gate_problems without the lesson part (brief_check runs
    lesson_problems itself). A brief folder that is undated, or dated other than today (or
    yesterday before noon) and not launched inside its window, excuses no swarm."""
    return gate_problems(stem_of(key) if key else None, root, memory_dir, now, lessons=False,
                        name_rule=False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("evidence")
    e.add_argument("--swarm", required=True)
    e.add_argument("--since", required=True)
    e.add_argument("--until", required=True)
    e.add_argument("--transcript", action="append", required=True)
    e.add_argument("--workflow", action="append", default=[])
    e.add_argument("--agents", action="append", default=[])
    e.add_argument("--project-dir", type=Path, default=None)
    e.add_argument("--no-discover", action="store_true")
    e.add_argument("--repo", type=Path, default=None)
    e.add_argument("--out", type=Path, required=True)
    e.add_argument("--no-run-metrics", action="store_true")
    c = sub.add_parser("claims")
    c.add_argument("--swarm", required=True)
    c.add_argument("--package", action="append", required=True)
    c.add_argument("--repo", type=Path, default=None)
    c.add_argument("--ref", default="main")
    c.add_argument("--out", type=Path, required=True)
    pc = sub.add_parser("plan-claims")
    pc.add_argument("--swarm", required=True)
    pc.add_argument("--root", type=Path, default=None)
    lc = sub.add_parser("log-check")
    lc.add_argument("--swarm", required=True)
    lc.add_argument("--since", default=None)
    lc.add_argument("--until", default=None)
    lc.add_argument("--transcript", action="append", default=[])
    lc.add_argument("--root", type=Path, default=None)
    oc = sub.add_parser("outside-check")
    oc.add_argument("--swarm", required=True)
    oc.add_argument("--section", required=True)
    oc.add_argument("--result", required=True, choices=("pass", "fail"))
    oc.add_argument("--line-file", type=Path, required=True)
    oc.add_argument("--output", required=True)
    oc.add_argument("--branch", default=None)
    oc.add_argument("--root", type=Path, default=None)
    k = sub.add_parser("check")
    k.add_argument("--swarm", required=True)
    k.add_argument("--root", type=Path, default=None)
    k.add_argument("--memory-dir", type=Path, default=None)
    g = sub.add_parser("gate")
    g.add_argument("--stem", default=None)
    g.add_argument("--via", default="workflow")
    g.add_argument("--record", action="store_true")
    g.add_argument("--root", type=Path, default=None)
    g.add_argument("--memory-dir", type=Path, default=None)
    d = sub.add_parser("due")
    d.add_argument("--root", type=Path, default=None)
    d.add_argument("--memory-dir", type=Path, default=None)
    a = ap.parse_args(argv)

    from vault_paths import main_checkout
    main_root = main_checkout(REPO_ROOT).resolve()
    if getattr(a, "out", None) is not None and not a.out.is_absolute():
        # output/ is the main checkout's; check reads it there (Grok retro-1204 ab8e012e F1).
        a.out = main_root / a.out
    try:
        if a.cmd == "evidence":
            res = evidence(a.swarm, to_utc(a.since), to_utc(a.until), a.transcript, a.workflow,
                           (a.repo or main_root), a.out, a.agents, not a.no_run_metrics,
                           a.project_dir, not a.no_discover)
            print(json.dumps({"status": "ok", "out": str(a.out), "sources": res["sources"],
                              "tool_calls": res["tool_calls"], "events_by_kind": res["events_by_kind"]}))
            return 0
        if a.cmd == "claims":
            res = claims(a.swarm, a.package, (a.repo or main_root).resolve(), a.ref, a.out)
            print(json.dumps({"status": "ok", "out": str(a.out), "summary": res["summary"]}))
            return 0
        if a.cmd == "plan-claims":
            print(json.dumps({"status": "ok", **plan_claims(a.swarm, (a.root or main_root).resolve())}))
            return 0
        if a.cmd == "outside-check":
            row = outside_check(a.swarm, a.section, a.result, a.line_file.read_text(), a.output, a.branch,
                                (a.root or main_root).resolve())
            print(json.dumps({"status": "ok", "row": row}))
            return 0
        if a.cmd == "log-check":
            res = log_check(a.swarm, (a.root or main_root).resolve(), a.since, a.until, a.transcript)
            if not res["gaps"] and not res["unlogged"]:
                return 0
            print(json.dumps({"status": "problems", "swarm": a.swarm, **res,
                              "not_checked": list(LOG_NOT_CHECKED)}))
            return 1
    except (ValueError, OSError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}))
        return 2
    root = (a.root or main_root).resolve()
    mem = a.memory_dir or default_memory_dir()
    if a.cmd == "check":
        probs = check(a.swarm, root, mem)
        cited = cited_items(a.swarm, root)
        print(json.dumps({"status": "ok" if not probs else "problems", "swarm": a.swarm, "problems": probs,
                          **({"cited": cited} if cited else {})}))
        return 1 if probs else 0
    if a.cmd == "gate":
        probs = gate_problems(a.stem, root, mem)
        stem = (a.stem or "").strip().lower()
        rec = record_launch(root, stem, a.via) if (a.record and not probs and stem) else None
        print(json.dumps({"status": "ok" if not probs else "refused", "stem": a.stem,
                          "problems": probs, "recorded": rec}))
        return 1 if probs else 0
    res = due(root, mem)
    print(json.dumps({"status": "ok" if not res else "due", "due": res}))
    return 1 if res else 0


if __name__ == "__main__":
    sys.exit(main())
