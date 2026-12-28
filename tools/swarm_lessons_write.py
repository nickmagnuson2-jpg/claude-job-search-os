#!/usr/bin/env python3
"""swarm_lessons_write.py: the one writer of output/lessons-<swarm>/lessons.jsonl.

WHY IT EXISTS (S6, swarm 2026-11-29b; Nick's E3 ruling: a JSONL writer for new lessons plus a
read-only adapter for the old markdown files). Swarm sessions wrote their lessons as free
markdown under output/lessons-*/, and nothing read them back: 0 readers in tools/, skills or
launchd, measured 2026-11-28 (output/analysis/112826-measure-lessons-drain.md), so 375
(rule, swarm folder) fires never reached a rule's `occurrences`. learning_ledger.py now reads
both forms as its swarm-lessons lane; this tool writes the structured form, and a row
without the schema is refused here, before it lands.

A row: {at, swarm, session, kind, lesson, incident?, rule?, dest?, new_rule?, disposition?}
  - new_rule: the rule file name a lesson with no existing rule should become (L3 1202).
  - disposition: a sealed {kind, detail, session, at, seal}; the vocabulary and the seal are
    defined ONCE in learning_ledger (DISPOSITION_KINDS, make_disposition). A disposition
    without a matching seal (a hand edit) is ignored: the lesson reads open.
A dispose event (L3 1202): {type: "dispose", at, swarm, session, line, lesson_sha,
  disposition}. The file is append-only, so a later disposition is an event naming the lesson's
  line and the sha of its text, never a rewrite of the lesson row.
Lessons of a swarm dated 2026-12-02 or later must be disposed before the next launch
  (learning_ledger.requires_disposition; launch_swarm refuses otherwise). Older swarms' rows are
  exempt by their swarm id, not by the field being absent (org note 2199.F12).
  - swarm: the folder suffix, e.g. 1129b for output/lessons-1129b/
  - kind: mistake | validated | friction (the three kinds the 11-28 extractors tagged), or
    none: the session had no lesson, and --lesson carries the reason. An organizer hands over on
    a lesson row or a none row (open_successor.handover_problems, swarm 122026 S4). add closes a
    none row as a drop with that reason, so it never waits for a disposition or counts as a fire.
  - rule: a rule file the lesson is a fire of (feedback_x.md). Naming one makes the lesson an
    exact match for learning_ledger.exact_rule_match, and so a planned bump in
    `memory_write.py bump-from-lessons`, if the file exists in the live tier.

Subcommands:
  add --swarm S --session X --kind K --lesson "..." [--incident ...] [--rule F] [--dest ...]
  add ... [--new-rule F] [--disposition K --detail D]
  dispose --swarm S --line N --session X --disposition K --detail D
                         dispose one lesson row (bump|new-rule|skill|drop|fixed)
  open [--swarm S]       list lesson rows that need a disposition and have none; exit 1 if any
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
import learning_ledger as ll  # noqa: E402  the disposition vocabulary and seal: one definition
from vault_paths import main_checkout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
KIND_NONE = "none"   # the session had no lesson; its reason is the lesson text
KINDS = ("mistake", "validated", "friction", KIND_NONE)
# The one disposition whose closure contract is a reason: how add closes a none row.
NONE_CLOSE = next(k for k, c in ll.CLOSE_CONTRACTS["swarm-lessons"].items() if c == "reason")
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


# From this swarm date on, a lesson names the file that would stop the problem, so the weekly scan
# (scan_promotion_candidates.returned_fixes) can match it to a closed LESSON-FIX item. Kept OUT of
# validate() for the reason above SESSION_RE.
SURFACE_REQUIRED_FROM = "2026-12-26"
SURFACE_NONE = re.compile(r"none: \S.*")


def surface_defect(row: dict, root: Path) -> str | None:
    """Why the row's surface is refused, or None."""
    s = str(row.get("surface") or "")
    if not s:
        if row["kind"] == KIND_NONE or ll.swarm_date(row["swarm"], row["at"]) < SURFACE_REQUIRED_FROM:
            return None
        return ("surface: missing. Name the repo file where a fix would stop this, or 'none: <reason>': "
                "run the same command with --surface \"$(cat -- <file:surface>)\" added")
    if SURFACE_NONE.fullmatch(s):
        return None
    p = Path(s)
    if p.is_absolute() or ".." in p.parts or p.as_posix() != s or not (root / p).is_file():
        return (f"surface: {s!r} is not the repo path of an existing file (like tools/x.py) or "
                "'none: <reason>'; for a file that is only on a branch, give 'none:' and name it")
    return None


