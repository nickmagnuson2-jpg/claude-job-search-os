"""The review-round cap, counted once: at dispatch (codex_verify) and at landing (land_branch).

RULING Q104: at most REVIEW_ROUND_CAP review rounds per piece of work. One round is one distinct
reviewed tree, whichever models reviewed it. RULING Q105: at the cap with a P0 open, one design
question to the owner, then stop. Until 2026-12-20 the count lived only in land_branch.py, so a
fourth, fifth ... eleventh round was dispatched and refused only at landing (REPORT.md:35).

THE WORK, not the branch name (output/swarm-121326/audit/b2.md:56: a fresh branch reset the
count). A review row counts toward the work at `head` when ANY holds:
  - its reviewed commit is in `main..head` (the work's own unlanded lineage, so a new branch
    cut from the capped tip carries the count);
  - one of its unlanded commits has the patch-id of a commit `git cherry <main> <head>` lists
    as not on main (the same patches carried onto a new branch);
  - one of its unlanded commits has the patch-id of the COMBINED diff (merge-base with main to
    X) of an unlanded commit X that is the reviewed commit or descends from it: `git merge
    --squash` onto a new branch turns the whole reviewed line into one patch (swarm 122226 S4).
    LIMITS: a squash whose content was edited, or conflicted, before its commit is another patch;
    so is one of an unreviewed tip whose objects git has already pruned;
  - it carries this branch's name and its reviewed commit is not on main (an amended or
    rebased earlier version of the same branch).
A reviewed commit that is an ancestor of main, and a patch already on main, count for nothing:
landed work never carries the cap to a later branch cut from main.

The reviewed commit is the row's `head` (codex_verify records it from 2026-12-20). An older row
has only `tree`; its commits are the commits whose tree it is (`git log --all`). A row whose
tree no commit carries is counted by branch name alone, as land_branch counted before.

A BRIEF is its own work, keyed by its file's path (swarm 122226 S4; the 121326 brief ran 16
rounds). Its text is inline in the row's target and changes while the tree does not, so one
round is one distinct text. codex_verify records `brief`: {"paths": [...], "sha": <sha256>} on
the row. A row with a brief and no reviewed paths counts for its brief and for no branch.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_write as dw  # noqa: E402

# RULING Q104 (design 120426 C2, R6): at most 3 review rounds per branch, counted by a tool.
REVIEW_ROUND_CAP = 3
GRANT_CLASS = "round-cap"                    # decision_write.CLASSES: what the refusal asks with
LEGACY_GRANT_TOPIC = "review-round-cap-extension"   # questions asked before the class (Q127)
LAND_OPTION_RE = re.compile(r"^land\b", re.IGNORECASE)
# A name ends at a character that cannot continue a branch name; a sentence's full stop may follow.
_NAME_END = r"(?!(?:[\w/-]|\.[\w/-]))"
NAMED_AT_RE = re.compile(r"(?<![\w./-])([\w./-]+) at ([0-9a-f]{7,40})(?![0-9A-Za-z_])")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


# ---------------------------------------------------------------- git
def _git(root: Path, *args: str, stdin: str | None = None) -> str | None:
    try:
        p = subprocess.run(["git", *args], capture_output=True, text=True, cwd=str(root),
                           input=stdin, timeout=120)
    except (subprocess.SubprocessError, OSError):
        return None
    return p.stdout if p.returncode == 0 and isinstance(p.stdout, str) else None


def _lines(out: str | None) -> list[str]:
    return [x.strip() for x in (out or "").splitlines() if x.strip()]


def _patch_ids(root: Path, commits: list[str]) -> dict[str, set[str]]:
    """commit -> the patch-ids of that commit (a merge or an empty commit has none)."""
    if not commits:
        return {}
    out = _git(root, "show", "--no-color", "--format=commit %H", *commits)
    ids = _git(root, "patch-id", "--stable", stdin=out) if out else None
    res: dict[str, set[str]] = {}
    for line in _lines(ids):
        pid, commit = line.split()[:2]
        res.setdefault(commit, set()).add(pid)
    return res


class Lineage:
    """What `main` and the work at `head` hold, read from git once per check."""

    def __init__(self, root: Path, head: str | None, main_ref: str = "main"):
        self.root, self.head, self.main_ref = Path(root), head, main_ref
        self.on_main = set(_lines(_git(self.root, "rev-list", main_ref)))
        self.work = set(_lines(_git(self.root, "rev-list", head, f"^{main_ref}"))) if head else set()
        cherry = _lines(_git(self.root, "cherry", main_ref, head)) if head else []
        unlanded = [c.split()[1] for c in cherry if c.startswith("+ ")]
        self.patches = set().union(*_patch_ids(self.root, unlanded).values()) if unlanded else set()
        self._trees: dict[str, list[str]] | None = None
        self._unlanded_ids: dict[str, set[str]] = {}
        self._combined: dict[str, set[str]] = {}
        self._children: dict[str, list[str]] | None = None

    def commits_of_tree(self, tree: str) -> list[str]:
        if self._trees is None:
            self._trees = {}
            for line in _lines(_git(self.root, "log", "--all", "--format=%H %T")):
                c, t = line.split()[:2]
                self._trees.setdefault(t, []).append(c)
        return self._trees.get(tree, [])

    def shares_patch(self, commit: str) -> bool:
        """A commit of `commit`'s unlanded lineage carries a patch the work has not landed."""
        if not self.patches:
            return False
        if commit not in self._unlanded_ids:
            mine = _lines(_git(self.root, "rev-list", commit, f"^{self.main_ref}"))
            self._unlanded_ids[commit] = set().union(*_patch_ids(self.root, mine).values()) \
                if mine else set()
        return bool(self._unlanded_ids[commit] & self.patches)

    def _combined_ids(self, commit: str) -> set[str]:
        """The patch-id of everything `commit` holds that main does not, as one diff."""
        if commit not in self._combined:
            base = _lines(_git(self.root, "merge-base", self.main_ref, commit))
            diff = _git(self.root, "diff", "--no-color", base[0], commit) if base else None
            ids = _git(self.root, "patch-id", "--stable", stdin=diff) if diff else None
            self._combined[commit] = {line.split()[0] for line in _lines(ids)}
        return self._combined[commit]

    def squashed(self, commit: str) -> bool:
        """The work holds, as one commit, the whole line of `commit` or of a descendant."""
        if not self.patches:
            return False
        return any(self._combined_ids(c) & self.patches
                   for c in self._with_descendants(commit) - self.work)

    def _with_descendants(self, commit: str) -> set[str]:
        """`commit` and every unlanded commit built on it, from one read of the graph. Every commit
        object is read, not the refs: the squashed tip may have no review row, and its branch and
        worktree (so its reflog) may be gone."""
        if self._children is None:
            self._children = {}
            objects = _lines(_git(self.root, "cat-file", "--batch-all-objects", "--unordered",
                                  "--batch-check=%(objecttype) %(objectname)"))
            commits = [o.split()[1] for o in objects if o.startswith("commit ")]
            for line in _lines(_git(self.root, "rev-list", "--parents", "--stdin",
                                    stdin="\n".join([*commits, f"^{self.main_ref}"]) + "\n")):
                child, *parents = line.split()
                for p in parents:
                    self._children.setdefault(p, []).append(child)
        found, todo = {commit}, [commit]
        while todo:
            new = set(self._children.get(todo.pop(), [])) - found
            found |= new
            todo += new
        return found


