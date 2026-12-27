#!/usr/bin/env python3
"""open_successor.py - open a successor organizer's window, refused while the outgoing org has
written no lesson row and no none row since its takeover (swarm 122026 S4, audit P5), and
report it open only once the successor has answered its prompt (swarm 122626 S4).

WHY. Organizers -30 to -44 handed over without saving one lesson row; 16 lessons were found
only by reading 745 log lines (output/swarm-121326/audit/REPORT.md:45). The step was a line in
the successor prompt, and 15 consecutive organizers skipped it (REPORT.md:57). A handover is
the point where the outgoing org's lessons are lost, so the check sits here, in one function,
handover_problems; tools/brief_write.py's Organizer change imports it and keeps no copy.

THE CHECK. A row of output/lessons-<swarm>/lessons.jsonl counts when
  * swarm_lessons_write.validate accepts it (the one writer's schema: a none row counts once
    `none` is one of its KINDS, and only with its required reason),
  * its `session` is the outgoing org's name, or that name plus "-" and a 6-hex ref (the
    rule 6 '<session>-<ref>' form; org dispatch of 2026-12-20, Codex 3320.F2), so another
    lane's lesson never counts; names compare without case, since swarm_lessons_write stores
    only lowercase ones, and
  * its `swarm` field is the swarm of the file it sits in, and
  * its `at` is not before the org's start: the newest sealed decision_write takeover event
    naming the org, else (the launching org writes no takeover) the earliest launch row of
    the swarm's stem in swarm_events. With neither, the handover is refused.
Both readers are imported, read only: decision_write is a guarded library and this tool never
writes a takeover; swarm_events' launch rows are written by launch_swarm.

THE OPENING. Some windows opened in December 2026 never started with their prompt: they left no
transcript, or got no prompt and still answered another session's message.
So `running` asks for the process, the prompt in its transcript and an answer after it. The tool
waits up to WAIT_S for that, then writes one `opening` row through swarm_events.append, open or
not open. A prompt that does not contain the successor's name is refused: an old
ORG-successor-current.txt was launched under a new name on 2026-12-26.

USAGE (every value by file, per the brief's value-path line):
  open_successor.py --swarm-dir PATH --outgoing NAME --successor NAME [--dry-run] [--root R]
--swarm-dir is output/swarm-<stem>/, whose prompts/ORG-successor-current.txt is the prompt.
Exit 0 open (or, with --dry-run, would open: the command is printed); 1 refused, not open, or
open with no row written; 2 usage.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_write  # noqa: E402  (read only: paths, load_events, record_sealed)
import launch_swarm  # noqa: E402  (window_command, open_window)
import swarm_events  # noqa: E402  (read, launch_time, folder_key, stem_of)
import swarm_lessons_write as slw  # noqa: E402  (path_for, read_rows, validate, is_event)
from hook_runtime import claude_project_dir  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
PROMPT_REL = Path("prompts") / "ORG-successor-current.txt"
REF_RE = r"-[0-9a-f]{6}"
WAIT_S = 120        # nearly every measured successor answered within about a minute
POLL_S = 2


def _ts(value) -> datetime | None:
    """An aware datetime from an ISO string, else None (a naive or unparsable time never counts)."""
    try:
        t = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def lessons_swarm(stem: str) -> str | None:
    """The lessons folder suffix of a swarm stem: '122026' -> '1220', '122026b' -> '1220b'."""
    if swarm_events.parse_stem(stem) is None:
        return None
    return stem[:4] + stem[6:]


def is_orgs_session(session, org: str) -> bool:
    """True when `session` is `org` itself, in any case, or `org` plus '-' and exactly 6 hex digits."""
    return isinstance(session, str) and re.fullmatch(
        f"(?i:{re.escape(org)})(?:{REF_RE})?", session) is not None


def start_time(root: Path, stem: str, org: str) -> tuple[datetime | None, str]:
    """(when the org's tenure started, where that came from). The newest sealed takeover event
    naming the org; else the earliest launch row of the stem; else (None, reason)."""
    takeovers = [e for e in decision_write.load_events(decision_write.paths(root)["questions"])
                 if e.get("type") == "takeover" and str(e.get("org")).lower() == org.lower()
                 and decision_write.record_sealed(e) and _ts(e.get("at"))]
    if takeovers:
        return max(_ts(e["at"]) for e in takeovers), "takeover"
    launches = [t for t in (_ts(swarm_events.launch_time(r))
                            for r in swarm_events.read(root, "launch", stem)) if t]
    if launches:
        return min(launches), "launch"
    return None, f"no takeover event names {org!r} and swarm {stem!r} has no launch row"


def fix_commands(swarm: str, org: str) -> list[str]:
    """The two commands that let the handover go, every value in the by-file form."""
    base = ('PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py add --swarm "$(cat -- <file:mmdd>)" '
            '--session "$(cat -- <file:session>)"-"$(cat -- <file:ref>)"')
    return [f'{base} --kind "$(cat -- <file:kind>)" --lesson "$(cat -- <file:text>)"',
            f'{base} --kind none --lesson "$(cat -- <file:reason>)"']


def _counts_from(at, start: datetime) -> bool:
    t = _ts(at)
    return t is not None and t >= start


def handover_problems(root: Path, stem: str, org: str) -> list[str]:
    """Every reason the outgoing org `org` of swarm `stem` may not hand over; [] lets it go."""
    org = (org or "").strip()
    if not org:
        return ["no outgoing org named"]
    swarm = lessons_swarm(stem or "")
    if swarm is None:
        return [f"{stem!r} is not a swarm stem like 122026"]
    # The takeover queue and the lessons file are gitignored data of the MAIN checkout; a linked
    # worktree root (a brief or a tool run from one) reads them there (Codex r1 F1).
    root = main_checkout(Path(root))
    try:
        start, source = start_time(root, stem, org)
    except decision_write.Refusal as exc:
        return [f"the decision queue cannot be read: {exc}"]
    if start is None:
        return [source]
    rows = slw.read_rows(slw.path_for(root, swarm))
    mine = [r for _, r in rows
            if isinstance(r, dict) and not slw.is_event(r) and not slw.validate(r)
            and r.get("swarm") == swarm                     # a mislabeled row never counts (Codex r1 F2)
            and is_orgs_session(r.get("session"), org)
            and _counts_from(r.get("at"), start)]
    if mine:
        return []
    return [f"{org!r} wrote no lesson row and no none row to output/lessons-{swarm}/lessons.jsonl "
            f"since its {source} at {start.isoformat()}, under the session {org}-<6-hex ref>; write one of:", *fix_commands(swarm, org)]


def stem_of_dir(swarm_dir: Path) -> str | None:
    k = swarm_events.folder_key(Path(swarm_dir).name, datetime.now().astimezone().date())
    return swarm_events.stem_of(k) if k else None


def names(prompt: str, successor: str) -> bool:
    """True when the prompt contains the successor's whole name: org-1 is not in org-15 or org-1-2."""
    return re.search(rf"(?<![\w-]){re.escape(successor)}(?![\w-])", prompt, re.I) is not None


def answered(transcript: Path, prompt: str) -> str | None:
    """None when the transcript holds `prompt` as a user message and the model's answer after it,
    else what is missing. An API error written as an answer is none."""
    if not transcript.is_file():
        return "it has no transcript"
    seen = False
    with transcript.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:        # the last line can be half written
                continue
            if not isinstance(rec, dict) or not isinstance(rec.get("message"), dict):
                continue
            if rec.get("type") == "user" and not seen:
                content = rec["message"].get("content")
                texts = [content] if isinstance(content, str) else [
                    b.get("text") for b in content or [] if isinstance(b, dict)]
                seen = any(isinstance(t, str) and t.strip() == prompt.strip() for t in texts)
            elif rec.get("type") == "assistant" and seen and not rec.get("isApiErrorMessage"):
                return None
    return "it has not answered its prompt" if seen else "its prompt is not in its transcript"


def process_runs(session: str) -> bool:
    """True when a claude process was started with this session id."""
    r = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, timeout=20)
    return any(re.match(rf"(?:\S*/)?claude .*--session-id {re.escape(session)}(?:\s|$)", line)
               for line in r.stdout.splitlines())


