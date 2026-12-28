#!/usr/bin/env python3
"""
coaching_metrics.py — Longitudinal projection of interview performance, for the console.

Reads: coaching/progress/_summary.md (the Per-Dimension Trend table)
       coaching/hypotheses.md (the per-hypothesis test logs), with --ledger

WHY THIS EXISTS
---------------
The capability data is the only corpus in this repo with what analysis actually needs:
a date axis, repeated measures, a locked instrument (rubric v1.0, 2026-05-07), and an
outcome the owner controls. The pipeline has none of those — 103 closures carry two
distinct outcome values and no entered/closed dates — so "what is working" is not
answerable there and is answerable here.

It surfaced one finding immediately on the live file: four of five rubric dimensions
rose across the corpus while Delivery Crispness FELL (2.92 -> 2.77) and has scored <=3.0
on 17 of 25 calls. That dimension is the floor and it was invisible inside a 175KB doc.

WHAT IT DELIBERATELY DOES NOT DO
--------------------------------
No significance testing. n is 25-27 self-and-Claude-scored calls, the pre-2026-05-07
rows were backfilled under an earlier instrument, and a half-split is a crude trend
test. The numbers are reported with their n so a reader can discount them; dressing
them up as inference would be the exact defect this repo's name-the-scope rule governs.

LEDGER MODE (--ledger)
----------------------
Counts each hypothesis's test-log rows as real / drill / corrective and tallies the
verdicts, reading every value from the column the table's own header names. It never
searches a row for a word. Two whole-row classifiers were tried by hand on 2026-09-14
and both returned clean, wrong numbers: matching "drill" anywhere filed real calls as
drills, because one hypothesis has a column recording whether a drill preceded a real
call; scanning for a verdict word found the Note column's prose first.

Some rows in the append-only logs are one cell narrower than their header. For those
the verdict is read right-aligned and the Format cell is accepted only if it is made
of known format words. A row that fails either check is reported by line number as
unclassified or unparsed. It is never resolved by looking elsewhere in the row.

Ledger mode covers the hypothesis test logs only. Anti-pattern tallies and the
session counts in _summary.md are not computed here.

TABLE SHAPE (table_shape)
-------------------------
The guard behind ledger mode (W2 in data/workstreams/coaching-ledger-integrity.md):
every table row whose cell count differs from its own header row, split with the same
_cells() the ledger reads with, so the guard and the parser cannot disagree about what
a cell is. tests/scripts/test_coaching_metrics_table_shape.py runs it over every
coaching/**/*.md and fails on any mismatched row it does not list as known-bad.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/coaching_metrics.py [--repo-root PATH] [--out FILE]
  PYTHONIOENCODING=utf-8 python3 tools/coaching_metrics.py --ledger [--repo-root PATH] [--out FILE]
  PYTHONIOENCODING=utf-8 python3 tools/coaching_metrics.py --add-row --date YYYY-MM-DD --call TEXT
      --format TEXT --dims 2/5/n/a/3.5/3 --overall 3 --signal TEXT     (/debrief Step 9)
  PYTHONIOENCODING=utf-8 python3 tools/coaching_metrics.py --missing   (scored debriefs with no row)
"""
import argparse
import json
import re
import statistics
import sys
from collections import Counter
from datetime import date
from pathlib import Path

try:
    from md_table import safe_cell, write_atomic
except ImportError:  # imported as tools.coaching_metrics
    from tools.md_table import safe_cell, write_atomic

DIMENSIONS = {
    3: "format_resilience",
    4: "delivery_crispness",
    5: "star_quality",
    6: "applied_listening",
    7: "authenticity",
}
OVERALL_COL = 8
SIGNAL_COL = 9
RUBRIC_LOCKED = "2026-05-07"
MIN_ROWS = 5


def num(cell: str) -> float | None:
    """First number in a cell. '3.8/5' -> 3.8, '4' -> 4.0, 'n/a' -> None."""
    m = re.search(r"\d+(?:\.\d+)?", cell or "")
    return float(m.group()) if m else None


