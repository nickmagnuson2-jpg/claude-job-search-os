#!/usr/bin/env python3
"""ruling_action_probe.py -- owner rulings older than 24 hours with no linked to-do or pipeline row.

Why: Nick, 2026-12-02 14:30 (data/workstreams/orchestration.md, item 4): "The fact that my 11/21
rulings never turned into any action means: are there better ways to get action?" A ruling was
written down and nothing checked that it became work. This probe is that check. It is read-only
and report-only (exit 0): /standup prints its line, and the swarm org runs it before writing a
run's DECISIONS.md.

What counts as an owner ruling (deterministic, no judgment):
  (a) a numbered ruling: a `RULING Q<n> |` line in data/workstreams/*.md, or a "resolved" event
      in data/run-manifest/questions.jsonl (the decision queue holds only questions for Nick).
      Key: `Q<n>`. Dated by the event's `at`, else by the enclosing clock-stamped heading.
  (b) an un-numbered ruling section: a `## YYYY-MM-DD HH:MM by ...` heading whose title holds
      RULING and names Nick, or a section holding a line that starts with a RULING marker
      (`RULING`, `- RULING`, `- **RULING`) and names Nick. Key: `<file stem>@<YYYY-MM-DD HH:MM>`,
      e.g. `orchestration@2026-12-02 14:22`. Dated by the heading stamp (local time).
  An org ruling (no "Nick" on the heading or the marker line) is not an owner ruling.

What counts as linked: the key appears in a table row (a line starting with `|`) of
data/job-todos.md, any status, or data/job-pipeline.md. A Q key matches as a whole word. So the
way to link a ruling is to put its key in the to-do's Notes, e.g.
  todo_write.py add "<task>" High 2026-12-04 "ruling orchestration@2026-12-02 14:22"

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/ruling_action_probe.py --repo-root . [--json]
      [--since YYYY-MM-DD[THH:MM]] [--now ISO]  (--now is for tests)

Output (text): first line `rulings without action: N (last 14 days: M; linked L; fresh F)`,
then one line per unlinked ruling, newest first.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("America/Los_Angeles")  # workstream_write stamps headings from local `date`
AGE = timedelta(hours=24)
RECENT = timedelta(days=14)

WORKSTREAMS_REL = Path("data/workstreams")
TODOS_REL = Path("data/job-todos.md")
PIPELINE_REL = Path("data/job-pipeline.md")
QUESTIONS_REL = Path("data/run-manifest/questions.jsonl")  # same file decision_write.QUESTIONS_REL names

HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) by\b(.*)$")
Q_LINE = re.compile(r"^RULING (Q\d+) \|")
MARKER = re.compile(r"^(?:- )?\**RULING")
OWNER = re.compile(r"\bNick\b")


def parse_stamp(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M").replace(tzinfo=LOCAL_TZ)


def parse_when(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=LOCAL_TZ)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError):
        return ""


def workstream_rulings(root: Path) -> list[dict]:
    """Every owner ruling in data/workstreams/*.md, as {key, at, file, line, text}."""
    found: list[dict] = []
    folder = root / WORKSTREAMS_REL
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.md")):
        stem = path.stem
        rel = (WORKSTREAMS_REL / path.name).as_posix()
        stamp = None
        section_seen: set[str] = set()
        fenced = False
        for n, line in enumerate(read(path).splitlines(), 1):
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            h = HEADING.match(line)
            if h:
                stamp = h.group(1)
                title = h.group(2)
                if "RULING" in title and OWNER.search(title):
                    key = f"{stem}@{stamp}"
                    section_seen.add(key)
                    found.append({"key": key, "at": parse_stamp(stamp), "file": rel,
                                  "line": n, "text": line.strip()})
                continue
            q = Q_LINE.match(line)
            if q:
                found.append({"key": q.group(1), "at": parse_stamp(stamp) if stamp else None,
                              "file": rel, "line": n, "text": line.strip()})
                continue
            if stamp and MARKER.match(line.lstrip()) and OWNER.search(line):
                key = f"{stem}@{stamp}"
                if key not in section_seen:
                    section_seen.add(key)
                    found.append({"key": key, "at": parse_stamp(stamp), "file": rel,
                                  "line": n, "text": line.strip()})
    return found


def queue_rulings(root: Path) -> list[dict]:
    """Resolved events in the decision queue: each is a ruling Nick gave."""
    found = []
    for n, raw in enumerate(read(root / QUESTIONS_REL).splitlines(), 1):
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "resolved" or not ev.get("id"):
            continue
        at = None
        if ev.get("at"):
            try:
                at = parse_when(ev["at"])
            except ValueError:
                at = None
        found.append({"key": str(ev["id"]), "at": at, "file": str(QUESTIONS_REL), "line": n,
                      "text": f"resolved {ev['id']} option {ev.get('option', '?')}"})
    return found


def merge(rows: list[dict]) -> list[dict]:
    """One row per key. The queue event's `at` wins over a heading stamp (it is the answer time)."""
    by_key: dict[str, dict] = {}
    for r in rows:
        cur = by_key.get(r["key"])
        if cur is None:
            by_key[r["key"]] = r
        elif r["file"] == str(QUESTIONS_REL) and r["at"] is not None:
            by_key[r["key"]] = {**cur, "at": r["at"]}
        elif cur["at"] is None and r["at"] is not None:
            by_key[r["key"]] = {**cur, "at": r["at"]}
    return list(by_key.values())


def action_rows(root: Path) -> list[str]:
    rows = []
    for rel in (TODOS_REL, PIPELINE_REL):
        rows += [ln for ln in read(root / rel).splitlines() if ln.lstrip().startswith("|")]
    return rows


def is_linked(key: str, rows: list[str]) -> bool:
    if re.fullmatch(r"Q\d+", key):
        pat = re.compile(rf"\b{key}\b")
        return any(pat.search(r) for r in rows)
    return any(key in r for r in rows)


def probe(root: Path, now: datetime | None = None, since: str | None = None) -> dict:
    now = now or datetime.now(LOCAL_TZ)
    floor = parse_when(since) if since else None
    rulings = merge(workstream_rulings(root) + queue_rulings(root))
    rows = action_rows(root)
    linked, unlinked, fresh = [], [], []
    for r in rulings:
        if floor and r["at"] is not None and r["at"] < floor:
            continue
        out = {**r, "at": r["at"].isoformat() if r["at"] else None}
        if is_linked(r["key"], rows):
            linked.append(out)
        elif r["at"] is not None and now - r["at"] < AGE:
            fresh.append(out)
        else:
            out["recent"] = r["at"] is not None and now - r["at"] <= RECENT
            unlinked.append(out)
    unlinked.sort(key=lambda r: r["at"] or "", reverse=True)
    return {
        "now": now.isoformat(),
        "since": since,
        "unlinked_count": len(unlinked),
        "unlinked_recent_count": sum(1 for r in unlinked if r["recent"]),
        "linked_count": len(linked),
        "fresh_count": len(fresh),
        "unlinked": unlinked,
        "linked": linked,
        "fresh": fresh,
    }


def summary_line(out: dict) -> str:
    return (f"rulings without action: {out['unlinked_count']} "
            f"(last 14 days: {out['unlinked_recent_count']}; linked {out['linked_count']}; "
            f"fresh {out['fresh_count']})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--since", default=None)
    ap.add_argument("--now", default=None, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    now = parse_when(a.now) if a.now else None
    out = probe(Path(a.repo_root), now=now, since=a.since)
    if a.json:
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return 0
    print(summary_line(out))
    for r in out["unlinked"]:
        print(f"  {r['key']} | {r['file']}:{r['line']} | {r['text'][:120]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
