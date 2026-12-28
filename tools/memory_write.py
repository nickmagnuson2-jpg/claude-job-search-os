#!/usr/bin/env python3
"""memory_write.py: the command-line writer for memory-rule frontmatter state.

WHY IT EXISTS (B2 of the 2026-11-22 learning-loop build, org job-search-68). A replay of
every Bash call in the session transcripts that wrote a memory rule file found state
fields (`promoted`, `occurrences`, `last_cited`, ...) changed with `sed -i` or an inline
Python `str.replace`. Nothing validated those edits, so a typo'd token or a broken YAML
line landed silently. The write-time hook (check_memory_frontmatter_write.py) now blocks
those shapes and routes them here, where every change goes through
`memory_frontmatter.write()` or `memory_frontmatter.record_fire()`.

Subcommands:

  set <file> <key>=<value> [<key>=<value> ...]
      Set frontmatter keys through memory_frontmatter.write(): validated against
      learning_state, atomic, nothing else in the file changes. `occurrences` is refused:
      a count is never machine-written (state matrix; Nick's 2026-09-15 decision). Use
      `bump` to record a fire you witnessed.

  bump <file> --fire "<what happened, YYYY-MM-DD>" [--gate past|stopped|unknown]
      Record ONE fire you witnessed: occurrences + 1 and a dated evidence line at the end
      of the body, through memory_frontmatter.record_fire(), the only code path that
      changes `occurrences`. --gate says what the rule's own gate did and is required on a
      closed rule: `past` (it got past the gate, or happened where the gate does not look)
      also adds the fire's date, the first one in --fire, to the `past_gate` field, and is
      refused when that date is not later than the day it closed; two different such dates make the
      rule due again (learning_ledger.close_defects; Nick, 2026-12-24). `stopped` and
      `unknown` only add to the count. The answer is kept at the end of the evidence line.
      For a fire already on file: set <file> past_gate="<dates>".

  start-count <file> --promoted <token> --reopen-gate "<gate>" --reopen-at <n>
      Give a rule file that has no `occurrences` the counting keys, once, through
      memory_frontmatter.start_count(): occurrences 0 plus promoted, reopen_gate and
      reopen_at. Refused when the file already has occurrences. Each witnessed fire after it
      is one `bump` (RULING Q233 a, 2026-12-15).

WHO MAY CALL IT. A session recording what it saw. No detector, launchd job, scan or other
automatic path may call `bump` (or `set` on a count it inferred): a count records a
witnessed event. Enforcement is a TRIPWIRE, not a boundary: both subcommands refuse unless
CLAUDECODE=1 is in the environment, which Claude Code sets in every Bash call and launchd
and cron do not. Headless Claude jobs (`claude -p`, codex_verify, mutation runs) also
carry CLAUDECODE, so the tripwire does not stop them; the rule above does.

  bump-from-lessons [--repo-root DIR] --dry-run
      The swarm-lessons drain (S6, 2026-11-29b; Nick's E2 ruling: automatic bumps for exact
      matches only). Reads learning_ledger's swarm-lessons lane and, for each lesson that names
      exactly one existing rule (learning_ledger.exact_rule_match, the one match function),
      plans one bump. A lesson whose ref or swarm folder the rule body already cites is
      already recorded and never bumped again. Every lesson lands in exactly one bucket of
      PLAN_BUCKETS, by learning_ledger.classify_swarm_lessons (Q97, 2026-12-04): a lesson that
      names no rule or two, proposes the rule, or whose rule file record_fire would refuse
      goes to `to_nick` with its reason; none is skipped. --dry-run prints the exact bump
      commands and writes nothing. Without --dry-run it bumps each planned exact match through
      record_fire (AUTO_BUMP_ENABLED, the one switch; on since Nick's 2026-12-02 ruling, and a
      test pins it on).

<file> is a rule file name (resolved in the live memory folder of the main checkout) or a
path. --memory-dir overrides the folder (tests, dry runs on a copy).

Output: one JSON object on stdout. Exit 0 on success, 1 when the write was refused
(nothing written; `reasons` lists why), 2 on a usage error. One exit 1 has written: action
`bumped_but_past_gate_not_saved`, where the fire is counted and must not be bumped again.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/memory_write.py set feedback_x.md promoted="hook, 2026-11-22" reopen_at=3
  PYTHONIOENCODING=utf-8 python3 tools/memory_write.py bump feedback_x.md --fire "2026-11-22: blocked a sed on lessons.md"
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_frontmatter as mf  # noqa: E402
from learning_ledger import (DISPOSITION_OPEN, NOT_A_FIRE_RE,  # noqa: E402,F401
                             classify_swarm_lessons, exact_rule_match, lesson_cited,
                             read_swarm_lessons)
from hook_runtime import claude_project_dir  # noqa: E402
from md_table import writer_lock  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

# Pointers (a superseded path, a skill_file) resolve against the MAIN checkout: gitignored
# targets (framework/, memory/, data/) exist only there, so a run from a worktree would
# refuse a valid pointer (77's finding, 2026-11-22).
POINTER_ROOT = main_checkout(REPO_ROOT)
TRIPWIRE_ENV = "CLAUDECODE"
# The automatic exact-match bump. ON: Nick, 2026-12-02 14:22 item 4 (orchestration.md),
# "automatic occurrence bumps for exact rule matches: YES". L3 unit 8, swarm 120226.
AUTO_BUMP_ENABLED = True
# NOT_A_FIRE_RE moved to learning_ledger with the one classifier (Q97, 2026-12-04); imported
# above so existing callers keep the name.


def default_memory_dir() -> Path:
    """The live memory tier of the main checkout (a worktree resolves to main's folder)."""
    return claude_project_dir(main_checkout(REPO_ROOT)) / "memory"


def rule_lock(path: Path):
    """Hold the rule file from the read to the write: 40 bumps, 8 at once, all reported a fire
    and 27 were in the files (2026-12-28). Not free in time: WriteRefused."""
    return writer_lock(path, lambda message: mf.WriteRefused([message]))


def resolve(spec: str, memory_dir: Path) -> Path:
    """A bare file name resolves inside memory_dir; anything with a slash is a path."""
    if "/" in spec:
        return Path(os.path.expanduser(spec))
    return memory_dir / spec


def tripwire_refusal() -> str | None:
    if os.environ.get(TRIPWIRE_ENV) != "1":
        return (f"{TRIPWIRE_ENV}=1 is not set: memory_write records what a session "
                f"witnessed and is not for detectors, launchd or cron jobs")
    return None


# Keys the state matrix types as integers. A CLI value is a string, and the validator
# refuses reopen_at="3" (Grok r1 F1, 2026-11-22), so a digit string becomes an int here.
INT_KEYS = frozenset({"reopen_at"})


def parse_assignments(pairs: list[str]) -> tuple[dict, list[str]]:
    updates: dict = {}
    errors: list[str] = []
    for pair in pairs:
        key, sep, value = pair.partition("=")
        key = key.strip()
        if not sep or not key:
            errors.append(f"{pair!r}: expected key=value")
        elif key in updates:
            errors.append(f"{key}: given twice")
        else:
            updates[key] = int(value) if key in INT_KEYS and value.isdigit() else value
    return updates, errors


def emit(payload: dict, code: int) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return code


# The keys whose change can make, unmake or re-point a close (RULING Q122).
CLOSE_KEYS = frozenset({"promoted", "terminal", "exit_path", "exit1_gate", "exit1_evidence",
                        "skill_file", "skill_step", "reopen_gate"})


def close_refusal(path: Path, updates: dict, memory_dir: Path) -> list[str]:
    """Every reason the closure contract refuses the close this set would leave on the rule;
    [] when the set touches no close key, leaves the rule open, or passes. The check is
    learning_ledger.close_defects, on the fields as they will read after the write."""
    import learning_ledger as ll
    if not CLOSE_KEYS & set(updates):
        return []
    try:
        cur, defect = mf.read(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return []          # mf.write reports an unreadable file in its own words
    if defect is not None:
        return []
    merged = {**cur, **updates}
    kind = ll.memory_close_kind(merged)
    if kind is None:
        return []
    return [f"closure contract: {w}" for w in ll.close_defects(
        "memory", kind, ll.memory_close_record(merged), repo_root=POINTER_ROOT,
        memory_dir=memory_dir)]


def _bad_days(key: str, value) -> list[str]:
    """A refusal for each date in `value` that is no calendar day or has not come. A promoted_date
    ahead of today hides every fire until then, and a past_gate date ahead of today outlives each
    new close."""
    out, today = [], _dt.date.today()
    for d in re.findall(r"\d{4}-\d{2}-\d{2}", str(value)):
        try:
            if _dt.date.fromisoformat(d) > today:
                out.append(f"{key}: {d} is later than today, {today}")
        except ValueError:
            out.append(f"{key}: {d} is not a day in the calendar")
    return out


def cmd_set(args, memory_dir: Path) -> int:
    updates, errors = parse_assignments(args.assignments)
    if errors:
        return emit({"action": "usage_error", "reasons": errors}, 2)
    refused = sorted(k for k in updates if k in mf.NEVER_MACHINE_WRITTEN)
    if refused:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": [f"{k}: never machine-written; record a witnessed fire "
                                 f"with `memory_write.py bump <file> --fire ...`"
                                 for k in refused]}, 1)
    why = [w for k in ("promoted_date", "past_gate") for w in _bad_days(k, updates.get(k))]
    if not re.fullmatch(r"(\d{4}-\d{2}-\d{2}(, *|$))*", str(updates.get("past_gate", ""))):
        why.append(f"past_gate: {updates['past_gate']!r} is not a list of dates such as "
                   "2026-01-02, 2026-01-09")
    why += close_refusal(args.path, updates, memory_dir)
    if why:
        return emit({"action": "refused", "file": str(args.path), "reasons": why}, 1)
    try:
        fields = mf.write(args.path, updates, memory_dir=memory_dir, repo_root=POINTER_ROOT)
    except mf.WriteRefused as exc:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": list(exc.reasons)}, 1)
    return emit({"action": "set", "file": str(args.path),
                 "set": {k: fields.get(k) for k in updates}}, 0)


