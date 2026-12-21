#!/usr/bin/env python3
"""The design checklist every swarm build must meet, and its shadow-row writer.

ONE DEFINITION. The 13 items live here and nowhere else; launch_swarm.brief_check and
land_branch read them from this module (the owner's ruling on the checklist shape,
data/workstreams/orchestration.md, 2026-11-28).

SHADOW ROWS. `record` is the only writer of a run's shadow-rows.jsonl: one validated row per
refusal, rework round, review finding at P0/P1, or fix after landing, tagged with the item
1-13 that would have caught it earlier, or `none`. The close-out `evaluate` reads these rows,
so a malformed row is refused rather than counted.

    PYTHONIOENCODING=utf-8 python3 tools/design_checklist.py record \\
        --file output/<run>/shadow-rows.jsonl --kind refusal --section S2 --item 7 \\
        --source tools/land_branch.py:412 --what "land_branch refused: no mutation record"

Exit 0 written; exit 2 refused (JSON names the field); nothing is written on a refusal.

The source check is SHAPE ONLY: a git sha (7-40 hex), `ledger:<n>[.F<k>]`, a URL, or a
repo-relative path with an extension (optional `:line`). It does not resolve the reference,
because rows cite paths in other worktrees and ledger ids in the main checkout. What it
refuses is a row with no reference at all, which is the row the close-out cannot check.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402
from count_report import format_line  # noqa: E402


@dataclass(frozen=True)
class Item:
    n: int
    key: str
    text: str
    checked_at: tuple  # "launch" (brief_check reads a field) and/or "landing" (land_branch)
    scope: str = "section"  # "section": a '- **<field>:**' line per section; "run": a header line
    field: str | None = None  # the brief line that carries it; None when another check owns it
    owner: str | None = None  # the check that verifies it when it is not verified here


# Items 4-7 may read "n/a: no state written" in a research-only section (brief 112926 S1 Do).
NA_ITEMS = (4, 5, 6, 7)
NA_RE = re.compile(r"^n/a: no state written\b", re.I)
AUDIENCES = ("product", "factory", "owner-only")

ITEMS = (
    Item(1, "measure_first", "a Baseline command, its value and the date it ran, before any build",
         ("launch",), field="Baseline", owner="launch_swarm.section_field_problems"),
    Item(2, "source_fault", "a workaround names the source fix filed in the same report",
         ("launch",), field="Workarounds", owner="launch_swarm.brief_check"),
    Item(3, "one_definition", "a rule or domain constant has one definition, guarded by a single-source test",
         ("launch", "landing"), field="One definition"),
    Item(4, "script_writer", "state the section writes goes through a named script writer",
         ("launch",), field="Writer"),
    Item(5, "no_hand_writes", "the writer is the only writer: a guard or test names it",
         ("launch", "landing"), field="Writer guard"),
    Item(6, "wired_reader", "every output has a reader that references it, and when the owner last ran it",
         ("launch", "landing"), field="Reader"),
    Item(7, "proven_by_breaking", "a mutation record for the branch with 0 unexplained survivors",
         ("launch", "landing"), field="Breaking it"),
    Item(8, "numbers_have_sources", "every number names its command and denominator",
         ("launch",), scope="run", owner="launch_swarm.brief_check rule 8 verbatim"),
    Item(9, "audience", "the output's audience: product, factory or owner-only",
         ("launch",), field="Audience"),
    Item(10, "shared_file_ownership", "which copy of a shared ledger or file the section writes",
         ("launch",), field="Shared files"),
    Item(11, "review_bar", "every review states its bar: threat model, what counts, when it stops",
         ("launch",), scope="run", field="Review bar"),
    Item(12, "clean_base", "the branch is cut from main, not from an unlanded branch",
         ("launch",), scope="run", field="Clean base"),
    Item(13, "provider_fallback", "what the section does when a review provider runs out",
         ("launch",), scope="run", field="Provider fallback"),
)
BY_N = {i.n: i for i in ITEMS}

KINDS = ("refusal", "rework", "finding", "post_land_fix")
SEVERITIES = ("P0", "P1")
SECTION_RE = re.compile(r"^(?:[SL]\d+[a-z]?|org)$")
SOURCE_RES = (
    re.compile(r"^[0-9a-f]{7,40}$"),
    re.compile(r"^ledger:\d+(?:\.F\d+)?$"),
    re.compile(r"^https?://\S+$"),
    re.compile(r"^[\w.~-]+(?:/[\w.@~-]+)*\.\w+(?::\d+(?:-\d+)?)?$"),
)


# A Done when naming any of these is building state, so items 4-7 cannot be n/a.
BUILDS_STATE_RE = re.compile(r"\b(?:commit|branch|mutation|READY)\b|\btools/", re.I)
PLACEHOLDER_RE = re.compile(r"<[^<>\n]+>")


# Item 12 (Target (c), owner RULING 2026-11-29 14:28): a stated base is checked against main
# with git, not only for the presence of a 'Clean base:' line. A base is a sha, bare or in
# backticks, written as "from main <sha>", "from <branch> at <sha>", or "branch ... from
# <sha>" within one clause. A bare "from <hex word>" elsewhere in prose is not a base
# (Fable r1 F1: "lessons from 112926b" and "from 1700000 rows" were read as bases).
REPO = Path(__file__).resolve().parents[1]
MAIN_REF = "main"
BASE_RE = re.compile(
    r"(?:\bfrom\s+main\s+|\bfrom\s+[\w./-]+\s+at\s+|\bbranch(?:es)?\s+`[^`\n]+`\s+from\s+)"
    r"`?([0-9a-f]{7,40})`?(?![\w])")
# The branch form needs the branch NAME in backticks right before "from" (Fable r2 F4: "the
# branch rules from 112926b" read a swarm id as a base). The Clean base line's own first
# word may also be a bare sha, the template's literal form (Fable r2 F5).
LEAD_SHA_RE = re.compile(r"^`?([0-9a-f]{7,40})`?(?![\w])")


def base_problems(text: str, tag: str, repo: Path | None = None) -> list:
    """One problem per stated base in `text` that does not resolve to a commit, or is not an
    ancestor of main (git merge-base --is-ancestor)."""
    repo = REPO if repo is None else Path(repo)
    out = []
    for sha in dict.fromkeys(BASE_RE.findall(text or "")):
        head = f"{tag}: item 12 (clean_base): base {sha}"
        rc, _ = _git(["rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"], repo)
        if rc != 0:
            out.append(f"{head} does not resolve to a commit in {repo}")
            continue
        r = subprocess.run(["git", "merge-base", "--is-ancestor", sha, MAIN_REF], cwd=str(repo),
                           capture_output=True, text=True)
        if r.returncode == 1:
            out.append(f"{head} is not on {MAIN_REF}; cut the branch from main, not from an "
                       "unlanded branch")
        elif r.returncode != 0:
            out.append(f"{head}: merge-base --is-ancestor failed (rc {r.returncode}): "
                       f"{r.stderr.strip()[:200]}")
    return out


def _line(body: str, name: str) -> str | None:
    m = re.search(rf"^- \*\*{re.escape(name)}:\*\*[ \t]*(.*)$", body, re.M)
    return m.group(1).strip() if m and m.group(1).strip() else None


def _header(text: str, name: str) -> str | None:
    """The value of the first run-level line that starts with `name:`, or None if empty."""
    prefix = f"{name}:"
    for line in text.split("\n"):
        if line.startswith(prefix):
            return line[len(prefix):].strip() or None
    return None


def launch_fields() -> list:
    """The items whose launch field this module verifies (the rest name their owner)."""
    return [i for i in ITEMS if "launch" in i.checked_at and i.field and not i.owner]


def section_problems(sid: str, body: str, done_when: str | None) -> list:
    """Every checklist field missing or malformed in one section's body."""
    out = []
    for it in launch_fields():
        if it.scope != "section":
            continue
        v = _line(body, it.field)
        tag = f"{sid}: item {it.n} ({it.key})"
        if not v:
            out.append(f"{tag}: no '- **{it.field}:**' line")
            continue
        if NA_RE.match(v):
            if it.n not in NA_ITEMS:
                out.append(f"{tag}: only items 4-7 may be 'n/a: no state written'")
            elif done_when and BUILDS_STATE_RE.search(done_when):
                out.append(f"{tag}: '{it.field}' is n/a but Done when names a commit, branch, "
                           f"mutation, READY or tools/ path, which writes state")
            continue
        if it.n == 9 and not re.match(rf"^(?:{'|'.join(AUDIENCES)})\b", v, re.I):
            out.append(f"{tag}: Audience must start with one of {', '.join(AUDIENCES)}")
    out += base_problems(body, sid)          # item 12: every base this section states
    return out


