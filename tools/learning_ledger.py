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
import ast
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
DISPOSITION_FIXED = "fixed"   # launch_swarm accepts a Fixes lesson line on such a row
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


# ---------------------------------------------------------------- the closure contract
# THE ONE DEFINITION of what a close must carry, in every lane (RULING Q122, swarm-120626c S1,
# Nick 2026-12-06: "For Q122, let's go upstream"). Before it, a record could leave the due list
# by a closed record no tool checked: a no-op retag that reported success, a skill token with no
# step, a line-number pointer that drifts, a no-rule close counted as a promotion. Every writer
# calls close_defects before it writes and refuses on any reason; collect() calls it on every
# closed record it reads (behind CONTRACT_READER until the owner has seen the reopen count,
# NEEDS-OWNER item 5). A single-source test pins that each writer imports these names and
# keeps no copy of the vocabulary.
#
#   contract   what the close must carry                                       class
#   skill      a SKILL.md path that exists + quoted text on a step line of it  promoted
#              (a numbered item or a "Step N" heading), never a line number
#   gate       a path that exists; memory: exit1_gate and exit1_evidence exist,  promoted
#              and every tools/*.py its reopen_gate names exists in tools/
#   pointer    the resolvable-pointer check + every path it names exists;        pointer
#              `parked by` needs a path or a RULING id that resolves + a date
#   memory     a rule file that exists in the memory tier                        memory
#   quote      a path that exists + quoted text found in it                      promoted
#   reason     a reason of at least MIN_DROP_REASON characters                   terminal
#   fixed      a commit sha git resolves, or a path + quoted text found in it    terminal
#   resolve    a commit sha git resolves whose changed files include the row's   terminal
#              surface file (friction resolve)
#   stale      the close-stale form AND the resolve rule (RULING Q132)          terminal
#   terminal   memory `terminal: yes` (unchanged by this contract)               terminal
CONTRACT_READER = True    # the reader check; on since swarm-120726a S1 (drain answer (1), 2026-12-07)
NO_KIND_REASON = "a rulings close names no close kind (RULING Q136)"
CLOSE_CLASSES = ("promoted", "memory", "pointer", "terminal", "unclassified")
CLOSE_CONTRACTS = {
    "memory": {**{t: "gate" for t in ("hook", "script", "schema")},
               **{t: "pointer" for t in ls.POINTER_TOKENS},
               **{t: "quote" for t in ls.CLOSED_TOKENS
                  if t not in ("skill", "hook", "script", "schema")},
               "skill": "skill", "terminal": "terminal"},
    "swarm-lessons": {"bump": "memory", "new-rule": "memory", "skill": "skill",
                      "drop": "reason", "fixed": "fixed"},
    "rulings": {"skill": "skill", "gate": "gate", "pointer": "pointer", "memory": "memory",
                "no-rule": "reason"},
    "friction": {"resolve": "resolve", "stale": "stale"},
    "lessons-2": {"promoted": "quote"},
}
CONTRACT_CLASS = {"skill": "promoted", "gate": "promoted", "quote": "promoted",
                  "pointer": "pointer", "memory": "memory", "reason": "terminal",
                  "fixed": "terminal", "resolve": "terminal", "stale": "terminal",
                  "terminal": "terminal"}
RULINGS_CLOSE_KINDS = tuple(CLOSE_CONTRACTS["rulings"])
assert set(CLOSE_CONTRACTS["swarm-lessons"]) == set(DISPOSITION_KINDS)
MIN_QUOTE = 10
_QUOTE_RE = re.compile(r'"([^"\n]+)"|“([^”\n]+)”')
_LINE_NUMBER_RE = re.compile(r"\bL\d+\b|\blines?\s+\d+|[\w./-]+\.\w+:\d+")
_STEP_LINE_RE = re.compile(r"^\s*\d+\.\s|^#{2,4} .*[Ss]tep \d")
_RULE_CITE_RE = re.compile(r"\b(?:feedback|reference|project|user)_[a-z0-9_]+(?:\.md)?\b")
_SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
_SURFACE_FILE_RE = re.compile(r"[\w./-]+\.(?:py|sh|js|ts|md|json|jsonl|yaml|yml|txt)\b")
_RULING_ID_RE = re.compile(r"\bRULING (Q\d+)\b|\b(Q\d+)\b")
_GATE_TOOL_RE = re.compile(r"\btools/[\w./-]+\.py\b")
# A closed rule is due again after this many later fires that got past its gate (Nick, 2026-12-24).
PAST_GATE_LIMIT = 2
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def close_day(fields: dict) -> str:
    """The day a promoted memory rule closed: its promoted_date, else the first date in `promoted`
    (older rules carry it only there), else ""."""
    days = (_DAY_RE.search(str(fields.get(k) or "")) for k in ("promoted_date", "promoted"))
    return next((d.group() for d in days if d), "")


def past_gate_since_close(fields: dict) -> list[str]:
    """The dates in a memory rule's `past_gate` that are later than its close_day, so a new
    promoted_date clears the old ones. With no close day every date counts: the rule shows
    rather than hides. Each date counts once: two sessions often record one incident."""
    closed = close_day(fields)
    return sorted({d for d in _DAY_RE.findall(str(fields.get("past_gate") or "")) if d > closed})


def memory_close_kind(fields: dict) -> str | None:
    """The close kind of a memory rule from its frontmatter: "terminal" for terminal: yes,
    "skill" for exit_path skill, else the promoted token when it closes; None when the rule is
    open (no close to judge)."""
    if ls.is_terminal(fields):
        return "terminal"
    tok = ls.promoted_token(fields.get("promoted"))
    if tok not in ls.CLOSED_TOKENS + ls.POINTER_TOKENS:
        return None
    if str(fields.get("exit_path") or "").strip() == "skill" and tok not in ls.POINTER_TOKENS:
        return "skill"
    return tok


def memory_close_record(fields: dict) -> dict:
    """The close_defects record of a memory rule: the promoted value as detail, or for a skill
    close the skill_file and the quoted skill_step, which is where memory keeps them."""
    detail = str(fields.get("promoted") or "")
    if memory_close_kind(fields) == "skill" and fields.get("skill_file"):
        detail = f'{fields.get("skill_file")} "{fields.get("skill_step") or ""}"'
    return {"detail": detail, "fields": fields}


def close_class(lane: str, kind) -> str:
    """The class a close of this kind counts as: promoted, memory, pointer or terminal; and
    unclassified for a kind the lane does not know (a rulings close with no close_kind)."""
    contract = CLOSE_CONTRACTS.get(lane, {}).get(kind)
    return CONTRACT_CLASS[contract] if contract else "unclassified"


