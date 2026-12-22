#!/usr/bin/env python3
"""open_successor.py - open a successor organizer's window, refused while the outgoing org has
written no lesson row and no none row since its takeover (swarm 122026 S4, audit P5).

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
    lane's lesson never counts, and
  * its `swarm` field is the swarm of the file it sits in, and
  * its `at` is not before the org's start: the newest sealed decision_write takeover event
    naming the org, else (the launching org writes no takeover) the earliest launch row of
    the swarm's stem in swarm_events. With neither, the handover is refused.
Both readers are imported, read only: decision_write is a guarded library and this tool never
writes a takeover; swarm_events' launch rows are written by launch_swarm.

USAGE (every value by file, per the brief's value-path line):
  open_successor.py --swarm-dir PATH --outgoing NAME --successor NAME [--dry-run] [--root R]
--swarm-dir is output/swarm-<stem>/, whose prompts/ORG-successor-current.txt is the prompt.
Exit 0 opened (or, with --dry-run, would open: the command is printed); 1 refused; 2 usage.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_write  # noqa: E402  (read only: paths, load_events, record_sealed)
import launch_swarm  # noqa: E402  (window_command, open_window)
import swarm_events  # noqa: E402  (read, launch_time, folder_key, stem_of)
import swarm_lessons_write as slw  # noqa: E402  (path_for, read_rows, validate, is_event)
from vault_paths import main_checkout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
PROMPT_REL = Path("prompts") / "ORG-successor-current.txt"
REF_RE = r"-[0-9a-f]{6}"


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
    """True when `session` is `org` itself or `org` plus '-' and exactly 6 hex digits."""
    return isinstance(session, str) and re.fullmatch(re.escape(org) + f"(?:{REF_RE})?", session) is not None


def start_time(root: Path, stem: str, org: str) -> tuple[datetime | None, str]:
    """(when the org's tenure started, where that came from). The newest sealed takeover event
    naming the org; else the earliest launch row of the stem; else (None, reason)."""
    takeovers = [e for e in decision_write.load_events(decision_write.paths(root)["questions"])
                 if e.get("type") == "takeover" and e.get("org") == org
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
    if not prompt.is_file():
        problems.append(f"{prompt} does not exist")
    problems += handover_problems(root, stem or "", a.outgoing)
    if problems:
        print(json.dumps({"status": "refused", "reasons": problems}, ensure_ascii=False))
        return 1
    cmd = launch_swarm.window_command(root, prompt, name=successor)
    if not a.dry_run:
        launch_swarm.open_window(cmd)
    print(json.dumps({"status": "dry_run" if a.dry_run else "opened", "successor": successor,
                      "command": cmd}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
