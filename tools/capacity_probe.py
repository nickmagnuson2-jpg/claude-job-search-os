#!/usr/bin/env python3
"""Memory and load against live sessions, one tsv row per sample (S10, overnight 2026-11-29).

Replaces the per-run capacity_probe.sh. Each sample takes N `memory_pressure` readings GAP
seconds apart and keeps the MINIMUM (org 2f lesson 5: free memory swings 30-56% within
seconds, so one reading is not a reading), the 1- and 5-minute load, the count of processes
named `claude`, and the count of pytest and mutation_check runs.

A run is matched on the process's parsed argv, never on a substring of its command line: a
claude prompt, grep or echo that MENTIONS mutation_check is not a run (the org's 11:50 probe
counted one). A run is argv[0] = pytest, or argv[0] = a python interpreter whose first
non-option argument is `-m pytest`, `-m [pkg.]mutation_check`, a pytest script, or a
mutation_check.py script.
A mutation_check.py run from a scratch copy counts (capacity_probe.sh required the path
`tools/mutation_check.py` and read 0 while S7's scratch-copy run was live, 2026-11-28 12:12).
The pytest that mutation_check spawns counts as a pytest process too. An --in-worktree run
is one parent plus one child mutation_check process; the child (parent pid is a mutation
run) is not counted again.
Sessions are counted from `ps -axo comm=`, not `pgrep -x claude`: pgrep leaves out its own
ancestors, so run from inside a claude session it reads one short (12:12: pgrep 9, ps 10,
the missing pid was the calling session's own claude).
LIMIT: `ps -o args` does not quote, so an argv element containing a space is split; the repo
path has none.

The `slots` field reports what the brief's Heavy-jobs floor would allow (2 at >= --both-pct
free with load1 < --max-load, 1 at >= --one-pct, else 0). It reports; it does not grant. The
org's own readings stay the only start gate.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/capacity_probe.py --out output/<run>/lane-capacity.tsv \
      [--readings 3] [--gap 5] [--interval 120] [--both-pct 40] [--one-pct 25] [--max-load 10] [--json]

--interval 0 (default) takes one sample and exits; a positive value loops. The tsv's columns
match capacity_probe.sh, so an existing file keeps appending; a file with any other header is
refused (exit 2) rather than misaligned, as is an --out that is a directory or not text.
Exit 0 ok, 1 ps failed (the row records ps_failed), 2 usage, header or --out error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from count_report import format_line  # noqa: E402  (a count states its reach)

COLUMNS = ("time", "mem_free_min_pct", "load1", "load5", "claude_sessions", "pytest_procs", "mutation_procs")
FREE_RE = re.compile(r"free percentage:\s*(\d+)%", re.I)
PYTHON_RE = re.compile(r"^python[0-9.]*$", re.I)
# Interpreter options that take a value as the next argv element.
OPTS_WITH_VALUE = {"-W", "-X", "-Q"}


class HeaderMismatch(Exception):
    pass


class PsFailed(Exception):
    """ps exited nonzero: its table is not a reading, so no count may be taken from it."""


def parse_free_pct(text: str) -> int | None:
    m = FREE_RE.search(text)
    return int(m.group(1)) if m else None


def read_free_pct() -> int | None:
    try:
        r = subprocess.run(["memory_pressure"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_free_pct(r.stdout)


def min_free_pct(reader: Callable[[], int | None], n: int, gap: float,
                 sleep: Callable[[float], None] | None = None) -> int | None:
    sleep = sleep or time.sleep  # looked up per call, not bound at import (Fable narrow F1)
    vals = []
    for i in range(n):
        v = reader()
        if v is not None:
            vals.append(v)
        if i < n - 1:
            sleep(gap)
    return min(vals) if vals else None


def _base(p: str) -> str:
    return p.rsplit("/", 1)[-1]


def classify_argv(argv: list[str]) -> str | None:
    """'pytest' / 'mutation' / None for one process's argv."""
    if not argv:
        return None
    if _base(argv[0]) == "pytest":
        return "pytest"
    if not PYTHON_RE.match(_base(argv[0])):
        return None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a.startswith("-m") and not a.startswith("--"):
            # `-m mod` or the attached form `-mmod` (Fable r2 F4)
            mod = a[2:] or (argv[i + 1] if i + 1 < len(argv) else "")
            if mod == "pytest":
                return "pytest"
            if mod.rsplit(".", 1)[-1] == "mutation_check":
                return "mutation"
            return None
        if a == "-c":
            return None
        if a in OPTS_WITH_VALUE:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        b = _base(a)
        if b == "pytest":
            return "pytest"
        if b == "mutation_check.py":
            return "mutation"
        return None
    return None