def _roots(repo_root: Path | None, memory_dir: Path | None) -> list[Path]:
    """Where a named path may resolve: the repo, the main checkout (gitignored targets such as
    framework/voice-reference.md exist only there), the memory tier and the skills home."""
    from vault_paths import main_checkout
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    out = [root, main_checkout(root), ls.SKILLS_HOME]
    if memory_dir is not None:
        out.append(Path(memory_dir))
    seen, uniq = set(), []
    for r in out:
        key = str(Path(r).resolve())
        if key not in seen:
            seen.add(key)
            uniq.append(Path(r))
    return uniq


def _resolve_path(rel: str, roots: list[Path]) -> Path | None:
    """The file `rel` names under one of roots (no escape by .. or symlink), or None. A path
    under ~/.claude/skills may be written with its home prefix."""
    rel = rel.strip().strip("`'\"()[],;")
    for prefix in ("~/.claude/skills/", str(ls.SKILLS_HOME) + "/"):
        if rel.startswith(prefix):
            rel = rel[len(prefix):]
            roots = [ls.SKILLS_HOME]
    if "/" not in rel and rel.endswith(".py"):
        rel = f"tools/{rel}"   # a bare tool name: tools/ is the one home of a repo tool
    for r in roots:
        if ls._inside(r, rel) and (Path(r).resolve() / rel).resolve().is_file():
            return (Path(r).resolve() / rel).resolve()
    return None


def _paths(detail: str) -> list[str]:
    return [m.group(0) for m in ls._PATH.finditer(detail or "")]


def _quotes(detail: str) -> list[str]:
    return [(m.group(1) or m.group(2)).strip() for m in _QUOTE_RE.finditer(detail or "")]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _step_lines(text: str) -> list[str]:
    """The step lines of a skill file: numbered items and "Step N" headings, outside HTML
    comments and fenced code blocks, and not citing a memory rule file."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or not _STEP_LINE_RE.match(line) or _RULE_CITE_RE.search(line):
            continue
        out.append(_norm(line))
    return out


def _quote_defects(detail: str, roots: list[Path], *, step: bool) -> list[str]:
    """[] when the detail names a path that exists and quoted text found in it (on one step
    line when `step`), else the reasons."""
    what = "a SKILL.md path" if step else "a path"
    paths = _paths(detail)
    if not paths:
        return [f"names no path: needs {what} that exists and \"quoted text\" that appears in it"]
    found = [(p, _resolve_path(p, roots)) for p in paths]
    files = [f for _, f in found if f is not None]
    if not files:
        return [f"path {paths[0]} does not exist under the repo, the main checkout, the memory "
                "folder or the skills folder"]
    if step and not any(f.name == "SKILL.md" for f in files):
        return [f"a skill close names a SKILL.md; {paths[0]} is not one"]
    quotes = [q for q in _quotes(detail) if len(q) >= MIN_QUOTE]
    if not quotes:
        return [f"carries no \"quoted text\" of at least {MIN_QUOTE} characters to find in "
                f"{files[0].name}"]
    for f in files if not step else [f for f in files if f.name == "SKILL.md"]:
        text = f.read_text(encoding="utf-8", errors="replace")
        hay = _step_lines(text) if step else [_norm(text)]
        if any(_norm(q) in line for q in quotes for line in hay):
            return []
    where = "on a step line (a numbered item or a Step N heading) of" if step else "in"
    return [f"quoted text {quotes[0][:60]!r} does not appear {where} {files[0].name}"]


def _git(root: Path, *args: str) -> str | None:
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                           timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _git_root(root: Path) -> Path:
    """`root` when it is a git checkout, else this tool's own repo: a sha names the same commit
    in every checkout of the repo, so a lessons root that is not one still resolves it."""
    return root if _git(root, "rev-parse", "--git-dir") is not None else REPO_ROOT


def _commits(detail: str, root: Path) -> list[str]:
    """The shas in the detail that git resolves to a commit, full length."""
    out = []
    for m in _SHA_RE.finditer(detail or ""):
        full = _git(root, "rev-parse", "--verify", "--quiet", f"{m.group(0)}^{{commit}}")
        if full:
            out.append(full.strip())
    return out


def _ruling_resolves(qid: str, roots: list[Path]) -> bool:
    for r in roots:
        folder = Path(r) / "data" / "workstreams"
        if folder.is_dir() and any(re.search(rf"^RULING {qid} \|", f.read_text(
                encoding="utf-8", errors="replace"), re.M) for f in folder.glob("*.md")):
            return True
    return False


def _pointer_defects(lane: str, kind, record: dict, roots: list[Path],
                     memory_dir: Path | None, repo_root: Path | None) -> list[str]:
    detail = str(record.get("detail") or "")
    out = []
    if lane == "memory":
        d = ls.disposition(detail, memory_dir=memory_dir, repo_root=repo_root)
        if d.state != "closed":
            out.append(d.defect or f"{detail[:40]!r} is not a closed pointer")
    missing = [p for p in _paths(detail) if _resolve_path(p, roots) is None
               and not (memory_dir is not None and (Path(memory_dir) / Path(p).name).is_file()
                        and "/" not in p)]
    out += [f"pointer path {p} does not exist" for p in missing]
    parked = lane == "memory" and ls.promoted_token(detail) == "parked"
    if parked or lane == "rulings":
        rulings = [a or b for a, b in _RULING_ID_RE.findall(detail)]
        paths = [p for p in _paths(detail) if p not in missing]
        if not paths and not any(_ruling_resolves(q, roots) for q in rulings):
            out.append("pointer names no path that exists and no RULING id found in "
                       "data/workstreams/*.md; a date alone does not resolve (RULING Q125)")
    return out


def _defined_tests(path: Path) -> set[str] | None:
    """The pytest node names a file defines as real code ("test_x", "TestK::test_y"), read
    with ast so a def in a comment or a string does not count (Codex 2575.F2). None when the
    file does not parse."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None
    names: set[str] = set()

    def walk(body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.add(prefix + node.name)
            elif isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}::")

    walk(tree.body, "")
    return names


def _gate_defects(lane: str, record: dict, roots: list[Path]) -> list[str]:
    fields = record.get("fields") or {}
    out = []
    if lane == "memory":
        gate = str(fields.get("exit1_gate") or "").strip()
        ev = str(fields.get("exit1_evidence") or "").strip()
        if not gate or _resolve_path(gate, roots) is None:
            out.append(f"exit1_gate {gate or '(missing)'} does not name a file that exists")
        ev_file, _, ev_test = ev.partition("::")
        hit = _resolve_path(ev_file, roots) if ev_file else None
        if hit is None:
            out.append(f"exit1_evidence {ev or '(missing)'} does not name a test file that exists")
        elif ev_test:
            defined = _defined_tests(hit)
            if defined is None:
                out.append(f"exit1_evidence file {ev_file} does not parse as Python")
            elif ev_test.split("[")[0] not in defined:
                out.append(f"exit1_evidence test {ev_test} is not defined in {ev_file}")
        for tool in _GATE_TOOL_RE.findall(str(fields.get("reopen_gate") or "")):
            if _resolve_path(tool, roots) is None:
                out.append(f"reopen_gate names {tool}, which is not in tools/; correct "
                           "reopen_gate in the same write")
        return out
    paths = _paths(str(record.get("detail") or ""))
    if not paths or not any(_resolve_path(p, roots) for p in paths):
        out.append("a gate close names a path that exists (the hook, check or test)")
    return out