GATE_ANSWERS = ("past", "stopped", "unknown")
MW = "PYTHONIOENCODING=utf-8 python3 tools/memory_write.py"


def _closed_by_a_gate(fields: dict) -> bool:
    """Closed as promoted, so a later fire must say whether it got past the gate."""
    import learning_ledger as ll
    kind = ll.memory_close_kind(fields)
    return kind is not None and ll.close_class("memory", kind) == "promoted"


def _fire_day(fire: str) -> str:
    """The date of the fire: the first in its text, "" when there is none."""
    day = re.search(r"\d{4}-\d{2}-\d{2}", fire)
    return day.group() if day else ""


def cmd_bump(args, memory_dir: Path) -> int:
    fields, _ = mf.read(args.path.read_text(encoding="utf-8", errors="replace"))
    if args.gate is None and _closed_by_a_gate(fields):
        return emit({"action": "refused", "file": str(args.path), "reasons": [
            "the rule is closed, so say what its gate did with this fire. Run this with CHOICE "
            "replaced by past (it got past the gate, or the gate does not look there), stopped "
            f"(the gate blocked it) or unknown: {MW} bump {shlex.quote(str(args.path))} "
            f"--fire {shlex.quote(args.fire)} --gate CHOICE"]}, 1)
    day = _fire_day(args.fire)
    if args.gate == "past" and _bad_days("--fire", day):
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": _bad_days("--fire", day)}, 1)
    if args.gate == "past" and day and _closed_by_a_gate(fields):
        import learning_ledger as ll
        if not ll.past_gate_since_close(dict(fields, past_gate=day)):
            return emit({"action": "refused", "file": str(args.path), "reasons": [
                f"the first date in --fire, {day}, is taken as the day of the fire, and it is not "
                f"later than the day the rule closed, {ll.close_day(fields)}, so it would not "
                "count against the gate. Put the day of the fire first in --fire; if it did "
                "happen on or before the day the rule closed, use --gate unknown"]}, 1)
    try:
        n = mf.record_fire(args.path, args.fire + (f" [gate: {args.gate}]" if args.gate else ""))
    except mf.WriteRefused as exc:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": list(exc.reasons)}, 1)
    out = {"action": "bumped", "file": str(args.path), "occurrences": n}
    if args.gate == "past":
        out["past_gate"] = ", ".join(x for x in (str(fields.get("past_gate") or ""), day) if x)
        try:
            mf.write(args.path, {"past_gate": out["past_gate"]}, memory_dir=memory_dir,
                     repo_root=POINTER_ROOT)
        except mf.WriteRefused as exc:
            return emit(dict(out, action="bumped_but_past_gate_not_saved", reasons=[
                *exc.reasons, "the fire is counted; do not bump again. Save the date with: "
                f"{MW} set {shlex.quote(str(args.path))} "
                f"past_gate={shlex.quote(out['past_gate'])}"]), 1)
    return emit(out, 0)


