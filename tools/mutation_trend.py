#!/usr/bin/env python3
"""
mutation_trend.py — longitudinal record of how much of the tool corpus is protected.

WHY. `mutation_report.py` answers "where does the corpus stand right now". It cannot answer
"is this getting better", because each sweep overwrites the last. The single number worth
watching is the share of mutated decisions that survive: 34% on 2026-09-02 (3,657 of 10,794).
A number nobody records cannot be a target.

APPEND-ONLY, newest-last, one row per recorded sweep. Never rewrite a historical row: the
whole value is the series. Re-recording the same baseline mtime is refused rather than
duplicated, so a second `record` after a re-read is a no-op instead of a fake data point.

  record     read a baseline.jsonl, append one dated row (refuses an unchanged baseline)
  show       print the series with deltas
  first-run  print one line: the share of changed-line breaks that the first run of a file on
             a branch missed, per week. It answers another question, whether new tests are
             better the first time, from the rows mutation_check.py writes. /standup prints it.

`record` and `show` take --state-dir (default: the live baseline directory).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # so `import tools.<name>` finds siblings too (S2b, 2026-11-25)
import count_report  # noqa: E402
import mutation_state  # noqa: E402
DEFAULT_STATE = mutation_state.state_dir()
TREND_NAME = mutation_state.TREND_NAME

# First runs count from this Monday. Branches that were open when the result row was built
# (2026-12-27) had their first runs before it, so their next run would pass for a first one.
SERIES_START = dt.date(2027, 1, 4)
MIN_RUNS = 20       # a choice, not a measurement: a week with fewer is shown, not compared
GROUP = 4           # weeks compared with the same number of weeks before them

# The aggregation lives in mutation_state, because mutation_report.py had its own inline
# copy of the same domain rule and the two had already diverged. `summarise` is
# re-exported because callers and tests use it from here. The trend file is read with the
# same JSONL reader as the baseline (mutation_state.read_rows), which is what the deleted
# load_trend duplicated line for line.
summarise = mutation_state.summarise


def cmd_record(state_dir: Path, note: str) -> int:
    baseline = state_dir / "baseline.jsonl"
    if not baseline.exists():
        print(json.dumps({"status": "error", "message": f"no baseline at {baseline}"}))
        return 1
    trend_path = state_dir / TREND_NAME
    stamp = dt.datetime.fromtimestamp(baseline.stat().st_mtime).isoformat(timespec="seconds")
    existing = mutation_state.read_rows(trend_path)
    if any(e.get("baseline_mtime") == stamp for e in existing):
        print(json.dumps({"status": "skipped",
                          "message": "this baseline is already recorded; nothing appended",
                          "baseline_mtime": stamp}))
        return 0
    entry = {"recorded": dt.date.today().isoformat(), "baseline_mtime": stamp}
    rows = mutation_state.read_rows(baseline)
    deduped = mutation_state.latest_per_tool(rows)
    entry |= summarise(deduped)
    # Recorded so a future reader can see the append-only file was collapsed, and by how
    # much. A silent dedupe would make the 175-vs-123 discrepancy invisible again.
    entry["baseline_rows"] = len(rows)
    entry["baseline_tools"] = len(deduped)
    if note:
        entry["note"] = note
    with trend_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    print(json.dumps({"status": "ok", "appended": entry}, indent=2))
    return 0


def cmd_show(state_dir: Path) -> int:
    entries = mutation_state.read_rows(state_dir / TREND_NAME)
    if not entries:
        print("no trend recorded yet — run: python3 tools/mutation_trend.py record")
        return 0
    print(f"{'date':<12}{'survival':>10}{'delta':>9}{'survived':>10}"
          f"{'mutants':>9}{'clean':>7}{'no verdict':>12}")
    print("-" * 69)
    prev = None
    for e in entries:
        pct = e.get("survival_pct")
        delta = "" if prev is None or pct is None else f"{pct - prev:+.2f}"
        print(f"{e['recorded']:<12}{(str(pct) + '%'):>10}{delta:>9}"
              f"{e['survived']:>10}{e['mutants']:>9}{e['tools_clean']:>7}"
              f"{e['tools_no_verdict']:>12}")
        if pct is not None:
            prev = pct
    first, last = entries[0], entries[-1]
    if len(entries) > 1 and first.get("survival_pct") and last.get("survival_pct"):
        print(f"\nsince {first['recorded']}: "
              f"{last['survival_pct'] - first['survival_pct']:+.2f} points")
    return 0


def first_runs(rows: list[dict]) -> list[dict]:
    """The one definition of a first run: the earliest row of a file on a branch, kept when it
    measured changed lines only. A whole-file first run is not comparable, and the run after
    it is not a first run. mutation_check.py writes no row for a run that was refused or
    killed or tried no break, so every row is a finished run."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: dt.datetime.fromisoformat(r["started_at"])):
        work = (r["target"], r["branch"])
        if r["branch"] is None or work in seen:
            continue
        seen.add(work)
        if r["scope"] == "changed_lines_only":
            out.append(r)
    return out