SCOPE = "processes in ps -axo pid=,ppid=,args="
NOT_A_RUN = "not a pytest or mutation run"
PS_FAILED = "ps_failed"
WT_CHILD = "--in-worktree child of a counted run"
UNDER_PYTEST = "under a pytest run (a test fixture or nested pytest)"


def _has_pytest_ancestor(pid: int, parent: dict, kind: dict, limit: int = 64) -> bool:
    """True if one of the first `limit` ancestors of `pid` (walked through ppid) is a pytest
    process. The step bound also ends a ppid cycle, which a stale ps table can contain."""
    cur = parent.get(pid)
    for _ in range(limit):  # past the top (cur None) every lookup is None, so no early exit
        if kind.get(cur) == "pytest":
            return True
        cur = parent.get(cur)
    return False


def job_counts(rows: list[str]) -> tuple[dict[str, int], int, dict[str, int]]:
    """(runs per kind, population, exclusions) over `ps -axo pid=,ppid=,args=` rows (a bare
    args line is also accepted). Every row is either counted or excluded with a reason, so
    the three conserve, as count_report requires.

    A mutation process whose parent is itself a mutation process is the --in-worktree child
    of a run already counted (mutation_check.py runs the worktree's copy and waits on it), so
    it is not counted again (Fable r2 F1, P0: one run read as 2). Its pytest children still
    count as pytest processes.

    A process with a pytest ancestor, through a shell or not, is a test fixture or a nested
    pytest started by a suite, not a run (org 9f 12:56: a suite started mutation_check as a
    fixture and it counted as a run). The pytest a mutation run starts still counts.
    LIMIT: an orphaned fixture whose suite has exited (ppid 1) is counted; matching its cwd
    under a pytest basetemp would need lsof per process, which this probe does not run."""
    procs = []
    for line in rows:
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            pid, ppid, argv = int(parts[0]), int(parts[1]), parts[2:]
        else:
            pid, ppid, argv = None, None, parts
        procs.append((pid, ppid, classify_argv(argv)))
    parent = {pid: ppid for pid, ppid, _ in procs if pid is not None}
    kind = {pid: k for pid, _, k in procs if pid is not None}
    mutation_pids = {pid for pid, k in kind.items() if k == "mutation"}
    out = {"pytest": 0, "mutation": 0}
    excluded = {NOT_A_RUN: 0, WT_CHILD: 0, UNDER_PYTEST: 0}
    for pid, ppid, k in procs:
        if not k:
            excluded[NOT_A_RUN] += 1
        elif k == "mutation" and ppid in mutation_pids:
            excluded[WT_CHILD] += 1
        elif pid is not None and _has_pytest_ancestor(pid, parent, kind):
            excluded[UNDER_PYTEST] += 1
        else:
            out[k] += 1
    return out, len(procs), {r: n for r, n in excluded.items() if n}


def count_jobs(rows: list[str]) -> dict[str, int]:
    """Runs per kind; see job_counts for what is excluded and why."""
    return job_counts(rows)[0]


def count_named(comms: list[str], name: str) -> int:
    return sum(1 for c in comms if _base(c.strip()) == name)


