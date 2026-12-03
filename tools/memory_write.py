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

  bump <file> --fire "<what happened, YYYY-MM-DD>"
      Record ONE fire you witnessed: occurrences + 1 and a dated evidence line at the end
      of the body, through memory_frontmatter.record_fire(), the only code path that
      changes `occurrences`.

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
      already recorded and never bumped again. Ambiguous lessons, and lessons that propose or
      create the rule rather than fire it, go to `to_nick`. --dry-run prints the exact bump
      commands and writes nothing. Without --dry-run it bumps each planned exact match through
      record_fire (AUTO_BUMP_ENABLED, the one switch; on since Nick's 2026-12-02 ruling, and a
      test pins it on).

<file> is a rule file name (resolved in the live memory folder of the main checkout) or a
path. --memory-dir overrides the folder (tests, dry runs on a copy).

Output: one JSON object on stdout. Exit 0 on success, 1 when the write was refused
(nothing written; `reasons` lists why), 2 on a usage error.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/memory_write.py set feedback_x.md promoted="hook, 2026-11-22" reopen_at=3
  PYTHONIOENCODING=utf-8 python3 tools/memory_write.py bump feedback_x.md --fire "2026-11-22: blocked a sed on lessons.md"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_frontmatter as mf  # noqa: E402
from learning_ledger import DISPOSITION_OPEN, exact_rule_match, read_swarm_lessons  # noqa: E402,F401
from hook_runtime import claude_project_dir  # noqa: E402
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
# A lesson that creates or proposes its rule is not a fire of it, and one that says not to
# bump is the author's own call; both go to Nick (11-29b live sample: 'Captured as feedback_x').
NOT_A_FIRE_RE = re.compile(r"captured as|new rule|new feedback|\bcreat(?:e|es|ed|ing)\b|"
                           r"\bpropos(?:e|es|ed|ing|al)\b|do not bump|don't bump|"
                           r"not bump twice", re.I)


def default_memory_dir() -> Path:
    """The live memory tier of the main checkout (a worktree resolves to main's folder)."""
    return claude_project_dir(main_checkout(REPO_ROOT)) / "memory"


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
    try:
        fields = mf.write(args.path, updates, memory_dir=memory_dir, repo_root=POINTER_ROOT)
    except mf.WriteRefused as exc:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": list(exc.reasons)}, 1)
    return emit({"action": "set", "file": str(args.path),
                 "set": {k: fields.get(k) for k in updates}}, 0)


def cmd_bump(args, memory_dir: Path) -> int:
    try:
        n = mf.record_fire(args.path, args.fire)
    except mf.WriteRefused as exc:
        return emit({"action": "refused", "file": str(args.path),
                     "reasons": list(exc.reasons)}, 1)
    return emit({"action": "bumped", "file": str(args.path), "occurrences": n}, 0)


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


def plan_lesson_bumps(repo_root: Path, memory_dir: Path) -> dict:
    """Sort the swarm-lessons lane into bump / already_recorded / to_nick. Reads only.
    A jsonl lesson that is already cited but still undisposed lands in `dispose_only`: the
    bump happened (or a person recorded it) and only the disposition is missing."""
    plan = {"bump": [], "already_recorded": [], "to_nick": [], "dispose_only": []}
    planned: set = set()
    for r in read_swarm_lessons(repo_root, memory_dir):
        if r["match"] == "none":
            continue
        item = {"ref": r["ref"], "rule": r["rule"], "when": r["when"]}
        disposed = r.get("disposition", DISPOSITION_OPEN) != DISPOSITION_OPEN
        # A `bump` disposition a session wrote is a claim that the fire was counted; it counts
        # as recorded only when the rule body carries the evidence record_fire writes (checked
        # below). Without it the bump is still owed (Fable 2229.F1, P0, org ruling 2026-12-02).
        if disposed and r.get("disposition_kind") != "bump":
            plan["already_recorded"].append(item)   # someone already decided this lesson
            continue
        if r["match"] != "exact":
            plan["to_nick"].append(dict(item, why="names more than one rule"))
            continue
        if r.get("kind") == "validated":   # Fable full-tip F4, org ruling 2026-12-02
            plan["to_nick"].append(dict(item, why="a validated lesson confirms the rule; "
                                                  "it is not a fire of it"))
            continue
        if NOT_A_FIRE_RE.search(r["what"]):
            plan["to_nick"].append(dict(item, why="the lesson proposes or creates the rule, "
                                                  "or says not to bump"))
            continue
        if not r["when"]:
            plan["to_nick"].append(dict(item, why="no YYYY-MM-DD date for the fire"))
            continue
        body = (memory_dir / r["rule"]).read_text(encoding="utf-8", errors="replace")
        folder = r["ref"].split("/")[1] if r["ref"].count("/") >= 2 else r["ref"]
        # Whole-name match: lessons-1129 must not match lessons-1129b (Fable r1 F3).
        cited = re.search(rf"{re.escape(folder)}(?![A-Za-z0-9])", body)
        # One fire per (rule, swarm folder), decided here so the dry run prints exactly what the
        # enabled path writes (Fable r1 F2).
        if r["ref"] in body or cited or (r["rule"], folder) in planned:
            extra = {} if disposed else _dispose_fields(r["ref"], r["rule"])
            (plan["dispose_only"] if extra else plan["already_recorded"]).append(dict(item, **extra))
            continue
        planned.add((r["rule"], folder))
        fire = f"{r['when']}: swarm lesson {r['ref']} names this rule (exact match)"
        plan["bump"].append(dict(item, fire=fire, command=(
            "PYTHONIOENCODING=utf-8 python3 tools/memory_write.py bump "
            f"{r['rule']} --fire {shlex.quote(fire)}"),
            **({} if disposed else _dispose_fields(r["ref"], r["rule"]))))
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
                         b["rule"], by=AUTO_BY)
        return out["action"] if out["action"] == "disposed" else "; ".join(out["reasons"])

    bumped, refused = [], []
    for b in plan["bump"]:   # already one per (rule, swarm folder): plan_lesson_bumps dedups
        try:
            n = mf.record_fire(memory_dir / b["rule"], b["fire"])
        except mf.WriteRefused as exc:
            refused.append(dict(b, reasons=list(exc.reasons)))
            continue
        bumped.append({"rule": b["rule"], "ref": b["ref"], "occurrences": n,
                       "disposition": _dispose(b)})
    disposed = [{"rule": b["rule"], "ref": b["ref"], "disposition": _dispose(b)}
                for b in plan["dispose_only"]]
    return emit({"action": "bumped", "bumped": bumped, "refused": refused, "disposed": disposed,
                 "already_recorded": plan["already_recorded"], "to_nick": plan["to_nick"]}, 0)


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
    return cmd_set(args, memory_dir) if args.cmd == "set" else cmd_bump(args, memory_dir)


if __name__ == "__main__":
    sys.exit(main())