def _share(runs: list[dict]) -> tuple[float, str]:
    """Percent missed over all breaks of `runs`, and the same as text with its counts."""
    missed, tried = sum(r["missed"] for r in runs), sum(r["tried"] for r in runs)
    pct = round(100 * missed / tried, 1)
    return pct, f"{pct}% ({missed} of {tried}, {len(runs)} runs)"


def first_run_line(rows: list[dict], today: dt.date) -> str:
    """The weekly line. Only complete weeks count, Monday to Sunday."""
    monday = max(today - dt.timedelta(days=today.weekday()), SERIES_START)
    weeks = [[] for _ in range((monday - SERIES_START).days // 7)]
    for r in first_runs(rows):
        n = (dt.datetime.fromisoformat(r["started_at"]).date() - SERIES_START).days // 7
        if 0 <= n < len(weeks):
            weeks[n].append(r)
    compared = [w for w in weeks if len(w) >= MIN_RUNS]
    if not weeks:
        line = f"Tests: counting starts on {SERIES_START}."
    elif not weeks[-1]:
        line = "Tests: no first run last week."
    else:
        line = ("Tests: share of deliberate breaks that new tests missed on their first run, "
                f"last week: {_share(weeks[-1])[1]}.")
        if len(weeks[-1]) < MIN_RUNS:
            line += f" Under {MIN_RUNS} runs, so this week is not compared."
    if len(compared) >= 2 * GROUP:
        new, new_text = _share(sum(compared[-GROUP:], []))
        old, old_text = _share(sum(compared[-2 * GROUP:-GROUP], []))
        word = "better" if new < old else "worse" if new > old else "no change"
        return f"{line} Last {GROUP} weeks {new_text}, the {GROUP} before {old_text}: {word}."
    if len(compared) >= GROUP:
        line += f" Baseline {_share(sum(compared[:GROUP], []))[1]}."
    else:
        end = monday + dt.timedelta(weeks=GROUP - len(compared), days=-1)
        line += f" Baseline until {end}."
    first = monday + dt.timedelta(weeks=2 * GROUP - len(compared))
    return f"{line} From {first} this line can say better or worse."


def cmd_first_run(path: Path | None, today: dt.date) -> int:
    if path is None:
        # Imported here: only this command needs the file mutation_check.py writes.
        import mutation_check
        import vault_paths
        root = vault_paths.main_checkout(Path(__file__).resolve().parents[1])
        path = Path(root) / mutation_check.RESULT_ROWS
    try:
        if not path.exists():
            raise OSError(f"no file {path}")
        rows = mutation_state.read_rows(path)
        line, first = first_run_line(rows, today), len(first_runs(rows))
        # On stderr: the line on stdout is what /standup prints.
        count_report.report(f"first runs on changed lines in {path.name}", len(rows), first,
                            {"later run, other scope or no branch": len(rows) - first},
                            file=sys.stderr)
        print(line)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Tests: first-run share unavailable ({type(e).__name__}: {e})")
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["record", "show", "first-run"])
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--note", default="", help="short label for this data point")
    ap.add_argument("--rows", type=Path, help="first-run: another result file")
    ap.add_argument("--today", type=dt.date.fromisoformat,
                    help="first-run: print the line as of this day")
    args = ap.parse_args(argv)
    if args.command == "first-run":
        return cmd_first_run(args.rows, args.today or dt.date.today())
    if args.rows or args.today:
        ap.error("only first-run takes --rows and --today")
    if args.command == "record":
        return cmd_record(args.state_dir, args.note)
    return cmd_show(args.state_dir)


if __name__ == "__main__":
    sys.exit(main())