def validate_event(row: dict) -> list[str]:
    """Every reason a dispose event breaks the schema; [] when it holds."""
    reasons = [f"{k}: missing" for k in ("at", "swarm", "session", "lesson_sha")
               if not str(row.get(k) or "").strip()]
    if type(row.get("line")) is not int or row["line"] < 1:  # bool is an int subclass; JSON true is not line 1
        reasons.append("line: not a positive integer")
    if ll.sealed_disposition(row.get("disposition")) is None:
        reasons.append("disposition: missing, invalid, or its seal does not match")
    return reasons


def is_event(row) -> bool:
    return isinstance(row, dict) and row.get("type") == "dispose"


def validate(row) -> list[str]:
    """Every reason a row breaks the schema; [] when it holds. add and check both call this."""
    if not isinstance(row, dict):
        return ["row: not a JSON object"]
    if is_event(row):
        return validate_event(row)
    reasons = [f"{k}: missing" for k in REQUIRED if not str(row.get(k) or "").strip()]
    if row.get("swarm") and not SWARM_RE.match(str(row["swarm"])):
        reasons.append(f"swarm: {row['swarm']!r} is not a folder suffix like 1129b")
    if row.get("kind") and row["kind"] not in KINDS:
        reasons.append(f"kind: {row['kind']!r} is not one of {'|'.join(KINDS)}")
    lesson = str(row.get("lesson") or "").strip()
    if lesson and len(lesson) < MIN_LESSON:
        reasons.append(f"lesson: under {MIN_LESSON} characters")
    if row.get("rule") and not RULE_RE.match(str(row["rule"])):
        reasons.append(f"rule: {row['rule']!r} is not a rule file name like feedback_x.md; "
                       "--rule names the rule file; put the rule text in --lesson")
    if row.get("new_rule") and not RULE_RE.match(str(row["new_rule"])):
        reasons.append(f"new_rule: {row['new_rule']!r} is not a rule file name like feedback_x.md; "
                       "--new-rule names the file to create; put the rule text in --lesson")
    if row.get("at"):
        # Parsed, not only matched: '2026-13-45T..' passed the regex, then swarm_date could
        # not date the row and it fell out of the disposition gate (Fable diff F6).
        try:
            if not re.match(r"^\d{4}-\d{2}-\d{2}T", str(row["at"])):
                raise ValueError
            datetime.fromisoformat(str(row["at"]))
        except ValueError:
            reasons.append("at: not an ISO timestamp")
    return reasons


def session_key(typed: str | None) -> str:
    """The --session value as a row stores it: a complete name-ref key in lowercase, since
    sections are launched under names with capitals and swarm_watch --closeout compares the key
    exactly. Anything else is returned as typed, for session_form_defect to refuse."""
    typed = (typed or "").strip()
    return typed.lower() if SESSION_RE.fullmatch(typed.lower()) else typed


def session_form_defect(row: dict) -> str | None:
    """A reason when the row's session key is not name-ref, else None."""
    s = str(row.get("session") or "").strip()
    if s and not SESSION_RE.fullmatch(s):
        why = (f"session: {s!r} is not name-ref, the session name plus its 6-hex ref "
               "(e.g. proj-a1-abc123): lowercase letters, digits and hyphens only, ending "
               "'-' and six hex digits")
        if SESSION_RE.fullmatch(f"{s.lower()}-000000"):     # only the ref is missing
            why += (f". Pass --session {s.lower()}-REF, with REF the six hex digits in brackets "
                    "after this session's name in the first line of ListAgents")
        return why
    return None


