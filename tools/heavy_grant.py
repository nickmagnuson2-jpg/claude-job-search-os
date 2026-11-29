#!/usr/bin/env python3
"""heavy_grant.py -- the organizer's grant for one heavy job (a suite or a mutation run) in
one worktree, written before the job starts and read by the staged hook check_heavy_grant.py.

    grant --kind suite|mutation --worktree PATH --mem-free PCT --load1 N --by ORG
          [--minutes M] [--note TEXT]            append a grant (the ONLY writer)
    check --kind suite|mutation --worktree PATH  exit 0 when a fresh grant covers it
    list                                         the grants still in force, as JSON

WHY (owner-approved 2026-11-29, swarm 112926b S8; two recurring swarm lessons with no rule):
a heavy job started without the organizer's GO. On 2026-11-28 "may cut in" was read as a
grant and a mutation rerun started unasked (ORG-c9 More 3, S1 Added 16:01 item 32), and a
15-20 minute CPU-bound measurement ran with no grant (S22 item 5). The slot rule existed as
prose in every brief; it fired anyway. A grant is now a row this script writes, and the
staged hook refuses a mutation_check / mutation_sweep / `suite_record.py run` Bash command
for which no fresh row exists.

ONE DEFINITION: the file's location, its row format and what "fresh" means live here and
nowhere else. The hook imports `fresh_grant`; it never parses the file itself.

FORMAT: one JSON object per line in <main checkout>/output/heavy-grants/grants.jsonl
(output/ is gitignored by design, so nothing here reaches the public repo):

    {"kind": "suite"|"mutation", "worktree": "<absolute, resolved top level>",
     "granted_at": ISO-8601, "expires_at": ISO-8601, "minutes": M,
     "mem_free_pct": PCT, "load1": N, "by": "<org name>", "note": "..."}

The readings are required: the heavy-jobs rule grants only after the organizer reads memory
and load, and the row is the record that it did. FRESH means now < expires_at. A grant is
not consumed when a run starts: a run that fails in its first minute can be restarted under
the same grant, and the window (default 20 minutes, at most 120) bounds that.

The main checkout is the parent of `git rev-parse --git-common-dir`, so a grant written from
any worktree lands in the one file the hook reads.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inbox_lock import file_lock  # noqa: E402

KINDS = ("suite", "mutation")
GRANTS = Path("output") / "heavy-grants" / "grants.jsonl"
DEFAULT_MINUTES = 20
MAX_MINUTES = 120


class GrantError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now().astimezone()


def toplevel(path) -> Path:
    """The resolved top level of the git checkout holding `path`, or `path` resolved when it
    is not inside one."""
    p = Path(path).expanduser()
    r = subprocess.run(["git", "-C", str(p), "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() \
        else p.resolve()


def main_checkout(path) -> Path:
    """The main checkout of the repository holding `path` (git-common-dir's parent)."""
    r = subprocess.run(["git", "-C", str(Path(path).expanduser()), "rev-parse",
                        "--path-format=absolute", "--git-common-dir"],
                       capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise GrantError("not_a_repo", f"{path} is not inside a git checkout")
    return Path(r.stdout.strip()).resolve().parent


def grants_file(path) -> Path:
    return main_checkout(path) / GRANTS


def read_grants(path) -> list[dict]:
    """Every row of the grants file for the repository holding `path`. A malformed line is
    skipped: it can only fail to grant, never grant."""
    f = grants_file(path)
    if not f.is_file():
        return []
    rows = []
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _parse_ts(value) -> datetime | None:
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else None


def fresh_grant(kind: str, worktree, now: datetime | None = None) -> dict | None:
    """The newest grant still in force for `kind` in the checkout holding `worktree`, else
    None. This is the hook's whole reading of the file."""
    now = now or _now()
    top = str(toplevel(worktree))
    best = None
    for row in read_grants(worktree):
        if row.get("kind") != kind or row.get("worktree") != top:
            continue
        start, end = _parse_ts(row.get("granted_at")), _parse_ts(row.get("expires_at"))
        if start is None or end is None or not (start <= now < end):
            continue
        if best is None or end > _parse_ts(best["expires_at"]):
            best = row
    return best


def grant(kind: str, worktree, *, mem_free_pct: int, load1: float, by: str,
          minutes: int = DEFAULT_MINUTES, note: str = "", now: datetime | None = None) -> dict:
    if kind not in KINDS:
        raise GrantError("bad_kind", f"--kind must be one of {', '.join(KINDS)}")
    if not 1 <= minutes <= MAX_MINUTES:
        raise GrantError("bad_minutes", f"--minutes must be 1 to {MAX_MINUTES}")
    if not 0 <= mem_free_pct <= 100:
        raise GrantError("bad_reading", "--mem-free is a percentage, 0 to 100")
    if load1 < 0:
        raise GrantError("bad_reading", "--load1 cannot be negative")
    if not by.strip():
        raise GrantError("no_grantor", "--by names the organizer giving the grant")
    if not Path(worktree).expanduser().is_dir():
        raise GrantError("no_worktree", f"{worktree} is not a directory")
    now = now or _now()
    row = {"kind": kind, "worktree": str(toplevel(worktree)),
           "granted_at": now.isoformat(timespec="seconds"),
           "expires_at": (now + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
           "minutes": minutes, "mem_free_pct": mem_free_pct, "load1": load1,
           "by": by.strip(), "note": note}
    f = grants_file(worktree)
    f.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(f):
        with f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def _out(payload: dict, code: int) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Grant, check or list heavy-job grants.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("grant")
    g.add_argument("--kind", required=True, choices=KINDS)
    g.add_argument("--worktree", required=True)
    g.add_argument("--mem-free", type=int, required=True, help="minimum of the 3 readings, %%")
    g.add_argument("--load1", type=float, required=True)
    g.add_argument("--by", required=True)
    g.add_argument("--minutes", type=int, default=DEFAULT_MINUTES)
    g.add_argument("--note", default="")
    c = sub.add_parser("check")
    c.add_argument("--kind", required=True, choices=KINDS)
    c.add_argument("--worktree", default=".")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "grant":
            row = grant(a.kind, a.worktree, mem_free_pct=a.mem_free, load1=a.load1, by=a.by,
                        minutes=a.minutes, note=a.note)
            return _out({"status": "ok", "grant": row}, 0)
        if a.cmd == "check":
            row = fresh_grant(a.kind, a.worktree)
            return _out({"status": "ok", "granted": row is not None, "grant": row},
                        0 if row else 1)
        now = _now()
        live = [r for r in read_grants(".")
                if (_parse_ts(r.get("expires_at")) or now) > now]
        return _out({"status": "ok", "in_force": live, "file": str(grants_file("."))}, 0)
    except GrantError as e:
        return _out({"status": "error", "code": e.code, "message": str(e)}, 2)


if __name__ == "__main__":
    sys.exit(main())