# ---------------------------------------------------------------- the count
def _rows(ledgers: list[Path]):
    for path in ledgers:
        if not Path(path).is_file():
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(r, dict):
                    yield r


def brief_key(row: dict) -> tuple[set[str], str] | None:
    """(paths, text hash) of the brief a row reviewed, or None when it reviewed no brief."""
    b = row.get("brief")
    if not isinstance(b, dict) or not isinstance(b.get("sha"), str) \
            or not isinstance(b.get("paths"), list):
        return None
    return {p for p in b["paths"] if isinstance(p, str)}, b["sha"]


def counts_toward(row: dict, lin: Lineage, branch: str | None) -> bool:
    if brief_key(row) and not row.get("paths"):
        return False                       # a round of its brief, not of the branch it ran from
    head = row.get("head")
    commits = [head] if isinstance(head, str) and _SHA_RE.match(head) \
        else lin.commits_of_tree(row["tree"])
    same_name = branch is not None and row.get("branch") == branch
    if not commits:
        # By name alone only for a branch: the main ref is landed work by definition, and its
        # legacy dirty-tree rows (6 in the real ledger, 2026-12-20) would cap main forever.
        return same_name and branch != lin.main_ref
    for c in commits:
        if c in lin.on_main:
            continue
        if c in lin.work or same_name or lin.shares_patch(c) or lin.squashed(c):
            return True
    return False