def cmd_start_count(args, memory_dir: Path) -> int:
    try:
        fields = mf.start_count(args.path, promoted=args.promoted, reopen_gate=args.reopen_gate,
                                reopen_at=args.reopen_at, memory_dir=memory_dir,
                                repo_root=POINTER_ROOT)
    except mf.WriteRefused as exc:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": list(exc.reasons)}, 1)
    return emit({"action": "started", "file": str(args.path),
                 "set": {k: fields.get(k) for k in
                         ("occurrences", "promoted", "reopen_gate", "reopen_at")}}, 0)


# A lessons.jsonl record's ref (learning_ledger.read_swarm_lessons): output/lessons-<swarm>/lessons.jsonl:<n>.
JSONL_REF_RE = re.compile(r"^output/lessons-([0-9]{4}[a-z]?)/lessons\.jsonl:([0-9]+)$")
AUTO_BY = "memory_write bump-from-lessons"


def auto_session(ref: str) -> str:
    """The name-ref session key the automatic dispose writes under: `bump-from-lessons-` plus
    the first 6 hex of the ref's sha, so a reader can tell it from any live session and the
    same lesson always gets the same key. `by` on the disposition names the writer."""
    import learning_ledger as ll
    return f"bump-from-lessons-{ll.item_sha(ref)[:6]}"


