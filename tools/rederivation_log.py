#!/usr/bin/env python3
"""rederivation_log.py -- the ledger of things we rebuilt that already existed.

WHY THIS IS NOT THE FRICTION LOG. `friction_log.py` records "an error that burned a turn
during a script invocation, hook fire, or template use." A re-derivation is not an error.
Nothing failed. A correct, promoted, carefully written artifact existed and was not found,
and the work got done a second time from scratch. Different detector, different ladder,
different fix.

WHY IT IS NOT A SECTION PER SKILL. Thirty-eight pre-declared sections would be an index
that nothing reads. That is what the memory shards measured: zero consultations across
1,229 transcripts, while the shards were POPULATED (12 to 68 entries each). Emptiness was
not the cause; the channel was: nothing on the path of a working session opened them.
Sections per skill would sit on the same kind of channel. The `surface` emerges from the
rows that actually fire. Surfaces that never fire cost nothing.

THE FIELD THAT MATTERS IS `why_missed`. Everything else is bookkeeping. `rebuilt` and
`existed` tell you a re-derivation happened; `why_missed` tells you WHICH ENTRY POINT NEEDS
THE RETRIEVAL WIRED IN, which is the only action this ledger exists to produce. A row
without it is a complaint rather than a finding, so it is required.

THE LADDER, and it differs from friction's on purpose. It advances on WHETHER RETRIEVAL WAS
ALREADY WIRED at this surface, not on raw count:
  not yet wired, any count -> WIRE RETRIEVAL INTO THAT ENTRY POINT. The skill, hook or doc
                              that starts this task type loads the prior learnings itself,
                              as a dependency rather than as a discipline. The worked
                              instance is STEP 0 in the mckinsey-slides skill, 2026-09-17.
  wired, and it fired AGAIN -> the retrieval MECHANISM is wrong, not the pointer. Stop
                              adding pointers and fix how this corpus is searched.

WHY NOT RAW COUNT, found by running this tool on its own seed data 2026-09-17. Three
instruments were re-derived at one entry point from ONE root cause, a single one-way link.
A count-based ladder read that as three fires and jumped straight to "the mechanism is
broken" on day one, which is false and is how an instrument trains people to ignore it. N
things missed through one hole is one hole. The question the ladder answers is "did the fix
hold," so the fix has to be recorded before a later fire can mean anything.

ORIGIN. Three instruments re-derived in one afternoon on a client take-home:
per-number provenance tagging, the function test for cutting, and the read-surface audit.
All three existed in an earlier engagement corpus. `framework/deck-rubric.md` had named its own consumer
for five weeks while nothing pointed back at it. The user's framing, the same day: archaeology
that does not land is waste, and half-closed strands cost twice.

Usage:
  rederivation_log.py append <surface> <rebuilt> --existed <path:line> --why-missed <text>
  rederivation_log.py wire <surface> --how <text>   # record that retrieval was wired in
  rederivation_log.py list [--surface <name>] [--due]
  rederivation_log.py query <text>
  rederivation_log.py ladder            # what each surface owes right now

JSON-only on stdout. Atomic, locked write. Ledger at memory/rederivation-log.md.

MANAGED REGIONS (2026-11-06, cross-model findings 89.F12, 89.F23, 938.F2). The tool owns three
tables and nothing else: the main table (the first table whose header starts `| surface |
rebuilt |`), the table under `## Retrieval wired`, and the table under `## Wiring history`.
Every other byte of the file -- the preamble, hand-written sections, other tables -- is kept
verbatim on every write and is never read as data. Before this, write_rows regenerated the
whole file from a constant and read_rows took any seven-cell row anywhere in the file, so a
hand-added notes table was first parsed as ledger rows and then deleted.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402

LEDGER_REL = Path("memory") / "rederivation-log.md"

HEADER = """# Re-derivation Log

