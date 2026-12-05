#!/usr/bin/env python3
"""learning_ledger.py -- one record shape across every lane the learning loop captures into.

THE PROBLEM. The loop captured into five stores in four formats (a sixth, the rulings lane,
was added 2026-11-29), and only ONE of the first five has a drain that runs without a human:

    lane                     format                          auto-detector   drain
    memory/feedback_*.md     YAML frontmatter                none            scan_promotion_candidates.py
    memory/friction-log.md   | Date | Surface | Nature | ... |  YES (hook)   ladder in friction_log.py
    memory/lessons.md S1     | # | Pattern | Rule | Date |    none           none
    memory/lessons.md S2     | Pattern | Rule | Occ | Prom |  none           documented, no scanner
    anti-pattern-tracker.md  ### heading + **Status:**       none           read by prep, no ladder
    run-manifest/questions.jsonl  sealed JSON events         YES (resolve)  close-candidate
                             (the rulings lane, S6 2026-11-29: a correction's one-line why)
    output/lessons-*/        numbered/bold markdown items    none           memory_write.py
                             + lessons.jsonl (swarm_lessons_write.py)       bump-from-lessons
                             (the swarm-lessons lane, S6 2026-11-29b: 0 readers before it)

A LANE WHOSE SOURCE IS MISSING IS REPORTED ABSENT, never dropped (S6, 2026-11-29b). Measured:
run from a worktree, --summary printed 2 lanes where the main checkout printed 6, because
data/, memory/ and coaching/ are gitignored and a missing file read as an empty lane.

So "is this the 2nd fire?" -- the question the whole loop turns on -- can only be answered
for two of the five, and "what is due for promotion across everything" cannot be answered at
all. A rule at 2 fires in lessons.md is invisible to the only scanner that exists.

WHAT THIS DOES, AND DELIBERATELY DOES NOT DO. It NORMALIZES; it does not migrate. Every file
keeps its own format, its own writers, and its own history -- nothing is reformatted and
nothing is lost. This reads all six and yields one record shape:

    {lane, ref, what, when, occurrences, disposition, evidence}

WHY NOT CONVERT EVERYTHING TO JSON. Because the format was never the defect. The friction
lane closes its loop end to end and its store is a markdown table; what makes it work is
that `friction_log.py` owns the writes. The four broken lanes are broken because nothing
writes to them automatically, not because they are markdown. And the corpus is consulted by
`grep` -- moving 514 rules into JSON would break the one retrieval mechanism it actually has,
to fix a problem it does not have.

Exit codes:
    0  read every lane it could find (a lane with no source is listed as absent)
    1  bad usage
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning_state as ls  # noqa: E402  the one definition of due (Nick, 2026-11-22)

DISPOSITION_OPEN = "open"
DISPOSITION_DONE = "promoted"
DISPOSITION_TERMINAL = "terminal"

# ---------------------------------------------------------------- disposition vocabulary
# THE ONE DEFINITION (L3, swarm 120226; Nick 2026-12-02 14:22 item 5: "disposition required for
# every lesson at swarm close-out"; item 7: "fix the structural causes that cause lessons to be
# captured but never closed"). swarm_lessons_write and launch_swarm import these names; a
# single-source test pins that neither defines its own copy.
#   kind      detail it requires                      the record then reads as
#   bump      the rule file it is a fire of           promoted (memory_write bumps the count)
#   new-rule  the rule file name it should become     promoted (a rule to write)
#   skill     the skill or backlog row it routes to   promoted (a step to add)
#   drop      the reason it needs no action           terminal
#   fixed     a commit sha or file:line that fixed it terminal
DISPOSITION_KINDS = {
    "bump": DISPOSITION_DONE,
    "new-rule": DISPOSITION_DONE,
    "skill": DISPOSITION_DONE,
    "drop": DISPOSITION_TERMINAL,
    "fixed": DISPOSITION_TERMINAL,
}
# The one kind that claims a fire was counted; writers check its evidence (lesson_cited).
DISPOSITION_BUMP = "bump"
assert DISPOSITION_BUMP in DISPOSITION_KINDS
# The kind that claims a rule was written; writers check the rule file exists (retro-1204).
DISPOSITION_NEW_RULE = "new-rule"
assert DISPOSITION_NEW_RULE in DISPOSITION_KINDS
_RULE_FILE_RE = re.compile(r"^(?:feedback|reference|project|user)_[a-z0-9_]+\.md$")
_EVIDENCE_RE = re.compile(r"\b[0-9a-f]{7,40}\b|\S+:\d+")
MIN_DROP_REASON = 12
# Lessons of swarms dated on or after this day need a disposition before the next launch
# (org note 2199.F12: old rows are defined by swarm id, never by the field being absent).
DISPOSITION_REQUIRED_FROM = "2026-12-02"
SEAL_TAG = "learning_ledger.disposition.v1"


def disposition_defects(kind: str, detail: str) -> list[str]:
    """Every reason a (kind, detail) pair is not a valid disposition; [] when it is."""
    detail = (detail or "").strip()
    if kind not in DISPOSITION_KINDS:
        return [f"disposition: {kind!r} is not one of {'|'.join(DISPOSITION_KINDS)}"]
    if not detail:
        return [f"disposition {kind}: detail missing"]
    if kind in ("bump", "new-rule") and not _RULE_FILE_RE.match(detail):
        return [f"disposition {kind}: {detail!r} is not a rule file name like feedback_x.md"]
    if kind == "drop" and len(detail) < MIN_DROP_REASON:
        return [f"disposition drop: reason under {MIN_DROP_REASON} characters"]
    if kind == "fixed" and not _EVIDENCE_RE.search(detail):
        return ["disposition fixed: evidence must name a commit sha or file:line"]
    return []


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def seal(fields: dict) -> str:
    """The seal a writer stamps on a disposition: sha256 over the tag and the canonical fields
    (every key but `seal`). A hand edit that adds or changes a disposition without going through
    a writer does not carry a matching seal, so the record still reads as open."""
    import hashlib
    body = {k: v for k, v in fields.items() if k != "seal"}
    return hashlib.sha256(SEAL_TAG.encode() + b"\0" + _canonical(body)).hexdigest()


def sealed_disposition(d) -> dict | None:
    """The disposition dict if it is well formed and its seal matches, else None."""
    if not isinstance(d, dict):
        return None
    if disposition_defects(str(d.get("kind") or ""), str(d.get("detail") or "")):
        return None
    if d.get("seal") != seal(d):
        return None
    return d


def make_disposition(kind: str, detail: str, session: str, at: str, **extra) -> dict:
    """A sealed disposition. Callers check disposition_defects first."""
    d = {"kind": kind, "detail": detail.strip(), "session": session, "at": at, **extra}
    d["seal"] = seal(d)
    return d


def lesson_cited(body: str, ref: str) -> bool:
    """True when a rule body records a fire of this swarm lesson: its ref, or its swarm folder
    as a whole name (lessons-1129 never matches lessons-1129b). The ONE evidence test:
    memory_write's planner and swarm_lessons_write's bump refusal both call it, so what the
    writer accepts as evidence is exactly what the planner treats as already counted
    (Fable 2229.F1 and 2244.F1, org ruling 2026-12-02)."""
    folder = ref.split("/")[1] if ref.count("/") >= 2 else ref
    return ref in body or bool(re.search(rf"{re.escape(folder)}(?![A-Za-z0-9])", body))


def item_sha(text: str) -> str:
    import hashlib
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()[:16]


def swarm_date(swarm: str, at: str) -> str:
    """The ISO date of swarm id MMDD[x]: of the three candidate years around the row's `at`, the
    one that puts the swarm nearest the row (1231 read from a January row is last year's; 0101
    read from a December row is next year's). Review r2 (Codex F1, Grok F1, 2026-12-04): the old
    rule moved any swarm more than a day after its row back a year, so a 1202 row dated 11-30
    read as 2025-12-02 and fell out of the disposition gate and the due count."""
    import datetime as _dt
    m = re.fullmatch(r"(\d{2})(\d{2})[a-z]?", str(swarm or ""))
    am = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(at or ""))
    if not m or not am:
        return ""
    try:
        row = _dt.date(int(am.group(1)), int(am.group(2)), int(am.group(3)))
    except ValueError:
        return ""
    cands = []
    for year in (row.year - 1, row.year, row.year + 1):
        try:
            cands.append(_dt.date(year, int(m.group(1)), int(m.group(2))))
        except ValueError:
            continue
    if not cands:
        return ""
    return min(cands, key=lambda d: abs((d - row).days)).isoformat()


def requires_disposition(swarm: str, at: str) -> bool:
    d = swarm_date(swarm, at)
    return bool(d) and d >= DISPOSITION_REQUIRED_FROM


# The sidecar for records whose own store has no disposition field (the hand-written markdown
# lessons under output/lessons-*/). Keyed by lane, ref and the item's sha: if the item's text
# changes, the old disposition no longer applies and the item reads open again.
SIDECAR_REL = Path("output") / "learning-dispositions.jsonl"


def read_sidecar(repo_root: Path) -> dict:
    """{(lane, ref, sha): sealed disposition}; a row with a bad seal is ignored."""
    f = repo_root / SIDECAR_REL
    out: dict = {}
    if not f.is_file():
        return out
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        d = sealed_disposition(row) if isinstance(row, dict) else None
        if d and d.get("lane") and d.get("ref") and d.get("sha"):
            out[(d["lane"], d["ref"], d["sha"])] = d
    return out


def _row_cells(line: str) -> list[str]:
    """Split a markdown table row into cells. Returns [] for separators and non-rows."""
    s = line.strip()
    if not s.startswith("|"):
        return []
    cells = [c.strip() for c in s.strip("|").split("|")]
    if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
        return []  # the |---|---| separator
    return cells


def _int(value: str, default: int = 1) -> int:
    m = re.search(r"\d+", value or "")
    return int(m.group(0)) if m else default


def _disposition(value: str) -> str:
    """Only `yes`/`promoted` closes a record.

    `partial` deliberately stays OPEN and needs no branch of its own: half-landed
    enforcement is unfinished work, and counting it as done retires the rule from the
    backlog while the other half of the surface is still ungated. An earlier version had an
    explicit `partial` branch returning the same value, which was dead code pretending to be
    a decision -- the intent belongs in this docstring, not in an unreachable line.
    """
    v = (value or "").strip().lower()
    if v.startswith("yes") or v.startswith("promoted"):
        return DISPOSITION_DONE
    return DISPOSITION_OPEN


LESSON_ITEM_RE = re.compile(r"^(?:\d+\.\s+|- \*\*)")
RULE_NAME_RE = re.compile(r"\b((?:feedback|reference|project|user)_[a-z0-9_]+?)(?:\.md)?\b")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def exact_rule_match(text: str, memory_dir: Path) -> tuple[str, str | None]:
    """THE lesson-to-rule exact match (S6, 2026-11-29b; Nick's E2 ruling: automatic bumps for
    exact matches only). ("exact", "<file>.md") when the text names exactly one rule file that
    exists in memory_dir; ("ambiguous", None) when it names two or more existing rules, because
    a lesson that compares rules is not a fire of either one; ("none", None) otherwise. A name
    with no matching file is not a match: keyword or family similarity never counts (the 11-28
    measure put family matches at about 60% right). The bump path imports this function."""
    if not memory_dir.is_dir():
        return "none", None
    named = []
    for m in RULE_NAME_RE.finditer(text or ""):
        f = f"{m.group(1)}.md"
        if f not in named and (memory_dir / f).is_file():
            named.append(f)
    if len(named) == 1:
        return "exact", named[0]
    return ("ambiguous", None) if named else ("none", None)


def _lesson_items(text: str) -> list[str]:
    """Top-level numbered items and `- **bold**` bullets, each with its indented continuation
    lines, outside any section whose heading says Inventory (those list branches, not lessons)."""
    items, current, skip = [], None, False
    for line in text.splitlines():
        if line.startswith("#"):
            skip = "inventory" in line.lower()
            current = None
            continue
        if skip:
            continue
        if LESSON_ITEM_RE.match(line):
            current = [line.strip()]
            items.append(current)
        elif current is not None and line.strip() and line[:1].isspace():
            current.append(line.strip())
        else:
            current = None
    return [" ".join(i) for i in items]


def _folder_date(folder: str, f: Path) -> str:
    import datetime as _dt
    fm = re.fullmatch(r"lessons-(\d{2})(\d{2})[a-z]?", folder)
    if not fm:
        return ""
    year = _dt.datetime.fromtimestamp(f.stat().st_mtime, _dt.timezone.utc).year
    try:
        return _dt.date(year, int(fm.group(1)), int(fm.group(2))).isoformat()
    except ValueError:
        return ""


# ---------------------------------------------------------------- swarm-lesson states (Q97)
# THE ONE CLASSIFIER (owner ruling Q97, 2026-12-04). Before it, memory_write.plan_lesson_bumps
# skipped every lesson naming no rule and the ledger marked no swarm lesson due: 1,744 of 1,850
# live records reached no list. Every record now gets exactly one state; memory_write imports
# this function and keeps no branches of its own (CLAUDE.md: a dependency the interpreter
# enforces).
#   bump      an exact match, a fire, not yet in the rule body, and record_fire would accept it
#   recorded  the rule body already cites it, or an earlier lesson of the same swarm folder is
#             the one fire counted for that rule
#   to_nick   needs a person: names no rule, names two, proposes or validates the rule, has no
#             date, is a row defect, the writer would refuse the fire, a new-rule disposition
#             names a rule file that does not exist, or a bump disposition the rule body does
#             not back (sealed before the writer checked it; Grok r1 F1) (reason says which)
#   disposed  carries a sealed disposition other than drop
#   dropped   carries a sealed drop disposition (its detail is the reason)
# Due: a to_nick record whose swarm is dated on or after DISPOSITION_REQUIRED_FROM, by the swarm
# id as swarm_lessons_write.undisposed reads it (org note 2199.F12), or whose date cannot be read
# (an unreadable date is not "older"). Older to_nick records stay open, not due; the ledger
# counts them as open_pre_cutoff, for Q97's triage.
LESSON_STATES = ("bump", "recorded", "to_nick", "disposed", "dropped")
# A lesson that creates or proposes its rule is not a fire of it, and one that says not to
# bump is the author's own call; both go to Nick (11-29b live sample: 'Captured as feedback_x').
NOT_A_FIRE_RE = re.compile(r"captured as|new rule|new feedback|\bcreat(?:e|es|ed|ing)\b|"
                           r"\bpropos(?:e|es|ed|ing|al)\b|do not bump|don't bump|"
                           r"not bump twice", re.I)
_FOLDER_SWARM_RE = re.compile(r"lessons-([0-9]{4}[a-z]?)")


def fire_refusal(path: Path, pending: int = 0) -> list[str]:
    """Every reason memory_frontmatter.record_fire would refuse one more fire on this rule file
    after `pending` fires already planned on it; [] when it would accept. The writer's own checks,
    in its order (memory_frontmatter is a guarded file, so they are called, not copied): read,
    frontmatter defect, an integer count, the no-reopen_at refusal at 2, and the re-read of the
    result, and the symlink refusal _atomic_write makes (Codex r1 F1, Grok r1 F2: a symlinked rule
    was planned and then refused). Not checked: the CLAUDECODE tripwire (a property of the
    caller, not the file) and the evidence date (the planner writes the evidence, always dated)."""
    import memory_frontmatter as mf
    if Path(path).is_symlink():   # _atomic_write's own test and message
        return [f"{Path(path).name} is a symlink; write the file it points to"]
    try:
        text = mf._read_checked(path, None)
        fields, defect = mf.read(text)
        if defect:
            return [f"frontmatter: {defect.code}: {defect.detail}"]
        occ = fields.get("occurrences")
        if type(occ) is not int or occ < 0:   # record_fire's own test, verbatim
            return [f"occurrences: {occ!r} is not a non-negative integer to add one to"]
        n = occ + pending + 1
        mf._refuse_a_fire_with_no_threshold(path, fields, n)
        mf._refuse_unless_consistent(fields, mf._set_keys(text, {"occurrences": n}),
                                     {"occurrences": n})
    except mf.WriteRefused as exc:
        return list(exc.reasons)
    except (OSError, UnicodeDecodeError) as exc:
        return [f"unreadable: {type(exc).__name__}: {exc}"]
    return []


def lesson_date(r: dict) -> str:
    """The swarm date of a lesson record: its row's swarm and at for a jsonl row (as
    swarm_lessons_write.undisposed reads it), else its folder's MMDD with the year of `when`.
    "" when neither can be read."""
    m = _FOLDER_SWARM_RE.search(r["ref"])
    swarm = r.get("swarm") or (m.group(1) if m else "")
    return swarm_date(swarm, r.get("at") or r.get("when") or "")


def classify_swarm_lessons(records: list[dict], memory_dir: Path) -> list[dict]:
    """Set `state` (one of LESSON_STATES), `reason` and `due` on every swarm-lesson record, in
    order, and return them. Order matters only for the one-fire-per-(rule, folder) rule and the
    pending count per rule, both decided here so the dry run prints what the apply writes."""
    import swarm_lessons_write as sw
    planned: set = set()
    pending: dict = {}
    bodies: dict = {}
    for r in records:
        r["due"] = False
        kind = r.get("disposition_kind")
        reason = None
        unbacked = (sw.bump_evidence_defect(memory_dir, str(r.get("disposition_detail") or ""),
                                            r["ref"]) if kind == DISPOSITION_BUMP else None)
        if unbacked:
            reason = unbacked
        elif kind == "new-rule" and not (memory_dir / str(r.get("disposition_detail") or "")).is_file():
            # retro-1204's writer refuses a new-rule disposition until the rule file exists;
            # rows sealed before that check are not counted as disposed (coordinator, 2026-12-04).
            reason = (f"new-rule disposition names {r.get('disposition_detail')}, "
                      "which does not exist in the memory tier")
        elif kind:
            r["state"] = "dropped" if kind == "drop" else "disposed"
            r["reason"] = r["evidence"]
            continue
        elif r["match"] == "none":
            reason = (r["evidence"] if r["evidence"].startswith("row defect")
                      else "names no rule")
        elif r["match"] != "exact":
            reason = "names more than one rule"
        elif r.get("kind") == "validated":   # Fable full-tip F4, org ruling 2026-12-02
            reason = "a validated lesson confirms the rule; it is not a fire of it"
        elif r.get("not_a_fire", NOT_A_FIRE_RE.search(r["what"])):   # full text (Grok r1 F3)
            reason = "the lesson proposes or creates the rule, or says not to bump"
        elif not r["when"]:
            reason = "no YYYY-MM-DD date for the fire"
        if reason is None:
            rule = r["rule"]
            if rule not in bodies:
                bodies[rule] = (memory_dir / rule).read_text(encoding="utf-8", errors="replace")
            folder = r["ref"].split("/")[1] if r["ref"].count("/") >= 2 else r["ref"]
            # One fire per (rule, swarm folder) (Fable r1 F2). The evidence test is lesson_cited,
            # the same one the writer's bump refusal uses.
            if lesson_cited(bodies[rule], r["ref"]) or (rule, folder) in planned:
                r["state"], r["reason"] = "recorded", "the rule already records this fire"
                continue
            why = fire_refusal(memory_dir / rule, pending.get(rule, 0))
            if not why:
                planned.add((rule, folder))
                pending[rule] = pending.get(rule, 0) + 1
                r["state"], r["reason"] = "bump", f"exact: {rule}"
                continue
            reason = "the writer would refuse the fire: " + "; ".join(why)
        r["state"], r["reason"] = "to_nick", reason
        d = lesson_date(r)
        r["due"] = not d or d >= DISPOSITION_REQUIRED_FROM
    return records


def read_swarm_lessons(repo_root: Path, memory_dir: Path) -> list[dict]:
    """The swarm-lessons lane. Two sources under output/lessons-*/: the markdown files sessions
    wrote by hand (read-only adapter; nothing is reformatted), and lessons.jsonl, written only
    by swarm_lessons_write.py. `rule`/`match` carry exact_rule_match; `state`, `reason` and `due`
    carry classify_swarm_lessons (Q97: a lesson that needs a person is due once its swarm is on
    or after DISPOSITION_REQUIRED_FROM; a fire of a rule still counts on the rule)."""
    import swarm_lessons_write as sw
    out = []
    side = read_sidecar(repo_root)
    for d in sorted((repo_root / "output").glob("lessons-*")):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.md")):
            text = f.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^Last updated:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
            # No "Last updated" line (51 of 79 named-rule lessons, 11-29b): the run date is the
            # folder's MMDD with the year of the file's mtime. Not the file's first date, which can
            # be a cited rule's origin date (Fable r1 F9). No MMDD in the name: no date.
            when = m.group(1) if m else _folder_date(d.name, f)
            rel = f.relative_to(repo_root).as_posix()
            for n, item in enumerate(_lesson_items(text), 1):
                match, rule = exact_rule_match(item, memory_dir)
                ref = f"{rel}#{n}"
                disp = side.get(("swarm-lessons", ref, item_sha(item)))
                out.append({"lane": "swarm-lessons", "ref": ref, "what": item[:400],
                            "not_a_fire": bool(NOT_A_FIRE_RE.search(item)),
                            "when": when, "occurrences": 1,
                            "disposition_kind": disp["kind"] if disp else None,
                            "disposition_detail": disp["detail"] if disp else None,
                        "disposition": DISPOSITION_KINDS[disp["kind"]] if disp
                            else DISPOSITION_OPEN,
                            "due": False, "rule": rule, "match": match,
                            "evidence": (f"disposed {disp['kind']}: {disp['detail']}" if disp
                                         else f"exact: {rule}" if rule
                                         else f"rule match: {match}")})
        j = d / "lessons.jsonl"
        if not j.is_file():
            continue
        rel = j.relative_to(repo_root).as_posix()
        rows = sw.read_rows(j)
        done = sw.dispositions(rows)
        for n, line in enumerate(j.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if sw.is_event(row) and not sw.validate(row):
                    continue   # a dispose event is joined onto its lesson, not a record
                bad = sw.validate(row)   # the writer's own schema check, not a second one
                if bad:
                    raise ValueError("; ".join(bad))
            except ValueError as exc:
                # `at` dates the defect by its folder (Q97 due rule), never a fire date: `when`
                # stays empty, so no bump can read it.
                out.append({"lane": "swarm-lessons", "ref": f"{rel}:{n}", "what": line[:200],
                            "at": _folder_date(d.name, j),
                            "when": "", "occurrences": 0, "disposition": DISPOSITION_OPEN,
                            "due": False, "rule": None, "match": "none",
                            "evidence": f"row defect: {exc}; run swarm_lessons_write.py check"})
                continue
            named = row.get("rule") or ""
            match, rule = exact_rule_match(f"{named} {'' if named else row['lesson']}", memory_dir)
            dm = DATE_RE.search(str(row.get("at") or ""))
            disp = done.get(n)
            out.append({"lane": "swarm-lessons", "ref": f"{rel}:{n}", "what": str(row["lesson"])[:400],
                        "not_a_fire": bool(NOT_A_FIRE_RE.search(str(row["lesson"]))),
                        "kind": row.get("kind"), "swarm": row["swarm"], "at": row["at"],
                        "when": dm.group(1) if dm else "", "occurrences": 1,
                        "disposition_kind": disp["kind"] if disp else None,
                        "disposition_detail": disp["detail"] if disp else None,
                        "disposition": DISPOSITION_KINDS[disp["kind"]] if disp
                        else DISPOSITION_OPEN,
                        "due": False, "rule": rule, "match": match,
                        "evidence": (f"disposed {disp['kind']}: {disp['detail']}" if disp
                                     else f"exact: {rule}" if rule
                                     else f"rule match: {match}")})
    return classify_swarm_lessons(out, memory_dir)


def read_memory(memory_dir: Path) -> list[dict]:
    """Every memory record, from learning_state.iter_records (the population the scanner
    reads too), judged by learning_state.memory_state. A record whose frontmatter does not
    parse stays open and is never due; its defect is the evidence."""
    out = []
    for rec in ls.iter_records(memory_dir):
        if rec.fields is None:
            out.append({"lane": "memory", "ref": rec.path.name, "what": rec.path.stem,
                        "when": "", "occurrences": 0, "disposition": DISPOSITION_OPEN,
                        "due": False, "evidence": f"frontmatter defect: {rec.defect.code}"})
        else:
            out.append(_memory_record(rec.path, rec.fields, memory_dir))
    return out


def _memory_record(path: Path, fields: dict, memory_dir: Path) -> dict:
    st = ls.memory_state(fields, memory_dir=memory_dir)
    disp = (DISPOSITION_TERMINAL if st.terminal
            else DISPOSITION_OPEN if ls.in_backlog(st.disposition)
            else DISPOSITION_DONE)
    occ = ls._count(fields.get("occurrences"))
    return {
        "lane": "memory", "ref": path.name,
        "what": str(fields.get("description") or path.stem),
        "when": str(fields.get("last_cited") or ""),
        "occurrences": occ if occ is not None else 0,
        "disposition": disp, "due": st.due == "due",
        "evidence": str(fields.get("reopen_gate") or ""),
    }


def read_lessons(path: Path) -> list[dict]:
    """Both sections. Section 1 has no occurrence column, so it counts as 1 -- stated, not
    silently defaulted, because a lane that cannot express a repeat can never trip a gate."""
    if not path.is_file():
        return []
    out = []
    section = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## Section 1"):
            section = 1
            continue
        if line.startswith("## Section 2"):
            section = 2
            continue
        if section is None:
            continue
        if section == 2:
            # learning_state.parse_lessons_row is the one Section 2 row reader (Grok s1 F4:
            # _row_cells' strip("|") turned "...|| " into five cells and a due row). A row it
            # cannot read is a record with that defect, never due, never dropped.
            row, defect = ls.parse_lessons_row(line)
            if row is not None:
                out.append({"lane": "lessons-2", "ref": f"lessons.md:{row[4]}",
                            "what": row[0][:200], "when": row[4],
                            "occurrences": _int(row[2]),
                            "disposition": _disposition(row[3]),
                            "due": ls.lessons_state(row)[1] == "due",
                            "evidence": row[1][:200]})
            elif defect is not None:
                out.append({"lane": "lessons-2", "ref": f"lessons.md:{line.strip()[:40]}",
                            "what": line.strip()[:200], "when": "", "occurrences": 0,
                            "disposition": DISPOSITION_OPEN, "due": False,
                            "evidence": f"row defect: {defect}"})
            continue
        cells = _row_cells(line)
        if not cells:
            continue
        if section == 1 and len(cells) >= 4:
            if cells[0].lower().startswith("#"):
                continue
            out.append({"lane": "lessons-1", "ref": f"lessons.md#{cells[0]}",
                        "what": cells[1], "when": cells[3], "occurrences": 1,
                        "disposition": DISPOSITION_OPEN, "due": False,
                        "evidence": "Section 1 has no occurrence column"})
    return out


def read_friction(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        cells = _row_cells(line)
        if len(cells) < 6 or cells[0].lower() == "date":
            continue
        # The Promotion column here is NOT a done/not-done flag. It records which LADDER
        # RUNG the row reached: "-" (nothing demanded), "memory (do now)" at the 2nd fire,
        # "script-patch (mandatory)" at the 3rd. Live values, 2026-08-25: 170 / 54 / 79.
        # So a rung is a DEMAND, and this lane has no field anywhere recording whether the
        # demand was met -- 79 rows say a script patch is mandatory and not one of them can
        # say whether it was written. The lane closes its detection loop and not its drain.
        # Due is learning_state.friction_state on the Kind, Fix and Occurrences cells (the
        # RESOLVED marker closes a row; a block-as-designed or harness kind never counts),
        # not the rung: on 2026-11-25 the rung read 413 due where friction_state read 300.
        rung = cells[5].strip()
        kind = cells[6] if len(cells) > 6 else ""
        state = ls.friction_state(kind, cells[3], cells[4])
        disp = {"resolved": "resolved", "not_counting": "no-action-needed"}.get(
            state, DISPOSITION_OPEN)
        out.append({"lane": "friction", "ref": f"{cells[1]}:{cells[0]}",
                    "what": cells[2][:200], "when": cells[0],
                    "occurrences": _int(cells[4]),
                    "disposition": disp, "due": state == "due",
                    "evidence": f"state: {state}; rung: {rung or '-'}"})
    return out


def read_antipatterns(path: Path) -> list[dict]:
    """### heading + **Status:** blocks. No occurrence column exists, so every entry reads
    as 1 and this lane can never trip a count gate -- which is the finding, not a gap to
    paper over with a guess."""
    if not path.is_file():
        return []
    out, current, resolved = [], None, False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## "):
            resolved = "resolved" in line.lower()
            continue
        if line.startswith("### "):
            current = line[4:].strip()
            out.append({"lane": "anti-pattern", "ref": current[:80], "what": current[:200],
                        "when": "", "occurrences": 1,
                        "disposition": DISPOSITION_DONE if resolved else DISPOSITION_OPEN,
                        "due": False, "evidence": "no occurrence column in this lane"})
        elif current and line.startswith("**Status:**") and out:
            out[-1]["evidence"] = line.replace("**Status:**", "").strip()[:200]
    return out


def read_rulings(repo_root: Path) -> list[dict]:
    """The sixth lane (S6, 2026-11-29): Nick's corrections in the decision queue. Before it, a
    ruling that overturned the organizer's prediction reached no learning lane at all
    (`grep -c questions.jsonl` on this file read 0 on 2026-11-28).

    Read through decision_write, from the MAIN checkout (a worktree reads the live queue, as
    every decision_write command does). One record per correction or new-direction ruling:
      - with a why on the resolved event (the one-line why resolve now demands; the event is the
        candidate): due until a candidate-closed event says where the rule went, then promoted;
      - without one (resolved before the why existed): listed, never due, because there is no
        why to turn into a rule and inventing one would be a guess.
    Agreements and amendments are not records: they confirm the prediction, nothing to learn.
    No main checkout or no queue file is an empty lane, not an error; a queue line that does
    not parse is one defect record, never due."""
    import decision_write as dw
    try:
        p = dw.paths(dw.resolve_main(repo_root))
    except dw.Refusal:
        return []
    if not p["questions"].is_file():
        return []
    events, problems = dw.read_lines(p["questions"])
    if problems:
        return [{"lane": "rulings", "ref": "questions.jsonl", "what": problems[0], "when": "",
                 "occurrences": 0, "disposition": DISPOSITION_OPEN, "due": False,
                 "evidence": "queue defect: a line that does not parse; run decision_write.py check"}]
    cands = {c["id"]: c for c in dw.rule_candidates(events)}
    out = []
    for e in events:
        if e.get("type") != "resolved" or e.get("outcome") not in dw.CORRECTING:
            continue
        c = cands.get(e["id"])
        base = {"lane": "rulings", "ref": f"questions.jsonl:{e['id']}", "when": e.get("at") or "",
                "occurrences": 1}
        if c is None:
            out.append(dict(base, what=e.get("reason") or e["id"], disposition=DISPOSITION_OPEN,
                            due=False, evidence=f"{e['outcome']} to option {e.get('option')}; "
                                                "no why recorded (resolved before the why field)"))
        elif c["closed"]:
            out.append(dict(base, what=c["why"], disposition=DISPOSITION_DONE, due=False,
                            evidence=f"rule went to {c['to']}"))
        else:
            out.append(dict(base, what=c["why"], disposition=DISPOSITION_OPEN, due=True,
                            evidence=f"{e['outcome']}: ruled {c['option']}, predicted "
                                     f"{c['predicted']} ({c['owner']}, {c['class']})"))
    return out


ALL_LANES = ("memory", "lessons-1", "lessons-2", "friction", "anti-pattern", "rulings",
             "swarm-lessons", "detector")

# The detector lane (L3 unit 9; kb-deep-dive F7, K4 unit 3): the nightly detector_run writes its
# full report to output/detector-runs/<date>.json; this reads the NEWEST file, one record per
# proposed fire. Read-only and never due: a fire is a proposed bump, and any bump stays Nick's
# (kb-deep-dive decision 3).
DETECTOR_DIR_REL = Path("output") / "detector-runs"


def read_detector(repo_root: Path) -> list[dict]:
    folder = repo_root / DETECTOR_DIR_REL
    files = sorted(f for f in folder.glob("*.json")
                   if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.stem)) if folder.is_dir() else []
    if not files:
        return []
    newest = files[-1]
    rel = newest.relative_to(repo_root).as_posix()
    try:
        report = json.loads(newest.read_text(encoding="utf-8"))
        fires = report["fires"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [{"lane": "detector", "ref": rel, "what": "", "when": newest.stem,
                 "occurrences": 0, "disposition": DISPOSITION_OPEN, "due": False,
                 "evidence": f"defect: {rel} unreadable ({type(exc).__name__})"}]
    out = []
    for f in fires:
        out.append({"lane": "detector", "ref": f"{f.get('rule')}:{f.get('key') or f.get('session')}",
                    "what": str(f.get("match") or f.get("line") or "")[:200],
                    "when": newest.stem, "occurrences": 1, "disposition": DISPOSITION_OPEN,
                    "due": False, "rule": f.get("rule"),
                    "evidence": f"proposed fire of {f.get('rule')} in {f.get('session')} ({rel})"})
    return out


def absent_lanes(repo_root: Path, memory_dir: Path) -> list[str]:
    """The lanes whose source does not exist from here. Each is named, never dropped silently."""
    import decision_write as dw
    out = []
    if not memory_dir.is_dir():
        out.append("memory")
    if not (repo_root / "memory" / "lessons.md").is_file():
        out += ["lessons-1", "lessons-2"]
    if not (repo_root / "memory" / "friction-log.md").is_file():
        out.append("friction")
    if not (repo_root / "coaching" / "anti-pattern-tracker.md").is_file():
        out.append("anti-pattern")
    if not any(d.is_dir() for d in (repo_root / "output").glob("lessons-*")):
        out.append("swarm-lessons")
    if not (repo_root / DETECTOR_DIR_REL).is_dir():
        out.append("detector")
    try:
        if not dw.paths(dw.resolve_main(repo_root))["questions"].is_file():
            out.append("rulings")
    except dw.Refusal:
        out.append("rulings")
    return out


def collect(repo_root: Path, memory_dir: Path) -> dict:
    records = ((read_memory(memory_dir) if memory_dir.is_dir() else [])
               + read_lessons(repo_root / "memory" / "lessons.md")
               + read_friction(repo_root / "memory" / "friction-log.md")
               + read_antipatterns(repo_root / "coaching" / "anti-pattern-tracker.md")
               + read_rulings(repo_root)
               + read_swarm_lessons(repo_root, memory_dir)
               + read_detector(repo_root))
    lanes: dict[str, dict] = {}
    for r in records:
        s = lanes.setdefault(r["lane"], {"records": 0, "open": 0, "due": 0, "promoted": 0,
                                         "terminal": 0})
        s["records"] += 1
        s[r["disposition"]] = s.get(r["disposition"], 0) + 1
        # "due" is each lane reader's learning_state verdict; nothing is re-derived here.
        if r["due"]:
            s["due"] += 1
        if "state" in r:   # the swarm-lessons lane (Q97): one state per record
            s.setdefault("states", {})
            s["states"][r["state"]] = s["states"].get(r["state"], 0) + 1
            s.setdefault("open_pre_cutoff", 0)
            if r["state"] == "to_nick" and not r["due"]:
                s["open_pre_cutoff"] += 1
    absent = absent_lanes(repo_root, memory_dir)
    # A lane whose source exists but holds no records prints a zero row, so "present and empty"
    # never looks like "never read" (Fable r1 F5).
    for lane in ALL_LANES:
        if lane not in absent:
            lanes.setdefault(lane, {"records": 0, "open": 0, "due": 0, "promoted": 0,
                                    "terminal": 0})
    if "swarm-lessons" in lanes:   # standup reads these; a present empty lane prints zeros
        lanes["swarm-lessons"].setdefault("states", {})
        lanes["swarm-lessons"].setdefault("open_pre_cutoff", 0)
    return {"total": len(records), "lanes": lanes, "records": records,
            "due_total": sum(v["due"] for v in lanes.values()), "absent": absent}


# ---------------------------------------------------------------- snapshot and flow
# due_total is a stock. A loop that captures faster than it closes shows nothing until the stock
# is large (promotions 60 in October, 8 in November: kb-deep-dive.md section 2). The flow is
# per lane: captured_7d (refs present now and absent from the baseline) and closed_7d (refs open
# in the baseline and closed now, or new and already closed). L3 unit 5, swarm 120226.
SNAPSHOT_DIR_REL = Path("output") / "learning-snapshots"
FLOW_DAYS = 7


def snapshot_payload(report: dict, today: str) -> dict:
    lanes: dict = {}
    for r in report["records"]:
        side = "open" if r["disposition"] == DISPOSITION_OPEN else "closed"
        lanes.setdefault(r["lane"], {"open": set(), "closed": set()})[side].add(r["ref"])
    return {"date": today, "due_total": report.get("due_total", 0),
            "lanes": {k: {"open": sorted(v["open"]), "closed": sorted(v["closed"])}
                      for k, v in sorted(lanes.items())}}


def flow(now: dict, old: dict) -> dict:
    out = {}
    for lane, cur in now["lanes"].items():
        base = old["lanes"].get(lane, {"open": [], "closed": []})
        before = set(base["open"]) | set(base["closed"])
        was_open = set(base["open"])
        closed_now = set(cur["closed"])
        captured = (set(cur["open"]) | closed_now) - before
        closed = (closed_now & was_open) | (closed_now & captured)
        out[lane] = {"captured_7d": len(captured), "closed_7d": len(closed)}
    return {"baseline": old["date"], "lanes": out}


def _baseline(folder: Path, today: str) -> dict | None:
    """The newest snapshot dated at least FLOW_DAYS before today, or None."""
    import datetime as _dt
    cutoff = (_dt.date.fromisoformat(today) - _dt.timedelta(days=FLOW_DAYS)).isoformat()
    if not folder.is_dir():
        return None
    dated = sorted(f for f in folder.glob("*.json")
                   if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.stem) and f.stem <= cutoff)
    for f in reversed(dated):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
    return None


def flow_report(repo_root: Path, now: dict) -> dict:
    old = _baseline(repo_root / SNAPSHOT_DIR_REL, now["date"])
    if old is None:
        return {"date": now["date"], "baseline": None, "lanes": None,
                "reason": f"no snapshot {FLOW_DAYS}+ days old in {SNAPSHOT_DIR_REL}"}
    return {"date": now["date"], **flow(now, old)}


def write_snapshot(repo_root: Path, now: dict) -> dict:
    """Write today's snapshot (same day overwrites) and return the flow against the baseline."""
    folder = repo_root / SNAPSHOT_DIR_REL
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{now['date']}.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(now, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return {"snapshot": str(target), **flow_report(repo_root, now)}


# Lanes whose own store has a writer that closes a record; dispose names it and refuses.
OTHER_WRITERS = {
    "friction": "tools/friction_log.py resolve",
    "memory": "tools/memory_write.py",
    "rulings": "tools/decision_write.py close-candidate",
    "lessons-1": "memory/lessons.md Section 2 Promoted cell",
    "lessons-2": "memory/lessons.md Section 2 Promoted cell",
    "anti-pattern": "coaching/anti-pattern-tracker.md **Status:** line",
}


def dispose_main(argv: list[str]) -> int:
    """learning_ledger.py dispose --lane swarm-lessons --ref REF --disposition K --detail D
    --session X [--repo-root R]. A jsonl ref (`output/lessons-S/lessons.jsonl:N`) goes through
    swarm_lessons_write's dispose; a markdown ref (`output/lessons-S/<file>.md#N`) is written to
    the sidecar, keyed by lane, ref and the item's current sha. Prints one JSON object."""
    import swarm_lessons_write as sw
    from vault_paths import main_checkout
    ap = argparse.ArgumentParser(prog="learning_ledger.py dispose")
    ap.add_argument("--lane", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--disposition", required=True)
    ap.add_argument("--detail", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--repo-root", type=Path, default=None)
    ap.add_argument("--memory-dir", type=Path, default=None,
                    help="where a bump disposition's rule file is read (default: the live tier)")
    ap.add_argument("--replace", action="store_true")
    a = ap.parse_args(argv)
    root = a.repo_root or main_checkout(REPO_ROOT)

    def refuse(*reasons):
        print(json.dumps({"action": "refused", "reasons": list(reasons)}))
        return 1

    if a.lane in OTHER_WRITERS:
        return refuse(f"lane {a.lane} has its own writer: {OTHER_WRITERS[a.lane]}")
    if a.lane != "swarm-lessons":
        return refuse(f"unknown lane {a.lane!r}")
    bad = disposition_defects(a.disposition, a.detail)
    if bad:
        return refuse(*bad)
    form = sw.session_form_defect({"session": a.session})
    if form:
        return refuse(form)
    jm = re.fullmatch(r"output/lessons-([0-9a-z]+)/lessons\.jsonl:(\d+)", a.ref)
    if jm:
        argv2 = ["--root", str(root)] + (["--memory-dir", str(a.memory_dir)] if a.memory_dir
                                          else [])
        argv2 += ["dispose", "--swarm", jm.group(1), "--line", jm.group(2),
                 "--session", a.session, "--disposition", a.disposition, "--detail", a.detail]
        return sw.main(argv2 + (["--replace"] if a.replace else []))
    mm = re.fullmatch(r"(output/lessons-[0-9a-z]+/[^/#]+\.md)#(\d+)", a.ref)
    if not mm:
        return refuse(f"ref {a.ref!r} is not output/lessons-S/lessons.jsonl:N or "
                      "output/lessons-S/<file>.md#N")
    f = root / mm.group(1)
    items = _lesson_items(f.read_text(encoding="utf-8", errors="replace")) if f.is_file() else []
    n = int(mm.group(2))
    if not 1 <= n <= len(items):
        return refuse(f"{a.ref}: no lesson item {n} in that file")
    sha = item_sha(items[n - 1])
    if a.disposition == DISPOSITION_BUMP:
        # The same evidence check as swarm_lessons_write's writer: the planner reads any
        # disposed lesson as recorded, so an unbacked bump here would lose the bump
        # (Fable 2260.F1, regression of 291092bb, org ruling 2026-12-02).
        why = sw.bump_evidence_defect(a.memory_dir, a.detail.strip(), a.ref)
        if why:
            return refuse(why)
    side_f = root / SIDECAR_REL
    side_f.parent.mkdir(parents=True, exist_ok=True)
    import inbox_lock
    from datetime import datetime, timezone
    try:
        with inbox_lock.file_lock(side_f):
            if ("swarm-lessons", a.ref, sha) in read_sidecar(root) and not a.replace:
                return refuse(f"{a.ref} already has a disposition; pass --replace to supersede")
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            row = make_disposition(a.disposition, a.detail, a.session, at,
                                   lane="swarm-lessons", ref=a.ref, sha=sha)
            with side_f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except inbox_lock.LockTimeout as exc:
        return refuse(f"locked by another writer: {exc}")
    print(json.dumps({"action": "disposed", "ref": a.ref, "sha": sha,
                      "reads_as": DISPOSITION_KINDS[a.disposition], "file": str(side_f)}))
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "dispose":
        return dispose_main(argv[1:])
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--memory-dir", required=True, type=Path)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--due", action="store_true", help="list only the records learning_state calls due")
    ap.add_argument("--summary", action="store_true",
                    help="with --json: the per-lane counts and due_total only, no records "
                         "(what standup_collect reads)")
    ap.add_argument("--snapshot", action="store_true",
                    help="write output/learning-snapshots/<today>.json and print the 7-day flow")
    ap.add_argument("--flow", action="store_true",
                    help="print the 7-day flow against the newest snapshot 7+ days old; writes nothing")
    ap.add_argument("--today", default=None, help="YYYY-MM-DD (tests); default: today")
    args = ap.parse_args(argv)

    report = collect(args.repo_root, args.memory_dir)
    if args.snapshot or args.flow:
        import datetime as _dt
        today = args.today or _dt.date.today().isoformat()
        now = snapshot_payload(report, today)
        out = write_snapshot(args.repo_root, now) if args.snapshot \
            else flow_report(args.repo_root, now)
        print(json.dumps(out, indent=2))
        return 0

    if args.json and args.summary:
        print(json.dumps({k: report[k] for k in ("total", "lanes", "due_total", "absent")},
                         indent=2))
    elif args.json:
        print(json.dumps(report, indent=2))
    elif args.due:
        for r in report["records"]:
            if r["due"]:
                print(f"{r['occurrences']:>3}  {r['lane']:<12} {r['ref'][:44]:<46} {r['what'][:60]}")
    else:
        print(f"{'lane':<14}{'records':>9}{'open':>7}{'due':>6}{'promoted':>10}{'terminal':>10}")
        for lane, s in sorted(report["lanes"].items()):
            print(f"{lane:<14}{s['records']:>9}{s.get('open',0):>7}{s['due']:>6}"
                  f"{s.get('promoted',0):>10}{s.get('terminal',0):>10}")
        sl = report["lanes"].get("swarm-lessons", {})
        if sl.get("states"):
            st = sl["states"]
            print("swarm-lessons states: " + " · ".join(
                f"{k} {st.get(k, 0)}" + (f" (due {sl['due']}, before {DISPOSITION_REQUIRED_FROM} "
                                         f"{sl['open_pre_cutoff']})" if k == "to_nick" else "")
                for k in LESSON_STATES if k in st))
        for lane in report["absent"]:
            print(f"{lane:<14}{'absent: no source from ' + str(args.repo_root):>9}")
        print(f"{'TOTAL':<14}{report['total']:>9}{'':>7}{report['due_total']:>6}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
