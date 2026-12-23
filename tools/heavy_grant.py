#!/usr/bin/env python3
"""heavy_grant.py -- the organizer's grant for one heavy job (a suite or a mutation run) in
one worktree, written before the job starts and read by the staged hook check_heavy_grant.py.

    grant --kind suite|mutation --worktree PATH --mem-free PCT --load1 N --by ORG
          [--minutes M] [--note TEXT]            append a grant (the ONLY writer); refused
                                                 when MAX_CONCURRENT other worktrees hold one
    release --kind suite|mutation --worktree PATH --by ORG
                                                 end that worktree's grant: its run is over
    check --kind suite|mutation --worktree PATH  exit 0 when a fresh grant covers it
    list                                         the grants still in force, as JSON
    gate on --hours H --by ORG | gate off --by ORG | gate status
                                                 the organizer's gate: the hook enforces
                                                 grants only while it is on (max 16 h)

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
and load, and the row is the record that it did. FRESH means now < expires_at and no later
release row. A grant is not consumed when a run starts: a run that fails in its first minute
can be restarted under the same grant, and the window (default 20 minutes, at most 120)
bounds that. A release row is

    {"kind": ..., "worktree": ..., "released_at": ISO-8601, "by": "<org name>"}

THE CAP (swarm 122226 S8): at most MAX_CONCURRENT worktrees hold a grant of one kind at once;
grant() refuses the next with cap_reached. A second grant for a worktree that already holds
one is the same slot. LIMITS: only grants are counted, so a run started with no grant (the
gate is off) or still going after its grant expired is not; grant minutes must cover the run.

The main checkout comes from vault_paths.main_checkout (the repo's one definition), so a grant
written from any worktree lands in the one file the hook reads.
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
from vault_paths import main_checkout as _vault_main_checkout  # noqa: E402

KINDS = ("suite", "mutation")
GRANTS = Path("output") / "heavy-grants" / "grants.jsonl"
# THE GATE (Fable r2 F1, 2026-11-29): the hook enforces grants only while the organizer has
# the gate on, so the owner's own sessions outside a swarm (the /standup step that runs
# mutation_sweep.py --targets) are never blocked. One JSON object, written only here.
GATE = Path("output") / "heavy-grants" / "gate.json"
MAX_GATE_HOURS = 16
DEFAULT_MINUTES = 20
MAX_MINUTES = 120
MAX_CONCURRENT = 2      # runs of ONE kind at once on this machine; defined here only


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
    """The main checkout of the repository holding `path`. The top level comes from git, so
    any directory inside a checkout works and a path outside one raises not_a_repo (the hook
    and the CLI rely on that); placing the main checkout from a linked worktree is
    vault_paths.main_checkout, the repo's one definition (test_main_checkout_single_source)."""
    r = subprocess.run(["git", "-C", str(Path(path).expanduser()), "rev-parse",
                        "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise GrantError("not_a_repo", f"{path} is not inside a git checkout")
    return Path(_vault_main_checkout(Path(r.stdout.strip()))).resolve()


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


def in_force(path, kind: str, now: datetime | None = None) -> list[dict]:
    """The grants of `kind` in force in the repository holding `path`, in file order: started,
    not expired, and with no release row for the same worktree after them in the file."""
    now = now or _now()
    live: list[dict] = []
    for row in read_grants(path):
        if row.get("kind") != kind:
            continue
        start, end = _parse_ts(row.get("granted_at")), _parse_ts(row.get("expires_at"))
        if "released_at" in row:
            live = [r for r in live if r.get("worktree") != row.get("worktree")]
        elif start is not None and end is not None and start <= now < end:
            live.append(row)
    return live


def fresh_grant(kind: str, worktree, now: datetime | None = None,
                any_worktree: bool = False) -> dict | None:
    """The newest grant still in force for `kind` in the checkout holding `worktree`, else
    None. This is the hook's whole reading of the file. any_worktree: a grant of the kind
    for ANY worktree of this repository counts, for a job whose directory the hook cannot
    resolve (`cd $(...)`; Fable r2 F6)."""
    top = str(toplevel(worktree))
    rows = [r for r in in_force(worktree, kind, now)
            if any_worktree or r.get("worktree") == top]
    return max(rows, key=lambda r: _parse_ts(r["expires_at"]), default=None)


def _append(f: Path, row: dict) -> None:
    """One row at the end of the grants file. The caller holds the file's lock."""
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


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
    f = grants_file(worktree)
    f.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(f):                  # the clock, the count and the append are one step
        now = now or _now()             # read before the wait, it would miss a newer grant
        row = {"kind": kind, "worktree": str(toplevel(worktree)),
               "granted_at": now.isoformat(timespec="seconds"),
               "expires_at": (now + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
               "minutes": minutes, "mem_free_pct": mem_free_pct, "load1": load1,
               "by": by.strip(), "note": note}
        holders = {r.get("worktree"): r for r in in_force(worktree, kind, now)
                   if r.get("worktree") != row["worktree"]}
        if len(holders) >= MAX_CONCURRENT:
            held = "; ".join(f"{w} until {r['expires_at']} (granted by {r.get('by')})"
                             for w, r in holders.items())
            raise GrantError("cap_reached", f"the limit is {MAX_CONCURRENT} at once for {kind}, "
                             f"held by {held}. Wait for one to end, or "
                             "release one whose run is over (heavy_grant.py release)")
        _append(f, row)
    return row


def release(kind: str, worktree, *, by: str, repo=None, now: datetime | None = None) -> dict:
    """End every grant of `kind` that `worktree` holds. Refused when it holds none, so another
    worktree's grant is never touched. `repo` is any path in the repository, for a worktree
    that has been removed (default: `worktree`)."""
    if kind not in KINDS:
        raise GrantError("bad_kind", f"--kind must be one of {', '.join(KINDS)}")
    if not by.strip():
        raise GrantError("no_grantor", "--by names the organizer releasing the grant")
    repo = worktree if repo is None else repo
    f = grants_file(repo)
    with file_lock(f):
        now = now or _now()             # as in grant()
        row = {"kind": kind, "worktree": str(toplevel(worktree)),
               "released_at": now.isoformat(timespec="seconds"), "by": by.strip()}
        if not any(r.get("worktree") == row["worktree"] for r in in_force(repo, kind, now)):
            raise GrantError("no_grant", f"{row['worktree']} holds no {kind} grant in force; "
                                         "nothing released")
        _append(f, row)
    return row


def read_gate(path) -> dict | None:
    """The gate row, None when there is no gate file. A file that is not a JSON object is
    returned as {"malformed": True}: only this module writes it, so a broken one means a
    run is in progress and something went wrong."""
    f = main_checkout(path) / GATE
    if not f.is_file():
        return None
    try:
        row = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"malformed": True}
    return row if isinstance(row, dict) else {"malformed": True}


def gate_active(path, now: datetime | None = None) -> bool:
    """True while the organizer's gate is on: set, not turned off, and before its until.
    No gate file: off. A malformed file: on (fail closed while a run is in progress)."""
    row = read_gate(path)
    if row is None:
        return False
    if row.get("malformed"):
        return True
    if not row.get("on"):
        return False
    until = _parse_ts(row.get("until"))
    return True if until is None else (now or _now()) < until   # on with no end: on


def _write_gate(path, row: dict) -> dict:
    f = main_checkout(path) / GATE
    f.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(f):
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(f)
    return row


def gate_on(path, *, until: datetime, by: str, now: datetime | None = None) -> dict:
    now = now or _now()
    if not by.strip():
        raise GrantError("no_grantor", "--by names the organizer setting the gate")
    if not now < until <= now + timedelta(hours=MAX_GATE_HOURS):
        raise GrantError("bad_until", f"the gate must end after now and within "
                                      f"{MAX_GATE_HOURS} hours")
    return _write_gate(path, {"on": True, "until": until.isoformat(timespec="seconds"),
                              "by": by.strip(), "set_at": now.isoformat(timespec="seconds")})


def gate_off(path, *, by: str, now: datetime | None = None) -> dict:
    now = now or _now()
    if not by.strip():
        raise GrantError("no_grantor", "--by names the organizer turning the gate off")
    return _write_gate(path, {"on": False, "until": None, "by": by.strip(),
                              "set_at": now.isoformat(timespec="seconds")})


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
    r = sub.add_parser("release", help="end a worktree's grant once its run is over")
    r.add_argument("--kind", required=True, choices=KINDS)
    r.add_argument("--worktree", required=True)
    r.add_argument("--by", required=True)
    c = sub.add_parser("check")
    c.add_argument("--kind", required=True, choices=KINDS)
    c.add_argument("--worktree", default=".")
    sub.add_parser("list")
    gp = sub.add_parser("gate", help="turn the organizer's gate on or off, or show it")
    gsub = gp.add_subparsers(dest="gate_cmd", required=True)
    gon = gsub.add_parser("on")
    gon.add_argument("--hours", type=float, required=True)
    gon.add_argument("--by", required=True)
    goff = gsub.add_parser("off")
    goff.add_argument("--by", required=True)
    gsub.add_parser("status")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "grant":
            row = grant(a.kind, a.worktree, mem_free_pct=a.mem_free, load1=a.load1, by=a.by,
                        minutes=a.minutes, note=a.note)
            return _out({"status": "ok", "grant": row}, 0)
        if a.cmd == "release":
            return _out({"status": "ok", "released": release(a.kind, a.worktree, by=a.by,
                                                             repo=".")}, 0)
        if a.cmd == "gate":
            if a.gate_cmd == "on":
                now = _now()
                row = gate_on(".", until=now + timedelta(hours=a.hours), by=a.by, now=now)
                return _out({"status": "ok", "gate": row}, 0)
            if a.gate_cmd == "off":
                return _out({"status": "ok", "gate": gate_off(".", by=a.by)}, 0)
            return _out({"status": "ok", "active": gate_active("."), "gate": read_gate(".")}, 0)
        if a.cmd == "check":
            row = fresh_grant(a.kind, a.worktree)
            return _out({"status": "ok", "granted": row is not None, "grant": row},
                        0 if row else 1)
        live = [r for k in KINDS for r in in_force(".", k)]
        return _out({"status": "ok", "in_force": live, "file": str(grants_file("."))}, 0)
    except GrantError as e:
        return _out({"status": "error", "code": e.code, "message": str(e)}, 2)


if __name__ == "__main__":
    sys.exit(main())
