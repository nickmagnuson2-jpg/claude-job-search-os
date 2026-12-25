#!/usr/bin/env python3
"""swarm_status.py -- three lines: what needs the owner, what runs, what comes next.

The owner often asks where things stand. Every line is read from
records, never from a typed status: the decision queue (open questions), swarm events (a push
line shown and not yet pushed; launch end times), suite_record.py status (running suites) and
the heavy-job grants. Read-only.

  PYTHONIOENCODING=utf-8 python3 tools/swarm_status.py [--repo-root .]

A source that cannot be read is named on line 1, so "nothing" always means "read, and empty".
Exit 0 every source read; 1 at least one was not.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_write as dw  # noqa: E402
import heavy_grant as hg  # noqa: E402
import swarm_events as se  # noqa: E402
import swarm_watch  # noqa: E402

SHOWN = 3       # newest questions named on line 1


def _clock(ts: datetime) -> str:
    return ts.astimezone().strftime("%m-%d %H:%M")


def _when(value) -> datetime | None:
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else None


def _present(path: Path) -> Path:
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist")
    return path


def _bad_lines(path: Path) -> list[str]:
    """What the source's own reader skips without a word: lines that are not JSON objects."""
    bad = 0
    for line in _present(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            bad += bool(line.strip()) and not isinstance(json.loads(line), dict)
        except ValueError:
            bad += 1
    return [f"{bad} lines that are not records"] if bad else []


def _questions(root: Path, now: datetime) -> dict:
    path = _present(dw.paths(dw.resolve_main(root))["questions"])
    qs = list(dw.open_questions(dw.load_events(path)))
    if not qs:
        return {}
    more = f" and {len(qs) - SHOWN} older" if len(qs) > SHOWN else ""
    return {"needs": [f"answer {', '.join(qs[-SHOWN:][::-1])}{more} (decision_write.py list)"]}


def _events(root: Path, now: datetime) -> dict:
    out: dict = {"unread": _bad_lines(se.events_path(root))}
    rows = se.read(root)
    pushes = [r for r in rows if r.get("kind") in ("push_line_shown", "pushed")]
    if pushes and pushes[-1]["kind"] == "push_line_shown":
        out["needs"] = [f"push {str(pushes[-1].get('tip'))[:8]} to main"]
    # Only the newest launch: an earlier swarm can have closed before the end it planned.
    launch = next((r for r in reversed(rows) if r.get("kind") == "launch"), {})
    end = _when(launch.get("ends_at"))
    out["next"] = [(end, f"swarm {launch['stem']} ends")] if end and end > now else []
    return out


def _suites(root: Path, now: datetime) -> dict:
    got = swarm_watch.suite_status(root)
    if got["state"] not in ("free", "held"):
        raise RuntimeError(f"state {got['state']}")
    held = got["detail"].get("held") or []
    return {"runs": [(("suite", h.get("branch")), f"suite {h.get('branch')} since "
                      + (_clock(t) if (t := _when(h.get("started_at"))) else "an unknown time"))
                     for h in held]}


def _grants(root: Path, now: datetime) -> dict:
    out: dict = {"unread": _bad_lines(hg.grants_file(root)), "runs": [], "next": []}
    for kind in ("mutation", "suite"):
        by_worktree: dict = {}
        for g in hg.in_force(root, kind, now):
            by_worktree.setdefault(g["worktree"], []).append(g)
        for worktree, grants in by_worktree.items():      # an extended grant is one entry
            name = f"{kind} grant {Path(worktree).name}"
            since = min(_when(g["granted_at"]) for g in grants)
            out["runs"].append(((kind, se.branch_of(worktree) or worktree),
                                f"{name} since {_clock(since)}"))
            out["next"].append((max(_when(g["expires_at"]) for g in grants), f"{name} ends"))
    return out


SOURCES = {"decision queue": _questions, "swarm events": _events, "suite status": _suites,
           "grants": _grants}


def status(root: Path, now: datetime | None = None) -> tuple[list[str], bool]:
    """(the three lines, was every source read)."""
    now = now or datetime.now(timezone.utc)
    got: dict = {"needs": [], "runs": [], "next": []}
    unread = []
    for name, read in SOURCES.items():
        try:
            found = read(root, now)
            unread += [f"{name} ({why})" for why in found.pop("unread", [])]
            for key, items in found.items():
                got[key] += items
        except Exception as e:  # noqa: BLE001 -- named on line 1, never shown as "nothing"
            unread.append(f"{name} ({type(e).__name__}: {e})")
    needs = "; ".join(got["needs"])
    if unread:
        needs = "; ".join(filter(None, [needs, "NOT READ: " + ", ".join(unread)]))
    runs: dict = {}
    for job, text in got["runs"]:       # a suite is read before its grant, so the run is shown
        runs.setdefault(job, text)
    first = min(got["next"], default=None)
    return ([f"Needs you: {needs or 'nothing'}",
             f"Running: {'; '.join(runs.values()) or 'nothing recorded'}",
             f"Next: {f'{first[1]} at {_clock(first[0])}' if first else 'no time on record'}"],
            not unread)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    lines, complete = status(Path(ap.parse_args(argv).repo_root).resolve())
    print("\n".join(lines))
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