def path_for(root: Path, swarm: str) -> Path:
    return root / "output" / f"lessons-{swarm}" / "lessons.jsonl"


def read_rows(f: Path) -> list[tuple[int, dict | None]]:
    """(line number, parsed row or None) for every non-blank line."""
    out = []
    if not f.is_file():
        return out
    for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append((n, json.loads(line)))
        except json.JSONDecodeError:
            out.append((n, None))
    return out


def dispositions(rows: list[tuple[int, dict | None]]) -> dict[int, dict]:
    """{lesson line: sealed disposition}. A lesson's own sealed field, then any later dispose
    event whose lesson_sha matches that line's text (the last valid event wins)."""
    lessons = {n: r for n, r in rows if isinstance(r, dict) and not is_event(r)}
    out: dict[int, dict] = {}
    for n, r in lessons.items():
        d = ll.sealed_disposition(r.get("disposition"))
        if d:
            out[n] = d
    for _, r in rows:
        if not is_event(r) or validate_event(r):
            continue
        target = lessons.get(r["line"])
        if target and r["lesson_sha"] == ll.item_sha(str(target.get("lesson") or "")):
            out[r["line"]] = r["disposition"]
    return out


def undisposed(root: Path, swarm: str | None = None) -> list[dict]:
    """Lesson rows that require a disposition (swarm dated on or after
    learning_ledger.DISPOSITION_REQUIRED_FROM) and carry none. launch_swarm reads this."""
    files = ([path_for(root, swarm)] if swarm
             else sorted((root / "output").glob("lessons-*/lessons.jsonl")))
    out = []
    for f in files:
        rows = read_rows(f)
        done = dispositions(rows)
        for n, r in rows:
            if not isinstance(r, dict) or is_event(r) or validate(r):
                continue
            if ll.requires_disposition(r["swarm"], r["at"]) and n not in done:
                out.append({"file": str(f), "line": n, "swarm": r["swarm"], "at": r["at"],
                            "session": r["session"], "lesson": str(r["lesson"])[:160]})
    return out


def invalid_rows(root: Path, swarm: str | None = None) -> list[dict]:
    """Rows of output/lessons-*/lessons.jsonl that do not parse or fail the schema, as
    {file, line, swarm (from the folder name), reason}. undisposed() cannot judge these, so a
    check that must fail closed (launch_swarm) reads this beside it (Codex 2207.F1)."""
    files = ([path_for(root, swarm)] if swarm
             else sorted((root / "output").glob("lessons-*/lessons.jsonl")))
    out = []
    for f in files:
        folder = f.parent.name[len("lessons-"):]
        for n, r in read_rows(f):
            reasons = ["not a JSON object"] if r is None else validate(r)
            if reasons:
                out.append({"file": str(f), "line": n, "swarm": folder,
                            "reason": "; ".join(reasons)})
    return out


def emit(obj: dict, code: int) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return code


