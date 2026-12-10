#!/usr/bin/env python3
"""role_decision_write.py - the daily apply/skip/outreach table and its one writer.

Each morning /standup runs `table`: one numbered table of every role waiting in the role
queue, with its source and fit lines. The owner marks rows apply, skip or outreach in his
own words (ruling 2026-12-09 14:37); /standup runs `decide` once per marked row, which
records the mark in data/role-decisions.jsonl and acks that row out of the queue BY KEY
(role_queue_read.acknowledge). Unmarked rows stay in the queue for tomorrow. `export`
writes the day's apply and outreach rows to apply-rows.json, the one format the nightly
applications-brief generator reads (S1, swarm 120926b).

Why the table is frozen to decision-table.json: `decide` removes the acked row from the
queue (role_queue_read.py acknowledge), so `export` cannot read it back from there. The
frozen file holds every apply-rows/1 field except the mark itself.

Commands (all take --repo-root; output is one JSON object; exit 2 on a refusal):
    table  --date YYYY-MM-DD
    decide --date YYYY-MM-DD --row N --decision apply|skip|outreach --words TEXT [--supersede]
    export --date YYYY-MM-DD
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import date as _date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tools import inbox_lock  # noqa: E402
from tools.count_report import format_line  # noqa: E402
from tools.role_queue_read import acknowledge, read_queue  # noqa: E402

# THE one writer of this file (a test greps tools/ for this string and finds only this one).
DECISIONS_REL = "data/role-decisions.jsonl"
DAY_DIR = "output/nightly-applications"
DECISIONS = ("apply", "skip", "outreach")
EXPORTED = ("apply", "outreach")

# --- THE apply-rows format. One definition; S1's generator refuses any other schema string.
APPLY_ROWS_SCHEMA = "apply-rows/1"
APPLY_ROW_FIELDS = ("n", "role_key", "decision", "company", "title", "url", "location",
                    "secondary_locations", "source", "score", "published_at", "words",
                    "decided_at")
# What the table freezes: the row as read, without the mark. posted_pay and family_match
# are display-only and stay out of apply-rows.
MARK_FIELDS = ("decision", "words", "decided_at")
FROZEN_FIELDS = tuple(f for f in APPLY_ROW_FIELDS if f not in MARK_FIELDS)
DISPLAY_FIELDS = ("posted_pay", "family_match", "previously_closed")


class Refused(Exception):
    """A request the writer will not carry out. Nothing has been written."""


def day_dir_rel(day: str) -> str:
    return f"{DAY_DIR}/{day}"


def _check_date(day: str) -> None:
    try:
        if _date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (TypeError, ValueError):
        raise Refused(f"date must be YYYY-MM-DD, got {day!r}") from None


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _records(root: Path) -> list[dict]:
    path = root / DECISIONS_REL
    if not path.exists():
        return []
    out = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            raise Refused(f"{DECISIONS_REL} line {i} is unreadable; fix it before "
                          f"recording another mark") from None
        if not isinstance(rec, dict):
            raise Refused(f"{DECISIONS_REL} line {i} is unreadable: not an object")
        out.append(rec)
    return out


def _marks_for(root: Path, day: str) -> dict[int, dict]:
    """Newest mark per row number for one date (file order; a supersede comes later)."""
    return {r.get("n"): r for r in _records(root) if r.get("date") == day}


def _frozen(root: Path, day: str) -> dict:
    path = root / day_dir_rel(day) / "decision-table.json"
    if not path.exists():
        raise Refused(f"no table for {day}; run `table --date {day}` first")
    return json.loads(path.read_text(encoding="utf-8"))


def _cell(value) -> str:
    if value is None or value == "":
        return "-"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _ledger_lock(root: Path):
    """The one lock over the ledger AND the frozen table. table holds it across its
    no-marks check, the queue read and the frozen write; decide holds it across reading
    the frozen row and appending the mark. Without it a second table run interleaved with
    a decide renumbered the frozen rows after the mark was recorded, and export attached
    the mark to the next role (Codex r1 F1, reproduced)."""
    path = root / DECISIONS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    return inbox_lock.file_lock(path)


def table(root: Path, day: str, replace: bool = False) -> dict:
    _check_date(day)
    out_dir = root / day_dir_rel(day)
    with _ledger_lock(root):
        # The owner marks by the numbers he was shown. A rewrite after a new scan would
        # renumber them under him before his first mark (Fable r2 F2), so an existing table
        # stands; /standup shows it again. --replace is for a table nobody has read.
        if (out_dir / "decision-table.json").exists() and not replace:
            raise Refused(f"a table for {day} already exists; show {day_dir_rel(day)}/"
                          f"decision-table.md and keep deciding on its row numbers, or pass "
                          f"--replace if nobody has read it")
        if _marks_for(root, day):
            raise Refused(f"marks are already recorded for {day}; rewriting the table would "
                          f"renumber its rows under them")
        q = read_queue(root, all_rows=True)
        if not q.get("exists"):
            raise Refused(f"role queue unavailable: {q.get('reason')}")
        rows = []
        for n, r in enumerate(q["roles"], 1):
            row = {"n": n}
            for f in FROZEN_FIELDS[1:]:
                row[f] = r.get(f)
            for f in DISPLAY_FIELDS:
                row[f] = r.get(f)
            rows.append(row)
        frozen = {"schema": "decision-table/1", "date": day, "scanned_at": q.get("scanned_at"),
                  "order": q.get("order"), "rows": rows}
        _atomic_write(out_dir / "decision-table.json", json.dumps(frozen, indent=2) + "\n")

    lines = [f"# Roles to decide, {day}", "",
             f"{len(rows)} roles waiting, ordered by {q.get('order')}. Reply with row numbers "
             f"and a, s or o (a = apply, s = skip, o = outreach), in your own words, for "
             f"example \"3 a, 7 o, 9 s too much travel\". Rows you do not name stay for tomorrow.",
             "",
             "| # | Company | Role | Location | Posted pay | Score | Fit | Posted | Source | Link |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        loc = r["location"] or ""
        if r["secondary_locations"]:
            loc = f"{loc} (also: {'; '.join(r['secondary_locations'])})" if loc \
                else "; ".join(r["secondary_locations"])
        posted = (r["published_at"] or "")[:10]
        # A role matching a closed pipeline row says so: worth a look if relisted, never new.
        role = f"{r['title']} (previously: {r['previously_closed']})" \
            if r.get("previously_closed") else r["title"]
        lines.append("| " + " | ".join(_cell(v) for v in (
            r["n"], r["company"], role, loc, r["posted_pay"], r["score"],
            r["family_match"], posted, r["source"], r["url"])) + " |")
    _atomic_write(out_dir / "decision-table.md", "\n".join(lines) + "\n")
    return {"rows": len(rows), "pending": q.get("new_count"),
            "reach": format_line("pending rows in the role queue", q.get("new_count") or 0,
                                 len(rows)),
            "table": str(out_dir / "decision-table.md"), "fetch_failures": q.get("fetch_failures"),
            "is_stale": q.get("is_stale"), "pending_overflow": q.get("pending_overflow")}


def decide(root: Path, day: str, n: int, decision: str, words: str,
           supersede: bool = False) -> dict:
    _check_date(day)
    if decision not in DECISIONS:
        raise Refused(f"decision must be one of {', '.join(DECISIONS)}, got {decision!r}")
    if not isinstance(words, str) or not words.strip():
        raise Refused("words are required: record the owner's own words for the mark")
    path = root / DECISIONS_REL
    with _ledger_lock(root):
        # The frozen row is read under the lock, so the role_key recorded is the one the
        # table holds when the mark lands, never one a concurrent table run replaced.
        by_n = {r["n"]: r for r in _frozen(root, day)["rows"]}
        if n not in by_n:
            raise Refused(f"row {n} is not in the {day} table (rows 1-{len(by_n)})")
        row = by_n[n]
        prior = _marks_for(root, day).get(n)
        if prior and not supersede:
            raise Refused(f"row {n} already marked {prior['decision']!r}; pass --supersede "
                          f"to replace it")
        if supersede and not prior:
            raise Refused(f"--supersede given but row {n} has no earlier mark")
        rec = {"date": day, "n": n, "role_key": row["role_key"], "decision": decision,
               "words": words.strip(),
               "decided_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "supersedes": bool(prior)}
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    # Mark first, then ack: a failed ack leaves the row for tomorrow, never a lost mark.
    ack = acknowledge(root, [row["role_key"]])
    return {"recorded": rec, "acknowledged": ack.get("acknowledged"),
            "remaining": ack.get("remaining")}


def export(root: Path, day: str) -> dict:
    _check_date(day)
    frozen = _frozen(root, day)
    marks = _marks_for(root, day)
    counts = {d: 0 for d in DECISIONS}
    rows = []
    for r in frozen["rows"]:
        m = marks.get(r["n"])
        if not m:
            continue
        if m.get("role_key") != r.get("role_key"):
            raise Refused(f"{DECISIONS_REL}: the mark on row {r['n']} of {day} is for "
                          f"{m.get('role_key')!r} but the table's row {r['n']} is "
                          f"{r.get('role_key')!r}; the table changed under the mark")
        if m.get("decision") not in DECISIONS:
            raise Refused(f"{DECISIONS_REL}: row {r['n']} of {day} has decision "
                          f"{m.get('decision')!r}; fix the ledger line")
        counts[m["decision"]] += 1
        if m["decision"] in EXPORTED:
            out = {f: r.get(f) for f in FROZEN_FIELDS}
            out.update({f: m[f] for f in MARK_FIELDS})
            rows.append({f: out[f] for f in APPLY_ROW_FIELDS})
    doc = {"schema": APPLY_ROWS_SCHEMA, "date": day, "rows": rows}
    path = root / day_dir_rel(day) / "apply-rows.json"
    _atomic_write(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    unmarked = len(frozen["rows"]) - sum(counts.values())
    reach = format_line(f"rows in the {day} decision table", len(frozen["rows"]),
                        counts["apply"] + counts["outreach"],
                        {"skip": counts["skip"], "unmarked": unmarked})
    return {**counts, "unmarked": unmarked, "path": str(path), "reach": reach}


def validate_apply_rows(doc) -> list[str]:
    """Problems with an apply-rows document; [] when it is valid. S1 can import this."""
    if not isinstance(doc, dict):
        return ["document is not an object"]
    problems = []
    if doc.get("schema") != APPLY_ROWS_SCHEMA:
        problems.append(f"schema is {doc.get('schema')!r}, expected {APPLY_ROWS_SCHEMA!r}")
    if not isinstance(doc.get("date"), str):
        problems.append("date missing")
    rows = doc.get("rows")
    if not isinstance(rows, list):
        return problems + ["rows is not a list"]
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            problems.append(f"row {i}: not an object")
            continue
        missing = [f for f in APPLY_ROW_FIELDS if f not in r]
        extra = [f for f in r if f not in APPLY_ROW_FIELDS]
        if missing:
            problems.append(f"row {i}: missing {', '.join(missing)}")
        if extra:
            problems.append(f"row {i}: unknown field {', '.join(extra)}")
        if r.get("decision") not in EXPORTED:
            problems.append(f"row {i}: decision {r.get('decision')!r} is not apply or outreach")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("table", "decide", "export"):
        p = sub.add_parser(name)
        p.add_argument("--date", required=True)
        if name == "table":
            p.add_argument("--replace", action="store_true",
                           help="rewrite an existing table nobody has read; refused once a "
                                "mark is recorded")
        if name == "decide":
            p.add_argument("--row", type=int, required=True)
            p.add_argument("--decision", required=True)
            p.add_argument("--words", required=True)
            p.add_argument("--supersede", action="store_true")
    a = ap.parse_args()
    root = Path(a.repo_root)
    try:
        if a.cmd == "table":
            out = table(root, a.date, a.replace)
        elif a.cmd == "decide":
            out = decide(root, a.date, a.row, a.decision, a.words, a.supersede)
        else:
            out = export(root, a.date)
    except Refused as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