def close_defects(lane: str, kind, record: dict, *, repo_root: Path | None = None,
                  memory_dir: Path | None = None) -> list[str]:
    """Every reason this close is not valid; [] when it is. `kind` is the lane's close kind
    (a memory promoted token or "terminal"; a swarm-lessons disposition; a rulings close_kind;
    "resolve" or "stale" for friction; "promoted" for lessons-2). `record` carries `detail`
    (the text the close wrote: the promoted value, the disposition detail, the rulings `to`,
    the friction Fix cell, the lessons-2 Promoted cell) and, by lane, `fields` (memory
    frontmatter) or `surface` (friction). One definition for every writer and the reader."""
    contract = CLOSE_CONTRACTS.get(lane, {}).get(kind)
    if contract is None:
        known = "|".join(CLOSE_CONTRACTS.get(lane, {})) or "none"
        return [f"close kind {kind!r} is not a {lane} close kind; the {lane} kinds are {known}"]
    if lane == "memory" and CONTRACT_CLASS[contract] == "promoted":
        past = past_gate_since_close(record.get("fields") or {})
        if len(past) >= PAST_GATE_LIMIT:
            return [f"{len(past)} fires got past the gate after it closed ({', '.join(past)}); fix "
                    "the gate, then close it again with a new promoted_date"]
    detail = str(record.get("detail") or "").strip()
    roots = _roots(repo_root, memory_dir)
    root = _git_root(Path(repo_root) if repo_root is not None else REPO_ROOT)
    if contract == "terminal":
        return []
    if contract == "stale":
        import friction_log as fl   # the close-stale form is friction_log's own test
        if not fl.is_stale_close(detail):
            return ["not a close-stale Fix cell"]
        contract = "resolve"   # RULING Q132: a stale close stands only with a fix commit
    if not detail:
        return [f"{lane} {kind} close carries no detail"]
    if contract == "reason":
        return ([] if len(detail) >= MIN_DROP_REASON
                else [f"{kind}: reason under {MIN_DROP_REASON} characters"])
    if contract == "memory":
        name = detail.split()[0].strip("`'\",;")
        if not _RULE_FILE_RE.match(name):
            return [f"{kind}: {name!r} is not a rule file name like feedback_x.md"]
        if memory_dir is None or not (Path(memory_dir) / name).is_file():
            return [f"{kind}: {name} does not exist in the memory tier"]
        return []
    if contract == "skill":
        if _LINE_NUMBER_RE.search(detail):
            return ["a skill close quotes step text, never a line number (RULING Q122)"]
        return _quote_defects(detail, roots, step=True)
    if contract == "quote":
        q = _quote_defects(detail, roots, step=False)
        fields = record.get("fields") or {}
        if q and lane == "memory" and str(fields.get("exit_path") or "").strip() == "exit1" \
                and not _gate_defects(lane, record, roots):
            return []   # a yes carrying exit1_gate and exit1_evidence is a gate close
        return q
    if contract == "pointer":
        return _pointer_defects(lane, kind, record, roots, memory_dir, repo_root)
    if contract == "gate":
        return _gate_defects(lane, record, roots)
    if contract == "fixed":
        if _commits(detail, root):
            return []
        q = _quote_defects(detail, roots, step=False)
        return [] if not q else ["fixed needs a commit sha git resolves, or " + q[0]]
    # contract == "resolve"
    shas = _commits(detail, root)
    if not shas:
        return ["a friction resolve note names a commit sha that git resolves"]
    surface = _SURFACE_FILE_RE.findall(str(record.get("surface") or ""))
    if not surface:
        return [f"surface {record.get('surface')!r} names no file a commit can change; a row "
                "with no code fix leaves by an owner-approved kind change, never by resolve"]
    path, why = _surface_path(surface[0], root)
    if why:
        return [why]
    for sha in shas:
        changed = _git(root, "show", "--name-only", "--format=", sha) or ""
        if path in changed.split():
            return []
    return [f"commit {shas[0][:10]} does not change {path}"]


def _surface_path(surface: str, root: Path) -> tuple[str, str | None]:
    """The repo path a friction surface names (Grok 2576.F4: a commit that changed a file of the
    same basename elsewhere is not a fix of it). A surface written as a path is taken as given;
    a bare name is the one tracked file with that basename, or tools/<name> when several are."""
    if "/" in surface:
        return surface, None
    tracked = [f for f in (_git(root, "ls-files") or "").split() if Path(f).name == surface]
    if len(tracked) == 1:
        return tracked[0], None
    if f"tools/{surface}" in tracked:
        return f"tools/{surface}", None
    if not tracked:
        return surface, (f"surface {surface} names no tracked file; write the surface as its "
                         "repo path")
    return surface, (f"surface {surface} matches more than one tracked file and none is "
                     f"tools/{surface}; write the surface as its repo path")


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
            r["_close"] = (kind, {"detail": str(r.get("disposition_detail") or "")})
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


def read_memory(memory_dir: Path, *, repo_root: Path | None = None) -> list[dict]:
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
            out.append(_memory_record(rec.path, rec.fields, memory_dir, repo_root))
    return out


def _memory_record(path: Path, fields: dict, memory_dir: Path,
                   repo_root: Path | None = None) -> dict:
    # A pointer path is judged against the root the caller was given, never the checkout the
    # code runs from (learning_state.REPO_ROOT is only the default when none is given).
    st = ls.memory_state(fields, memory_dir=memory_dir, repo_root=repo_root)
    disp = (DISPOSITION_TERMINAL if st.terminal
            else DISPOSITION_OPEN if ls.in_backlog(st.disposition)
            else DISPOSITION_DONE)
    occ = ls._count(fields.get("occurrences"))
    kind = memory_close_kind(fields) if disp != DISPOSITION_OPEN else None
    return {
        "_close": (kind, memory_close_record(fields)) if kind else None,
        "lane": "memory", "ref": path.name,
        "what": str(fields.get("description") or path.stem),
        "when": str(fields.get("last_cited") or ""),
        "occurrences": occ if occ is not None else 0,
        "disposition": disp, "due": st.due == "due",
        "evidence": str(fields.get("reopen_gate") or ""),
    }


