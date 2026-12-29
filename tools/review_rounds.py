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
    as not on main (the same patches carried onto a new branch). A commit that BOTH lines hold,
    the same sha, ties them only when the row's branch made it, or when no branch with a review
    of its own is known to have made it (stack_check.own_commits). Otherwise a repair that
    several branches took in would make a review of one a round of all (RULING Q444 a).
    LIMIT: a deleted branch or an expired reflog leaves the maker unknown, and the row counts;
  - one of its unlanded commits has the patch-id of the COMBINED diff (merge-base with main to
    X) of an unlanded commit X that is the reviewed commit or descends from it: `git merge
    --squash` onto a new branch turns the whole reviewed line into one patch (swarm 122226 S4).
    LIMITS: a squash whose content was edited, or conflicted, before its commit is another patch;
    so is one of an unreviewed tip whose objects git has already pruned;
  - it carries this branch's name and its reviewed commit is not on main (an amended or
    rebased earlier version of the same branch), and its squash has not landed: when the
    COMBINED diff of it, or of an unlanded commit built on it, is one commit on main, the
    name is being used again for new work.
    LIMIT: a squash edited before it landed is another patch, so the reused name still counts.
A reviewed commit that is an ancestor of main, and a patch already on main, count for nothing:
landed work never carries the cap to a later branch cut from main.

The reviewed commit is the row's `head` (codex_verify records it from 2026-12-20). An older row
has only `tree`; its commits are the commits whose tree it is (`git log --all`). A row whose
tree no commit carries is counted by branch name alone, as land_branch counted before.

A git read that fails or times out raises GitReadFailed, which names the read, and cap_check
refuses with it: until 2026-12-23 a failed object listing read as "no earlier rounds" and let
a fourth round through. A commit git no longer has, and a repo with no main, are answers and
not failed reads. So is a folder in no repo when no head is given: only the name counts there.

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
import stack_check  # noqa: E402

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
GIT_TIMEOUT = 120


class GitReadFailed(RuntimeError):
    """A git read the count rests on failed, so the rounds are unknown."""


def _run(root: Path, *args: str, stdin: str | None = None) -> tuple[int | None, str]:
    """(exit code, stdout); the code is None when git timed out or could not start."""
    try:
        p = subprocess.run(["git", *args], capture_output=True, text=True, cwd=str(root),
                           input=stdin, timeout=GIT_TIMEOUT)
    except (subprocess.SubprocessError, OSError):
        return None, ""
    return p.returncode, p.stdout


def _failed(what: str, rc: int | None, *args: str) -> GitReadFailed:
    how = f"timed out after {GIT_TIMEOUT} s or could not start" if rc is None else f"exit {rc}"
    return GitReadFailed(f"git could not read {what} (subcommand {args[0]}: {how}), so the review "
                         "rounds cannot be counted")


def _read(root: Path, what: str, *args: str, stdin: str | None = None) -> list[str]:
    """The non-blank lines git printed. Raises GitReadFailed, naming `what`, on any failure."""
    return _lines(_text(root, what, *args, stdin=stdin))


def _text(root: Path, what: str, *args: str, stdin: str | None = None) -> str:
    rc, out = _run(root, *args, stdin=stdin)
    if rc != 0:
        raise _failed(what, rc, *args)
    return out