def cmd_add(a, root: Path) -> int:
    rule = (a.rule or "").strip()
    if rule and not rule.endswith(".md"):
        rule += ".md"
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "swarm": a.swarm,
           "session": session_key(a.session), "kind": a.kind, "lesson": (a.lesson or "").strip()}
    new_rule = (a.new_rule or "").strip()
    if new_rule and not new_rule.endswith(".md"):
        new_rule += ".md"
    for k, v in (("incident", a.incident), ("rule", rule), ("dest", a.dest),
                 ("new_rule", new_rule), ("surface", a.surface)):
        if v and v.strip():
            row[k] = v.strip()
    reasons = validate(row)
    if not reasons:
        reasons += filter(None, [surface_defect(row, root)])
    if a.kind == KIND_NONE and not (a.disposition or a.detail):
        a.disposition, a.detail = NONE_CLOSE, row["lesson"]
    if a.disposition or a.detail:
        bad = ll.disposition_defects(a.disposition or "", a.detail or "")
        if not bad:     # the closure contract, as dispose runs it (Grok 2576.F1)
            bad = ll.close_defects("swarm-lessons", a.disposition, {"detail": a.detail},
                                   repo_root=root,
                                   memory_dir=a.memory_dir or _default_memory_dir())
        if bad:
            reasons += bad
        else:
            row["disposition"] = ll.make_disposition(a.disposition, a.detail, row["session"],
                                                     row["at"])
            if a.disposition == ll.DISPOSITION_NEW_RULE:
                why = new_rule_evidence_defect(a.memory_dir, a.detail.strip())
                if why:
                    reasons.append(why)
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
            if a.disposition == ll.DISPOSITION_BUMP:
                # The new row's ref uses the physical line, as every reader numbers rows.
                phys = len(f.read_text(encoding="utf-8").splitlines()) if f.is_file() else 0
                why = bump_evidence_defect(a.memory_dir, row["disposition"]["detail"],
                                           f"output/lessons-{a.swarm}/lessons.jsonl:{phys + 1}")
                if why:
                    return emit({"action": "refused", "reasons": [why]}, 1)
            with f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except inbox_lock.LockTimeout as exc:
        return emit({"action": "refused", "reasons": [f"locked by another writer: {exc}"]}, 1)
    return emit({"action": "added", "file": str(f), "line": n + 1, "session": row["session"]}, 0)


def _default_memory_dir() -> Path:
    import memory_write
    return memory_write.default_memory_dir()


def bump_evidence_defect(memory_dir: Path | None, rule: str, ref: str) -> str | None:
    """Why a `bump` disposition for lesson `ref` is not backed, or None. A bump disposition
    says the fire was counted; it is accepted only when the rule body already records it
    (learning_ledger.lesson_cited), so it can never stand for a bump that did not happen
    (2229.F1) and the planner never counts it twice (2244.F1). Org ruling 2026-12-02."""
    md = memory_dir or _default_memory_dir()
    f = md / rule
    try:
        body = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return f"disposition bump: rule file {f} is missing"
    if ll.lesson_cited(body, ref):
        return None
    from outside_text import Raw, render_command
    return (f"disposition bump: {rule} does not record a fire of {ref}. Either run "
            + render_command(["PYTHONIOENCODING=utf-8", "python3", "tools/memory_write.py"]
                             + ['bump'] + [rule, Raw("--fire"), f"<YYYY-MM-DD>: swarm lesson {ref} ..."]) +
            " first (the fire line must name the lesson), "
            f"or leave the lesson open: memory_write.py bump-from-lessons bumps the rule and writes "
            f"the disposition. If you already bumped without naming the lesson, tell the org; "
            f"do not dispose it")


def new_rule_evidence_defect(memory_dir: Path | None, rule: str) -> str | None:
    """Why a `new-rule` disposition is not backed, or None: the rule file must exist in the
    memory tier, so the disposition cannot stand for a rule nobody wrote (red team, retro-1204:
    four new_rule names in lessons-1203 had no file)."""
    f = (memory_dir or _default_memory_dir()) / rule
    if f.is_file():
        return None
    return (f"disposition new-rule: {f} does not exist. Write the rule file first (memory tier, "
            f"with the frontmatter CLAUDE.md requires), then dispose")