def run_problems(text: str) -> list:
    """The run-level header lines (items 11-13): 'Review bar: ...' and the rest."""
    out = []
    for it in launch_fields():
        if it.scope != "run":
            continue
        v = _header(text, it.field)
        if not v or PLACEHOLDER_RE.fullmatch(v):
            out.append(f"item {it.n} ({it.key}): no '{it.field}: <text>' header line")
        elif it.n == 12:
            lead = LEAD_SHA_RE.match(v)
            stated = v + (f" from main {lead.group(1)}" if lead else "")
            out += [p.split(": ", 1)[1] for p in base_problems(stated, "Clean base")]
    return out


class RowError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def _source_ok(src: str) -> bool:
    return any(rx.match(src) for rx in SOURCE_RES)


def validate_row(*, kind, section, item, source, what, severity) -> dict:
    """The row as it will be written, or RowError naming the first bad field."""
    if kind not in KINDS:
        raise RowError("kind", f"kind {kind!r} is not one of {', '.join(KINDS)}")
    if not section or not SECTION_RE.match(section):
        raise RowError("section", f"section {section!r} is not S<n>, L<n> or org")
    if item == "none":
        item_v = "none"
    elif item is not None and re.fullmatch(r"\d{1,2}", item) and int(item) in BY_N:
        item_v = int(item)
    else:
        raise RowError("item", f"item {item!r} is not 1-13 or none")
    src = (source or "").strip()
    if not src or not _source_ok(src):
        raise RowError("source", f"source {source!r} is not a reference (sha, ledger:<n>, URL, "
                                 f"or repo path with an extension and optional :line)")
    if not what or not what.strip() or "\n" in what:
        raise RowError("what", "what must be one non-empty line")
    if kind == "finding":
        if severity not in SEVERITIES:
            raise RowError("severity", f"a finding row needs --severity P0 or P1, got {severity!r}")
    elif severity is not None:
        raise RowError("severity", "--severity is only for kind finding")
    row = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "kind": kind,
           "section": section, "item": item_v, "source": src, "what": what.strip()}
    if severity:
        row["severity"] = severity
    return row


