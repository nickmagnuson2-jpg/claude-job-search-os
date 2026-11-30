#!/usr/bin/env python3
"""learning_ledger.py -- one record shape across every lane the learning loop captures into.

THE PROBLEM. The loop captured into five stores in four formats (a sixth, the rulings lane,
was added 2026-11-29), and only ONE of the first five has a drain that runs without a human:

    lane                     format                          auto-detector   drain
    memory/feedback_*.md     YAML frontmatter                none            scan_promotion_candidates.py
    memory/friction-log.md   | Date | Surface | Nature | ... |  YES (hook)   ladder in friction_log.py
    memory/lessons.md S1     | # | Pattern | Rule | Date |    none           none
    memory/lessons.md S2     | Pattern | Rule | Occ | Prom |  none           documented, no scanner
    anti-pattern-tracker.md  ### heading + **Status:**       none           read by prep, no ladder
    run-manifest/questions.jsonl  sealed JSON events         YES (resolve)  close-candidate
                             (the rulings lane, S6 2026-11-29: a correction's one-line why)
    output/lessons-*/        numbered/bold markdown items    none           memory_write.py
                             + lessons.jsonl (swarm_lessons_write.py)       bump-from-lessons
                             (the swarm-lessons lane, S6 2026-11-29b: 0 readers before it)

A LANE WHOSE SOURCE IS MISSING IS REPORTED ABSENT, never dropped (S6, 2026-11-29b). Measured:
run from a worktree, --summary printed 2 lanes where the main checkout printed 6, because
data/, memory/ and coaching/ are gitignored and a missing file read as an empty lane.

So "is this the 2nd fire?" -- the question the whole loop turns on -- can only be answered
for two of the five, and "what is due for promotion across everything" cannot be answered at
all. A rule at 2 fires in lessons.md is invisible to the only scanner that exists.

WHAT THIS DOES, AND DELIBERATELY DOES NOT DO. It NORMALIZES; it does not migrate. Every file
keeps its own format, its own writers, and its own history -- nothing is reformatted and
nothing is lost. This reads all six and yields one record shape:

    {lane, ref, what, when, occurrences, disposition, evidence}

WHY NOT CONVERT EVERYTHING TO JSON. Because the format was never the defect. The friction
lane closes its loop end to end and its store is a markdown table; what makes it work is
that `friction_log.py` owns the writes. The four broken lanes are broken because nothing
writes to them automatically, not because they are markdown. And the corpus is consulted by
`grep` -- moving 514 rules into JSON would break the one retrieval mechanism it actually has,
to fix a problem it does not have.

Exit codes:
    0  read every lane it could find (a lane with no source is listed as absent)
    1  bad usage
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning_state as ls  # noqa: E402  the one definition of due (Nick, 2026-11-22)

DISPOSITION_OPEN = "open"
DISPOSITION_DONE = "promoted"
DISPOSITION_TERMINAL = "terminal"


def _row_cells(line: str) -> list[str]:
    """Split a markdown table row into cells. Returns [] for separators and non-rows."""
    s = line.strip()
    if not s.startswith("|"):
        return []
    cells = [c.strip() for c in s.strip("|").split("|")]
    if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
        return []  # the |---|---| separator
    return cells


def _int(value: str, default: int = 1) -> int:
    m = re.search(r"\d+", value or "")
    return int(m.group(0)) if m else default


def _disposition(value: str) -> str:
    """Only `yes`/`promoted` closes a record.

    `partial` deliberately stays OPEN and needs no branch of its own: half-landed
    enforcement is unfinished work, and counting it as done retires the rule from the
    backlog while the other half of the surface is still ungated. An earlier version had an
    explicit `partial` branch returning the same value, which was dead code pretending to be
    a decision -- the intent belongs in this docstring, not in an unreachable line.
    """
    v = (value or "").strip().lower()
    if v.startswith("yes") or v.startswith("promoted"):
        return DISPOSITION_DONE
    return DISPOSITION_OPEN


LESSON_ITEM_RE = re.compile(r"^(?:\d+\.\s+|- \*\*)")
RULE_NAME_RE = re.compile(r"\b((?:feedback|reference|project|user)_[a-z0-9_]+?)(?:\.md)?\b")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def exact_rule_match(text: str, memory_dir: Path) -> tuple[str, str | None]:
    """THE lesson-to-rule exact match (S6, 2026-11-29b; Nick's E2 ruling: automatic bumps for
    exact matches only). ("exact", "<file>.md") when the text names exactly one rule file that
    exists in memory_dir; ("ambiguous", None) when it names two or more existing rules, because
    a lesson that compares rules is not a fire of either one; ("none", None) otherwise. A name
    with no matching file is not a match: keyword or family similarity never counts (the 11-28
    measure put family matches at about 60% right). The bump path imports this function."""
    if not memory_dir.is_dir():
        return "none", None
    named = []
    for m in RULE_NAME_RE.finditer(text or ""):
        f = f"{m.group(1)}.md"
        if f not in named and (memory_dir / f).is_file():
            named.append(f)
    if len(named) == 1:
        return "exact", named[0]
    return ("ambiguous", None) if named else ("none", None)


def _lesson_items(text: str) -> list[str]:
    """Top-level numbered items and `- **bold**` bullets, each with its indented continuation
    lines, outside any section whose heading says Inventory (those list branches, not lessons)."""
    items, current, skip = [], None, False
    for line in text.splitlines():
        if line.startswith("#"):
            skip = "inventory" in line.lower()
            current = None
            continue
        if skip:
            continue
        if LESSON_ITEM_RE.match(line):
            current = [line.strip()]
            items.append(current)
        elif current is not None and line.strip() and line[:1].isspace():
            current.append(line.strip())
        else:
            current = None
    return [" ".join(i) for i in items]


def _folder_date(folder: str, f: Path) -> str:
    import datetime as _dt
    fm = re.fullmatch(r"lessons-(\d{2})(\d{2})[a-z]?", folder)
    if not fm:
        return ""
    year = _dt.datetime.fromtimestamp(f.stat().st_mtime, _dt.timezone.utc).year
    try:
        return _dt.date(year, int(fm.group(1)), int(fm.group(2))).isoformat()
    except ValueError:
        return ""


def read_swarm_lessons(repo_root: Path, memory_dir: Path) -> list[dict]:
    """The swarm-lessons lane. Two sources under output/lessons-*/: the markdown files sessions
    wrote by hand (read-only adapter; nothing is reformatted), and lessons.jsonl, written only
    by swarm_lessons_write.py. A lesson is never due itself: it is a fire of the rule it names,
    and due stays learning_state's verdict on that rule. `rule`/`match` carry exact_rule_match."""
    import swarm_lessons_write as sw
    out = []
    for d in sorted((repo_root / "output").glob("lessons-*")):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.md")):
            text = f.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^Last updated:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
            # No "Last updated" line (51 of 79 named-rule lessons, 11-29b): the run date is the
            # folder's MMDD with the year of the file's mtime. Not the file's first date, which can
            # be a cited rule's origin date (Fable r1 F9). No MMDD in the name: no date.
            when = m.group(1) if m else _folder_date(d.name, f)
            rel = f.relative_to(repo_root).as_posix()
            for n, item in enumerate(_lesson_items(text), 1):
                match, rule = exact_rule_match(item, memory_dir)
                out.append({"lane": "swarm-lessons", "ref": f"{rel}#{n}", "what": item[:400],
                            "when": when, "occurrences": 1, "disposition": DISPOSITION_OPEN,
                            "due": False, "rule": rule, "match": match,
                            "evidence": f"exact: {rule}" if rule else f"rule match: {match}"})
        j = d / "lessons.jsonl"
        if not j.is_file():
            continue
        rel = j.relative_to(repo_root).as_posix()
        for n, line in enumerate(j.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                bad = sw.validate(row)   # the writer's own schema check, not a second one
                if bad:
                    raise ValueError("; ".join(bad))
            except ValueError as exc:
                out.append({"lane": "swarm-lessons", "ref": f"{rel}:{n}", "what": line[:200],
                            "when": "", "occurrences": 0, "disposition": DISPOSITION_OPEN,
                            "due": False, "rule": None, "match": "none",
                            "evidence": f"row defect: {exc}; run swarm_lessons_write.py check"})
                continue
            named = row.get("rule") or ""
            match, rule = exact_rule_match(f"{named} {'' if named else row['lesson']}", memory_dir)
            dm = DATE_RE.search(str(row.get("at") or ""))
            out.append({"lane": "swarm-lessons", "ref": f"{rel}:{n}", "what": str(row["lesson"])[:400],
                        "when": dm.group(1) if dm else "", "occurrences": 1,
                        "disposition": DISPOSITION_OPEN, "due": False, "rule": rule,
                        "match": match,
                        "evidence": f"exact: {rule}" if rule else f"rule match: {match}"})
    return out


def read_memory(memory_dir: Path) -> list[dict]:
    """Every memory record, from learning_state.iter_records (the population the scanner
    reads too), judged by learning_state.memory_state. A record whose frontmatter does not
    parse stays open and is never due; its defect is the evidence."""
    out = []
    for rec in ls.iter_records(memory_dir):
        if rec.fields is None:
            out.append({"lane": "memory", "ref": rec.path.name, "what": rec.path.stem,
                        "when": "", "occurrences": 0, "disposition": DISPOSITION_OPEN,
                        "due": False, "evidence": f"frontmatter defect: {rec.defect.code}"})
        else:
            out.append(_memory_record(rec.path, rec.fields, memory_dir))
    return out


def _memory_record(path: Path, fields: dict, memory_dir: Path) -> dict:
    st = ls.memory_state(fields, memory_dir=memory_dir)
    disp = (DISPOSITION_TERMINAL if st.terminal
            else DISPOSITION_OPEN if ls.in_backlog(st.disposition)
            else DISPOSITION_DONE)
    occ = ls._count(fields.get("occurrences"))
    return {
        "lane": "memory", "ref": path.name,
        "what": str(fields.get("description") or path.stem),
        "when": str(fields.get("last_cited") or ""),
        "occurrences": occ if occ is not None else 0,
        "disposition": disp, "due": st.due == "due",
        "evidence": str(fields.get("reopen_gate") or ""),
    }


def read_lessons(path: Path) -> list[dict]:
    """Both sections. Section 1 has no occurrence column, so it counts as 1 -- stated, not
    silently defaulted, because a lane that cannot express a repeat can never trip a gate."""
    if not path.is_file():
        return []
    out = []
    section = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## Section 1"):
            section = 1
            continue
        if line.startswith("## Section 2"):
            section = 2
            continue
        if section is None:
            continue
        if section == 2:
            # learning_state.parse_lessons_row is the one Section 2 row reader (Grok s1 F4:
            # _row_cells' strip("|") turned "...|| " into five cells and a due row). A row it
            # cannot read is a record with that defect, never due, never dropped.
            row, defect = ls.parse_lessons_row(line)
            if row is not None:
                out.append({"lane": "lessons-2", "ref": f"lessons.md:{row[4]}",
                            "what": row[0][:200], "when": row[4],
                            "occurrences": _int(row[2]),
                            "disposition": _disposition(row[3]),
                            "due": ls.lessons_state(row)[1] == "due",
                            "evidence": row[1][:200]})
            elif defect is not None:
                out.append({"lane": "lessons-2", "ref": f"lessons.md:{line.strip()[:40]}",
                            "what": line.strip()[:200], "when": "", "occurrences": 0,
                            "disposition": DISPOSITION_OPEN, "due": False,
                            "evidence": f"row defect: {defect}"})
            continue
        cells = _row_cells(line)
        if not cells:
            continue
        if section == 1 and len(cells) >= 4:
            if cells[0].lower().startswith("#"):
                continue
            out.append({"lane": "lessons-1", "ref": f"lessons.md#{cells[0]}",
                        "what": cells[1], "when": cells[3], "occurrences": 1,
                        "disposition": DISPOSITION_OPEN, "due": False,
                        "evidence": "Section 1 has no occurrence column"})
    return out


def read_friction(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        cells = _row_cells(line)
        if len(cells) < 6 or cells[0].lower() == "date":
            continue
        # The Promotion column here is NOT a done/not-done flag. It records which LADDER
        # RUNG the row reached: "-" (nothing demanded), "memory (do now)" at the 2nd fire,
        # "script-patch (mandatory)" at the 3rd. Live values, 2026-08-25: 170 / 54 / 79.
        # So a rung is a DEMAND, and this lane has no field anywhere recording whether the
        # demand was met -- 79 rows say a script patch is mandatory and not one of them can
        # say whether it was written. The lane closes its detection loop and not its drain.
        # Due is learning_state.friction_state on the Kind, Fix and Occurrences cells (the
        # RESOLVED marker closes a row; a block-as-designed or harness kind never counts),
        # not the rung: on 2026-11-25 the rung read 413 due where friction_state read 300.
        rung = cells[5].strip()
        kind = cells[6] if len(cells) > 6 else ""
        state = ls.friction_state(kind, cells[3], cells[4])
        disp = {"resolved": "resolved", "not_counting": "no-action-needed"}.get(
            state, DISPOSITION_OPEN)
        out.append({"lane": "friction", "ref": f"{cells[1]}:{cells[0]}",
                    "what": cells[2][:200], "when": cells[0],
                    "occurrences": _int(cells[4]),
                    "disposition": disp, "due": state == "due",
                    "evidence": f"state: {state}; rung: {rung or '-'}"})
    return out


def read_antipatterns(path: Path) -> list[dict]:
    """### heading + **Status:** blocks. No occurrence column exists, so every entry reads
    as 1 and this lane can never trip a count gate -- which is the finding, not a gap to
    paper over with a guess."""
    if not path.is_file():
        return []
    out, current, resolved = [], None, False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## "):
            resolved = "resolved" in line.lower()
            continue
        if line.startswith("### "):
            current = line[4:].strip()
            out.append({"lane": "anti-pattern", "ref": current[:80], "what": current[:200],
                        "when": "", "occurrences": 1,
                        "disposition": DISPOSITION_DONE if resolved else DISPOSITION_OPEN,
                        "due": False, "evidence": "no occurrence column in this lane"})
        elif current and line.startswith("**Status:**") and out:
            out[-1]["evidence"] = line.replace("**Status:**", "").strip()[:200]
    return out


def read_rulings(repo_root: Path) -> list[dict]:
    """The sixth lane (S6, 2026-11-29): Nick's corrections in the decision queue. Before it, a
    ruling that overturned the organizer's prediction reached no learning lane at all
    (`grep -c questions.jsonl` on this file read 0 on 2026-11-28).

    Read through decision_write, from the MAIN checkout (a worktree reads the live queue, as
    every decision_write command does). One record per correction or new-direction ruling:
      - with a why on the resolved event (the one-line why resolve now demands; the event is the
        candidate): due until a candidate-closed event says where the rule went, then promoted;
      - without one (resolved before the why existed): listed, never due, because there is no
        why to turn into a rule and inventing one would be a guess.
    Agreements and amendments are not records: they confirm the prediction, nothing to learn.
    No main checkout or no queue file is an empty lane, not an error; a queue line that does
    not parse is one defect record, never due."""
    import decision_write as dw
    try:
        p = dw.paths(dw.resolve_main(repo_root))
    except dw.Refusal:
        return []
    if not p["questions"].is_file():
        return []
    events, problems = dw.read_lines(p["questions"])
    if problems:
        return [{"lane": "rulings", "ref": "questions.jsonl", "what": problems[0], "when": "",
                 "occurrences": 0, "disposition": DISPOSITION_OPEN, "due": False,
                 "evidence": "queue defect: a line that does not parse; run decision_write.py check"}]
    cands = {c["id"]: c for c in dw.rule_candidates(events)}
    out = []
    for e in events:
        if e.get("type") != "resolved" or e.get("outcome") not in dw.CORRECTING:
            continue
        c = cands.get(e["id"])
        base = {"lane": "rulings", "ref": f"questions.jsonl:{e['id']}", "when": e.get("at") or "",
                "occurrences": 1}
        if c is None:
            out.append(dict(base, what=e.get("reason") or e["id"], disposition=DISPOSITION_OPEN,
                            due=False, evidence=f"{e['outcome']} to option {e.get('option')}; "
                                                "no why recorded (resolved before the why field)"))
        elif c["closed"]:
            out.append(dict(base, what=c["why"], disposition=DISPOSITION_DONE, due=False,
                            evidence=f"rule went to {c['to']}"))
        else:
            out.append(dict(base, what=c["why"], disposition=DISPOSITION_OPEN, due=True,
                            evidence=f"{e['outcome']}: ruled {c['option']}, predicted "
                                     f"{c['predicted']} ({c['owner']}, {c['class']})"))
    return out


ALL_LANES = ("memory", "lessons-1", "lessons-2", "friction", "anti-pattern", "rulings",
             "swarm-lessons")


def absent_lanes(repo_root: Path, memory_dir: Path) -> list[str]:
    """The lanes whose source does not exist from here. Each is named, never dropped silently."""
    import decision_write as dw
    out = []
    if not memory_dir.is_dir():
        out.append("memory")
    if not (repo_root / "memory" / "lessons.md").is_file():
        out += ["lessons-1", "lessons-2"]
    if not (repo_root / "memory" / "friction-log.md").is_file():
        out.append("friction")
    if not (repo_root / "coaching" / "anti-pattern-tracker.md").is_file():
        out.append("anti-pattern")
    if not any(d.is_dir() for d in (repo_root / "output").glob("lessons-*")):
        out.append("swarm-lessons")
    try:
        if not dw.paths(dw.resolve_main(repo_root))["questions"].is_file():
            out.append("rulings")
    except dw.Refusal:
        out.append("rulings")
    return out


def collect(repo_root: Path, memory_dir: Path) -> dict:
    records = ((read_memory(memory_dir) if memory_dir.is_dir() else [])
               + read_lessons(repo_root / "memory" / "lessons.md")
               + read_friction(repo_root / "memory" / "friction-log.md")
               + read_antipatterns(repo_root / "coaching" / "anti-pattern-tracker.md")
               + read_rulings(repo_root)
               + read_swarm_lessons(repo_root, memory_dir))
    lanes: dict[str, dict] = {}
    for r in records:
        s = lanes.setdefault(r["lane"], {"records": 0, "open": 0, "due": 0, "promoted": 0,
                                         "terminal": 0})
        s["records"] += 1
        s[r["disposition"]] = s.get(r["disposition"], 0) + 1
        # "due" is each lane reader's learning_state verdict; nothing is re-derived here.
        if r["due"]:
            s["due"] += 1
    absent = absent_lanes(repo_root, memory_dir)
    # A lane whose source exists but holds no records prints a zero row, so "present and empty"
    # never looks like "never read" (Fable r1 F5).
    for lane in ALL_LANES:
        if lane not in absent:
            lanes.setdefault(lane, {"records": 0, "open": 0, "due": 0, "promoted": 0,
                                    "terminal": 0})
    return {"total": len(records), "lanes": lanes, "records": records,
            "due_total": sum(v["due"] for v in lanes.values()), "absent": absent}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--memory-dir", required=True, type=Path)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--due", action="store_true", help="list only the records learning_state calls due")
    ap.add_argument("--summary", action="store_true",
                    help="with --json: the per-lane counts and due_total only, no records "
                         "(what standup_collect reads)")
    args = ap.parse_args(argv)

    report = collect(args.repo_root, args.memory_dir)

    if args.json and args.summary:
        print(json.dumps({k: report[k] for k in ("total", "lanes", "due_total", "absent")},
                         indent=2))
    elif args.json:
        print(json.dumps(report, indent=2))
    elif args.due:
        for r in report["records"]:
            if r["due"]:
                print(f"{r['occurrences']:>3}  {r['lane']:<12} {r['ref'][:44]:<46} {r['what'][:60]}")
    else:
        print(f"{'lane':<14}{'records':>9}{'open':>7}{'due':>6}{'promoted':>10}{'terminal':>10}")
        for lane, s in sorted(report["lanes"].items()):
            print(f"{lane:<14}{s['records']:>9}{s.get('open',0):>7}{s['due']:>6}"
                  f"{s.get('promoted',0):>10}{s.get('terminal',0):>10}")
        for lane in report["absent"]:
            print(f"{lane:<14}{'absent: no source from ' + str(args.repo_root):>9}")
        print(f"{'TOTAL':<14}{report['total']:>9}{'':>7}{report['due_total']:>6}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