def parse_trend(content: str) -> list[dict]:
    """Rows of the Per-Dimension Trend table, oldest first.

    Identified by shape, not by heading position: a table row whose first cell is a
    bare ISO date and which has at least 10 columns. The summary file carries several
    other tables, and heading-anchored parsing broke when sections were reordered.
    """
    rows = []
    for line in content.splitlines():
        if not line.startswith("|"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 10 or not re.match(r"^\d{4}-\d{2}-\d{2}$", cols[0]):
            continue
        rows.append({
            "date": cols[0],
            "call": re.sub(r"\s*[(/].*", "", cols[1]).strip(),
            "format": re.sub(r"\s*[( ].*", "", cols[2]).strip(),
            "is_drill": "drill" in cols[2].lower() or "drill" in cols[1].lower(),
            "scores": {name: num(cols[i]) for i, name in DIMENSIONS.items()},
            "overall": num(cols[OVERALL_COL]),
            "signal_raw": cols[SIGNAL_COL],
        })
    rows.sort(key=lambda r: r["date"])
    return rows


def half_split(series: list[tuple[str, float]]) -> dict | None:
    """Chronological first-half vs second-half means. None below 4 points."""
    if len(series) < 4:
        return None
    h = len(series) // 2
    early = statistics.mean(v for _, v in series[:h])
    late = statistics.mean(v for _, v in series[h:])
    return {"n": len(series), "early": round(early, 2),
            "late": round(late, 2), "delta": round(late - early, 2)}


def calibration(rows: list[dict]) -> dict:
    """Agreement between the user's read and Claude's read of interviewer signal. A row
    counts when it holds exactly two reads, one labelled Claude and one labelled with any
    other name: the user's own (it was the owner's first name only until S1 2026-11-29)."""
    agree = disagree = 0
    for r in rows:
        found = re.findall(r"(high|med-high|med|low)[^/]*?\(([^()/]+?)\)",
                           r["signal_raw"], re.I)
        claude = [f for f in found if f[1].strip().lower() == "claude"]
        if len(found) == 2 and len(claude) == 1:
            if found[0][0].lower() == found[1][0].lower():
                agree += 1
            else:
                disagree += 1
    total = agree + disagree
    return {"scored_both": total, "agree": agree, "disagree": disagree,
            "agreement_pct": round(agree / total * 100) if total else None}


def compute(content: str) -> dict:
    rows = parse_trend(content)
    real = [r for r in rows if not r["is_drill"]]

    trends = {}
    for name in DIMENSIONS.values():
        series = [(r["date"], r["scores"][name]) for r in rows
                  if r["scores"][name] is not None]
        trends[name] = half_split(series)
    trends["overall"] = half_split(
        [(r["date"], r["overall"]) for r in rows if r["overall"] is not None])

    # The floor: how often each dimension sits at or below 3.0.
    floors = {}
    for name in DIMENSIONS.values():
        vals = [r["scores"][name] for r in rows if r["scores"][name] is not None]
        floors[name] = {
            "n": len(vals),
            "at_or_below_3": sum(1 for v in vals if v <= 3.0),
            "max": max(vals) if vals else None,
            "mean": round(statistics.mean(vals), 2) if vals else None,
        }

    by_format = {}
    for fmt, n in Counter(r["format"] for r in rows).items():
        vals = [r["overall"] for r in rows if r["format"] == fmt and r["overall"]]
        by_format[fmt] = {"n": n,
                          "mean_overall": round(statistics.mean(vals), 2) if vals else None}

    return {
        "rubric_locked": RUBRIC_LOCKED,
        "sessions": {"scored_rows": len(rows), "real": len(real),
                     "drills": len(rows) - len(real),
                     "date_range": [rows[0]["date"], rows[-1]["date"]] if rows else None},
        "trends": trends,
        "floors": floors,
        "by_format": by_format,
        "calibration": calibration(rows),
        "sessions_detail": [
            {"date": r["date"], "call": r["call"], "format": r["format"],
             "is_drill": r["is_drill"], "overall": r["overall"], **r["scores"]}
            for r in rows
        ],
        "caveats": [
            f"Rows before {RUBRIC_LOCKED} were backfilled under an earlier instrument.",
            "Scores are self-and-Claude assessed, not independent.",
            "Half-split is a crude trend test; no significance testing is performed.",
        ],
    }


# --- ledger mode -----------------------------------------------------------------

LEDGER_KINDS = ("real", "drill", "corrective", "unclassified")
VERDICTS = ("Support", "Refute", "Inconclusive")
# The six formats /debrief prescribes, plus two more that appear in the logs, plus
# the "controlled" qualifier used on drill rows. Consulted ONLY for rows whose cell
# count differs from the header, to confirm the cell at the Format index is a Format.
FORMAT_WORDS = frozenset({
    "unstructured-chat", "structured-behavioral", "founder-vibe-check", "peer-screen",
    "technical-deep-dive", "drill", "structured-case-reasoning", "hiring-manager",
    "controlled",
})
# Non-verdict labels the Verdict column legitimately carries.
OTHER_VERDICT_LABELS = frozenset({"soft-miss", "not tested"})
_HYP_HEADING = re.compile(r"^##\s+(H\d+[a-z]?)\s*:")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_VERDICT = re.compile(r"^(support|refute|inconclusive)\b\s*(?=$|[(/\-–—])", re.I)
_LABEL_END = re.compile(r"\s*(?:\(|/|–|—|\s-\s)")
_CORRECTIVE = re.compile(r"^(?:\w+\s+)?corrective row\b", re.I)


def _cells(line: str) -> list[str]:
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [c.strip() for c in _CELL_SPLIT.split(body)]


def _is_separator(line: str) -> bool:
    return line.startswith("|") and "-" in line and set(line.strip()) <= set("|-: ")


def _format_words(cell: str) -> list[str]:
    """Words of the Format cell's head. A parenthetical is a qualifier, not the format."""
    head = cell.replace("*", "").split("(", 1)[0].lower()
    return re.findall(r"[^\s+:,;]+", head)


def _verdict(cell: str) -> tuple[str | None, str]:
    """(canonical verdict or None, leading label) of a Verdict cell."""
    text = cell.replace("*", "").strip()
    m = _VERDICT.match(text)
    if m:
        return m.group(1).capitalize(), m.group(1).capitalize()
    return None, _LABEL_END.split(text, 1)[0].strip()


def table_shape(content: str) -> dict:
    """Every table row whose cell count differs from its own header.

    A table starts at a "|" line followed by a separator line, and ends at the first
    line that does not start with "|". A "|" run with no separator under its first
    line is not a table. Inside a table every line after the header's separator is a
    data row, as in GFM: a separator-shaped line there is a row, and a new table needs
    a non-"|" line before it. Line numbers are 1-based file lines.
    """
    tables, rows, mismatched = 0, 0, []
    lines = content.splitlines()
    header_cells = body_start = None
    for i, line in enumerate(lines):
        if not line.startswith("|"):
            header_cells = None
            continue
        if header_cells is None:
            if i + 1 < len(lines) and _is_separator(lines[i + 1]):
                header_cells = len(_cells(line))
                body_start = i + 2
                tables += 1
            continue
        if i < body_start:
            continue
        rows += 1
        n = len(_cells(line))
        if n != header_cells:
            mismatched.append({"line": i + 1, "cells": n, "header_cells": header_cells,
                               "text": line})
    return {"tables": tables, "rows": rows, "mismatched": mismatched}


def compute_ledger(content: str) -> dict:
    """Per-hypothesis real/drill/corrective counts and verdict tallies.

    Line numbers in the result are 1-based file lines.
    """
    hyps: dict[str, dict] = {}
    malformed, unclassified, unparsed, others, missing = [], [], [], [], []
    lines = content.splitlines()
    hyp = cols = None
    for i, line in enumerate(lines):
        lineno = i + 1
        if line.startswith("## "):
            m = _HYP_HEADING.match(line)
            hyp = m.group(1) if m else None
        if not line.startswith("|"):
            cols = None
            continue
        if _is_separator(line):
            continue
        if i + 1 < len(lines) and _is_separator(lines[i + 1]):
            cols = None
            if hyp is not None:
                header = _cells(line)
                if "Format" in header and "Verdict" in header:
                    cols = {"n": len(header), "format": header.index("Format"),
                            "verdict": header.index("Verdict"),
                            "call": header.index("Call") if "Call" in header else None}
                else:
                    missing.append({"line": lineno, "hypothesis": hyp, "header": header})
            continue
        if cols is None:
            continue

        cells = _cells(line)
        short = cols["n"] - len(cells)
        where = {"line": lineno, "hypothesis": hyp}
        if short:
            malformed.append({**where, "cells": len(cells), "header_cells": cols["n"]})

        # Format: always the header's index. On a mis-sized row that index is only
        # trusted when the cell there is built from format words.
        fmt = cells[cols["format"]] if cols["format"] < len(cells) else ""
        words = _format_words(fmt)
        format_ok = short == 0 or (bool(words) and all(w in FORMAT_WORDS for w in words))
        call = cells[cols["call"]] if cols["call"] is not None else ""
        if _CORRECTIVE.match(call.replace("*", "").strip()):
            kind = "corrective"
        elif not format_ok:
            kind = "unclassified"
            unclassified.append({**where, "date": cells[0]})
        else:
            kind = "drill" if "drill" in words else "real"

        # Verdict: the header's index, right-aligned when the row is narrow. A row
        # WIDER than its header has no defensible alignment and is left unparsed.
        vi = cols["verdict"] - short
        canonical, label = _verdict(cells[vi]) if short >= 0 and 0 <= vi < len(cells) \
            else (None, "")
        if canonical:
            verdict = canonical
        elif short == 0 or (short > 0 and label.lower() in OTHER_VERDICT_LABELS):
            verdict = "Other"
            others.append({**where, "label": label})
        else:
            verdict = "Unparsed"
            unparsed.append({**where, "date": cells[0]})

        h = hyps.setdefault(hyp, {"rows": 0, **{k: {"n": 0, "verdicts": {}}
                                               for k in LEDGER_KINDS}})
        h["rows"] += 1
        h[kind]["n"] += 1
        h[kind]["verdicts"][verdict] = h[kind]["verdicts"].get(verdict, 0) + 1

    totals = {"rows": sum(h["rows"] for h in hyps.values()),
              **{k: sum(h[k]["n"] for h in hyps.values()) for k in LEDGER_KINDS}}
    return {
        "source": "coaching/hypotheses.md",
        "hypotheses": hyps,
        "totals": totals,
        "malformed_rows": malformed,
        "unclassified_rows": unclassified,
        "unparsed_verdicts": unparsed,
        "other_verdicts": others,
        "tables_missing_columns": missing,
        "caveats": [
            "Line numbers are 1-based file lines.",
            "Drill, real and corrective rows are reported separately, never pooled.",
            "A row in unclassified_rows or unparsed_verdicts is NOT in the real or "
            "drill counts; those counts are short by that many until the row is read "
            "by hand.",
            "Covers hypothesis test logs only: no anti-pattern tallies, no session counts.",
        ],
    }


# --- writing the trend row (item e87112f0d29c) -------------------------------------

ROW_FIELDS = ("date", "call", "format", "dims", "overall", "signal")
_HALF_POINT = re.compile(r"[1-4](?:\.[05])?|5(?:\.0)?")
_PRACTICE = re.compile(r"drill|-sim(?:-|\.)")          # practice files, never a table row
_SCORE = re.compile(r"[1-4](?:\.\d+)?|5(?:\.0)?")


class RowRefused(Exception):
    """The row was not written; the message says why."""


def _is_date(text: str) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def trend_row(values: dict) -> str:
    """One checked table row, or RowRefused."""
    v = {k: " ".join(safe_cell(values.get(k) or "").split()) for k in ROW_FIELDS}
    empty = [k for k in ROW_FIELDS if not v[k]]
    if empty:
        raise RowRefused(f"no value for: {', '.join(empty)}")
    if not _is_date(v["date"]):
        raise RowRefused(f"date {v['date']!r} is not YYYY-MM-DD")
    if "drill" in (v["call"] + v["format"]).lower():
        raise RowRefused("the trend table holds real calls only, not drills")
    dims = v["dims"].replace("n/a", "na").split("/")
    if len(dims) != len(DIMENSIONS) or not all(d == "na" or _HALF_POINT.fullmatch(d) for d in dims):
        raise RowRefused("dims must be five values like 2/5/n/a/3.5/3, each n/a or 1 to 5 in "
                         "half points")
    if v["overall"] != "n/a":
        if not _SCORE.fullmatch(v["overall"]):
            raise RowRefused(f"overall {v['overall']!r} is not n/a or a number from 1 to 5")
        v["overall"] += "/5"
    cells = [v["date"], v["call"], v["format"], *("n/a" if d == "na" else d for d in dims),
             v["overall"], v["signal"]]
    return "| " + " | ".join(cells) + " |"


def add_row(content: str, values: dict) -> str:
    """`content` with the row in the Per-Dimension Trend table, above the first row that is
    not newer. Raises RowRefused on a bad value, a missing table, or a call already there."""
    new = trend_row(values)
    day, call = _cells(new)[:2]
    lines = content.split("\n")
    head = next((i for i, line in enumerate(lines[:-1])
                 if line.startswith("|") and _cells(line)[:4] == ["Date", "Call", "Format", "Dim 1"]
                 and _is_separator(lines[i + 1])), None)
    if head is None:
        raise RowRefused("no Per-Dimension Trend table (| Date | Call | Format | Dim 1 | ...)")
    at = end = head + 2
    while end < len(lines) and lines[end].startswith("|"):
        cells = _cells(lines[end])
        if cells[:2] == [day, call]:
            raise RowRefused(f"line {end + 1} already holds {day} {call}")
        if cells[0] > day:
            at = end + 1
        end += 1
    return "\n".join([*lines[:at], new, *lines[at:]])


def scored_without_row(progress: Path, content: str) -> list[str]:
    """Debrief files with a Final Scores section on a date that has fewer trend rows than such
    files. A file does not name its row, so every file of a short date is listed."""
    rows = Counter(r["date"] for r in parse_trend(content))
    scored: dict[str, list[str]] = {}
    for p in sorted(progress.glob("20??-??-??-*.md")):
        day = p.name[:10]
        if day >= RUBRIC_LOCKED and not _PRACTICE.search(p.name) and re.search(
                r"(?m)^## Final Scores\b", p.read_text(encoding="utf-8")):
            scored.setdefault(day, []).append(p.name)
    return [n for day, names in scored.items() if len(names) > rows[day] for n in names]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Longitudinal interview-performance metrics.")
    ap.add_argument("--repo-root", type=Path,
                    default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--ledger", action="store_true",
                    help="count coaching/hypotheses.md test-log rows by column")
    ap.add_argument("--add-row", action="store_true",
                    help="write one scored real call into the Per-Dimension Trend table")
    ap.add_argument("--missing", action="store_true",
                    help="list the scored debriefs that have no row in that table")
    ap.add_argument("--date", help="with --add-row: YYYY-MM-DD")
    ap.add_argument("--call", help="with --add-row: Company / Person (what kind of call)")
    ap.add_argument("--format", help="with --add-row: the rubric's format tag")
    ap.add_argument("--dims", help="with --add-row: five scores like 2/5/n/a/3.5/3")
    ap.add_argument("--overall", help="with --add-row: a number from 1 to 5, or n/a")
    ap.add_argument("--signal", help="with --add-row: the interviewer signal")
    args = ap.parse_args(argv)

    if args.ledger:
        src = args.repo_root / "coaching" / "hypotheses.md"
        if not src.exists():
            print(f"ERROR: {src} not found", file=sys.stderr)
            return 1
        result = compute_ledger(src.read_text(encoding="utf-8"))
        n = result["totals"]["rows"]
        # Same reasoning as below: zero rows parsed is a shape change, not a real zero.
        if n == 0:
            print("REFUSED: no test-log table with both a Format and a Verdict column "
                  "was found under a '## H<n>:' heading.", file=sys.stderr)
            return 2
        payload = json.dumps(result, indent=2)
        if args.out:
            args.out.write_text(payload + "\n", encoding="utf-8")
            print(f"wrote {args.out} ({n} test-log rows)")
        else:
            print(payload)
        return 0

    src = args.repo_root / "coaching" / "progress" / "_summary.md"
    if not src.exists():
        print(f"ERROR: {src} not found", file=sys.stderr)
        return 1
    content = src.read_text(encoding="utf-8")

    if args.add_row:
        try:
            updated = add_row(content, vars(args))
        except RowRefused as exc:
            print(f"REFUSED: {exc}. Nothing was written.", file=sys.stderr)
            return 2
        write_atomic(src, updated)
        print(f"added the {args.date} row to {src}")
        return 0
    if args.missing:
        print(json.dumps({"scored_without_row": scored_without_row(src.parent, content)}, indent=2))
        return 0

    result = compute(content)
    n = result["sessions"]["scored_rows"]
    # Hard abort, not a warning: an empty parse here reads as "no interviews scored",
    # which is indistinguishable from a real zero on a dashboard.
    if n < MIN_ROWS:
        print(f"REFUSED: parsed {n} scored row(s), below the {MIN_ROWS} minimum. "
              "The Per-Dimension Trend table shape has probably changed.",
              file=sys.stderr)
        return 2

    payload = json.dumps(result, indent=2)
    if args.out:
        args.out.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {args.out} ({n} scored sessions)")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