def _dispose_fields(ref: str, rule: str) -> dict:
    """For a jsonl lesson: the `bump` disposition this bump also writes (org ruling 2026-12-02,
    unit 8 follow-up b), so a bumped lesson does not hold the next launch. {} for markdown."""
    m = JSONL_REF_RE.match(ref)
    if not m:
        return {}
    return {"swarm": m.group(1), "line": int(m.group(2)), "dispose_command": (
        "PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py dispose "
        f"--swarm {m.group(1)} --line {m.group(2)} --session {auto_session(ref)} --disposition bump "
        f"--detail {shlex.quote(rule)}")}


# Each plan bucket and the one learning_ledger state it holds. `recorded` splits by ref shape
# only: a jsonl lesson still owes its `bump` disposition (dispose_only), a markdown one owes
# nothing (already_recorded). Every record lands in exactly one bucket (Q97 conservation).
PLAN_BUCKETS = {"bump": "bump", "dispose_only": "recorded", "already_recorded": "recorded",
                "to_nick": "to_nick", "already_disposed": "disposed", "dropped": "dropped"}


def plan_lesson_bumps(repo_root: Path, memory_dir: Path) -> dict:
    """Sort every swarm-lessons record into PLAN_BUCKETS by learning_ledger.classify_swarm_lessons'
    state (read_swarm_lessons applies it). Reads only. No branch of its own decides a state:
    an unknown state raises rather than drop the record (Q97, owner ruling 2026-12-04)."""
    plan = {k: [] for k in (*PLAN_BUCKETS, "gate_not_said")}
    for r in read_swarm_lessons(repo_root, memory_dir):
        item = {"ref": r["ref"], "rule": r["rule"], "when": r["when"]}
        st = r.get("state")
        if st == "bump":
            fire = f"{r['when']}: swarm lesson {r['ref']} names this rule (exact match)"
            fields, _ = mf.read((memory_dir / r["rule"]).read_text(encoding="utf-8", errors="replace"))
            closed = _closed_by_a_gate(fields)
            plan["bump"].append(dict(item, fire=fire, command=(
                "PYTHONIOENCODING=utf-8 python3 tools/memory_write.py bump "
                f"{shlex.quote(r['rule'])} --fire {shlex.quote(fire)}"
                + (" --gate unknown" if closed else "")), gate_mark=" [gate: unknown]" * closed,
                **_dispose_fields(r["ref"], r["rule"])))
            if closed:   # counted like any other, but no session said what the gate did
                plan["gate_not_said"].append(dict(
                    item, past_gate_now=str(fields.get("past_gate") or ""),
                    if_it_got_past="add the fire's date to past_gate, keeping the dates in it: "
                                   f"{MW} set {shlex.quote(str(memory_dir / r['rule']))} "
                                   "past_gate=DATES"))
        elif st == "recorded":
            extra = _dispose_fields(r["ref"], r["rule"])
            (plan["dispose_only"] if extra else plan["already_recorded"]).append(dict(item, **extra))
        elif st == "to_nick":
            plan["to_nick"].append(dict(item, why=r["reason"], due=r["due"]))
        elif st == "disposed":
            plan["already_disposed"].append(dict(item, why=r["reason"]))
        elif st == "dropped":
            plan["dropped"].append(dict(item, why=r["reason"]))
        else:
            raise ValueError(f"{r['ref']}: unknown lesson state {st!r}")
    return plan