def _check_file(path: Path) -> None:
    if path.suffix != ".jsonl":
        raise RowError("file", f"{path} is not a .jsonl file")
    if path.exists():
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            try:
                json.loads(line)
            except json.JSONDecodeError:
                raise RowError("file", f"{path}:{n} is not JSON; fix the file before appending")


def _append_jsonl(path: Path, row: dict) -> None:
    """Append one row as one line; the caller holds the file lock. The one append for both
    writers (Grok r2 F3: the second writer lacked the first's guard).

    A last line with no newline would glue two rows into one unreadable line (Fable r1 F6),
    so one is added first. ASCII-escaped JSON keeps U+2028, U+2029 and U+0085 out of the
    file: splitlines() splits on them and the row would be dropped (Fable r2 F4)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lead = "\n" if path.exists() and path.read_bytes()[-1:] not in (b"", b"\n") else ""
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(lead + json.dumps(row) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def record(path: Path, row: dict) -> None:
    with inbox_lock.file_lock(path):
        _check_file(path)
        _append_jsonl(path, row)


# ---------------------------------------------------------------- item 7: mutation records
# One row per (branch, target) in <main checkout>/output/analysis/mutation-records/<branch>.jsonl,
# written only by `mutation-record`, read by land_branch through landing_mutation_problems.
# Counts come from the run's own file, never from an argument (org 9f condition, 2026-11-28:
# a hand .md table is a typed number, so hand mutations come in as JSON rows, one per mutant).
RECORDS_DIR = Path("output") / "analysis" / "mutation-records"
HAND_VERDICTS = ("killed", "survived", "baseline_pass", "red_control")
TEST_PATH_RE = re.compile(r"tests/[\w./-]+\.py")


def _git(args: list, cwd) -> tuple:
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def _json_or_none(line: str):
    """One JSON object from a line, or None for a blank, corrupt or non-object line."""
    try:
        row = json.loads(line)
    except json.JSONDecodeError:
        return None
    return row if isinstance(row, dict) else None


def records_path(main_root: Path, branch: str) -> Path:
    return Path(main_root) / RECORDS_DIR / (branch.replace("/", "__") + ".jsonl")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel(path: str, wt: Path) -> str:
    """A run's path relative to the worktree. A relative path is taken as relative to the
    worktree (pathlib's `/` leaves an absolute path as it is); a path outside the worktree
    keeps its tests/... tail, or stays as given."""
    p = (Path(wt) / path).resolve()
    try:
        return str(p.relative_to(Path(wt).resolve()))
    except ValueError:
        m = TEST_PATH_RE.search(str(path))
        return m.group(0) if m else str(path)


def _blob_id(wt: Path, commit: str, rel: str) -> str | None:
    rc, out = _git(["rev-parse", "--verify", "--quiet", f"{commit}:{rel}"], wt)
    return out if rc == 0 and out else None


def _resolves(wt: Path, commit: str) -> bool:
    return _git(["cat-file", "-e", f"{commit}^{{commit}}"], wt)[0] == 0


def conftest_paths(tests) -> list:
    """Every conftest.py pytest loads for these test files: one per directory from each
    test's own up to the repo root. A change there alters what the listed tests check
    without touching them (Grok r3 F1, org 1e ruling 2026-11-28)."""
    out = []
    for t in tests:
        if Path(t).is_absolute():
            continue          # outside the repo: no repo conftest.py governs it (Fable r3 F4)
        # Path.parents is finite, so the walk is bounded by construction: there is no stop
        # condition for a mutant to disable (org 67: a while-loop's IF_FALSE mutant hung).
        for d in Path(t).parents:
            out.append(str(d / "conftest.py") if str(d) != "." else "conftest.py")
    return list(dict.fromkeys(out))


def _dirs_of(tests) -> list:
    """Each directory from each in-repo test's own up to the repo root ("" for the root)."""
    out = []
    for t in tests:
        if Path(t).is_absolute():
            continue
        for d in Path(t).parents:     # finite: bounded by construction
            out.append("" if str(d) == "." else d.as_posix())
    return list(dict.fromkeys(out))


def _ls(wt: Path, commit: str, dirs) -> set:
    """Paths of the files directly inside `dirs` at `commit` (empty when it does not resolve)."""
    out = set()
    for d in dirs:
        rc, names = _git(["ls-tree", "--name-only", commit, "--", f"{d}/" if d else "."], wt)
        if rc == 0:
            out.update(x for x in names.splitlines() if x)
    return out


def record_test_inputs(wt: Path, tests, commits) -> list:
    """Every file whose change alters what `tests` check, at any of `commits` (L28, owner
    approved 2026-11-29): the tests, each conftest.py pytest loads for them, the pytest
    configuration files pytest reads from their directories up to the root (pytest.ini,
    pyproject.toml, setup.cfg, tox.ini and any pytest.* / .pytest.* file; the names are
    mutation_check's, imported, so the two checks cannot disagree), and every module in
    those directories that a test imports (a helper). A file present at only one commit
    still counts, so an added or deleted helper or config file voids a record."""
    from mutation_check import (_PYTEST_CONFIG_FILES, _PYTEST_CONFIG_PREFIXES,
                                _imported_names)
    tests = sorted(dict.fromkeys(tests))
    dirs = _dirs_of(tests)
    out = [*tests, *conftest_paths(tests)]
    for d in dirs:
        out += [f"{d}/{n}" if d else n for n in sorted(_PYTEST_CONFIG_FILES)]
    present = set()
    names = set()
    for c in commits:
        present |= _ls(wt, c, dirs)
        for t in tests:
            if not Path(t).is_absolute():
                blob = _blob(wt, c, t)
                if blob is not None:
                    names |= _imported_names(blob.decode("utf-8", "replace"))
    for p in sorted(present):
        name = Path(p).name
        if name.startswith(_PYTEST_CONFIG_PREFIXES) or (
                p.endswith(".py") and Path(p).stem in names):
            out.append(p)
    return list(dict.fromkeys(out))


def changed_paths(wt: Path, a: str, b: str, paths) -> list:
    """The paths whose content differs between commits a and b (a path missing in one counts).

    CONTENT, not history: a rebase restamps every commit and gives a new sha, but a run on
    a byte-identical target and tests measured the same code (S2's finding via org 9f,
    2026-11-28; committer time and ancestry both refused valid runs after a rebase)."""
    return [x for x in dict.fromkeys(paths) if _blob_id(wt, a, x) != _blob_id(wt, b, x)]


def _blob(wt: Path, commit: str, rel: str) -> bytes | None:
    r = subprocess.run(["git", "show", f"{commit}:{rel}"], cwd=str(wt), capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _json_commit(d: dict) -> str | None:
    """The run commit a mutation_check JSON records, when it records a full sha."""
    c = d.get("run_commit")
    return c if isinstance(c, str) and re.fullmatch(r"[0-9a-f]{40}", c) else None


def _from_mutation_check(d: dict, src: Path, wt: Path, head: str, run_commit: str) -> dict:
    if d.get("status") != "ok":
        raise RowError("from", f"mutation_check status is {d.get('status')!r}, not 'ok'")
    for k in ("killed", "survived", "allowlisted"):
        if not isinstance(d.get(k), int):
            raise RowError("from", f"mutation_check JSON has no integer {k!r}")
    survivors = d.get("survivors")
    if not isinstance(survivors, list) or len(survivors) != d["survived"]:
        raise RowError("from", "survivors list does not match the survived count")
    target, tests = _run_tree(d, src, wt, head, run_commit)
    unfinished = int(d.get("unfinished") or 0)
    return {"kind": "mutation_check", "target": target, "run_commit": run_commit,
            "tests": tests, "isolation": _isolation_of(d),
            "mutants": d["killed"] + d["survived"] + d["allowlisted"] + unfinished,
            "killed": d["killed"], "survived": d["survived"], "explained": d["allowlisted"],
            "unfinished": unfinished, "unexplained": d["survived"] + unfinished}


def _run_tree(d: dict, src: Path, wt: Path, head: str, run_commit: str) -> tuple:
    """(target, tests) of a mutation_check run JSON, after proving it measured the tree at
    HEAD: started with the target matching HEAD, run commit resolves, measured blob is the
    committed one, the file postdates the last commit to the target or its tests, and none
    of them moved since. One definition for a mutation_check record and for a hand record's
    isolation_run (Q218 b, 2026-12-14)."""
    if d.get("target_matched_head_at_start") is not True:
        raise RowError("from", "the run did not start with the target matching HEAD")
    target = _rel(d.get("target") or "", wt)
    tests = sorted({_rel(t, wt) for t in d.get("tests") or []})
    # The run's commit: --run-commit when given, else the "run_commit" mutation_check's JSON
    # records (run_identity, S4 mutcheck-hybrid-1129; S4 Fable r1 F5), else HEAD for a JSON
    # from before that field existed. Checked below either way.
    if not _resolves(wt, run_commit):
        raise RowError("run_commit", f"run commit {run_commit[:12]} does not resolve")
    at = _blob_id(wt, run_commit, target)
    if at is None:
        raise RowError("from", f"{target} does not exist at run commit {run_commit[:8]}")
    measured = (d.get("blobs") or {}).get(target) if isinstance(d.get("blobs"), dict) else None
    if measured is not None and measured != at:
        raise RowError("from", f"the run measured {target} blob {str(measured)[:12]}, but run "
                               f"commit {run_commit[:8]} holds blob {at[:12]}: it ran on "
                               "uncommitted content")
    # The run must postdate the last commit touching the target OR any mapped test at
    # run_commit: a test-only commit after the run means the run never saw those tests
    # (Grok r1 F1, P0, 2026-11-28). The target's blob exists there, so ct is never empty.
    support = [x for x in record_test_inputs(wt, tests, [run_commit, head]) if x != target]
    ct = _git(["log", "-1", "--format=%ct", run_commit, "--", target, *support], wt)[1]
    if src.stat().st_mtime < int(ct):
        raise RowError("from", f"{src} is older than the last commit to {target} or its tests "
                               f"at {run_commit[:8]}; it names another tree")
    moved = changed_paths(wt, run_commit, head, [target, *support])
    if moved:
        raise RowError("from", f"{', '.join(moved)} differ between run commit {run_commit[:8]} "
                               f"and HEAD; it names another tree")
    return target, tests


# mutation_check's --isolation fields, as stored on a record row (C3, 120426 ready-by-morning
# design 8a): run JSON key -> row key.
ISOLATION_KEYS = {"isolation_failures": "failures", "isolation_timed_out": "timed_out",
                  "isolation_refused": "refused"}


def _isolation_of(d: dict) -> dict | None:
    """The run's isolation result, or None when it has none: run without --isolation
    (no isolation_failures), or a field that is not a list. Absent timed_out/refused keys
    are empty lists: mutation_check writes them only when non-empty."""
    if not isinstance(d.get("isolation_failures"), list):
        return None
    out = {}
    for src, key in ISOLATION_KEYS.items():
        v = d.get(src, [])
        if not isinstance(v, list):
            return None
        out[key] = v
    return out


def isolation_problem(row: dict) -> str | None:
    """Why a record's isolation result is not READY, or None when every test file ran alone
    and passed (R2: a file never run alone counts as a failure)."""
    iso = row.get("isolation")
    if not isinstance(iso, dict) or not all(isinstance(iso.get(k), list)
                                            for k in ISOLATION_KEYS.values()):
        return "has no isolation result"
    if iso["timed_out"] or iso["refused"]:
        return (f"is isolation_unmeasured: {len(iso['timed_out']) + len(iso['refused'])} "
                f"test file(s) never ran alone (timed out or refused)")
    if iso["failures"]:
        return f"has {len(iso['failures'])} test file(s) that fail alone"
    return None


def _from_hand(d: dict, wt: Path, head: str) -> dict:
    target = d.get("target") or ""
    tip = d.get("tip") or ""
    rows = d.get("rows")
    if not re.fullmatch(r"[0-9a-f]{40}", tip):
        raise RowError("from", "hand-mutation JSON needs a 40-hex 'tip'")
    if not _resolves(wt, tip):
        raise RowError("from", f"tip {tip[:8]} does not resolve; it names another tree")
    if changed_paths(wt, tip, head, [target]):
        raise RowError("from", f"{target} differs between tip {tip[:8]} and HEAD; it names another tree")
    blob = _blob(wt, head, target)
    if blob is None:
        raise RowError("from", f"{target} does not exist at HEAD")
    if d.get("target_sha256_after") != _sha256(blob):
        raise RowError("from", "target_sha256_after is not the target's sha256 at HEAD (not restored)")
    if not isinstance(rows, list) or not rows:
        raise RowError("from", "hand-mutation JSON has no rows")
    text = blob.decode("utf-8", "replace")
    n = {v: 0 for v in HAND_VERDICTS}
    explained, tests = 0, set()
    for r in rows:
        v, rc = r.get("verdict"), r.get("rc")
        if v not in HAND_VERDICTS or not isinstance(rc, int):
            raise RowError("from", f"row {r.get('id')!r}: verdict {v!r} / rc {rc!r} malformed")
        want = ("killed" if rc != 0 else "survived") if v in ("killed", "survived") else v
        if v == "baseline_pass" and rc != 0 or v == "red_control" and rc == 0 or v != want:
            raise RowError("from", f"row {r.get('id')!r}: verdict {v!r} does not follow from rc {rc}")
        if v in ("killed", "survived"):
            old = r.get("old") or ""
            if not old or old not in text:
                raise RowError("from", f"row {r.get('id')!r}: its old text is not in {target} at HEAD")
            if (r.get("new") or "") == old:
                raise RowError("from", f"row {r.get('id')!r}: new text equals old text")
        if v == "survived" and (r.get("reason") or "").strip():
            explained += 1
        tests.update(TEST_PATH_RE.findall(r.get("cmd") or ""))
        n[v] += 1
    moved = changed_paths(wt, tip, head, record_test_inputs(wt, sorted(tests), [tip, head]))
    if moved:
        raise RowError("from", f"{', '.join(moved)} differ between tip {tip[:8]} and HEAD; "
                               f"it names another tree")
    if not (n["killed"] + n["survived"]):
        raise RowError("from", "hand-mutation JSON has no mutant rows")
    if not n["baseline_pass"]:
        raise RowError("from", "hand-mutation JSON has no baseline_pass row (tests green on the original)")
    isolation, tests = _hand_isolation(d, wt, head, target, sorted(tests))
    return {"kind": "hand", "target": target, "tests": tests, "isolation": isolation,
            "mutants": n["killed"] + n["survived"], "killed": n["killed"],
            "survived": n["survived"], "explained": explained, "unfinished": 0,
            "unexplained": n["survived"] - explained}


# Statuses a hand record's isolation_run may carry. no_changed_mutants and isolation_only are
# accepted only here: the hand rows are the mutants, the run supplies only the isolation pass
# (Q218 b). isolation_only is mutation_check --isolation-only, which runs no mutant at all
# (iso-only-1220); a plain record still needs "ok" (_from_run).
ISOLATION_RUN_STATUSES = ("ok", "no_changed_mutants", "isolation_only")


def _require_committed_blobs(run: dict, wt: Path, run_commit: str, paths: list) -> None:
    """The isolation run must record the blob it measured for the target and every test file
    it ran, each equal to run_commit's: test bytes edited during the run and restored after
    are refused (Grok 3021.F1, P0). Hand isolation_run path only (org -16 ruling,
    2026-12-14): a standalone mutation_check record is not changed by this."""
    blobs = run.get("blobs")
    if not isinstance(blobs, dict) or not blobs:
        raise RowError("from", "isolation_run records no blobs, so its test bytes cannot be "
                               "matched to the run commit")
    got = {_rel(k, wt): v for k, v in blobs.items() if isinstance(k, str)}
    for x in paths:
        if x not in got:
            raise RowError("from", f"isolation_run blobs do not record {x}")
        if got[x] != _blob_id(wt, run_commit, x):
            raise RowError("from", f"isolation_run blobs record {x} as {str(got[x])[:12]}, not "
                                   f"its blob at run commit {run_commit[:8]}: it ran on "
                                   "uncommitted content")


def _hand_isolation(d: dict, wt: Path, head: str, target: str, tests: list) -> tuple:
    """(isolation, tests) for a hand record. Isolation keys typed into the hand JSON are
    self-reported and ignored; only `isolation_run`, the path of a mutation_check
    --isolation JSON for the same target on the same tree, supplies one. Its tests must
    include every test file the hand rows ran, and the row lists the union."""
    if "isolation_run" not in d:
        return None, tests
    if not tests:
        # An empty set is a subset of any run's tests: it would prove nothing ran alone
        # (Codex 3015.F1, P0).
        raise RowError("from", "the hand rows name no test file (tests/...py) in any cmd, so "
                               "an isolation_run cannot show they ran alone")
    gone = [t for t in tests if _blob_id(wt, head, t) is None]
    if gone:
        raise RowError("from", f"{', '.join(gone)} named by the hand rows does not exist at HEAD")
    p = d["isolation_run"]
    if not isinstance(p, str) or not p.strip():
        raise RowError("from", f"isolation_run {p!r} is not a path")
    src = Path(p)
    try:
        run = json.loads(src.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise RowError("from", f"isolation_run {p} is not readable JSON: {e}")
    if not isinstance(run, dict):
        raise RowError("from", f"isolation_run {p} is not a JSON object")
    if run.get("status") not in ISOLATION_RUN_STATUSES:
        raise RowError("from", f"isolation_run status is {run.get('status')!r}, not one of "
                               f"{ISOLATION_RUN_STATUSES}")
    if _rel(run.get("target") or "", wt) != target:
        raise RowError("from", f"isolation_run target {run.get('target')!r} is not {target}")
    run_commit = _json_commit(run)
    if run_commit is None:
        raise RowError("from", "isolation_run records no 40-hex run_commit")
    _, run_tests = _run_tree(run, src, wt, head, run_commit)
    _require_committed_blobs(run, wt, run_commit, [target, *run_tests])
    missing = [t for t in tests if t not in run_tests]
    if missing:
        raise RowError("from", f"{', '.join(missing)} never ran alone in isolation_run {p}")
    return _isolation_of(run), sorted(set(tests) | set(run_tests))


def parse_not_mutated(items: list) -> dict:
    """--not-mutated FILE=REASON pairs; an empty reason refuses, as in mutation-allow.json
    (org 9f ruling, 2026-11-28: an unmutated changed file is accepted only with a reason)."""
    out = {}
    for x in items or []:
        f, sep, reason = x.partition("=")
        f, reason = f.strip(), reason.strip()
        if not sep or not f.startswith("tools/") or not f.endswith(".py"):
            raise RowError("not_mutated", f"{x!r} is not tools/<file>.py=<reason>")
        if not reason:
            raise RowError("not_mutated", f"{f}: an unmutated file needs a non-empty reason")
        out[f] = reason
    return out


def mutation_record(wt: Path, branch: str, src: Path, main_root: Path,
                    not_mutated: dict | None = None, run_commit: str | None = None) -> dict:
    """Validate one mutation run's file against the branch at HEAD and append its row."""
    wt = Path(wt)
    for f, reason in (not_mutated or {}).items():
        if not (reason or "").strip():
            raise RowError("not_mutated", f"{f}: an unmutated file needs a non-empty reason")
    rc, head = _git(["rev-parse", "HEAD"], wt)
    rc2, tip = _git(["rev-parse", f"refs/heads/{branch}"], wt)
    if rc or rc2 or head != tip:
        raise RowError("branch", f"HEAD of {wt} is not the tip of {branch}; run it in the branch's worktree")
    try:
        d = json.loads(Path(src).read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise RowError("from", f"{src} is not readable JSON: {e}")
    if not isinstance(d, dict):
        raise RowError("from", f"{src} is not a JSON object")
    body = _from_hand(d, wt, head) if d.get("kind") == "hand-mutation" \
        else _from_mutation_check(d, Path(src), wt, head, run_commit or _json_commit(d) or head)
    row = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "branch": branch,
           "commit": head, "tree": _git(["rev-parse", "HEAD^{tree}"], wt)[1],
           "source": str(src), "source_sha256": _sha256(Path(src).read_bytes()), **body}
    if not_mutated:
        row["not_mutated"] = dict(not_mutated)
    out = records_path(main_root, branch)
    with inbox_lock.file_lock(out):
        _append_jsonl(out, row)
    return row


def _read_records(path: Path) -> list:
    lines = path.read_text().splitlines() if path.is_file() else []
    return [r for r in map(_json_or_none, lines)
            if r is not None and r.get("target") and r.get("commit")]


def landing_mutation_problems(main_root: Path, wt: Path, branch: str, tip: str, base: str) -> dict:
    """Item 7 at landing: {"ok", "problems", "notes", "records"} for one branch.

    Refused: a branch that changes tools/ Python with no record; a record whose commit does
    not resolve, or whose target or tests differ in CONTENT between it and the tip (it names
    another tree; a rebase that leaves them byte-identical keeps the record); a record with unexplained survivors or unfinished mutants; a record with no isolation result, or
    one where a test file failed alone or never ran alone (C3); a changed tools/
    Python file with neither a record of its own nor a not_mutated reason recorded at or after
    its last change (org 9f ruling, 2026-11-28). Accepted reasons are printed as notes."""
    rows = _read_records(records_path(main_root, branch))
    rc, names = _git(["diff", "--name-only", f"{base}...{tip}", "--", "tools/"], wt)
    changed = [x for x in names.splitlines() if x.endswith(".py")] if rc == 0 else []
    out = {"ok": True, "problems": [], "notes": [], "records": len(rows)}
    if rc != 0:
        # Fail closed: without the list of changed files nothing below can be checked
        # (Fable r1 F4: a failed diff with a record present read as ok).
        out["problems"].append(f"item 7: could not list the files {branch} changes against {base}")
    if not rows:
        if changed:
            out["problems"].append(
                f"item 7: no mutation record for {branch} in {RECORDS_DIR}/; run "
                f"design_checklist.py mutation-record --branch {branch} --from <run json> in its worktree")
        out["ok"] = not out["problems"]
        return out
    latest = {}
    for row in rows:
        latest[row["target"]] = row
    for target, row in latest.items():
        c = row["commit"]
        if not _resolves(wt, c):
            out["problems"].append(f"item 7: record for {target} names commit {c[:8]}, which does not resolve")
            continue
        tests = row.get("tests", [])
        if changed_paths(wt, c, tip, [target, *record_test_inputs(wt, tests, [c, tip])]):
            out["problems"].append(f"item 7: {target} or its tests changed since the record at {c[:8]}; "
                                   f"rerun the mutation and record it")
        if row.get("unexplained", 1) != 0:
            out["problems"].append(f"item 7: record for {target} has {row.get('unexplained')} "
                                   f"unexplained survivor(s) or unfinished mutant(s)")
        why = isolation_problem(row)
        if why:
            out["problems"].append(f"item 7: record for {target} {why}; rerun mutation_check "
                                   f"with --isolation and record it")
    excused = {}
    for row in rows:                      # later rows override earlier reasons for a file
        for f, reason in (row.get("not_mutated") or {}).items():
            excused[f] = (reason, row["commit"])
    for f in changed:
        if f in latest:
            continue
        if f not in excused or not (excused[f][0] or "").strip():
            out["problems"].append(f"item 7: {f} changed with no mutation record of its own and "
                                   f"no not_mutated reason (org 9f ruling, 2026-11-28)")
            continue
        reason, c = excused[f]
        if not _resolves(wt, c) or changed_paths(wt, c, tip, [f]):
            out["problems"].append(f"item 7: {f} changed since its not_mutated reason at {c[:8]}")
            continue
        out["notes"].append(f"item 7: {f} not mutated: {reason}")
    out["ok"] = not out["problems"]
    return out


# ---------------------------------------------------------------- evaluate (close-out)
# Which items have a built verifier: an item tagged on a shadow row counts as a CATCH only when
# its check now runs; tagged to an item with no verifier, or tagged none, it is a MISS.
LANDING_VERIFIERS = {7: "landing_mutation_problems"}


def verified(n: int) -> bool:
    it = BY_N[n]
    return bool(it.field or it.owner) and "launch" in it.checked_at or n in LANDING_VERIFIERS


def evaluate_brief(path: Path) -> dict:
    """Per launch item: how many sections (or the run, for run items) pass, out of how many,
    with each failing line. Items 1 and 2 use launch_swarm's own checks; item 8 is rule 8
    matching the template verbatim."""
    import launch_swarm
    path = Path(path)
    b = launch_swarm.parse_brief(path.read_text())
    root = launch_swarm.repo_root_of(path, launch_swarm.LEDGER_ROOT)
    head = b.text.split("\n## ", 1)[0]
    per = {i.n: {"pass": 0, "of": 0, "fails": []} for i in ITEMS}

    def tally(n, bad):
        per[n]["of"] += 1
        per[n]["pass"] += not bad
        per[n]["fails"] += bad

    sec12 = []                            # item 12 is run-scope but checks section bases too
    for s in b.sections:
        mine = section_problems(s.id, s.body, s.done_when)
        sec12 += [p for p in mine if "item 12 (" in p]
        owned = launch_swarm.section_field_problems(s, root)
        for it in ITEMS:
            if it.scope != "section":
                continue
            if it.owner:
                bad = [p for p in owned if it.field in p]
                if it.n == 2 and not s.workarounds:
                    bad.append(f"{s.id}: no '- **Workarounds:**' line")
            else:
                bad = [p for p in mine if f"item {it.n} " in p]
            tally(it.n, bad)
    runp = run_problems(head)
    for it in ITEMS:
        if it.scope == "run" and it.field:
            tally(it.n, [p for p in runp if p.startswith(f"item {it.n} ")]
                  + (sec12 if it.n == 12 else []))
    want, have = launch_swarm.template_rules(), launch_swarm._rule_lines(b.text)
    ok8 = 8 in want and want[8].match(have.get(8, ""))
    tally(8, [] if ok8 else ["rule 8 missing or not the template's text"])
    return {"brief": str(path), "sections": len(b.sections), "items": per}


def evaluate_shadow(path: Path) -> dict:
    """Per item: rows tagged to it, split into catches (its check is built) and misses."""
    rows = [r for r in map(_json_or_none, Path(path).read_text().splitlines()) if r is not None]
    per = {i.n: {"tagged": 0, "built": verified(i.n)} for i in ITEMS}
    none = [r for r in rows if r.get("item") == "none"]
    for r in rows:
        if isinstance(r.get("item"), int) and r["item"] in per:
            per[r["item"]]["tagged"] += 1
    catches = sum(v["tagged"] for v in per.values() if v["built"])
    unbuilt = sum(v["tagged"] for v in per.values() if not v["built"])
    rate = format_line(
        f"shadow rows in {path}; included = tagged to an item with a built check "
        f"(a launch field, or a landing check: items {sorted(LANDING_VERIFIERS)})",
        population=len(rows), included=catches,
        excluded={"tagged to an item with no built check": unbuilt,
                  "tagged none": len(none),
                  "no valid item": len(rows) - catches - unbuilt - len(none)})
    return {"shadow": str(path), "rows": len(rows), "tagged_none": len(none),
            "catches": catches, "misses": len(rows) - catches, "items": per,
            "catch_rate": rate}


def evaluate_branch(main_root: Path, wt: Path, branch: str, base: str) -> dict:
    rc, tip = _git(["rev-parse", f"refs/heads/{branch}"], wt)
    out = {"branch": branch, "tip": tip if rc == 0 else None, "items": {}}
    for it in ITEMS:
        if "landing" not in it.checked_at:
            continue
        if it.n in LANDING_VERIFIERS and rc == 0:
            out["items"][it.n] = landing_mutation_problems(main_root, wt, branch, tip, base)
        else:
            out["items"][it.n] = {"ok": None, "problems": [], "notes": ["no landing verifier built"]}
    return out


def _refuse(e: RowError) -> int:
    print(json.dumps({"status": "refused", "field": e.field, "message": str(e)}))
    return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="append one validated shadow row")
    r.add_argument("--file", required=True)
    r.add_argument("--kind", required=True)
    r.add_argument("--section", required=True)
    r.add_argument("--item", required=True)
    r.add_argument("--source")
    r.add_argument("--what", required=True)
    r.add_argument("--severity")
    sub.add_parser("items", help="print the 13 items as JSON")
    e = sub.add_parser("evaluate", help="per-item results over a brief, branches and shadow rows")
    e.add_argument("--brief")
    e.add_argument("--shadow")
    e.add_argument("--branch", action="append", default=[])
    e.add_argument("--base", default="main")
    e.add_argument("--repo", default=".", help="any checkout of the repo (default: cwd)")
    e.add_argument("--main", default=None, help="main checkout holding the records (default: from --repo)")
    lc = sub.add_parser("landing-check", help="item 7 for one branch, as JSON (land_branch step 9)")
    lc.add_argument("--main", required=True)
    lc.add_argument("--worktree", required=True)
    lc.add_argument("--branch", required=True)
    lc.add_argument("--tip", required=True)
    lc.add_argument("--base", required=True)
    m = sub.add_parser("mutation-record", help="record one mutation run for a branch (item 7)")
    m.add_argument("--branch", required=True)
    m.add_argument("--from", dest="src", required=True,
                   help="mutation_check --json output, or a hand-mutation JSON (kind hand-mutation)")
    m.add_argument("--worktree", default=".", help="the branch's worktree (default: cwd)")
    m.add_argument("--main", default=None, help="main checkout (default: from the worktree)")
    m.add_argument("--run-commit", default=None,
                   help="the commit a mutation_check run measured (default HEAD); after a "
                        "rebase, the pre-rebase commit. Its target and tests must match HEAD")
    m.add_argument("--not-mutated", action="append", default=[], metavar="tools/F.py=REASON",
                   help="a changed file this run does not mutate, with the reason (repeatable)")
    a = ap.parse_args(argv)

    if a.cmd == "items":
        print(json.dumps([i.__dict__ for i in ITEMS], indent=2))
        return 0
    if a.cmd == "evaluate":
        if not (a.brief or a.shadow or a.branch):
            print(json.dumps({"status": "refused", "field": "evaluate",
                              "message": "give --brief, --shadow or --branch"}))
            return 2
        from vault_paths import main_checkout
        rep = {"status": "ok"}
        if a.brief:
            rep["brief"] = evaluate_brief(Path(a.brief))
        if a.shadow:
            rep["shadow"] = evaluate_shadow(Path(a.shadow))
        if a.branch:
            # Refs and objects are shared by every worktree, so any checkout reads any branch.
            repo = Path(a.repo).resolve()
            rep["branches"] = [evaluate_branch(Path(a.main) if a.main else main_checkout(repo),
                                               repo, b, a.base) for b in a.branch]
        print(json.dumps(rep, indent=2, default=str))
        return 0
    if a.cmd == "landing-check":
        out = landing_mutation_problems(Path(a.main), Path(a.worktree), a.branch, a.tip, a.base)
        print(json.dumps(out))
        return 0 if out["ok"] else 1
    if a.cmd == "mutation-record":
        from vault_paths import main_checkout
        wt = Path(a.worktree).resolve()
        try:
            row = mutation_record(wt, a.branch, Path(a.src), Path(a.main) if a.main else main_checkout(wt),
                                  parse_not_mutated(a.not_mutated), a.run_commit)
        except RowError as e:
            return _refuse(e)
        print(json.dumps({"status": "ok", "row": row}))
        return 0
    path = Path(a.file)
    try:
        row = validate_row(kind=a.kind, section=a.section, item=a.item, source=a.source,
                           what=a.what, severity=a.severity)
        record(path, row)
    except RowError as e:
        return _refuse(e)
    print(json.dumps({"status": "ok", "file": str(path), "row": row}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