def _resolves(root: Path, what: str, rev: str) -> bool:
    """`rev` names a commit here. Exit 1 is git's answer "no"; anything else is a failure."""
    args = ("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    rc, _ = _run(root, *args)
    if rc not in (0, 1):
        raise _failed(what, rc, *args)
    return rc == 0


def in_a_repo(root: Path) -> bool:
    """`root` or a folder above it holds a .git. Read from disk: git exits 128 both for "not a
    repository" and for a failure inside one."""
    root = Path(root).resolve()
    return any((d / ".git").exists() for d in (root, *root.parents))


def _lines(out: str) -> list[str]:
    return [x.strip() for x in out.splitlines() if x.strip()]


def _ids_of(root: Path, what: str, diff: str) -> list[str]:
    return _read(root, f"the patch-ids of {what}", "patch-id", "--stable", stdin=diff) \
        if diff else []


def _patch_ids(root: Path, what: str, commits: list[str]) -> dict[str, set[str]]:
    """commit -> the patch-ids of that commit (a merge or an empty commit has none)."""
    if not commits:
        return {}
    out = _text(root, f"the patches of {what}", "show", "--no-color", "--format=commit %H",
                *commits)
    res: dict[str, set[str]] = {}
    for line in _ids_of(root, what, out):
        pid, commit = line.split()[:2]
        res.setdefault(commit, set()).add(pid)
    return res


class Lineage:
    """What `main` and the work at `head` hold, read from git once per check."""

    def __init__(self, root: Path, head: str | None, main_ref: str = "main",
                 reviewed: frozenset[str] = frozenset()):
        self.root, self.head, self.main_ref = Path(root), head, main_ref
        self.reviewed = reviewed           # the branches that have a review of their own
        self.on_main: set[str] = set()
        self.work: set[str] = set()
        self.patches: set[str] = set()
        self.in_repo = head is not None or in_a_repo(self.root)
        # No main: nothing is landed or unlanded, and only the branch name can count a row.
        self.has_main = self.in_repo and _resolves(
            self.root, f"whether {main_ref} exists", main_ref)
        if self.has_main:
            self.on_main = set(_read(self.root, f"the commits on {main_ref}", "rev-list",
                                     main_ref))
        if self.has_main and head:
            self.work = set(self._unlanded(head))
            cherry = _read(self.root, f"the patches not on {main_ref}", "cherry", main_ref, head)
            unlanded = [c.split()[1] for c in cherry if c.startswith("+ ")]
            self.patches = set().union(
                *_patch_ids(self.root, f"the work at {head[:8]}", unlanded).values())
        self._trees: dict[str, list[str]] | None = None
        self._unlanded_ids: dict[str, dict[str, set[str]]] = {}
        self._makers: dict[str, set[str]] | None = None
        self._combined: dict[str, tuple[str, set[str]]] = {}
        self._main_ids: dict[str, set[str]] = {}
        self._children: dict[str, list[str]] | None = None
        self._here: dict[str, bool] = {}

    def _unlanded(self, commit: str) -> list[str]:
        return _read(self.root, f"the unlanded commits of {commit[:8]}", "rev-list", commit,
                     f"^{self.main_ref}")

    def _has(self, commit: str) -> bool:
        """Git still holds `commit`. A pruned one is an answer, not a failed read."""
        if commit not in self._here:
            self._here[commit] = _resolves(self.root, f"whether commit {commit[:8]} exists",
                                           commit)
        return self._here[commit]

    def commits_of_tree(self, tree: str) -> list[str]:
        if self._trees is None:
            self._trees = {}
            for line in _read(self.root, "the tree of every commit", "log", "--all",
                              "--format=%H %T") if self.in_repo else []:
                c, t = line.split()[:2]
                self._trees.setdefault(t, []).append(c)
        return self._trees.get(tree, [])

    def shares_patch(self, commit: str, by: str | None = None) -> bool:
        """A commit of `commit`'s unlanded lineage carries a patch the work has not landed. With
        `by`, the branch the review names, a commit both lines hold must tie them (_ties)."""
        if not self.patches or not self._has(commit):
            return False
        if commit not in self._unlanded_ids:
            self._unlanded_ids[commit] = _patch_ids(
                self.root, f"the line of {commit[:8]}", self._unlanded(commit))
        return any(c not in self.work or self._ties(c, by)
                   for c, ids in self._unlanded_ids[commit].items() if ids & self.patches)

    def _ties(self, shared: str, by: str | None) -> bool:
        """A review of branch `by` counts through a commit both lines hold: `by` made it, or no
        reviewed branch is known to have made it."""
        if by is None:
            return True
        if self._makers is None:
            self._makers = {}
            refs = _read(self.root, "the local branches", "for-each-ref", "--format=%(refname)",
                         "refs/heads")
            for ref in refs:
                name = ref.removeprefix("refs/heads/")
                if name in self.reviewed:
                    for c in stack_check.produced(_text(self.root, f"the reflog of {name}",
                                                        *stack_check.REFLOG, ref)):
                        self._makers.setdefault(c, set()).add(name)
        makers = self._makers.get(shared, set())
        return not makers or by in makers

    def _combined_ids(self, commit: str) -> tuple[str, set[str]]:
        """(merge-base with main, the patch-id of everything `commit` holds that main does not,
        as one diff). ("", empty) when the two share no history."""
        if commit not in self._combined:
            short = commit[:8]
            args = ("merge-base", self.main_ref, commit)
            rc, out = _run(self.root, *args)
            if rc not in (0, 1):
                raise _failed(f"the merge-base of {short}", rc, *args)
            base = _lines(out)[0] if rc == 0 else ""
            diff = _text(self.root, f"the combined diff of {short}", "diff", "--no-color", base,
                         commit) if base else ""
            self._combined[commit] = base, {
                line.split()[0] for line in _ids_of(self.root, f"the line of {short}", diff)}
        return self._combined[commit]

    def squashed(self, commit: str) -> bool:
        """The work holds, as one commit, the whole line of `commit` or of a descendant."""
        if not self.patches or not self._has(commit):
            return False
        return any(self._combined_ids(c)[1] & self.patches
                   for c in self._with_descendants(commit) - self.work)

    def squash_landed(self, commit: str) -> bool:
        """Main holds, as one commit, the whole line of `commit` or of a descendant."""
        if not self.has_main or not self._has(commit):
            return False
        for c in self._with_descendants(commit):
            base, ids = self._combined_ids(c)
            if ids and ids & self._ids_on_main_since(base):
                return True
        return False

    def _ids_on_main_since(self, base: str) -> set[str]:
        if base not in self._main_ids:
            since = _read(self.root, f"the commits on {self.main_ref} since {base[:8]}",
                          "rev-list", self.main_ref, f"^{base}")
            self._main_ids[base] = set().union(*_patch_ids(
                self.root, f"{self.main_ref} since {base[:8]}", since).values())
        return self._main_ids[base]

    def _with_descendants(self, commit: str) -> set[str]:
        """`commit` and every unlanded commit built on it, from one read of the graph. Every commit
        object is read, not the refs: the squashed tip may have no review row, and its branch and
        worktree (so its reflog) may be gone."""
        if self._children is None:
            self._children = {}
            objects = _read(self.root, "every commit object", "cat-file", "--batch-all-objects",
                            "--unordered", "--batch-check=%(objecttype) %(objectname)")
            commits = [o.split()[1] for o in objects if o.startswith("commit ")]
            for line in _read(self.root, "the commit graph", "rev-list", "--parents", "--stdin",
                              stdin="\n".join([*commits, f"^{self.main_ref}"]) + "\n"):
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


def _brief_only(row: dict) -> bool:
    """A round of its brief, not of the branch it ran from."""
    return brief_key(row) is not None and not row.get("paths")


def counts_toward(row: dict, lin: Lineage, branch: str | None) -> bool:
    if _brief_only(row):
        return False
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
        if c in lin.work or lin.shares_patch(c, row.get("branch")) or lin.squashed(c):
            return True
        if same_name and not lin.squash_landed(c):
            return True
    return False


def review_rounds(ledgers: list[Path], root: Path, branch: str | None, head: str | None,
                  main_ref: str = "main") -> list[str]:
    """The distinct reviewed trees of the work at `head` (module docstring), from every ledger
    given. Rows with tree null, or waived, are not counted. Raises GitReadFailed when git cannot
    answer: a count taken without a read is not a count."""
    rows = [r for r in _rows(ledgers) if r.get("tree") and not r.get("waived")]
    lin = Lineage(root, head, main_ref, frozenset(
        r["branch"] for r in rows if isinstance(r.get("branch"), str) and not _brief_only(r)))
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
    `branch` at `head`, or when git cannot give the count. A tree already reviewed is not a new
    round."""
    try:
        trees = review_rounds(ledgers, root, branch, head, main_ref)
    except GitReadFailed as e:
        return {"ok": False, "rounds": None, "cap": REVIEW_ROUND_CAP, "trees": [],
                "problem": f"nothing sent: {e}. Run the same command again; if it fails again, "
                           "check this checkout with that git subcommand."}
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
