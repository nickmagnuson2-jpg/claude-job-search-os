#!/usr/bin/env python3
"""swarm_lessons_write.py: the one writer of output/lessons-<swarm>/lessons.jsonl.

WHY IT EXISTS (S6, swarm 2026-11-29b; Nick's E3 ruling: a JSONL writer for new lessons plus a
read-only adapter for the old markdown files). Swarm sessions wrote their lessons as free
markdown under output/lessons-*/, and nothing read them back: 0 readers in tools/, skills or
launchd, measured 2026-11-28 (output/analysis/112826-measure-lessons-drain.md), so 375
(rule, swarm folder) fires never reached a rule's `occurrences`. learning_ledger.py now reads
both forms as its swarm-lessons lane; this tool writes the structured form, and a row
without the schema is refused here, before it lands.

A row: {at, swarm, session, kind, lesson, incident?, rule?, dest?}
  - swarm: the folder suffix, e.g. 1129b for output/lessons-1129b/
  - kind: mistake | validated | friction (the three kinds the 11-28 extractors tagged)
  - rule: a rule file the lesson is a fire of (feedback_x.md). Naming one makes the lesson an
    exact match for learning_ledger.exact_rule_match, and so a planned bump in
    `memory_write.py bump-from-lessons`, if the file exists in the live tier.

Subcommands:
  add --swarm S --session X --kind K --lesson "..." [--incident ...] [--rule F] [--dest ...]
  check [--swarm S]      validate every row of every lessons.jsonl; exit 1 on any defect, or on a
                         row since SESSION_FORM_SINCE whose session is not name-ref (listed under
                         session_form, never rewritten)

The file is written in the MAIN checkout (output/ is gitignored and exists only there);
--root overrides it (tests). Appends hold inbox_lock.file_lock. Exit 0 ok, 1 refused or a
defect found, 2 usage error. Output is one JSON object.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
KINDS = ("mistake", "validated", "friction")
SWARM_RE = re.compile(r"^\d{4}[a-z]?$")
RULE_RE = re.compile(r"^(?:feedback|reference|project|user)_[a-z0-9_]+\.md$")
MIN_LESSON = 12
REQUIRED = ("at", "swarm", "session", "kind", "lesson")
# --session is the session's name plus its 6-hex ref, the brief's '<session>-<ref>' (e.g.
# proj-a1-abc123). Rows keyed by a lane label alone ('L4', 'L5-<8 hex>') or a name plus a
# lane label could not be found by key in swarm_watch --closeout (swarm L7 U8).
# Kept OUT of validate(): learning_ledger turns a row validate() refuses into a row defect and
# drops its lesson; an old-form key is a naming defect, not a broken lesson.
SESSION_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{6}$")
SESSION_FORM_SINCE = "2026-12-02T00:00:00+00:00"   # rows before the rule are not reported


def validate(row) -> list[str]:
    """Every reason a row breaks the schema; [] when it holds. add and check both call this."""
    if not isinstance(row, dict):
        return ["row: not a JSON object"]
    reasons = [f"{k}: missing" for k in REQUIRED if not str(row.get(k) or "").strip()]
    if row.get("swarm") and not SWARM_RE.match(str(row["swarm"])):
        reasons.append(f"swarm: {row['swarm']!r} is not a folder suffix like 1129b")
    if row.get("kind") and row["kind"] not in KINDS:
        reasons.append(f"kind: {row['kind']!r} is not one of {'|'.join(KINDS)}")
    lesson = str(row.get("lesson") or "").strip()
    if lesson and len(lesson) < MIN_LESSON:
        reasons.append(f"lesson: under {MIN_LESSON} characters")
    if row.get("rule") and not RULE_RE.match(str(row["rule"])):
        reasons.append(f"rule: {row['rule']!r} is not a rule file name like feedback_x.md")
    if row.get("at") and not re.match(r"^\d{4}-\d{2}-\d{2}T", str(row["at"])):
        reasons.append("at: not an ISO timestamp")
    return reasons


def session_form_defect(row: dict) -> str | None:
    """A reason when the row's session key is not name-ref, else None."""
    s = str(row.get("session") or "").strip()
    if s and not SESSION_RE.fullmatch(s):
        return (f"session: {s!r} is not name-ref, the session name plus its 6-hex ref "
                "(e.g. proj-a1-abc123)")
    return None


def path_for(root: Path, swarm: str) -> Path:
    return root / "output" / f"lessons-{swarm}" / "lessons.jsonl"


def emit(obj: dict, code: int) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return code


def cmd_add(a, root: Path) -> int:
    rule = (a.rule or "").strip()
    if rule and not rule.endswith(".md"):
        rule += ".md"
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "swarm": a.swarm,
           "session": (a.session or "").strip(), "kind": a.kind, "lesson": (a.lesson or "").strip()}
    for k, v in (("incident", a.incident), ("rule", rule), ("dest", a.dest)):
        if v and v.strip():
            row[k] = v.strip()
    reasons = validate(row)
    form = session_form_defect(row)
    if form:
        reasons.append(form)
    if reasons:
        return emit({"action": "refused", "reasons": reasons}, 1)
    f = path_for(root, a.swarm)
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        with inbox_lock.file_lock(f):
            n = (sum(1 for line in f.read_text(encoding="utf-8").splitlines() if line.strip())
                 if f.is_file() else 0)
            with f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except inbox_lock.LockTimeout as exc:
        return emit({"action": "refused", "reasons": [f"locked by another writer: {exc}"]}, 1)
    return emit({"action": "added", "file": str(f), "line": n + 1}, 0)


def cmd_check(a, root: Path) -> int:
    files = ([path_for(root, a.swarm)] if a.swarm
             else sorted((root / "output").glob("lessons-*/lessons.jsonl")))
    defects, total, form = [], 0, []
    for f in files:
        if not f.is_file():
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            total += 1
            try:
                row = json.loads(line)
                reasons = validate(row)
            except json.JSONDecodeError as exc:
                row, reasons = None, [f"not JSON: {exc.msg}"]
            if (isinstance(row, dict) and str(row.get("at") or "") >= SESSION_FORM_SINCE
                    and session_form_defect(row)):
                # reported, never rewritten: the file is append-only
                form.append({"file": str(f), "line": n, "session": row.get("session")})
            if reasons:
                defects.append({"file": str(f), "line": n, "reasons": reasons})
    return emit({"action": "check", "files": len(files), "rows": total, "defects": defects,
                 "session_form": form}, 1 if defects or form else 0)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="swarm_lessons_write.py", description=__doc__.split("\n")[0])
    p.add_argument("--root", type=Path, default=None, help="default: the main checkout")
    sub = p.add_subparsers(dest="cmd", required=True)
    pa = sub.add_parser("add", help="append one lesson row")
    pa.add_argument("--swarm", required=True)
    pa.add_argument("--session", required=True)
    pa.add_argument("--kind", required=True)
    pa.add_argument("--lesson", required=True)
    pa.add_argument("--incident")
    pa.add_argument("--rule")
    pa.add_argument("--dest")
    pc = sub.add_parser("check", help="validate every row")
    pc.add_argument("--swarm")
    a = p.parse_args(argv)
    root = a.root or main_checkout(REPO_ROOT)
    return cmd_add(a, root) if a.cmd == "add" else cmd_check(a, root)


if __name__ == "__main__":
    sys.exit(main())