def review_rounds(ledgers: list[Path], root: Path, branch: str | None, head: str | None,
                  main_ref: str = "main") -> list[str]:
    """The distinct reviewed trees of the work at `head` (module docstring), from every ledger
    given. Rows with tree null, or waived, are not counted."""
    lin = Lineage(root, head, main_ref)
    rows = [r for r in _rows(ledgers) if r.get("tree") and not r.get("waived")]
    return sorted({r["tree"] for r in rows if counts_toward(r, lin, branch)})


def brief_rounds(ledgers: list[Path], paths: list[str]) -> list[str]:
    """The distinct reviewed texts of the brief at any of `paths`, from every ledger given.
    Waived rows are not counted."""
    keys = [brief_key(r) for r in _rows(ledgers) if not r.get("waived")]
    return sorted({k[1] for k in keys if k and k[0] & set(paths)})


# ---------------------------------------------------------------- the owner's grant
def one_named_at(text: str) -> tuple[str, str] | None:
    """The single `<name> at <sha>` in `text`, or None when there is none or more than one
    (round-grant r3 F2: a ruling naming two branches grants neither)."""
    hits = NAMED_AT_RE.findall(text or "")
    return hits[0] if len(hits) == 1 else None


def names_branch(text: str, branch: str) -> bool:
    return re.search(r"(?<![\w./-])" + re.escape(branch) + _NAME_END, text or "") is not None


def question_binds(q: dict, branch: str, tip: str) -> bool:
    """The sealed question text, the text the owner read, binds the grant to this branch
    (round-grant r3 F1: the class is the asker's label, so alone it binds nothing).
    A `round-cap` question names exactly one `<name> at <sha>`: this branch at a prefix of
    `tip`. A question asked before that class, carrying the legacy cap topic (Q127), names the
    branch; its RULING line supplies the tip."""
    text = q.get("question") if isinstance(q.get("question"), str) else ""
    if q.get("class") == GRANT_CLASS:
        hit = one_named_at(text)
        return hit is not None and hit[0] == branch and tip.startswith(hit[1])
    na = q.get("not_answered")
    return (isinstance(na, dict) and LEGACY_GRANT_TOPIC in (na.get("topics") or [])
            and names_branch(text, branch))


def round_cap_grant(main: Path, branch: str, tip: str) -> str | None:
    """The id of an owner question that grants `branch` at `tip` past the round cap, or None.
    Read from the MAIN checkout. Valid only when all hold:
      - exactly one `asked` event for the id, its record_hash and question_hash verify, and a
        `resolved` event for it whose record_hash verifies (decision_write's seal predicates);
      - the sealed question text binds this branch (question_binds);
      - the resolved RULING line lies under main's data/workstreams/ and still hashes to its
        line_hash (decision_write.intact_ruling_line);
      - the option the line names equals the resolved option, and that option's label in the
        sealed asked event begins with "land";
      - the line's reason names exactly one `<name> at <sha>`: this branch, sha 7+ hex and a
        prefix of `tip`, so a later commit voids it."""
    p = dw.paths(main)
    events, _ = dw.read_lines(p["questions"]) if p["questions"].is_file() else ([], [])
    events = [e for e in events if isinstance(e, dict)]
    asked: dict = {}
    for e in events:
        if e.get("type") == "asked":
            asked.setdefault(e.get("id"), []).append(e)
    for e in events:
        if e.get("type") != "resolved" or not dw.record_sealed(e):
            continue
        qs = asked.get(e.get("id")) or []
        if len(qs) != 1 or not (dw.record_sealed(qs[0]) and dw.question_sealed(qs[0])) \
                or not question_binds(qs[0], branch, tip):
            continue
        try:
            line = dw.intact_ruling_line(p, e)
            labels = {o.group(1): o.group(2)
                      for o in map(dw.OPTION_RE.match, qs[0].get("options") or []) if o}
        except (dw.Refusal, OSError, KeyError, TypeError):
            continue
        m = dw.RULING_RE.match(line or "")
        if not m or m.group(2) != e.get("option") \
                or not LAND_OPTION_RE.match(labels.get(m.group(2), "")):
            continue
        hit = one_named_at(m.group(3))
        if hit is not None and hit[0] == branch and tip.startswith(hit[1]):
            return e["id"]
    return None