> Things we rebuilt that already existed. **Not** the friction log: nothing errored here, a
> correct artifact simply was not found. Mutate via `tools/rederivation_log.py` only.
>
> **The actionable column is `why missed`.** It names which entry point needs retrieval wired
> into it. The rest is bookkeeping.
>
> **Ladder:** a surface that has not had retrieval wired owes the wiring, whatever the count.
> A surface that WAS wired and fired again means the retrieval mechanism is wrong, not the
> pointer. N things missed through one hole is one hole; the rung tracks whether the fix held.
> Wirings are recorded in the `## Retrieval wired` section below the table.
>
> Origin: three instruments re-derived in one afternoon that all existed in
> an earlier engagement corpus. See `output/analysis/091726-deck-rubric-gap-register.md`.

"""

MAIN_HEAD = ("| surface | rebuilt | already existed | why missed | count | first..last | owes |\n"
             "|---|---|---|---|---|---|---|\n")

WIRED_MARK = "wired"          # recorded in the `owes` column once retrieval is in place
OWES_WIRE = "wire retrieval into this entry point"
OWES_MECHANISM = "retrieval MECHANISM is wrong -- it was wired and fired again"


def ledger_path(root: Path) -> Path:
    return root / LEDGER_REL


def _cell(s: str) -> str:
    """Escape a value for a markdown table cell.

    A raw `|` in ordinary prose shifted every subsequent field one column left on read:
    `rebuilt` swallowed by the split, `existed` read from `why_missed`, and the dates read
    from text, which then compared lexicographically in _rung() and produced nonsense rungs.
    `why_missed` is the one column this ledger exists to produce, so losing it silently is
    the worst available failure. Found by cross-model review 2026-09-17, reproduced before fix.
    """
    return str(s).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _uncell(s: str) -> str:
    return str(s).replace("\\|", "|").replace("\\\\", "\\")


def _split_row(line: str) -> list[str]:
    """Split a table row on UNESCAPED pipes only."""
    import re as _re
    parts = _re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [_uncell(x.strip()) for x in parts]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


WIRED_HEADING = "## Retrieval wired"
WIRED_TABLE_HEAD = "| surface | how | date | fires at wiring |\n|---|---|---|---|\n"
HISTORY_HEADING = "## Wiring history"
HISTORY_TABLE_HEAD = "| surface | how | date |\n|---|---|---|\n"


def _is_separator(line: str) -> bool:
    """The `|---|---|` line that makes the line above it a table header."""
    return re.fullmatch(r"\|(\s*:?-+:?\s*\|)+", line.strip()) is not None


def _regions(text: str) -> list[list]:
    """Split the ledger into segments: [kind, text], kind in text|main|wired|history.

    A table is a run of lines starting with `|` whose second line is a separator. A line
    starting with `|` that no separator follows is prose. A table is MANAGED only if it is the first table
    whose header is the main header, or the first table directly under the wired or history
    heading (blank lines allowed between heading and table). Everything else is `text`.
    """
    segs: list[list] = []
    lines = text.splitlines(keepends=True)
    found = set()
    under = None            # heading whose table may follow, cleared by any non-blank text
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|") and i + 1 < len(lines) and _is_separator(lines[i + 1]):
            j = i + 2       # the header and its separator
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            block = "".join(lines[i:j])
            kind = "text"
            if "main" not in found and ln.startswith("| surface | rebuilt |"):
                kind = "main"
            elif under and under not in found:
                kind = under
            if kind != "text":
                found.add(kind)
            segs.append([kind, block])
            under = None
            i = j
            continue
        stripped = ln.strip()
        if stripped == WIRED_HEADING:
            under = "wired"
        elif stripped == HISTORY_HEADING:
            under = "history"
        elif stripped:
            under = None
        if segs and segs[-1][0] == "text":
            segs[-1][1] += ln
        else:
            segs.append(["text", ln])
        i += 1
    return segs


def _table_rows(path: Path, kind: str) -> list[list[str]]:
    if not path.exists():
        return []
    out = []
    for k, block in _regions(path.read_text(encoding="utf-8")):
        if k != kind:
            continue
        for line in block.splitlines():
            if _is_separator(line):
                continue
            out.append(_split_row(line))
        return out[1:]          # drop the header row
    return []


def read_wired(path: Path) -> list[dict]:
    """Surfaces that have had retrieval wired in: the FIRST wiring, which is the watermark.

    Reads only the table directly under the `## Retrieval wired` heading at line start (the
    ledger's own preamble mentions that heading in prose; 2026-09-17), and stops there: a
    later section's table is not a wired row (89.F23).
    """
    out = []
    for c in _table_rows(path, "wired"):
        if len(c) >= 3:
            out.append({"surface": c[0], "how": c[1], "date": c[2],
                        "fires_at_wiring": int(c[3]) if len(c) > 3 and c[3].isdigit() else 0})
    return out


def read_wiring_history(path: Path) -> list[dict]:
    """Every re-wiring after the first, in order (89.F6). The first stays in read_wired."""
    return [{"surface": c[0], "how": c[1], "date": c[2]}
            for c in _table_rows(path, "history") if len(c) >= 3]


def read_rows(path: Path) -> list[dict]:
    rows = []
    for cells in _table_rows(path, "main"):
        if len(cells) < 7:
            continue
        span = cells[5].split("..")
        rows.append({
            "surface": cells[0], "rebuilt": cells[1], "existed": cells[2],
            "why_missed": cells[3], "count": int(cells[4]) if cells[4].isdigit() else 1,
            "first": span[0], "last": span[-1], "owes": cells[6],
        })
    return rows


def write_rows(path: Path, rows: list[dict], wired: list[dict] | None = None,
               history: list[dict] | None = None) -> None:
    """Atomic. Rewrites the managed tables only; every other byte is kept (see MANAGED
    REGIONS in the module docstring). A half-written ledger is worse than no ledger."""
    wired = wired if wired is not None else read_wired(path)
    history = history if history is not None else read_wiring_history(path)
    main = MAIN_HEAD + "".join(
        f"| {_cell(r['surface'])} | {_cell(r['rebuilt'])} | {_cell(r['existed'])} "
        f"| {_cell(r['why_missed'])} | {r['count']} | {r['first']}..{r['last']} "
        f"| {_cell(r['owes'])} |\n"
        for r in sorted(rows, key=lambda r: (-r["count"], r["surface"])))
    wtab = WIRED_TABLE_HEAD + "".join(
        f"| {_cell(w['surface'])} | {_cell(w['how'])} | {w['date']} "
        f"| {w.get('fires_at_wiring', 0)} |\n" for w in wired)
    htab = HISTORY_TABLE_HEAD + "".join(
        f"| {_cell(h['surface'])} | {_cell(h['how'])} | {h['date']} |\n" for h in history)
    new = {"main": main, "wired": wtab, "history": htab}
    segs = (_regions(path.read_text(encoding="utf-8")) if path.exists()
            else [["text", HEADER], ["main", ""]])
    present = {k for k, _ in segs}
    for seg in segs:
        if seg[0] in new:
            seg[1] = new[seg[0]]
    body = "".join(s[1] for s in segs)
    if "main" not in present:
        # A blank line first: joined to the last line, the new table would not be read back.
        while body and not body.endswith("\n\n"):
            body += "\n"
        body += main
    if "wired" not in present:
        body += f"\n{WIRED_HEADING}\n\n" + wtab
    if "history" not in present and history:
        body += f"\n{HISTORY_HEADING}\n\n" + htab
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _wired_for(surface: str, wired: list[dict]) -> dict | None:
    return next((w for w in wired if _norm(w["surface"]) == _norm(surface)), None)


def _rung(surface: str, rows: list[dict], wired: list[dict]) -> tuple[str, str]:
    """(owes, note). Depends on whether retrieval was wired and whether it fired since."""
    w = _wired_for(surface, wired)
    fires = [r for r in rows if _norm(r["surface"]) == _norm(surface)]
    n = len(fires)
    if not w:
        return OWES_WIRE, (
            f"`{surface}` has {n} re-derivation(s) and retrieval has never been wired here. "
            f"Wire it into the entry point so it loads prior learnings as a dependency, not "
            f"a habit. Record it with `wire` when done.")
    # WATERMARK, NOT DATES. A date comparison at day precision cannot see the case that
    # matters most: wire retrieval in, and it fails again the same session. `last > date` is
    # False when both are the same day, so the ladder reported "holding" on the exact
    # recurrence it exists to escalate. Found by cross-model review 2026-09-17 and
    # reproduced before the fix. Total fires at this surface is monotonic, so comparing it
    # against the count captured at wiring time is correct at any time resolution.
    since = sum(r["count"] for r in fires) - w.get("fires_at_wiring", 0)
    if since > 0:
        return OWES_MECHANISM, (
            f"`{surface}` was wired on {w['date']} ({w['how']}) and has fired {since} "
            f"time(s) SINCE. Stop adding pointers: the retrieval MECHANISM is the defect. "
            f"How is this corpus searched at the moment of need?")
    return WIRED_MARK, f"`{surface}` wired {w['date']}: {w['how']}. Holding so far."


def cmd_append(args, root: Path) -> dict:
    path = ledger_path(root)
    # LOCKED read-modify-write (88.F7): two concurrent appends each read the file, each
    # incremented their copy, and the second os.replace discarded the first update.
    with inbox_lock.file_lock(path):
        return _append_locked(args, path)


def _append_locked(args, path: Path) -> dict:
    rows, wired = read_rows(path), read_wired(path)
    today = args.date or date.today().isoformat()
    key = (_norm(args.surface), _norm(args.rebuilt))

    # Same (surface, rebuilt) AND same existed/why_missed -> increment. Same pair with a
    # DIFFERENT existed or why_missed is its own row (89.F7): the increment used to discard
    # the new values, and why_missed is the one column this ledger exists to produce.
    # A new row rather than text packed into the old cell keeps every cell one value.
    action, variant_of = "added", None
    same_pair = [r for r in rows if (_norm(r["surface"]), _norm(r["rebuilt"])) == key]
    exact = next((r for r in same_pair if r["existed"] == args.existed
                  and r["why_missed"] == args.why_missed), None)
    if exact:
        exact["count"] += 1
        exact["last"] = today
        action = "incremented"
    else:
        if same_pair:
            action, variant_of = "added_variant", same_pair[0]["rebuilt"]
        rows.append({"surface": args.surface, "rebuilt": args.rebuilt,
                     "existed": args.existed, "why_missed": args.why_missed,
                     "count": 1, "first": today, "last": today, "owes": ""})

    owes, note = _rung(args.surface, rows, wired)
    for r in rows:
        if _norm(r["surface"]) == key[0]:
            r["owes"] = owes
    write_rows(path, rows, wired)
    out = {"status": "ok", "action": action, "surface": args.surface,
           "surface_fires": sum(1 for r in rows if _norm(r["surface"]) == key[0]),
           "owes": owes, "ladder_note": note}
    if variant_of is not None:
        out["variant_of"] = variant_of
    return out


def cmd_wire(args, root: Path) -> dict:
    """Record that retrieval was wired in. A later fire here means the MECHANISM is wrong."""
    path = ledger_path(root)
    with inbox_lock.file_lock(path):
        return _wire_locked(args, path)


def _wire_locked(args, path: Path) -> dict:
    rows, wired = read_rows(path), read_wired(path)
    history = read_wiring_history(path)
    today = args.date or date.today().isoformat()
    at = sum(r["count"] for r in rows if _norm(r["surface"]) == _norm(args.surface))
    existing = _wired_for(args.surface, wired)
    if existing:
        # RE-WIRE KEEPS THE WATERMARK (89.F6). Overwriting fires_at_wiring with the current
        # count absorbed every post-wiring fire, so re-wiring a surface whose retrieval had
        # already failed dropped its rung from "mechanism is wrong" back to "holding". The
        # first wiring stays the baseline; each later attempt is recorded in its own table.
        history.append({"surface": args.surface, "how": args.how, "date": today})
    else:
        wired.append({"surface": args.surface, "how": args.how, "date": today,
                      "fires_at_wiring": at})
    owes, note = _rung(args.surface, rows, wired)
    for r in rows:
        if _norm(r["surface"]) == _norm(args.surface):
            r["owes"] = owes
    write_rows(path, rows, wired, history)
    return {"status": "ok", "action": "wired", "surface": args.surface,
            "how": args.how, "date": today, "owes": owes, "ladder_note": note}


def cmd_list(args, root: Path) -> dict:
    rows = read_rows(ledger_path(root))
    if args.surface:
        rows = [r for r in rows if _norm(args.surface) in _norm(r["surface"])]
    if args.due:
        rows = [r for r in rows if r["owes"] != WIRED_MARK]
    return {"status": "ok", "count": len(rows), "rows": rows}


def cmd_query(args, root: Path) -> dict:
    q = _norm(args.text)
    rows = [r for r in read_rows(ledger_path(root))
            if q in _norm(r["rebuilt"] + " " + r["surface"] + " " + r["why_missed"])]
    return {"status": "ok", "count": len(rows), "rows": rows}


def cmd_ladder(args, root: Path) -> dict:
    path = ledger_path(root)
    rows, wired = read_rows(path), read_wired(path)
    surfaces = sorted({r["surface"] for r in rows})
    out = []
    for s in surfaces:
        owes, note = _rung(s, rows, wired)
        out.append({"surface": s,
                    "fires": sum(1 for r in rows if _norm(r["surface"]) == _norm(s)),
                    "wired": bool(_wired_for(s, wired)), "owes": owes, "note": note})
    out.sort(key=lambda o: (o["owes"] == WIRED_MARK, -o["fires"]))
    return {"status": "ok", "surfaces": len(out), "total_rederivations": len(rows),
            "due": [o for o in out if o["owes"] != WIRED_MARK], "all": out}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo-root", default=".")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("append", help="record a re-derivation")
    a.add_argument("surface", help="the entry point where it happened (skill, task type)")
    a.add_argument("rebuilt", help="what was re-derived")
    a.add_argument("--existed", required=True, help="where it already existed, path:line")
    a.add_argument("--why-missed", required=True, dest="why_missed",
                   help="why the existing thing was not found. THE actionable field")
    a.add_argument("--date", help="ISO date, defaults to today")

    w = sub.add_parser("wire", help="record that retrieval was wired into a surface")
    w.add_argument("surface")
    w.add_argument("--how", required=True, help="what was wired, e.g. STEP 0 in <skill>")
    w.add_argument("--date")

    l = sub.add_parser("list")
    l.add_argument("--surface")
    l.add_argument("--due", action="store_true", help="only surfaces owing an action")

    q = sub.add_parser("query")
    q.add_argument("text")

    sub.add_parser("ladder", help="what each surface owes right now")

    args = p.parse_args(argv)
    root = Path(args.repo_root).resolve()
    fn = {"append": cmd_append, "list": cmd_list, "query": cmd_query,
          "ladder": cmd_ladder, "wire": cmd_wire}
    try:
        print(json.dumps(fn[args.cmd](args, root), indent=2))
        return 0
    except Exception as exc:  # surfaced as JSON so a caller never parses a traceback
        print(json.dumps({"status": "error", "message": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
