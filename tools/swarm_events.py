#!/usr/bin/env python3
"""swarm_events.py - the one writer of a swarm's launch, gate, landing and opening records.

WHY. The swarm-120626b design took 4 review rounds and found 14 P0s, and 12 of them came from
one shape: five tools each wrote their own records, to three files, chose their own keys, and
wrote from whatever checkout they ran in; the rows were joined later (RULING Q121, 2026-12-06:
go upstream, one event writer). This module is that writer. Where to write, the lock, the
time and checkout stamps, and each kind's required fields are mechanism and live here. Which
events a tool records stays in that tool.

WHERE. One file in the MAIN checkout's gitignored output/ (EVENTS), resolved with
vault_paths.main_checkout, so a call from a linked worktree writes the main copy: worktree-only
writes are lost when the worktree is removed (2026-11-09). Appends hold inbox_lock.file_lock.

KINDS. Each kind's required and optional fields are one table, KINDS. append raises
EventError on a missing required field, an unknown field, or a field the kind refuses, so a
caller cannot write a partial row. `at` is stamped from the clock; `head` and `tree` of the
calling checkout are stamped on gate, landed and source-launch rows. A backfill row carries
neither, since the backfill run's checkout says nothing about a past launch; its own time is
`at_source`.

THE LAUNCH PROMPT. launch_swarm.section_prompt begins with LAUNCH_SENTENCE; LAUNCH_RE, beside
it, reads the section, org and brief path back out of a transcript. One copy of each, here,
so the writer and the parser cannot drift (launch_swarm imports this module, not the reverse).

COMMANDS
  read [--kind K] [--stem S] [--json]       rows of the main copy
  backfill-launches --since YYYY-MM-DD [--project-dir D] [--json]
        one launch row (source backfill) per transcript whose first typed prompt is a launch
        prompt; prints transcripts read, launches found, not a launch (with reasons for prompts
        that looked like a launch but name no swarm folder). Rerunning writes no duplicate.
  rulings [--ref main] [--json]
        per RULING id, the commits on main whose message has a `Rulings:` line naming it.
        Read with git log, not git's trailer parser: land_branch appends a footer after the
        landing description, so the line is not always in the last trailer block.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

EVENTS = Path("output") / "swarm-events.jsonl"
SOURCES = ("launch", "backfill")

# kind -> required, optional, and per-value extras for one discriminating field.
# "by" maps a field to {value: (required, refused)}; a value not listed is refused.
KINDS = {
    "gate": {"required": ("stem", "via"), "optional": ()},
    "launch": {
        "required": ("stem", "section", "session", "prompt_sha", "source"),
        # ends_at (round-cap-1220): when the swarm's window ends, ISO 8601 with an offset;
        # codex_verify and mutation_check refuse to start after it (ended() below).
        "optional": ("ends_at",),
        "by": {"source": {
            "launch": (("branch", "prompt_path", "brief_path", "rulings", "opened"),
                       ("transcript", "line", "at_source")),
            "backfill": (("transcript", "line", "at_source"),
                         ("branch", "prompt_path", "brief_path", "rulings", "opened", "ends_at")),
        }},
    },
    "landed": {"required": ("base", "tip", "branches"), "optional": ()},
    # One per window open_successor.py asked for, written after its wait (swarm 122626 S4).
    "opening": {
        "required": ("stem", "outgoing", "successor", "session", "prompt_sha", "prompt_path",
                     "result", "waited_s"),
        "optional": (),
        "by": {"result": {"open": ((), ("why",)), "not open": (("why",), ())}},
    },
}
STAMPED = ("at", "head", "tree")

RULING_ID_RE = re.compile(r"(?<![\w-])Q\d+(?![\w-])")
LAUNCH_SENTENCE = "You are {section} in the swarm. Org is {org}. Read {brief}: the rules, then section {section}. "
LAUNCH_RE = re.compile(r"\AYou are (?P<section>\S+) in the swarm\. Org is (?P<org>\S+)\. "
                       r"Read (?P<brief>\S+): the rules, then section (?P=section)\. ")
# A swarm folder: swarm-|overnight- then MMDDYY or MMDD, an optional letter, any suffix. The one
# parser of folder names: swarm_retro imports it, so a launch event's stem is always one the
# retro gate can join (Grok 2586.F1 = Codex 2585.F1: two parsers disagreed).
_FOLDER_RE = re.compile(r"^(swarm|overnight)-(\d{6}|\d{4})([a-z]?)(?:[-_.].*)?$", re.I)
_STEM_RE = re.compile(r"^(\d{2})(\d{2})(\d{2})([a-z]?)$")


class EventError(ValueError):
    """A row append refuses: unknown kind, missing or unknown field."""


def events_path(root) -> Path:
    return Path(main_checkout(Path(root))) / EVENTS


def prompt_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_stem(stem: str) -> tuple | None:
    """'120426b' -> ('2026-12-04', 'b'); None when it is not a real date."""
    m = _STEM_RE.match(str(stem or ""))
    if not m:
        return None
    try:
        iso = date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None
    return iso, m.group(4)


def stem_of(key: tuple) -> str:
    iso, letter = key
    return iso[5:7] + iso[8:10] + iso[2:4] + letter


def folder_key(name: str, today: date) -> tuple | None:
    """(iso date, letter) of a swarm folder name, else None. MMDD takes the latest year whose
    date is not after `today`."""
    m = _FOLDER_RE.match(name)
    if not m:
        return None
    digits, letter = m.group(2), m.group(3).lower()
    if len(digits) == 6:
        return parse_stem(digits + letter)
    mm, dd = int(digits[:2]), int(digits[2:])
    for year in (today.year, today.year - 1):
        try:
            d = date(year, mm, dd)
        except ValueError:
            return None
        if d <= today:
            return d.isoformat(), letter
    return None


def stem_of_brief(brief: str, today: date | None = None) -> str | None:
    """'output/Swarm-120626d-night/brief.md' -> '120626d'; None when the folder is no swarm folder.
    `today` dates an MMDD folder (default: the local date)."""
    k = folder_key(Path(str(brief)).parent.name, today or datetime.now().astimezone().date())
    return stem_of(k) if k else None


def _git(root: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def check_fields(kind: str, fields: dict) -> None:
    """Raise EventError unless `fields` is a complete, known row of `kind`."""
    spec = KINDS.get(kind)
    if spec is None:
        raise EventError(f"unknown kind {kind!r}; one of {', '.join(KINDS)}")
    required, allowed = list(spec["required"]), set(spec["required"]) | set(spec["optional"])
    for key, values in spec.get("by", {}).items():
        v = fields.get(key)
        if not isinstance(v, str) or v not in values:
            raise EventError(f"{kind}: {key} {v!r} is not one of {', '.join(values)}")
        req, refused = values[v]
        required += list(req)
        allowed |= set(req)
        bad = sorted(set(refused) & set(fields))
        if bad:
            raise EventError(f"{kind}: {key} {v} refuses {', '.join(bad)}")
    missing = [f for f in required if fields.get(f) is None]
    if missing:
        raise EventError(f"{kind}: missing {', '.join(missing)}")
    unknown = sorted(set(fields) - allowed)
    if unknown:
        raise EventError(f"{kind}: unknown field(s) {', '.join(unknown)}")
    if kind == "landed":
        b = fields["branches"]
        if not isinstance(b, list) or not all(
                isinstance(x, dict) and set(x) == {"branch", "tip"} and x["branch"] and x["tip"] for x in b):
            raise EventError("landed: branches must be a list of {branch, tip}")
    if "ends_at" in fields:
        parse_end(fields["ends_at"])
    if kind == "launch" and fields["source"] == "launch":
        r = fields["rulings"]
        if not isinstance(r, list) or not all(isinstance(x, str) and RULING_ID_RE.fullmatch(x) for x in r):
            raise EventError("launch: rulings must be a list of Q ids")


def parse_end(value) -> datetime:
    """`value` as an aware datetime, or EventError: an end with no offset names no instant."""
    try:
        end = datetime.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        end = None
    if end is None:
        raise EventError(f"launch: ends_at {value!r} is not an ISO 8601 time "
                         "(e.g. 2026-12-22T16:00:00-08:00)")
    if end.tzinfo is None or end.utcoffset() is None:
        raise EventError(f"launch: ends_at {value!r} has no UTC offset; write it as "
                         "2026-12-22T16:00:00-08:00")
    return end


def append(root, kind: str, **fields) -> dict:
    """Append one `kind` row to the main checkout's EVENTS, under its lock; return the row."""
    stamped = sorted(set(fields) & set(STAMPED))
    if stamped:
        raise EventError(f"{kind}: {', '.join(stamped)} are stamped here, not passed")
    check_fields(kind, fields)
    row = {"kind": kind, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if fields.get("source") != "backfill":
        row["head"] = _git(Path(root), "rev-parse", "HEAD")
        row["tree"] = _git(Path(root), "rev-parse", "HEAD^{tree}")
    row.update(fields)
    p = events_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with inbox_lock.file_lock(p):
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    return row


def read(root, kind: str | None = None, stem: str | None = None) -> list:
    """Rows of the main copy, in file order; a line that is not a JSON object is skipped."""
    p = events_path(root)
    if not p.is_file():
        return []
    out = []
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(d, dict):
                continue
            if (kind is None or d.get("kind") == kind) and (stem is None or d.get("stem") == stem):
                out.append(d)
    return out


_NAME = r"`?(\w(?:[\w./-]*\w)?)`?"
_FIRST_RE = re.compile(rf"\s*{_NAME}(?: \([^)]*\))?(?:,? and {_NAME})?")
_THEN_RE = re.compile(rf", then {_NAME}")
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"


def declared_branches(line) -> set:
    """The branches a brief's Branch line says its section builds on: the name it opens with,
    one joined to it by "and", and each name after a ", then", up to the first ";".
    launch_swarm records the whole line, and the rest of it is prose that names other branches
    (cut from main, merges main after another branch lands); those are not the section's, so
    they are not returned."""
    text = line.partition(";")[0] if isinstance(line, str) else ""
    first = _FIRST_RE.match(text)
    names = {n for n in (first.groups() if first else ()) if n} | set(_THEN_RE.findall(text))
    return names - {"none", "main"}


def _shares_work(root: Path, branches: set) -> set:
    """Those of `branches` whose unlanded work HEAD holds too, by review_rounds' definition of
    the same work (patch-id, so a new name, a detached HEAD or a cherry-pick does not hide it)."""
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD") if branches else None
    if not head:
        return set()
    # Here, not at the top: launch_swarm and the retro import this module for its records only.
    from review_rounds import Lineage
    lin = Lineage(root, head)
    tips = {b: _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{b}") for b in branches}
    return {b for b, tip in tips.items() if tip and lin.shares_patch(tip)}


def ended(root, branch: str | None, now: datetime | None = None,
          session: str | None = None) -> dict | None:
    """The end of the swarm this run belongs to when it has passed, else None.

    The run belongs to the swarm of the newest source-launch row that launched its session
    (`session`, by default the one Claude Code names in the environment), declares `branch`, or
    declares a branch whose unlanded work HEAD holds. That swarm's end is the newest `ends_at`
    among its source-launch rows: a relaunch that moves the end wins, a row with none changes
    nothing. No row, or no end on any of them, is no end. An end that does not parse counts as
    passed: a window nobody can read is not an open one."""
    session = os.environ.get(SESSION_ENV) if session is None else session
    launches = [r for r in read(root, "launch") if r.get("source") == "launch"]
    declared = [declared_branches(r.get("branch")) for r in launches]
    same = _shares_work(Path(root), set().union(*declared)) | ({branch} if branch else set())
    mine = [r for r, names in zip(launches, declared)
            if names & same or (session and r.get("session") == session)]
    if not mine:
        return None
    stem = mine[-1].get("stem")
    ends = [r for r in launches if r.get("stem") == stem and r.get("ends_at") is not None]
    if not ends:
        return None
    newest = ends[-1]
    value = newest["ends_at"]
    try:
        end = parse_end(value)
    except EventError:
        return {"stem": stem, "ends_at": value, "section": newest.get("section"),
                "why": "its end does not parse"}
    if (now or datetime.now(timezone.utc)) < end:
        return None
    return {"stem": stem, "ends_at": value, "section": newest.get("section"),
            "why": "its window has ended"}


def branch_of(root) -> str | None:
    """The branch checked out at `root`; None on a detached HEAD or when git fails."""
    name = _git(Path(root), "rev-parse", "--abbrev-ref", "HEAD")
    return name if name and name != "HEAD" else None


def end_refusal(root, branch: str | None, tool: str, now: datetime | None = None) -> str:
    """The message `tool` prints and stops on when `branch`'s swarm has ended, else ""."""
    e = ended(root, branch, now=now)
    if e is None:
        return ""
    return (f"{tool}: BLOCKED, nothing started: swarm {e['stem']} ends at {e['ends_at']} "
            f"and {e['why']} (launch row of {e.get('section')}); no new review or mutation run "
            "starts after the window end. File the unfinished work as a dated next item:\n"
            "  PYTHONIOENCODING=utf-8 python3 tools/workstream_write.py add-next "
            "data/workstreams/orchestration.md --action \"$(cat -- <file:action>)\" "
            "--done-when \"$(cat -- <file:done_when>)\"")


def launch_time(row: dict) -> str | None:
    """When a launch happened: `at` for source launch, `at_source` for backfill."""
    return row.get("at_source") if row.get("source") == "backfill" else row.get("at")


# ---------------------------------------------------------------- backfill from transcripts
def first_prompt(path: Path):
    """(line number, record, text) of the transcript's first typed prompt, else None."""
    from check_email_block_in_chat import _is_typed_prompt
    from run_metrics import _text_of
    with open(path, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict) or rec.get("type") != "user":
                continue
            msg = rec.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if content is None or not _is_typed_prompt(rec, content):
                continue
            return n, rec, _text_of(content)
    return None


def _first_date(path: Path) -> date | None:
    """Local date of the transcript's first timestamped record."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = rec.get("timestamp") if isinstance(rec, dict) else None
            try:      # a missing or unreadable timestamp ("None", "") raises here too
                d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            except ValueError:
                continue
            return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone().date()
    return None


def _local_date(ts) -> date | None:
    """Local date of one record timestamp; None when it is missing or unreadable."""
    try:      # a missing or unreadable timestamp ("None", "") raises here too
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone().date()


def backfill_launches(root, since: date, project_dir: Path | None = None) -> dict:
    """Launch events from transcripts. With no project_dir, every project folder of this repo:
    the main checkout's and its worktrees', as ask_capture.default_transcript_dirs lists them
    (Grok 2596.F1). A launch is dated by its own prompt's timestamp, not the file's first
    record; a launch prompt with no timestamp is skipped, which fails the command (2596.F2)."""
    if project_dir is None:
        from ask_capture import default_transcript_dirs
        dirs = [Path(d) for d in default_transcript_dirs(Path(root))]
    else:
        dirs = [Path(project_dir)]
    have = {(r.get("stem"), r.get("section"), r.get("session")) for r in read(root, "launch")}
    res = {"project_dirs": [str(d) for d in dirs], "transcripts_read": 0, "launches_found": 0,
           "not_a_launch": 0, "written": 0, "already_present": 0, "unmatched": [], "skipped": []}
    for t in sorted(f for d in dirs for f in d.glob("*.jsonl")):
        fp = first_prompt(t)
        m = LAUNCH_RE.match(fp[2]) if fp else None
        d = _local_date(fp[1].get("timestamp")) if m else _first_date(t)
        if d is not None and d < since:
            continue
        if d is None and not m:
            continue
        res["transcripts_read"] += 1
        stem = stem_of_brief(m.group("brief"), d) if m else None
        if stem is None:
            res["not_a_launch"] += 1
            if m:
                res["unmatched"].append({"transcript": str(t), "line": fp[0],
                                         "reason": f"brief {m.group('brief')} is in no swarm-/overnight- folder"})
            continue
        res["launches_found"] += 1
        n, rec, text = fp
        session = rec.get("sessionId") or t.stem
        key = (stem, m.group("section"), session)
        if key in have:
            res["already_present"] += 1
            continue
        if d is None:   # append would refuse it; one such record must not end the run
            res["skipped"].append({"transcript": str(t), "line": n, "reason": "launch prompt has no timestamp"})
            continue
        append(root, "launch", stem=stem, section=m.group("section"), session=session,
               prompt_sha=prompt_sha(text), source="backfill", transcript=str(t), line=n,
               at_source=rec.get("timestamp"))
        have.add(key)
        res["written"] += 1
    return res


# ---------------------------------------------------------------- rulings from git
def rulings(root, ref: str = "main") -> list:
    """[{ruling, commits}] for every Q id on a `Rulings:` body line of a commit on `ref`."""
    repo = main_checkout(Path(root))
    r = subprocess.run(["git", "-C", str(repo), "log", ref, "--format=%H%x00%B%x1e"],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise EventError(f"git log {ref} failed: {r.stderr.strip()[:200]}")
    by = {}
    for rec in r.stdout.split("\x1e"):
        sha, _, body = rec.strip("\n").partition("\x00")   # the empty tail after the last \x1e has no lines
        for line in body.splitlines():
            if line.startswith("Rulings:"):
                for q in RULING_ID_RE.findall(line[len("Rulings:"):]):
                    if sha not in by.setdefault(q, []):
                        by[q].append(sha)
    return [{"ruling": q, "commits": by[q]} for q in sorted(by, key=lambda q: int(q[1:]))]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("--kind", default=None)
    r.add_argument("--stem", default=None)
    r.add_argument("--json", action="store_true")
    b = sub.add_parser("backfill-launches")
    b.add_argument("--since", required=True)
    b.add_argument("--project-dir", type=Path, default=None)
    b.add_argument("--json", action="store_true")
    g = sub.add_parser("rulings")
    g.add_argument("--ref", default="main")
    g.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "read":
            out = read(a.root, a.kind, a.stem)
        elif a.cmd == "backfill-launches":
            out = backfill_launches(a.root, date.fromisoformat(a.since), a.project_dir)
        else:
            out = rulings(a.root, a.ref)
    except (EventError, ValueError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}))
        return 2
    if a.cmd == "backfill-launches" or a.json:
        print(json.dumps(out, indent=None if a.cmd == "read" else 1))
    else:
        for row in out:
            print(json.dumps(row))
    if a.cmd == "backfill-launches" and out["skipped"]:
        return 1      # a launch it saw and did not write: the run is not complete
    return 0


if __name__ == "__main__":
    sys.exit(main())