# ---------------------------------------------------------------- the design question
# Printed when the cap refuses. Every value goes in by file (brief 122026 rule 7; org dispatch
# 2026-12-20: land_branch printed this with no --owner, which decision_write add requires).
ASK_COMMAND = (
    'PYTHONIOENCODING=utf-8 python3 tools/decision_write.py add --owner org --class round-cap '
    '--question "$(cat -- <file:question>)" --option "$(cat -- <file:option_a>)" '
    '--option "$(cat -- <file:option_b>)" --option "$(cat -- <file:option_c>)" '
    '--acts "$(cat -- <file:acts>)" --predict "$(cat -- <file:predict>)" '
    '--predict-reason "$(cat -- <file:predict_reason>)" '
    '--rests-on "$(cat -- <file:rests_on>)" --if-nothing "$(cat -- <file:if_nothing>)" '
    '--group policy')
OPTION_A = "a: land it as is, past the cap"
OPTION_B = "b: one more design pass, then a fresh round count under a new design"
OPTION_C = "c: shelve it as a dated next item"


def design_values(branch: str | None, at: str, rounds: int,
                  noun: str = "Branch") -> dict[str, str]:
    """The values the session writes to files for ASK_COMMAND. The question names exactly one
    `<branch> at <sha>`, the form round_cap_grant binds a grant to (question_binds)."""
    name = branch or "<detached HEAD>"
    return {
        "question": (f"{noun} {name} at {at} had {rounds} review rounds, past the cap of "
                     f"{REVIEW_ROUND_CAP} (RULING Q104). Land it?"),
        "option_a": OPTION_A, "option_b": OPTION_B, "option_c": OPTION_C,
        "acts": "the org lands it, sends it back for design, or files a next item",
        "rests_on": "tools/review_rounds.py:1",
        "if_nothing": "no further review round runs; the branch waits as a dated next item",
    }


def design_question(branch: str | None, at: str, rounds: int, noun: str = "Branch") -> str:
    vals = design_values(branch, at, rounds, noun)
    lines = [f"  {k}: {v}" for k, v in vals.items()]
    return ("register one design question (RULING Q105): write each value below to its own "
            "file, plus predict (your option label) and predict_reason, then run\n  "
            + ASK_COMMAND + "\n" + "\n".join(lines)
            + f"\nThe RULING line must name the same {noun.lower()} at sha once.")


def cap_check(ledgers: list[Path], root: Path, main: Path | None, branch: str | None,
              head: str | None, tree: str | None, main_ref: str = "main") -> dict:
    """Refuse when reviewing `tree` would be a round past the cap and no owner grant names
    `branch` at `head`. A tree already reviewed is not a new round."""
    trees = review_rounds(ledgers, root, branch, head, main_ref)
    return _judge(trees, tree, main, branch, head, "Branch",
                  "distinct trees already reviewed, counted by lineage and patch-id, not by "
                  "branch name")


def brief_cap_check(ledgers: list[Path], main: Path | None, paths: list[str], sha: str) -> dict:
    """cap_check for a brief: refuse when reviewing the text `sha` of the brief at `paths`
    would be a round past the cap and no owner grant names its first path at `sha`."""
    return _judge(brief_rounds(ledgers, paths), sha, main, paths[0], sha, "Brief",
                  f"distinct texts of {paths[0]} already reviewed")


def _judge(seen: list[str], this: str | None, main: Path | None, name: str | None,
           at_sha: str | None, noun: str, counted: str) -> dict:
    """The one verdict on a count: `seen` are the rounds so far, `this` the one asked for."""
    rounds = len(seen) + (0 if this in seen else 1)
    res = {"ok": rounds <= REVIEW_ROUND_CAP, "rounds": rounds, "cap": REVIEW_ROUND_CAP,
           "trees": seen}
    if res["ok"]:
        return res
    grant = round_cap_grant(main, name, at_sha) if main is not None and name and at_sha else None
    if grant:
        res.update(ok=True, grant=grant)
        return res
    at = (at_sha or "")[:8] or "<tip sha>"
    head_line = (f"review round {rounds} of this work exceeds the cap of {REVIEW_ROUND_CAP} "
                 f"(RULING Q104; {len(seen)} {counted}): nothing sent; run no further round; ")
    res["problem"] = head_line + design_question(name, at, len(seen), noun)
    return res