def dispose(root: Path, swarm: str, line: int, session: str, kind: str, detail: str,
            replace: bool = False, memory_dir: Path | None = None, **extra) -> dict:
    """Append one dispose event for lesson `line` of swarm `swarm`. Returns
    {"action": "disposed", ...} or {"action": "refused", "reasons": [...]}. The one dispose path:
    the CLI and memory_write's automatic bump both call it."""
    session = session_key(session)
    reasons = ll.disposition_defects(kind, detail)
    form = session_form_defect({"session": session})
    if form:
        reasons.append(form)
    if not SWARM_RE.match(swarm or ""):
        reasons.append(f"swarm: {swarm!r} is not a folder suffix like 1129b")
    if not reasons:     # the closure contract (RULING Q122), on a well-formed disposition
        reasons += ll.close_defects("swarm-lessons", kind, {"detail": detail}, repo_root=root,
                                    memory_dir=memory_dir or _default_memory_dir())
    if reasons:
        return {"action": "refused", "reasons": reasons}
    if kind == ll.DISPOSITION_BUMP:
        why = bump_evidence_defect(memory_dir, detail.strip(),
                                   f"output/lessons-{swarm}/lessons.jsonl:{line}")
        if why:
            return {"action": "refused", "reasons": [why]}
    if kind == ll.DISPOSITION_NEW_RULE:
        why = new_rule_evidence_defect(memory_dir, detail.strip())
        if why:
            return {"action": "refused", "reasons": [why]}
    f = path_for(root, swarm)
    if not f.is_file():
        return {"action": "refused", "reasons": [f"no lessons file: {f}"]}
    try:
        with inbox_lock.file_lock(f):
            rows = read_rows(f)
            target = dict(rows).get(line)
            if not isinstance(target, dict) or is_event(target) or validate(target):
                return {"action": "refused", "reasons": [f"line {line} is not a valid lesson row"]}
            if line in dispositions(rows) and not replace:
                return {"action": "refused", "reasons": [
                    f"line {line} already has a disposition; pass --replace to supersede"]}
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            event = {"type": "dispose", "at": at, "swarm": swarm, "session": session,
                     "line": line, "lesson_sha": ll.item_sha(str(target["lesson"])),
                     "disposition": ll.make_disposition(kind, detail, session, at, **extra)}
            bad = validate_event(event)   # never append an event every reader would skip
            if bad:
                return {"action": "refused", "reasons": bad}
            with f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except inbox_lock.LockTimeout as exc:
        return {"action": "refused", "reasons": [f"locked by another writer: {exc}"]}
    return {"action": "disposed", "file": str(f), "line": line, "disposition": kind,
            "reads_as": ll.DISPOSITION_KINDS[kind]}


def cmd_dispose(a, root: Path) -> int:
    out = dispose(root, a.swarm, a.line, a.session, a.disposition, a.detail, a.replace,
                  memory_dir=a.memory_dir)
    return emit(out, 0 if out["action"] == "disposed" else 1)


def cmd_open(a, root: Path) -> int:
    rows = undisposed(root, a.swarm)
    return emit({"action": "open", "undisposed": len(rows), "rows": rows}, 1 if rows else 0)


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
    p.add_argument("--memory-dir", type=Path, default=None,
                   help="where a bump disposition's rule file is read (default: the live tier)")
    sub = p.add_subparsers(dest="cmd", required=True)
    pa = sub.add_parser("add", help="append one lesson row")
    pa.add_argument("--swarm", required=True)
    pa.add_argument("--session", required=True)
    pa.add_argument("--kind", required=True)
    pa.add_argument("--lesson", required=True)
    pa.add_argument("--incident")
    pa.add_argument("--rule")
    pa.add_argument("--dest")
    pa.add_argument("--new-rule", dest="new_rule")
    pa.add_argument("--surface", help="the repo file where a fix would stop this, or 'none: reason'; "
                                      f"required from swarm date {SURFACE_REQUIRED_FROM}")
    pa.add_argument("--disposition", choices=tuple(ll.DISPOSITION_KINDS))
    pa.add_argument("--detail")
    pd = sub.add_parser("dispose", help="dispose one lesson row (append-only event)")
    pd.add_argument("--swarm", required=True)
    pd.add_argument("--line", required=True, type=int)
    pd.add_argument("--session", required=True)
    pd.add_argument("--disposition", required=True, choices=tuple(ll.DISPOSITION_KINDS))
    pd.add_argument("--detail", required=True)
    pd.add_argument("--replace", action="store_true")
    po = sub.add_parser("open", help="lesson rows that need a disposition and have none")
    po.add_argument("--swarm")
    pc = sub.add_parser("check", help="validate every row")
    pc.add_argument("--swarm")
    a = p.parse_args(argv)
    root = a.root or main_checkout(REPO_ROOT)
    return {"add": cmd_add, "dispose": cmd_dispose, "open": cmd_open,
            "check": cmd_check}[a.cmd](a, root)


if __name__ == "__main__":
    sys.exit(main())