def _ps(fields: str) -> list[str]:
    """`ps -axo` with the comma-separated `fields`, headers suppressed. Raises PsFailed when ps
    exits nonzero: an empty table read as data recorded 0 runs (Fable coverage F2)."""
    spec = ",".join(f"{f}=" for f in fields.split(","))
    r = subprocess.run(["ps", "-axo", spec], capture_output=True, text=True)
    if r.returncode != 0:
        raise PsFailed(f"ps failed (rc {r.returncode}): {r.stderr.strip()[:200]}")
    return r.stdout.splitlines()


def slots(mem: int | None, load1: float, both_pct: float = 40, one_pct: float = 25,
          max_load: float = 10) -> int:
    if mem is None:
        return 0
    if mem >= both_pct and load1 < max_load:
        return 2
    if mem >= one_pct:
        return 1
    return 0


def append_row(path: Path, row: dict) -> None:
    header = "\t".join(COLUMNS)
    if path.exists() and path.stat().st_size:
        first = path.read_text(encoding="utf-8").splitlines()[0]
        if first != header:
            raise HeaderMismatch(f"{path} header is {first!r}, expected {header!r}")
        prefix = ""
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = header + "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(prefix + "\t".join(str(row[c]) for c in COLUMNS) + "\n")


def sample(readings: int, gap: float) -> dict:
    """One row. If ps fails, the three counts read `ps_failed` and the scope line says why:
    the tsv records the error in the row, never zeros."""
    mem = min_free_pct(read_free_pct, readings, gap)
    l1, l5, _ = os.getloadavg()
    row = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "mem_free_min_pct": "" if mem is None else mem,
           "load1": f"{l1:.2f}", "load5": f"{l5:.2f}"}
    try:
        jobs, population, excluded = job_counts(_ps("pid,ppid,args"))
        sessions = count_named(_ps("comm"), "claude")
    except PsFailed as e:
        return {**row, "claude_sessions": PS_FAILED, "pytest_procs": PS_FAILED,
                "mutation_procs": PS_FAILED, "scope": f"scope: {e}"}
    return {**row, "claude_sessions": sessions,
            "pytest_procs": jobs["pytest"], "mutation_procs": jobs["mutation"],
            # The counts' reach (count_report): not a tsv column, so the file keeps its shape.
            "scope": format_line(SCOPE, population, sum(jobs.values()), excluded)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--readings", type=int, default=3)
    ap.add_argument("--gap", type=float, default=5.0)
    ap.add_argument("--interval", type=float, default=0.0)
    ap.add_argument("--both-pct", type=float, default=40.0)
    ap.add_argument("--one-pct", type=float, default=25.0)
    ap.add_argument("--max-load", type=float, default=10.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.readings < 1:
        ap.error("--readings must be at least 1")
    if a.gap < 0 or a.interval < 0:
        ap.error("--gap and --interval must be >= 0")
    policy = {"both_pct": a.both_pct, "one_pct": a.one_pct, "max_load": a.max_load}
    while True:
        row = sample(a.readings, a.gap)
        try:
            append_row(a.out, row)
        except HeaderMismatch as e:
            print(json.dumps({"status": "error", "code": "header_mismatch", "message": str(e)}))
            return 2
        except (OSError, UnicodeDecodeError) as e:  # --out is a directory, unwritable or not text (Grok r2 F3)
            print(json.dumps({"status": "error", "code": "out_unusable", "message": str(e)}))
            return 2
        mem = row["mem_free_min_pct"]
        n = slots(None if mem == "" else int(mem), float(row["load1"]), **policy)
        if a.json:
            print(json.dumps({**row, "slots": n, "policy": policy, "readings": a.readings, "out": str(a.out)}))
        else:
            print(row["scope"], file=sys.stderr)
            print("\t".join(str(row[c]) for c in COLUMNS) + f"\tslots={n} "
                  f"(both>={a.both_pct:g}% & load1<{a.max_load:g}, one>={a.one_pct:g}%)")
        sys.stdout.flush()
        if a.interval <= 0:
            return 1 if row["pytest_procs"] == PS_FAILED else 0
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