def cmd_bump_from_lessons(args, memory_dir: Path) -> int:
    plan = plan_lesson_bumps(args.repo_root, memory_dir)
    if args.dry_run:
        return emit(dict(plan, action="dry_run"), 0)
    if not AUTO_BUMP_ENABLED:
        return emit({"action": "refused", "reasons": [
            "the automatic exact-match bump is not enabled (Nick enables it); "
            "run with --dry-run to print the commands"]}, 1)
    import swarm_lessons_write as sw

    def _dispose(b: dict) -> str | None:
        if "swarm" not in b:
            return None
        out = sw.dispose(args.repo_root, b["swarm"], b["line"], auto_session(b["ref"]), "bump",
                         b["rule"], memory_dir=memory_dir, by=AUTO_BY)
        return out["action"] if out["action"] == "disposed" else "; ".join(out["reasons"])

    bumped, refused = [], []
    for b in plan["bump"]:   # already one per (rule, swarm folder): plan_lesson_bumps dedups
        try:
            with rule_lock(memory_dir / b["rule"]):
                n = mf.record_fire(memory_dir / b["rule"], b["fire"] + b["gate_mark"])
        except mf.WriteRefused as exc:
            refused.append(dict(b, reasons=list(exc.reasons)))
            continue
        bumped.append({"rule": b["rule"], "ref": b["ref"], "occurrences": n,
                       "disposition": _dispose(b)})
    disposed = [{"rule": b["rule"], "ref": b["ref"], "disposition": _dispose(b)}
                for b in plan["dispose_only"]]
    return emit({"action": "bumped", "bumped": bumped, "refused": refused, "disposed": disposed,
                 "already_recorded": plan["already_recorded"], "to_nick": plan["to_nick"],
                 "already_disposed": plan["already_disposed"], "dropped": plan["dropped"],
                 "gate_not_said": plan["gate_not_said"]}, 0)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="memory_write.py", description=__doc__.split("\n")[0])
    p.add_argument("--memory-dir", type=Path, default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("set", help="set frontmatter keys (never occurrences)")
    ps.add_argument("file")
    ps.add_argument("assignments", nargs="+", metavar="key=value")
    pb = sub.add_parser("bump", help="record one witnessed fire")
    pb.add_argument("file")
    pb.add_argument("--fire", required=True, help="what happened, with a YYYY-MM-DD date")
    pb.add_argument("--gate", choices=GATE_ANSWERS,
                    help="what the rule's own gate did with this fire; required on a closed rule")
    pc = sub.add_parser("start-count", help="give a rule with no occurrences its counting keys")
    pc.add_argument("file")
    pc.add_argument("--promoted", required=True)
    pc.add_argument("--reopen-gate", required=True)
    pc.add_argument("--reopen-at", required=True, type=int)
    pl = sub.add_parser("bump-from-lessons", help="plan or apply exact-match swarm-lesson bumps")
    pl.add_argument("--repo-root", type=Path, default=POINTER_ROOT,
                    help="where output/lessons-*/ lives (default: the main checkout)")
    pl.add_argument("--dry-run", action="store_true", help="print the commands; write nothing")
    args = p.parse_args(argv)

    refusal = tripwire_refusal()
    if refusal:
        return emit({"action": "refused", "reasons": [refusal]}, 1)
    memory_dir = args.memory_dir or default_memory_dir()
    if args.cmd == "bump-from-lessons":
        return cmd_bump_from_lessons(args, memory_dir)
    args.path = resolve(args.file, memory_dir)
    if not args.path.is_file():
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": [f"no such file: {args.path}"]}, 1)
    try:
        with rule_lock(args.path):
            return {"set": cmd_set, "bump": cmd_bump,
                    "start-count": cmd_start_count}[args.cmd](args, memory_dir)
    except mf.WriteRefused as exc:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": list(exc.reasons)}, 1)


if __name__ == "__main__":
    sys.exit(main())