def running(root: Path, session: str, prompt: str) -> str | None:
    """THE definition of a running successor: None when it runs, else why it does not count."""
    try:
        if not process_runs(session):
            return "no process runs with its session id"
        return answered(claude_project_dir(root) / f"{session}.jsonl", prompt)
    except (OSError, subprocess.SubprocessError) as exc:      # one failed look must not end the wait
        return f"it could not be checked ({type(exc).__name__}: {exc})"


def open_and_wait(root: Path, prompt_path: Path, prompt: str, successor: str, session: str) -> tuple[str | None, int]:
    """Open the window and wait until its session runs: (None or why it is not open, seconds)."""
    began = time.monotonic()
    try:
        launch_swarm.open_window(
            launch_swarm.window_command(root, prompt_path, session=session, name=successor))
    except (OSError, subprocess.SubprocessError) as exc:
        return f"no window: {type(exc).__name__}: {exc}", round(time.monotonic() - began)
    while (why := running(root, session, prompt)) and time.monotonic() - began < WAIT_S:
        launch_swarm.pause(POLL_S)
    return why, round(time.monotonic() - began)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Open a successor org window after the lesson check.")
    ap.add_argument("--swarm-dir", required=True)
    ap.add_argument("--outgoing", required=True)
    ap.add_argument("--successor", required=True)
    ap.add_argument("--root", default=None, help="a checkout of the repo; its main checkout is read (default: the main checkout of this tool's)")
    ap.add_argument("--dry-run", action="store_true", help="print the command, open nothing")
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else main_checkout(REPO_ROOT)
    swarm_dir = root / a.swarm_dir      # an absolute --swarm-dir replaces root (pathlib join)
    stem = stem_of_dir(swarm_dir)
    successor = a.successor.strip()
    problems = [] if stem else [f"{swarm_dir.name!r} is not a swarm folder"]
    if not successor or not re.fullmatch(r"[A-Za-z0-9._-]+", successor):
        problems.append(f"successor name {successor!r} must be letters, digits, '.', '_' or '-'")
    prompt = swarm_dir / PROMPT_REL
    text = prompt.read_text(encoding="utf-8") if prompt.is_file() else None
    if text is None:
        problems.append(f"{prompt} does not exist")
    elif successor and not names(text, successor):
        problems.append(f"{prompt} does not contain the name {successor}: it may be the prompt of an "
                        f"earlier handover. If it is the right one, add the line: You are {successor}")
    problems += handover_problems(root, stem or "", a.outgoing)
    if problems:
        print(json.dumps({"status": "refused", "reasons": problems}, ensure_ascii=False))
        return 1
    if a.dry_run:
        print(json.dumps({"status": "dry_run", "successor": successor, "command":
                          launch_swarm.window_command(root, prompt, name=successor)}, ensure_ascii=False))
        return 0
    session = str(uuid.uuid4())
    why, waited = open_and_wait(root, prompt, text, successor, session)
    out = {"status": "not open" if why else "open", "successor": successor, "session": session,
           "waited_s": waited, **({"why": why, "next": "look at its window before you open another"} if why else {})}
    try:
        swarm_events.append(root, "opening", stem=stem, outgoing=a.outgoing.strip(), successor=successor,
                            session=session, prompt_sha=swarm_events.prompt_sha(text),
                            prompt_path=str(prompt), result=out["status"], waited_s=waited,
                            **({"why": why} if why else {}))
    except (OSError, swarm_events.EventError) as exc:
        out["row_not_written"] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(out, ensure_ascii=False))
    return 1 if why or "row_not_written" in out else 0


if __name__ == "__main__":
    sys.exit(main())