def read_lessons(path: Path, *, repo_root: Path | None = None,
                 memory_dir: Path | None = None) -> list[dict]:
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
                closed = _disposition(row[3]) == DISPOSITION_DONE
                out.append({"lane": "lessons-2", "ref": f"lessons.md:{row[4]}",
                            "_close": ("promoted", {"detail": row[3]}) if closed else None,
                            "what": row[0][:200], "when": row[4],
                            "occurrences": _int(row[2]),
                            "disposition": _disposition(row[3]),
                            "due": ls.lessons_state(row, memory_dir=memory_dir,
                                                    repo_root=repo_root)[1] == "due",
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
        close = None
        if state == "resolved":
            import friction_log as fl
            close = ("stale" if fl.is_stale_close(cells[3]) else "resolve",
                     {"detail": cells[3], "surface": cells[1]})
        out.append({"lane": "friction", "ref": f"{cells[1]}:{cells[0]}", "_close": close,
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
            # A close reads as its kind's class; with no close_kind it is unclassified, never
            # promoted, on the default reader too (Grok 2576.F2). The reader check reopens a
            # no-kind close as due (contract_check, RULING Q136).
            out.append(dict(base, what=c["why"], due=False,
                            disposition=close_class("rulings", c.get("close_kind")),
                            _close=(c.get("close_kind"), {"detail": c["to"]}),
                            evidence=f"rule went to {c['to']}"))
        else:
            out.append(dict(base, what=c["why"], disposition=DISPOSITION_OPEN, due=True,
                            evidence=f"{e['outcome']}: ruled {c['option']}, predicted "
                                     f"{c['predicted']} ({c['owner']}, {c['class']})"))
    return out


def _zero_lane(on: bool) -> dict:
    """A lane's counters. With the contract on, every close class prints apart."""
    base = {"records": 0, "open": 0, "due": 0, "promoted": 0, "terminal": 0}
    return {**base, "memory": 0, "pointer": 0, "unclassified": 0} if on else base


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


def contract_check(records: list[dict], repo_root: Path, memory_dir: Path) -> list[dict]:
    """Run close_defects on every closed record. Returns one entry per closed record:
    {lane, ref, kind, class, reasons}; reasons [] means the close stands. A rulings close with
    no close_kind is unclassified, never promoted, and reopens as due (RULING Q136)."""
    out = []
    for r in records:
        close = r.get("_close")
        if not close:
            continue
        kind, rec = close
        if r["lane"] == "rulings" and not str(kind or "").strip():
            out.append({"lane": "rulings", "ref": r["ref"], "kind": None,
                        "class": "unclassified", "reasons": [NO_KIND_REASON]})
            continue
        reasons = close_defects(r["lane"], kind, rec, repo_root=repo_root, memory_dir=memory_dir)
        out.append({"lane": r["lane"], "ref": r["ref"], "kind": kind,
                    "class": close_class(r["lane"], kind), "reasons": reasons})
    return out


def _apply_contract(records: list[dict], repo_root: Path, memory_dir: Path) -> None:
    """The reader check: a close that fails the contract reads as due with its reason; a close
    that passes reads as its class (promoted, memory, pointer, terminal, unclassified).

    The checks are computed here, from `records` itself, and never taken from a caller:
    contract_check returns one entry per closed record of the list it is given, in that list's
    order, so each check pairs with its own close by construction. A ref is not unique
    (lessons-2 `lessons.md:<date>`, friction `surface:date`), so keyed by ref every row of a ref
    took the last row's verdict (swarm-120726a S1, 2026-12-08); a caller-supplied check list
    could only be tested for shape, and one computed over a different list of the same shape
    passed and wrote its verdicts here (Grok switch-on r1 F2, Codex r2 F1)."""
    closed = [r for r in records if r.get("_close")]
    for r, c in zip(closed, contract_check(closed, repo_root, memory_dir)):
        if c["reasons"]:
            r["disposition"], r["due"] = DISPOSITION_OPEN, True
            r["evidence"] = "contract: " + "; ".join(c["reasons"])
        else:
            r["disposition"] = c["class"]


def _reason_key(reason: str) -> str:
    """A reason with its particulars (quoted values, paths, shas, numbers) blanked, to group."""
    s = re.sub(r"'[^']*'|\"[^\"]*\"", "<v>", reason)
    s = re.sub(r"\S+\.(?:py|md|sh|json|jsonl|yaml|yml|txt|js)\S*", "<path>", s)
    s = re.sub(r"\b[0-9a-f]{7,40}\b", "<sha>", s)
    return re.sub(r"\d+", "N", s)[:160]


def contract_dry_run(repo_root: Path, memory_dir: Path) -> dict:
    """Per lane: the closed records, how many the contract would reopen, the reasons grouped,
    and each reopened record with its reasons. Writes nothing; switches nothing on."""
    records = _read_all(repo_root, memory_dir)
    checks = contract_check(records, repo_root, memory_dir)
    lanes: dict = {}
    for c in checks:
        s = lanes.setdefault(c["lane"], {"closed": 0, "reopen": 0, "classes": {}, "reasons": {},
                                         "reopened": []})
        s["closed"] += 1
        if c["reasons"]:
            s["reopen"] += 1
            for why in c["reasons"]:
                k = _reason_key(why)
                s["reasons"][k] = s["reasons"].get(k, 0) + 1
            s["reopened"].append({"ref": c["ref"], "kind": c["kind"], "reasons": c["reasons"]})
        else:
            s["classes"][c["class"]] = s["classes"].get(c["class"], 0) + 1
    for s in lanes.values():
        s["reasons"] = dict(sorted(s["reasons"].items(), key=lambda kv: -kv[1]))
    return {"contract_reader": CONTRACT_READER, "lanes": lanes,
            "closed": sum(s["closed"] for s in lanes.values()),
            "reopen": sum(s["reopen"] for s in lanes.values())}


# ---------------------------------------------------------------- re-close candidates
# swarm-120726a S1 Do (1), drain answer (1) of 2026-12-07: "a script finds candidate proof in
# work already done (commits, rule text), a model picks it, close_defects decides". This is
# the script half. Every candidate is a proof value the lane's writer would write, and is kept
# only when close_defects accepts it, so a pick can never be a close the contract refuses.
RECLOSE_TOP = 3
_WORD_RE = re.compile(r"[a-z0-9]+")
_RECLOSE_PATH_RE = re.compile(r"(?:[\w./-]+/)?SKILL\.md\b|\btools/[\w./-]+\.py\b|"
                              r"\b[\w-]+\.py\b")


def _words(text: str) -> list[str]:
    return _WORD_RE.findall((text or "").lower())


def _longest_run(a: list[str], b: list[str]) -> int:
    """Length of the longest run of consecutive words the two lists share."""
    best, prev = 0, [0] * (len(b) + 1)
    for x in a:
        cur = [0] * (len(b) + 1)
        for j, y in enumerate(b, 1):
            if x == y:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def _quote_of(line: str) -> str | None:
    """The longest stretch of the line with no double quote, normalized, at least MIN_QUOTE
    characters and at most 200 (cut at a word boundary): text close_defects can find."""
    parts = [_norm(x).strip(" -*#>|`") for x in re.split(r'["“”]', line)]
    best = max(parts, key=len, default="")
    if len(best) > 200:
        best = best[:200].rsplit(" ", 1)[0]
    return best if len(best) >= MIN_QUOTE else None


def _best_lines(text: str, path: Path, *, step: bool, top: int = RECLOSE_TOP) -> list[dict]:
    """The lines of `path` (step lines only when `step`) sharing the longest run of words with
    `text`, best first; each as {quote, run}."""
    want = _words(text)
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = _step_lines(body) if step else body.splitlines()
    scored, seen = [], set()
    for line in lines:
        q = _quote_of(line)
        if q is None or q in seen:
            continue
        seen.add(q)
        run = _longest_run(want, _words(q))
        if run >= 2:
            scored.append({"quote": q, "run": run})
    scored.sort(key=lambda d: -d["run"])
    return scored[:top]


def _renames(root: Path) -> dict[str, str]:
    """old path -> newest path, from every rename git recorded (chains followed)."""
    out: dict[str, str] = {}
    log = _git(root, "log", "--diff-filter=R", "-M", "--name-status", "--format=") or ""
    for line in reversed(log.splitlines()):   # oldest first, so a later rename wins
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R"):
            out[parts[1]] = parts[2]
    for old in list(out):
        seen, new = {old}, out[old]
        while new in out and new not in seen:
            seen.add(new)
            new = out[new]
        out[old] = new
    return out


def _record_text(r: dict, memory_dir: Path) -> str:
    if r["lane"] == "memory":
        f = Path(memory_dir) / r["ref"]
        try:
            return f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return str(r.get("what") or "")
    return " ".join(str(r.get(k) or "") for k in ("what", "evidence"))


def _named_paths(r: dict, rec: dict) -> list[str]:
    """tools/*.py and SKILL.md paths the record's gate, Fix or Promoted text names."""
    fields = rec.get("fields") or {}
    hay = " ".join([str(rec.get("detail") or ""), str(r.get("evidence") or ""),
                    *(str(fields.get(k) or "") for k in ("reopen_gate", "promoted",
                                                         "skill_file", "exit1_gate"))])
    out = []
    for m in _RECLOSE_PATH_RE.finditer(hay):
        p = m.group(0)
        if p not in out:
            out.append(p)
    return out


def _with_path(detail: str, old: str | None, new: str) -> str:
    if old and old in detail:
        return detail.replace(old, new)
    return f"{detail.rstrip()} {new}" if new not in detail else detail


def _quote_candidates(r: dict, kind, rec: dict, reasons: list[str], roots: list[Path],
                      root: Path, renames: dict, memory_dir: Path) -> list[dict]:
    """Memory and lessons-2 quote closes: a path + "quote" appended to the close's own text."""
    detail = str(rec.get("detail") or "")
    text = _record_text(r, memory_dir)
    named = _paths(detail)
    targets: list[tuple[str | None, str, Path]] = []   # (old text, new path text, file)
    for pth in named:
        hit = _resolve_path(pth, roots)
        if hit is not None:
            targets.append((pth, pth, hit))
            continue
        rel = pth if "/" in pth or not pth.endswith(".py") else f"tools/{pth}"
        new = renames.get(rel)
        if new:
            hit = _resolve_path(new, roots)
            if hit is not None:
                targets.append((pth, new, hit))
    if not named:
        for pth in _named_paths(r, rec):
            hit = _resolve_path(pth, roots)
            if hit is not None:
                targets.append((None, pth, hit))
    out = []
    for old, new, f in targets:
        for line in _best_lines(text, f, step=False):
            proof = f'{_with_path(detail, old, new)} "{line["quote"]}"'
            out.append({"proof": proof, "path": new, "quote": line["quote"], "run": line["run"]})
    return out


def _skill_candidates(r: dict, rec: dict, roots: list[Path], memory_dir: Path) -> list[dict]:
    """Skill closes: the step lines of each SKILL.md the close names, or that names the file
    the close named. A memory skill close writes skill_step; a swarm-lesson writes detail."""
    detail = str(rec.get("detail") or "")
    text = _record_text(r, memory_dir)
    skills: list[Path] = []
    for pth in _paths(detail):
        bare = re.sub(r":\d+.*$", "", pth)
        hit = _resolve_path(bare, roots)
        if hit is not None and hit.name == "SKILL.md":
            skills.append(hit)
        else:   # _paths yields only non-empty names, so bare is never empty
            name = Path(bare).name
            for home in roots:
                for sk in sorted(Path(home).glob(".claude/skills/*/SKILL.md")) + sorted(
                        Path(home).glob("*/SKILL.md")):
                    try:
                        if name in sk.read_text(encoding="utf-8", errors="replace"):
                            skills.append(sk)
                    except OSError:
                        pass
    out, seen = [], set()
    for sk in skills:
        if sk in seen:
            continue
        seen.add(sk)
        rel = _rel_to_roots(sk, roots)
        for line in _best_lines(text, sk, step=True):
            out.append({"proof": f'{rel} "{line["quote"]}"', "path": rel,
                        "quote": line["quote"], "run": line["run"]})
    return out


def _rel_to_roots(f: Path, roots: list[Path]) -> str:
    """`f` relative to the first root that holds it (the form close_defects resolves)."""
    for h in roots:
        try:
            return str(f.resolve().relative_to(Path(h).resolve()))
        except ValueError:
            pass   # not under this root; try the next
    return str(f)


def _friction_candidates(r: dict, rec: dict, root: Path) -> list[dict]:
    """Commits after the row's first fire that change its surface file."""
    surface = _SURFACE_FILE_RE.findall(str(rec.get("surface") or ""))
    if not surface:
        return []
    path, why = _surface_path(surface[0], root)
    if why:
        return []
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", str(r.get("when") or ""))
    args = ["log", "--format=%H%x09%cs%x09%s"]
    if dates:
        args.append(f"--since={min(dates)}")
    out = []
    for line in (_git(root, *args, "--", path) or "").splitlines():
        sha, day, subject = (line.split("\t", 2) + ["", ""])[:3]
        changed = (_git(root, "show", "--name-only", "--format=", sha) or "").split()
        if path not in changed:
            continue
        subject = subject.replace("|", "/")[:120]
        out.append({"proof": f"RESOLVED {day}: fixed in {sha[:12]} ({subject})", "sha": sha,
                    "date": day, "subject": subject, "path": path})
    return out


def _rulings_candidates(rec: dict, roots: list[Path], repo_root: Path,
                        memory_dir: Path) -> list[dict]:
    """The close's own `to` text against each rulings close kind; set-close-outcome stamps a
    kind on the existing `to`, so no new proof can be attached."""
    return [{"proof": str(rec.get("detail") or ""), "close_kind": k}
            for k in RULINGS_CLOSE_KINDS
            if not close_defects("rulings", k, rec, repo_root=repo_root, memory_dir=memory_dir)]


def reclose_candidates(repo_root: Path, memory_dir: Path) -> dict:
    """For each close the contract reopens: its lane, ref, kind, reasons, the identity its
    writer needs, and the candidate proofs close_defects accepts. Writes nothing."""
    records = _read_all(repo_root, memory_dir)
    closed = [r for r in records if r.get("_close")]
    checks = contract_check(closed, repo_root, memory_dir)
    roots = _roots(repo_root, memory_dir)
    root = _git_root(Path(repo_root))
    renames = _renames(root)
    out, lanes = [], {}
    for r, c in zip(closed, checks):
        if not c["reasons"]:
            continue
        kind, rec = r["_close"]
        lane = r["lane"]
        if lane == "friction":
            cands = _friction_candidates(r, rec, root)
        elif lane == "rulings":
            cands = _rulings_candidates(rec, roots, repo_root, memory_dir)
        elif kind == "skill":
            cands = _skill_candidates(r, rec, roots, memory_dir)
        elif lane in ("memory", "lessons-2"):
            cands = _quote_candidates(r, kind, rec, c["reasons"], roots, root, renames,
                                      memory_dir)
        else:
            cands = []
        kept = []
        for i, cand in enumerate(cands):
            if lane == "rulings":
                kept.append(cand)
                continue
            new = dict(rec)
            if lane == "memory" and kind == "skill":
                path, _, step = cand["proof"].partition(" ")
                fields = {**(rec.get("fields") or {}), "skill_file": path,
                          "skill_step": step.strip().strip('"')}
                new = memory_close_record(fields)
                cand["field"], cand["value"] = "skill_step", fields["skill_step"]
            else:
                new["detail"] = cand["proof"]
                if lane == "memory":
                    new["fields"] = {**(rec.get("fields") or {}), "promoted": cand["proof"]}
                    cand["field"], cand["value"] = "promoted", cand["proof"]
            if not close_defects(lane, kind, new, repo_root=repo_root, memory_dir=memory_dir):
                kept.append(cand)
        for i, cand in enumerate(kept, 1):
            cand["id"] = f"c{i}"
        entry = {"lane": lane, "ref": r["ref"], "kind": kind, "reasons": c["reasons"],
                 "what": str(r.get("what") or "")[:300], "when": r.get("when") or "",
                 "detail": str(rec.get("detail") or ""), "candidates": kept}
        if lane == "friction":
            entry["surface"] = str(rec.get("surface") or "")
            entry["nature"] = str(r.get("what") or "")
        s = lanes.setdefault(lane, {"reopened": 0, "with_candidates": 0, "candidates": 0})
        s["reopened"] += 1
        s["with_candidates"] += bool(kept)
        s["candidates"] += len(kept)
        out.append(entry)
    return {"lanes": lanes, "reopened": len(out),
            "with_candidates": sum(s["with_candidates"] for s in lanes.values()),
            "records": out}


def _read_all(repo_root: Path, memory_dir: Path) -> list[dict]:
    return ((read_memory(memory_dir, repo_root=repo_root) if memory_dir.is_dir() else [])
            + read_lessons(repo_root / "memory" / "lessons.md", repo_root=repo_root,
                           memory_dir=memory_dir)
            + read_friction(repo_root / "memory" / "friction-log.md")
            + read_antipatterns(repo_root / "coaching" / "anti-pattern-tracker.md")
            + read_rulings(repo_root)
            + read_swarm_lessons(repo_root, memory_dir)
            + read_detector(repo_root))


def collect(repo_root: Path, memory_dir: Path, *, contract: bool | None = None) -> dict:
    """Every record of every lane, with per-lane counts. `contract` (default CONTRACT_READER)
    runs the reader check: failing closes read as due, passing ones count by class."""
    records = _read_all(repo_root, memory_dir)
    on = CONTRACT_READER if contract is None else contract
    if on:
        _apply_contract(records, repo_root, memory_dir)
    for r in records:
        r.pop("_close", None)
    return _summarize(records, repo_root, memory_dir, on)


def _summarize(records: list[dict], repo_root: Path, memory_dir: Path, on: bool) -> dict:
    lanes: dict[str, dict] = {}
    for r in records:
        s = lanes.setdefault(r["lane"], _zero_lane(on))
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
            lanes.setdefault(lane, _zero_lane(on))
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


def jm_ref_is_jsonl(ref: str) -> bool:
    return bool(re.fullmatch(r"output/lessons-([0-9a-z]+)/lessons\.jsonl:(\d+)", ref))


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
    if not jm_ref_is_jsonl(a.ref):   # a jsonl ref goes through sw.dispose, which runs it
        import memory_write
        bad = close_defects("swarm-lessons", a.disposition, {"detail": a.detail},
                            repo_root=root, memory_dir=a.memory_dir or memory_write.default_memory_dir())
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


# ---------------------------------------------------------------- the evidence sweep
# RULING Q369 to Q374 (Nick, 2026-12-21). For each open item (every open next item of
# data/workstreams/, every due record above) a script counts the failed calls of the tools the item
# names, with the time they took. Transcripts are read for counts only: no transcript text is
# written. The one definition of the file's path, fields and reader; swarm_retro.check and
# launch_swarm.brief_check import it.
#
# WHAT A HIT DOES NOT SAY. The named tool failed; not that this item's fault caused it. Two items
# that name one tool share its hits. So a model reads the cited excerpts of a row over a threshold.
SWEEP_DIR_REL = Path("output") / "evidence-sweep"
SWEEP_KIND = "evidence-sweep"
SWEEP_REQUIRED_FROM = "2026-12-24"   # the first swarm date both gates cover, inclusive
SWEEP_DAYS = 7
SWEEP_MAX_AGE_DAYS = 14   # a brief may cite a sweep made up to this many days before its swarm
# The cost threshold of Q370. Both numbers are judgments; no test of other values exists. Each
# file records how many rows pass each one, so they can be corrected from data.
SWEEP_MIN_MINUTES = 30
SWEEP_MIN_HITS = 20
SWEEP_CITATIONS = 3
SWEEP_HOW = ("rows: one per open next item of the workstream files that parse and per due ledger "
             "record; rows_measured: those that name a .py or .sh tool; rows_over_*: of rows_measured; "
             "tool_results: every tool result in the window, each tool_use_id once; "
             "failed_results and excluded: those that "
             "swarm_retro.classify_result labels, less those denied or rejected before the call "
             "ran; excluded are the ones on a transcript line where any call or result, failed or "
             "not, touches a sealed or credential path, failed_results the others, both of "
             "tool_results; files: transcripts changed since the window's start, in the folders of "
             "project_dirs, less those with a sealed or credential name; top_level: those directly "
             "in a folder, of files; bytes: the size of files; "
             "unread: workstream files with no readable next block, of unread_of")
SWEEP_REF_RE = re.compile(r"evidence-sweep/([\w.\-]+\.json)#([0-9a-f]{12})\b")
_TOOL_NAME_RE = re.compile(r"(?<![\w.\-])[\w\-]+\.(?:py|sh)(?![\w\-])")
# The stems of .gitignore's credential lines, each with any ending, and every .env file. Text that
# quotes JSON holds a line break as the two characters \n, so .env may follow those too.
_CREDENTIAL_RE = re.compile(r"(?:(?<!\w)|(?<=\\[nrt]))\.env(?!iron)|gmail_(?:credentials|token)"
                            r"|calendar_(?:write_)?token", re.I)


class SweepError(ValueError):
    """The sweep cannot count, or a file is not a sweep."""


def sweep_id(lane: str, ref: str, what: str) -> str:
    """The row id of a ledger record; a next item keeps workstream_write's own id."""
    import hashlib
    return hashlib.sha256(f"{lane}\n{ref}\n{what}".encode("utf-8")).hexdigest()[:12]


def _named_tools(text: str) -> list[str]:
    return sorted({t for t in _TOOL_NAME_RE.findall(text) if not t.startswith("test_")})


def scripts_run(command: str, depth: int = 0) -> set[str]:
    """File names of the scripts that `command` runs, read at command position by the parser of
    check_heavy_grant.py. A name that is only searched for, printed or passed on is not one:
    `grep "python3 tools/a.py"` exits 1 on no match."""
    from check_heavy_grant import MAX_DEPTH, _script
    from check_network_git import SHELLS, _strip_prefix
    from shell_tokens import simple_commands
    out: set[str] = set()
    if depth > MAX_DEPTH:
        return out
    for sc in simple_commands(command):
        for inner in sc.subs:
            out |= scripts_run(inner, depth + 1)
        words = _strip_prefix(sc.words)
        head = Path(words[0]).name if words else ""
        if head == "eval":
            out |= scripts_run(" ".join(words[1:]), depth + 1)
        elif head in SHELLS:
            at = next((i for i, w in enumerate(words) if i and not w.startswith("-")), None)
            if at and any(re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w) for w in words[1:at]):
                out |= scripts_run(words[at], depth + 1)
            elif at:
                out.add(Path(words[at]).name)
        elif head.endswith(".sh"):
            out.add(head)
        elif words and (ran := _script(words)):
            out.add(Path(ran[0]).name)
    return out


def sweep_items(repo_root: Path, records: list[dict]) -> tuple[list[dict], list[dict]]:
    """(items, unread): every open next item and every due record, and each workstream file whose
    next block cannot be read, with the reason."""
    import workstream_write as ww
    items, unread = [], []
    for p in sorted((repo_root / "data" / "workstreams").glob("*.md")):
        rel = p.relative_to(repo_root).as_posix()
        try:
            rows = ww.list_open(p)["open"]
        except (ww.WriteError, ValueError, OSError) as exc:
            unread.append({"file": rel, "reason": str(exc)[:160]})
            continue
        for r in rows:
            items.append({"id": r["id"], "source": rel, "item": r["action"][:160],
                          "tools": _named_tools(f"{r['action']} {r.get('done_when') or ''}")})
    for r in records:
        if r["due"]:
            items.append({"id": sweep_id(r["lane"], r["ref"], r["what"]), "source": r["lane"],
                          "item": f"{r['ref']}: {r['what']}"[:160],
                          "tools": _named_tools(f"{r['ref']} {r['what']}")})
    return items, unread


def count_failures(project_dirs: list, tools: set, since, until, markers=None) -> dict:
    """{'tools': {name: counts}, 'scope': denominators} over the transcripts under project_dirs.

    A hit is a failed tool result inside the window whose command ran the tool, or a block or crash
    of the hook with that name (the blocked command itself never ran). A result copied into a
    second transcript counts once. Left out: sealed and credential files, and every failed result
    on a line where any call or result, failed or not, touches one (counted in scope.excluded).
    The line decides, because a citation names the line."""
    import run_metrics as rm
    import swarm_retro as sr
    markers = sr.load_markers() if markers is None else markers
    if not markers:
        raise SweepError("the sealed markers could not be loaded, so nothing may be counted")
    missing = [str(d) for d in project_dirs if not d.is_dir()]
    if missing or not project_dirs:
        raise SweepError(f"no transcript folder {', '.join(missing)}".rstrip())

    def excluded(text: str) -> bool:
        return bool(_CREDENTIAL_RE.search(text) or rm.marker_hits(text.lower(), markers))

    found = {t: {"hits": 0, "sessions": set(), "first": None, "last": None, "seconds": 0.0,
                 "citations": []} for t in tools}
    scope = {"files": 0, "top_level": 0, "bytes": 0, "tool_results": 0, "failed_results": 0,
             "excluded": 0}
    seen = set()
    for folder, f in [(d, f) for d in project_dirs for f in sorted(d.rglob("*.jsonl"))]:
        rel = f.relative_to(folder)
        try:
            st = f.stat()
        except OSError:   # removed by Claude Code's own cleanup while the sweep runs
            continue
        if st.st_mtime < since.timestamp() or excluded(rel.as_posix()):
            continue
        scope["files"] += 1
        scope["top_level"] += len(rel.parts) == 1
        scope["bytes"] += st.st_size
        session = Path(rel.parts[0]).stem
        calls = {}
        with f.open("rb") as fh:
            for n, raw in enumerate(fh, 1):
                if b'"tool_use' not in raw:
                    continue
                try:
                    d = json.loads(raw)
                    content = d["message"]["content"]
                except (ValueError, KeyError, TypeError):
                    continue
                at = sr.record_time(d.get("timestamp"))
                if at is None or not isinstance(content, list):
                    continue
                blocks = [b for b in content if isinstance(b, dict)]
                for b in blocks:
                    if b.get("type") == "tool_use":
                        calls[b.get("id")] = (at, b.get("input") or {})
                    tid = b.get("tool_use_id")
                    if b.get("type") != "tool_result" or tid in seen or not since <= at <= until:
                        continue
                    seen.add(tid)
                    scope["tool_results"] += 1
                    started, inp = calls.get(tid, (at, {}))
                    cmd = str(inp.get("command") or "")
                    text = sr._text_of(b.get("content"))
                    label = sr.classify_result(text, b.get("is_error"), cmd)
                    kind, _, hook = label.partition(":")
                    if not label or kind == "harness":   # denied or rejected: the call never ran
                        continue
                    made = [calls.get(x.get("tool_use_id"), (at, {}))[1] for x in blocks]
                    if excluded("\n".join(rm._strings([d, made]))):
                        scope["excluded"] += 1
                        continue
                    scope["failed_results"] += 1
                    ran = {hook} if kind in ("hook-block", "hook-crash") \
                        else scripts_run(cmd)
                    for t in ran & found.keys():
                        c = found[t]
                        c["hits"] += 1
                        c["sessions"].add(session)
                        c["first"] = min(c["first"] or at, at)
                        c["last"] = max(c["last"] or at, at)
                        c["seconds"] += max(0.0, (at - started).total_seconds())
                        if len(c["citations"]) < SWEEP_CITATIONS:
                            c["citations"].append(f"{f}:{n}")
    return {"scope": scope, "tools": {
        t: {"hits": c["hits"], "sessions": len(c["sessions"]),
            "first": c["first"] and c["first"].isoformat(),
            "last": c["last"] and c["last"].isoformat(),
            "minutes": round(c["seconds"] / 60, 1), "citations": c["citations"]}
        for t, c in found.items()}}


def _sweep_row(item: dict, counts: dict, failed: int) -> dict:
    row = {**item, "hits": None, "hits_of": failed, "minutes": None, "by_tool": {},
           "read_excerpts": False, "citations": [], "note": ""}
    if not item["tools"]:
        row["note"] = "the item names no tool, so its failures were not counted"
        return row
    mine = {t: counts[t] for t in item["tools"]}
    row["by_tool"] = {t: c for t, c in mine.items() if c["hits"]}
    row["hits"] = sum(c["hits"] for c in mine.values())
    row["minutes"] = round(sum(c["minutes"] for c in mine.values()), 1)
    row["citations"] = [x for c in mine.values() for x in c["citations"]][:SWEEP_CITATIONS]
    row["read_excerpts"] = row["hits"] >= SWEEP_MIN_HITS or row["minutes"] >= SWEEP_MIN_MINUTES
    return row


def write_sweep(repo_root: Path, project_dirs: list, records: list[dict], *, now=None,
                days: int = SWEEP_DAYS, markers=None) -> Path:
    """Count and write one new evidence file; an earlier file is never overwritten, because a
    retro cites its hash."""
    from datetime import datetime, timedelta, timezone
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    items, unread = sweep_items(repo_root, records)
    got = count_failures(project_dirs, {t for i in items for t in i["tools"]}, since, now, markers)
    rows = [_sweep_row(i, got["tools"], got["scope"]["failed_results"]) for i in items]
    measured = [r for r in rows if r["hits"] is not None]
    payload = {
        "tool": "learning_ledger", "kind": SWEEP_KIND, "made_at": now.isoformat(),
        "window": [since.isoformat(), now.isoformat()], "scope": got["scope"], "unread": unread,
        "project_dirs": [str(d) for d in project_dirs],
        "unread_of": len(list((repo_root / "data" / "workstreams").glob("*.md"))), "how": SWEEP_HOW,
        "threshold": {"minutes": SWEEP_MIN_MINUTES, "hits": SWEEP_MIN_HITS,
                      "rows": len(rows), "rows_measured": len(measured),
                      "rows_over_minutes": sum(r["minutes"] >= SWEEP_MIN_MINUTES for r in measured),
                      "rows_over_hits": sum(r["hits"] >= SWEEP_MIN_HITS for r in measured)},
        "limit": "a hit is a failed call of a tool the item names, not proof that the item caused it",
        "rows": rows}
    folder = repo_root / SWEEP_DIR_REL
    folder.mkdir(parents=True, exist_ok=True)
    stem = now.astimezone().strftime("%Y-%m-%dT%H%M%S")
    for n in range(1, 10):
        target = folder / (f"{stem}.json" if n == 1 else f"{stem}-{n}.json")
        try:
            with target.open("x", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
            return target
        except FileExistsError:
            pass
    raise SweepError(f"{target} and every name before it are taken; run the sweep again")


def read_sweep(path: Path) -> dict:
    """The evidence file's content, or SweepError when it is not one."""
    from datetime import datetime
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SweepError(f"{path} cannot be read as JSON ({type(exc).__name__})") from exc
    if not isinstance(d, dict) or (d.get("tool"), d.get("kind")) != ("learning_ledger", SWEEP_KIND):
        raise SweepError(f"{path} was not written by learning_ledger.py sweep")
    try:
        made = datetime.fromisoformat(d["made_at"])
    except (KeyError, TypeError, ValueError):
        made = None
    if made is None or made.tzinfo is None or not isinstance(d.get("rows"), list):
        raise SweepError(f"{path} has no made_at time with an offset or no row list")
    return d


def sweep_main(argv: list[str]) -> int:
    """learning_ledger.py sweep [--days N] [--repo-root R] [--memory-dir M] [--project-dir P]:
    write output/evidence-sweep/<time>.json and print its path, hash and counts."""
    import hashlib
    import ask_capture
    import memory_write
    from vault_paths import main_checkout
    ap = argparse.ArgumentParser(prog="learning_ledger.py sweep")
    ap.add_argument("--repo-root", type=Path, default=None)
    ap.add_argument("--memory-dir", type=Path, default=None)
    ap.add_argument("--project-dir", type=Path, default=None,
                    help="one transcript folder (default: every one of this repo's, worktrees "
                         "included, as ask_capture lists them)")
    ap.add_argument("--days", type=int, default=SWEEP_DAYS)
    a = ap.parse_args(argv)
    root = (a.repo_root or main_checkout(REPO_ROOT)).resolve()
    memory_dir = a.memory_dir or memory_write.default_memory_dir()
    try:
        path = write_sweep(root, [a.project_dir] if a.project_dir
                           else ask_capture.default_transcript_dirs(root),
                           collect(root, memory_dir)["records"], days=a.days)
    except SweepError as exc:
        print(json.dumps({"status": "error", "message": str(exc)}))
        return 1
    d = read_sweep(path)
    print(json.dumps({"status": "ok", "file": str(path),
                      "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                      "rows": len(d["rows"]), "threshold": d["threshold"], "scope": d["scope"],
                      "unread": len(d["unread"]), "unread_of": d["unread_of"], "how": d["how"]}))
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "dispose":
        return dispose_main(argv[1:])
    if argv and argv[0] == "sweep":
        return sweep_main(argv[1:])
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
    ap.add_argument("--contract-dry-run", action="store_true",
                    help="with --json: per lane, the closed records and how many the closure "
                         "contract would reopen, with reasons; switches nothing on")
    ap.add_argument("--reclose-candidates", action="store_true",
                    help="with --json: for each close the contract reopens, the candidate "
                         "proofs close_defects accepts (swarm-120726a S1); writes nothing")
    args = ap.parse_args(argv)
    if args.reclose_candidates:
        print(json.dumps(reclose_candidates(args.repo_root, args.memory_dir), indent=2))
        return 0
    if args.contract_dry_run:
        print(json.dumps(contract_dry_run(args.repo_root, args.memory_dir), indent=2))
        return 0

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
