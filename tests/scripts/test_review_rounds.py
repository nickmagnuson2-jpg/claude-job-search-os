"""tools/review_rounds.py: one definition of the review-round cap, counted by the work.

Brief 122026 S2 Target, as a table: a 4th distinct reviewed tree is refused for (a) the same
branch, (b) a new branch cut from the capped branch's tip, (c) a new branch carrying the same
patches, each unless a grant names it; (d) a branch cut from main after the capped work landed
starts at 0. Real git repos in tmp_path; ledger rows written as codex_verify writes them.
"""
from __future__ import annotations

import ast
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import decision_write as dw  # noqa: E402
import land_branch as lb  # noqa: E402
import review_rounds as rr  # noqa: E402


def sh(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(root: Path, name: str, text: str) -> str:
    (root / name).write_text(text)
    sh(root, "add", name)
    sh(root, "commit", "-q", "-m", f"edit {name}")
    return sh(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "user.email", "t@example.com")
    sh(root, "config", "user.name", "t")
    commit(root, "base.txt", "base\n")
    return root


def tree(root: Path, rev: str = "HEAD") -> str:
    return sh(root, "rev-parse", f"{rev}^{{tree}}")


def row(root: Path, branch: str | None, rev: str = "HEAD", head=True, **extra) -> dict:
    r = {"model": "codex", "tree": tree(root, rev), "branch": branch}
    if head:
        r["head"] = sh(root, "rev-parse", rev)
    r.update(extra)
    return r


def ledger(tmp_path: Path, rows: list[dict]) -> list[Path]:
    p = tmp_path / "ledger.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return [p]


def capped(root: Path, branch: str = "feat-x", head=True) -> list[dict]:
    """`branch` with three reviewed commits, one row each; HEAD left on its tip."""
    sh(root, "checkout", "-q", "-b", branch)
    rows = []
    for i in range(3):
        commit(root, "f.txt", f"v{i}\n")
        rows.append(row(root, branch, head=head))
    return rows


def check(tmp_path, root, rows, branch):
    head = sh(root, "rev-parse", "HEAD")
    return rr.cap_check(ledger(tmp_path, rows), root, None, branch, head, tree(root))


# ------------------------------------------------------------------- the table
def case_a(root):
    rows = capped(root)
    commit(root, "f.txt", "v3\n")
    return rows, "feat-x"


def case_a_amended(root):
    """Same branch, earlier reviewed commits rewritten away (not on main, not in lineage)."""
    rows = capped(root)
    sh(root, "reset", "-q", "--hard", "main")
    commit(root, "f.txt", "rewritten\n")
    return rows, "feat-x"


def case_b(root):
    rows = capped(root)
    sh(root, "checkout", "-q", "-b", "feat-x-2")
    commit(root, "g.txt", "next\n")
    return rows, "feat-x-2"


def case_c(root):
    rows = capped(root)
    tip = sh(root, "rev-parse", "HEAD")
    sh(root, "checkout", "-q", "-b", "feat-x-copy", "main")
    commit(root, "unrelated.txt", "u\n")          # a different lineage and tree ...
    for c in sh(root, "rev-list", "--reverse", tip, "^main").split():
        sh(root, "cherry-pick", "--allow-empty", "--keep-redundant-commits", c)
    return rows, "feat-x-copy"                     # ... carrying the same patches


def case_d(root):
    rows = capped(root)
    sh(root, "checkout", "-q", "main")
    sh(root, "merge", "-q", "--no-ff", "-m", "land feat-x", "feat-x")
    sh(root, "checkout", "-q", "-b", "after-landing")
    commit(root, "h.txt", "new work\n")
    return rows, "after-landing"


def case_d_same_name(root):
    """The landed branch's name reused for new work cut from main."""
    rows = capped(root)
    sh(root, "checkout", "-q", "main")
    sh(root, "merge", "-q", "--no-ff", "-m", "land feat-x", "feat-x")
    sh(root, "branch", "-q", "-D", "feat-x")
    sh(root, "checkout", "-q", "-b", "feat-x")
    commit(root, "h.txt", "new work\n")
    return rows, "feat-x"


def case_d_cherry_landed(root):
    """The capped patches reached main by cherry-pick, then a new branch copies them again."""
    rows = capped(root)
    tip = sh(root, "rev-parse", "HEAD")
    sh(root, "checkout", "-q", "main")
    for c in sh(root, "rev-list", "--reverse", tip, "^main").split():
        sh(root, "cherry-pick", "--allow-empty", "--keep-redundant-commits", c)
    sh(root, "checkout", "-q", "-b", "later")
    commit(root, "h.txt", "new work\n")
    return rows, "later"


def case_legacy_no_head(root):
    """Rows written before codex_verify recorded `head`: their commit is found by tree."""
    rows = capped(root, head=False)
    sh(root, "checkout", "-q", "-b", "feat-x-2")
    commit(root, "g.txt", "next\n")
    return rows, "feat-x-2"


def case_b_empty_commits(root):
    """Reviewed commits that carry no patch (empty commits, each reviewed with uncommitted
    edits, so each row has its own tree): only the lineage clause counts them."""
    sh(root, "checkout", "-q", "-b", "feat-x")
    rows = []
    for i in range(3):
        sh(root, "commit", "-q", "--allow-empty", "-m", f"empty {i}")
        rows.append({"model": "codex", "tree": "%040x" % (100 + i), "branch": "feat-x",
                     "head": sh(root, "rev-parse", "HEAD")})
    sh(root, "checkout", "-q", "-b", "feat-x-2")
    commit(root, "g.txt", "next\n")
    return rows, "feat-x-2"


def case_d_patch_on_main_copied_from_old_base(root):
    """The capped patches reached main by cherry-pick; a branch from the OLD base copies them
    again. `git cherry` marks them '-' (on main), so they count for nothing."""
    old_base = sh(root, "rev-parse", "main")
    rows = capped(root)
    picks = sh(root, "rev-list", "--reverse", "HEAD", "^main").split()
    sh(root, "checkout", "-q", "main")
    commit(root, "main-moved.txt", "m\n")        # so the picks are new commits, not the same ones
    for c in picks:
        sh(root, "cherry-pick", "--allow-empty", "--keep-redundant-commits", c)
    sh(root, "checkout", "-q", "-b", "redo", old_base)
    commit(root, "unrelated.txt", "u\n")
    for c in picks:
        sh(root, "cherry-pick", "--allow-empty", "--keep-redundant-commits", c)
    return rows, "redo"


def lined(root, branch="feat-x"):
    """Three reviewed commits that each add their own file, so no single one is the squash."""
    sh(root, "checkout", "-q", "-b", branch)
    rows = []
    for i in range(3):
        commit(root, f"n{i}.txt", f"v{i}\n")
        rows.append(row(root, branch))
    return rows


def squash(root, source, branch="sq"):
    sh(root, "checkout", "-q", "-b", branch, "main")
    sh(root, "merge", "-q", "--squash", source)
    sh(root, "commit", "-q", "-m", "squash")


def case_squash(root):
    rows = lined(root)
    sh(root, "checkout", "-q", "main")
    commit(root, "m2.txt", "main moved\n")
    squash(root, "feat-x")
    return rows, "sq"


def case_squash_then_more(root):
    rows, branch = case_squash(root)
    commit(root, "g.txt", "next\n")
    return rows, branch


def case_squash_of_an_unreviewed_tip(root):
    """The squashed tip is a commit after the last review: the rows' heads are its ancestors."""
    rows = lined(root)
    commit(root, "fix.txt", "fix after round 3\n")
    squash(root, "feat-x")
    return rows, "sq"


def case_squash_branch_deleted(root):
    """No ref reaches the reviewed commits any more; the rows' own heads still do."""
    rows = lined(root)
    sh(root, "checkout", "-q", "main")
    commit(root, "m2.txt", "main moved\n")      # so the squash is not a tree already reviewed
    squash(root, "feat-x")
    sh(root, "branch", "-q", "-D", "feat-x")
    return rows, "sq"


def case_squash_of_an_unreviewed_tip_branch_deleted(root):
    """The squashed tip has no review row, no ref and no reflog entry (a removed worktree takes
    its reflog along): only the object is left."""
    rows, branch = case_squash_of_an_unreviewed_tip(root)
    sh(root, "branch", "-q", "-D", "feat-x")
    sh(root, "reflog", "expire", "--expire=now", "--all")
    return rows, branch


def case_squash_after_merging_main(root):
    rows = lined(root)
    sh(root, "checkout", "-q", "main")
    commit(root, "m2.txt", "main moved\n")
    sh(root, "checkout", "-q", "feat-x")
    sh(root, "merge", "-q", "--no-edit", "main")
    squash(root, "feat-x")
    return rows, "sq"


def case_squash_landed(root):
    """The squash is on main; a branch cut from there is new work."""
    rows = lined(root)
    sh(root, "checkout", "-q", "main")
    sh(root, "merge", "-q", "--squash", "feat-x")
    sh(root, "commit", "-q", "-m", "squash")
    sh(root, "checkout", "-q", "-b", "later")
    commit(root, "h.txt", "new work\n")
    return rows, "later"


def case_squash_landed_same_name(root):
    """The squash is on main and the branch name is used again for new work."""
    rows = lined(root)
    sh(root, "checkout", "-q", "main")
    sh(root, "merge", "-q", "--squash", "feat-x")
    sh(root, "commit", "-q", "-m", "squash")
    sh(root, "branch", "-q", "-D", "feat-x")
    sh(root, "checkout", "-q", "-b", "feat-x")
    commit(root, "h.txt", "new work\n")
    return rows, "feat-x"


def case_squash_of_a_later_tip_landed_same_name(root):
    """The landed squash holds a commit after the last review, and main moved before it."""
    rows = lined(root)
    commit(root, "fix.txt", "fix after round 3\n")
    sh(root, "checkout", "-q", "main")
    commit(root, "m2.txt", "main moved\n")
    sh(root, "merge", "-q", "--squash", "feat-x")
    sh(root, "commit", "-q", "-m", "squash")
    sh(root, "branch", "-q", "-D", "feat-x")
    sh(root, "checkout", "-q", "-b", "feat-x")
    commit(root, "h.txt", "new work\n")
    return rows, "feat-x"


def case_same_name_recut_and_nothing_landed(root):
    """The name is used again while the reviewed work never landed: still the same count."""
    rows = lined(root)
    sh(root, "checkout", "-q", "main")
    commit(root, "m2.txt", "main moved\n")
    sh(root, "branch", "-q", "-D", "feat-x")
    sh(root, "checkout", "-q", "-b", "feat-x")
    commit(root, "h.txt", "new work\n")
    return rows, "feat-x"


def case_squash_of_other_work(root):
    rows = lined(root)
    sh(root, "checkout", "-q", "-b", "other", "main")
    commit(root, "o1.txt", "1\n")
    commit(root, "o2.txt", "2\n")
    squash(root, "other")
    return rows, "sq"


def case_other_work(root):
    rows = capped(root)
    sh(root, "checkout", "-q", "-b", "other", "main")
    commit(root, "o.txt", "other\n")
    return rows, "other"


TABLE = [
    # (name, build, refused)
    ("a same branch", case_a, True),
    ("a same branch, amended", case_a_amended, True),
    ("b new branch from the capped tip", case_b, True),
    ("c new branch, same patches", case_c, True),
    ("d new branch from main after landing", case_d, False),
    ("d landed name reused", case_d_same_name, False),
    ("d patches landed by cherry-pick", case_d_cherry_landed, False),
    ("legacy rows found by tree", case_legacy_no_head, True),
    ("b empty reviewed commits, new branch", case_b_empty_commits, True),
    ("d patches on main, copied from an old base", case_d_patch_on_main_copied_from_old_base,
     False),
    ("unrelated work", case_other_work, False),
    ("squash onto a new branch", case_squash, True),
    ("squash, then more commits", case_squash_then_more, True),
    ("squash of a tip after the last review", case_squash_of_an_unreviewed_tip, True),
    ("squash, reviewed branch deleted", case_squash_branch_deleted, True),
    ("squash of a tip after the last review, branch deleted",
     case_squash_of_an_unreviewed_tip_branch_deleted, True),
    ("squash after merging main", case_squash_after_merging_main, True),
    ("squash landed, new branch", case_squash_landed, False),
    ("squash landed, name reused", case_squash_landed_same_name, False),
    ("squash of a later tip landed, name reused",
     case_squash_of_a_later_tip_landed_same_name, False),
    ("name reused, nothing landed", case_same_name_recut_and_nothing_landed, True),
    ("squash of unrelated work", case_squash_of_other_work, False),
]


@pytest.mark.parametrize("name,build,refused", TABLE, ids=[t[0] for t in TABLE])
def test_fourth_tree_of_the_work_is_refused(tmp_path, repo, name, build, refused):
    rows, branch = build(repo)
    res = check(tmp_path, repo, rows, branch)
    assert res["ok"] is (not refused), res
    if refused:
        assert res["rounds"] == 4
        assert "nothing sent" in res["problem"]
    else:
        assert res["rounds"] == 1


@pytest.mark.parametrize("name,build,refused", TABLE, ids=[t[0] for t in TABLE])
def test_a_grant_admits_the_fourth_round(tmp_path, repo, monkeypatch, name, build, refused):
    rows, branch = build(repo)
    seen = []
    monkeypatch.setattr(rr, "round_cap_grant",
                        lambda main, b, tip: seen.append((main, b, tip)) or "Q900")
    head = sh(repo, "rev-parse", "HEAD")
    res = rr.cap_check(ledger(tmp_path, rows), repo, repo, branch, head, tree(repo))
    assert res["ok"] is True
    if refused:
        assert res["grant"] == "Q900" and seen == [(repo, branch, head)]
    else:
        assert "grant" not in res and seen == []


# ------------------------------------------------------------------- a commit two branches hold
def shared(root, take=("merge", "-q", "base"), maker_reviewed=True, reviewed_as="feat-x"):
    """`base` makes one repair; feat-x takes it in by `take`, adds its own work and is reviewed;
    HEAD is on `sibling`, which holds the repair and work of its own."""
    sh(root, "checkout", "-q", "-b", "base")
    commit(root, "repair.txt", "r\n")
    rows = [row(root, "base")] if maker_reviewed else []
    sh(root, "checkout", "-q", "-b", "feat-x", "main")
    commit(root, "x.txt", "x\n") if "--no-ff" in take else None
    sh(root, *take)
    commit(root, "x2.txt", "x2\n")
    rows.append(row(root, reviewed_as))
    sh(root, "checkout", "-q", "-b", "sibling", "base")
    commit(root, "s.txt", "s\n")
    return rows


def shared_and_the_maker_went_on(root):
    rows = shared(root)
    sh(root, "checkout", "-q", "base")
    commit(root, "repair2.txt", "r2\n")
    rows.append(row(root, "base"))
    sh(root, "checkout", "-q", "sibling")
    return rows


def shared_and_the_maker_deleted(root):
    rows = shared(root)
    sh(root, "branch", "-q", "-D", "base")
    return rows


def shared_as_a_copy(root):
    """A reviewed branch `copy` made another commit with the repair's patch; feat-x holds that."""
    rows = shared(root)
    sh(root, "checkout", "-q", "-b", "copy", "main")
    commit(root, "c.txt", "c\n")
    sh(root, "cherry-pick", "base")
    copy = row(root, "copy")
    sh(root, "checkout", "-q", "-B", "feat-x", "copy")
    commit(root, "x.txt", "x\n")
    rows = [rows[0], copy, row(root, "feat-x")]
    sh(root, "checkout", "-q", "sibling")
    return rows


SHARED = [
    # (name, build, the branches whose reviews count for `sibling`)
    ("taken in by a merge commit", lambda r: shared(r, ("merge", "-q", "--no-ff", "-m", "m", "base")),
     ["base"]),
    ("taken in by fast-forward", shared, ["base"]),
    ("the reviewed branch made it", shared_and_the_maker_went_on, ["base", "base"]),
    ("its maker has no review", lambda r: shared(r, maker_reviewed=False), ["feat-x"]),
    ("its maker has only a brief's review", lambda r: [
        dict(x, brief={"paths": ["b.md"], "sha": "a"}) if x["branch"] == "base" else x
        for x in shared(r)], ["feat-x"]),
    ("its maker is deleted", shared_and_the_maker_deleted, ["base", "feat-x"]),
    ("the row names no branch", lambda r: shared(r, reviewed_as=None), ["base", None]),
    ("the patch under another sha", shared_as_a_copy, ["base", "copy", "feat-x"]),
]


@pytest.mark.parametrize("name,build,counted", SHARED, ids=[t[0] for t in SHARED])
def test_a_shared_commit_ties_a_review_to_the_branch_that_made_it(tmp_path, repo, name, build,
                                                                  counted):
    """2026-12-28: branches that held one repair used up each other's rounds."""
    rows = build(repo)
    trees = rr.review_rounds(ledger(tmp_path, rows), repo, "sibling",
                             sh(repo, "rev-parse", "HEAD"))
    assert sorted(str(r["branch"]) for r in rows if r["tree"] in trees) == sorted(map(str, counted))


def test_rereviewing_a_reviewed_tree_is_not_a_new_round(tmp_path, repo):
    rows = capped(repo)
    res = check(tmp_path, repo, rows, "feat-x")
    assert res["ok"] is True and res["rounds"] == 3


def test_third_round_is_allowed(tmp_path, repo):
    rows = capped(repo)[:2]
    commit(repo, "f.txt", "v9\n")
    res = check(tmp_path, repo, rows, "feat-x")
    assert res["ok"] is True and res["rounds"] == 3


@pytest.mark.parametrize("extra", [{"waived": True}, {"tree": None}], ids=["waived", "tree-null"])
def test_waived_and_treeless_rows_count_for_nothing(tmp_path, repo, extra):
    rows = [dict(r, **extra) for r in capped(repo)]
    commit(repo, "f.txt", "v3\n")
    res = check(tmp_path, repo, rows, "feat-x")
    assert res["ok"] is True and res["rounds"] == 1


def test_trees_from_every_ledger_are_counted_once(tmp_path, repo):
    rows = capped(repo)
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a.write_text("".join(json.dumps(r) + "\n" for r in rows[:2]))
    b.write_text("".join(json.dumps(r) + "\n" for r in rows[1:]))
    commit(repo, "f.txt", "v3\n")
    head = sh(repo, "rev-parse", "HEAD")
    res = rr.cap_check([a, b], repo, None, "feat-x", head, tree(repo))
    assert res["ok"] is False and res["rounds"] == 4


@pytest.mark.parametrize("bad", ["{not json", "[1, 2]", '"a string"', "7"],
                         ids=["malformed", "list", "string", "number"])
def test_a_ledger_line_that_is_not_a_row_is_skipped(tmp_path, repo, bad):
    """A malformed or non-object line, FIRST in the ledger, is skipped and the rows after it
    still count (mutation 41026106 survivors at _rows lines 114 and 115)."""
    rows = capped(repo)
    p = tmp_path / "ledger.jsonl"
    p.write_text(bad + "\n" + "".join(json.dumps(r) + "\n" for r in rows))
    assert [r["tree"] for r in rr._rows([p])] == [r["tree"] for r in rows]
    commit(repo, "f.txt", "v3\n")
    head = sh(repo, "rev-parse", "HEAD")
    res = rr.cap_check([p], repo, None, "feat-x", head, tree(repo))
    assert res["ok"] is False and res["rounds"] == 4


def test_main_itself_is_not_capped_by_unresolvable_legacy_rows(tmp_path, repo):
    """Real ledger 2026-12-20: 6 legacy rows on branch `main` (dirty-tree reviews from the main
    checkout, no head, a tree no commit carries) would refuse every review run from main.
    The main ref is landed work by definition; only a branch's own name falls back."""
    rows = [{"model": "codex", "tree": "%040x" % (i + 1), "branch": "main"} for i in range(6)]
    commit(repo, "f.txt", "on main\n")
    assert check(tmp_path, repo, rows, "main")["ok"] is True


def test_a_tree_no_commit_carries_counts_by_branch_name(tmp_path, repo):
    rows = [{"model": "codex", "tree": "%040x" % (i + 1), "branch": "feat-x"} for i in range(3)]
    sh(repo, "checkout", "-q", "-b", "feat-x")
    commit(repo, "f.txt", "v\n")
    assert check(tmp_path, repo, rows, "feat-x")["ok"] is False
    sh(repo, "checkout", "-q", "-b", "elsewhere")
    assert check(tmp_path, repo, rows, "elsewhere")["ok"] is True


# ------------------------------------------------------------------- a brief is its own work
A, B = "output/swarm-010126/brief.md", "output/swarm-010226/brief.md"


def brief_row(paths, sha, **extra) -> dict:
    return {"model": "codex", "tree": "%040x" % 7, "branch": "main", "paths": [],
            "brief": {"paths": list(paths), "sha": sha}, **extra}


BRIEF_TABLE = [
    # (name, rows, asked paths, asked text, rounds, ok)
    ("4th text of one path", [brief_row([A], s) for s in "abc"], [A], "d", 4, False),
    ("3rd text", [brief_row([A], s) for s in "ab"], [A], "c", 3, True),
    ("a reviewed text again", [brief_row([A], s) for s in "abc"], [A], "c", 3, True),
    ("two models on one text", [brief_row([A], s) for s in "aabb"], [A], "c", 3, True),
    ("another path starts at 0", [brief_row([A], s) for s in "abc"], [B], "d", 1, True),
    ("one shared path is enough", [brief_row([A, B], s) for s in "abc"], [B], "d", 4, False),
    ("waived rows", [brief_row([A], s, waived=True) for s in "abc"], [A], "d", 1, True),
    ("rows with no brief", [dict(brief_row([A], s), brief=None) for s in "abc"], [A], "d", 1,
     True),
    ("malformed briefs", [dict(brief_row([A], "a"), brief=b) for b in
                          ("x", {"paths": [A]}, {"sha": "b"}, {"paths": A, "sha": "c"})],
     [A], "d", 1, True),
]


@pytest.mark.parametrize("name,rows,paths,sha,rounds,ok", BRIEF_TABLE,
                         ids=[t[0] for t in BRIEF_TABLE])
def test_brief_rounds_are_counted_by_path(tmp_path, name, rows, paths, sha, rounds, ok):
    res = rr.brief_cap_check(ledger(tmp_path, rows), None, paths, sha)
    assert (res["rounds"], res["ok"]) == (rounds, ok)
    if not ok:
        assert f"Brief {paths[0]} at {sha} had 3 review rounds" in res["problem"]
        assert rr.ASK_COMMAND in res["problem"]


def test_a_grant_admits_a_4th_brief_round(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(rr, "round_cap_grant", lambda *a: seen.append(a) or "Q901")
    res = rr.brief_cap_check(ledger(tmp_path, [brief_row([A], s) for s in "abc"]), tmp_path,
                             [A], "d")
    assert res["ok"] is True and res["grant"] == "Q901" and seen == [(tmp_path, A, "d")]


def test_the_brief_question_binds_a_grant_to_its_path_and_text():
    sha = "ab12cd34" * 8
    vals = rr.design_values(A, sha[:8], 3, "Brief")
    q = {"class": rr.GRANT_CLASS, "question": vals["question"]}
    assert rr.question_binds(q, A, sha)
    assert not rr.question_binds(q, B, sha) and not rr.question_binds(q, A, "ff" * 32)


@pytest.mark.parametrize("paths,rounds", [([], 1), (["f.txt"], 4)], ids=["brief only", "with paths"])
def test_a_brief_round_is_not_a_round_of_the_branch(tmp_path, repo, paths, rounds):
    """Swarm 121326 reviewed its brief from another branch's checkout; those rows would cap
    that branch. A row that also reviewed the branch's paths still counts for it."""
    rows = [dict(r, brief={"paths": [A], "sha": "a"}, paths=paths) for r in capped(repo)]
    commit(repo, "f.txt", "v3\n")
    assert check(tmp_path, repo, rows, "feat-x")["rounds"] == rounds


# ------------------------------------------------------------------- the printed question
def printed_command(problem: str) -> str:
    return next(ln.strip() for ln in problem.splitlines() if "decision_write.py add" in ln)


def test_printed_question_parses_with_decision_writes_own_parser(tmp_path, repo):
    rows, branch = case_a(repo)
    cmd = printed_command(check(tmp_path, repo, rows, branch)["problem"])
    argv = shlex.split(cmd)
    i = argv.index("tools/decision_write.py")
    args = dw.parser().parse_args(argv[i + 1:])
    assert args.cmd == "add" and args.owner == "org" and args.cls == rr.GRANT_CLASS
    assert args.cls in dw.CLASSES
    assert args.group in dw.GROUPS
    assert len(args.option) == 3


def test_every_printed_value_goes_in_by_file():
    argv = shlex.split(rr.ASK_COMMAND)
    i = argv.index("tools/decision_write.py") + 2      # past `add`
    fixed = {"--owner": "org", "--class": "round-cap", "--group": "policy"}
    opts = argv[i:]
    for flag, val in zip(opts[::2], opts[1::2]):
        if flag in fixed:
            assert val == fixed[flag]
        else:
            assert val.startswith("$(cat -- <file:") and val.endswith(">)"), (flag, val)


def test_the_question_binds_the_grant_to_this_branch_and_tip(tmp_path, repo):
    rows, branch = case_a(repo)
    head = sh(repo, "rev-parse", "HEAD")
    vals = rr.design_values(branch, head[:8], 3)
    q = {"class": rr.GRANT_CLASS, "question": vals["question"]}
    assert rr.question_binds(q, branch, head)
    assert not rr.question_binds(q, "feat-y", head)
    assert rr.LAND_OPTION_RE.match(vals["option_a"].split(": ", 1)[1])
    assert all(dw.OPTION_RE.match(vals[k]) for k in ("option_a", "option_b", "option_c"))


def test_the_problem_names_every_value_the_command_reads(tmp_path, repo):
    rows, branch = case_a(repo)
    problem = check(tmp_path, repo, rows, branch)["problem"]
    blanks = set(__import__("re").findall(r"<file:(\w+)>", rr.ASK_COMMAND))
    listed = {k for k in blanks if f"  {k}: " in problem}
    assert blanks - listed == {"predict", "predict_reason"}
    assert "predict" in problem and "predict_reason" in problem


# ------------------------------------------------------------------- one definition
def _defines(path: Path, names: set[str]) -> set[str]:
    tree_ = ast.parse(path.read_text(encoding="utf-8"))
    found = set()
    for node in tree_.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            found.add(node.name)
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found |= {t.id for t in targets if isinstance(t, ast.Name) and t.id in names}
    return found


ONE_HOME = {"REVIEW_ROUND_CAP", "review_rounds", "brief_rounds", "brief_key", "counts_toward", "round_cap_grant", "question_binds",
            "GRANT_CLASS"}


@pytest.mark.parametrize("tool", ["codex_verify.py", "land_branch.py"])
def test_a_reader_defines_no_copy_of_the_count(tool):
    """Dispatch and landing read one count; land_branch held its own until 2026-12-21."""
    assert _defines(TOOLS / tool, ONE_HOME) == set()
    assert "import review_rounds" in (TOOLS / tool).read_text(encoding="utf-8")


# ------------------------------------------------------------------- landing reads the same count
@pytest.mark.parametrize("name,build,refused", TABLE, ids=[t[0] for t in TABLE])
def test_landing_counts_what_dispatch_counts(tmp_path, repo, name, build, refused):
    """The table's tip, once reviewed itself: land_branch's rounds and trees are dispatch's."""
    rows, branch = build(repo)
    rows.append(row(repo, branch))
    tools = tmp_path / "main" / "tools"
    tools.mkdir(parents=True)
    [led] = ledger(tmp_path, rows)
    (tools / lb.CROSS_LEDGER).write_text(led.read_text())
    tip = sh(repo, "rev-parse", "HEAD")
    landing = lb.review_round_check(tools, repo, branch, tip, "main")
    dispatch = rr.cap_check([led], repo, None, branch, tip, tree(repo))
    assert (landing["rounds"], landing["trees"]) == (dispatch["rounds"], dispatch["trees"])
    assert landing["rounds"] == (4 if refused else 1)
    assert landing["ok"] is dispatch["ok"] is (not refused)
    if refused:
        assert rr.ASK_COMMAND in landing["problem"]
        assert f"Branch {branch} at {tip[:8]} had 4 review rounds" in landing["problem"]


def test_landing_counts_against_the_main_it_is_given(tmp_path, repo):
    """Landed work is what is on the main being landed onto, not a stale local `main`."""
    rows = capped(repo)
    commit(repo, "f.txt", "v3\n")
    rows.append(row(repo, "feat-x"))
    tip = sh(repo, "rev-parse", "HEAD")
    sh(repo, "update-ref", "refs/remotes/origin/main", tip)
    tools = tmp_path / "main" / "tools"
    tools.mkdir(parents=True)
    [led] = ledger(tmp_path, rows)
    (tools / lb.CROSS_LEDGER).write_text(led.read_text())
    assert lb.review_round_check(tools, repo, "feat-x", tip, "main")["rounds"] == 4
    assert lb.review_round_check(tools, repo, "feat-x", tip, "origin/main")["rounds"] == 0
    assert lb.review_round_check(tools, repo, "feat-x", tip)["rounds"] == 0   # the default


# ------------------------------------------------------------------- a failed git read refuses
def case_shared(root):
    return shared(root), "sibling"


READS = [
    # (name, the git arguments that identify the read, what the refusal names, build)
    ("object listing", ("cat-file", "--batch-all-objects"), "every commit object", case_squash),
    ("commit graph", ("rev-list", "--parents"), "the commit graph", case_squash),
    ("landed commits", ("rev-list", "main"), "the commits on main", case_squash),
    ("the work", ("rev-list", "HEAD", "^main"), "the unlanded commits of", case_squash),
    ("patches on main", ("cherry",), "the patches not on main", case_squash),
    ("main ref", ("rev-parse",), "whether main exists", case_squash),
    ("trees", ("log", "--all"), "the tree of every commit", case_legacy_no_head),
    ("one reviewed line", ("rev-list", "ROW", "^main"), "the unlanded commits of", case_squash),
    ("one combined diff", ("diff",), "the combined diff of", case_squash),
    ("one merge-base", ("merge-base",), "the merge-base of", case_squash),
    ("patch text", ("show",), "the patches of", case_squash),
    ("patch ids", ("patch-id",), "the patch-ids of", case_squash),
    ("local branches", ("for-each-ref",), "the local branches", case_shared),
    ("a branch's reflog", ("reflog",), "the reflog of", case_shared),
]
FAILURES = {
    "nonzero exit": lambda cmd: subprocess.CompletedProcess(cmd, 128, "", "fatal"),
    "timeout": lambda cmd: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 120)),
    "cannot start": lambda cmd: (_ for _ in ()).throw(OSError("no git")),
}


def _fail_read(monkeypatch, root, rows, words, how):
    names = {"HEAD": {sh(root, "rev-parse", "HEAD")}, "ROW": {r.get("head") for r in rows}}
    real, hit = subprocess.run, []

    def fake(cmd, **kw):
        args = list(cmd[1:]) if cmd and cmd[0] == "git" else []
        if args and args[0] == words[0] and all(
                w in args or names.get(w, set()) & set(args) for w in words[1:]):
            hit.append(args)
            return FAILURES[how](cmd)
        return real(cmd, **kw)
    monkeypatch.setattr(rr.subprocess, "run", fake)
    return hit


@pytest.mark.parametrize("how", FAILURES)
@pytest.mark.parametrize("name,words,named,build", READS, ids=[t[0] for t in READS])
def test_a_failed_git_read_refuses_and_names_the_read(tmp_path, repo, monkeypatch, name, words,
                                                      named, build, how):
    """codex-verify.md next item, 2026-12-22: a failed listing let a 4th round through."""
    rows, branch = build(repo)
    head, tip_tree = sh(repo, "rev-parse", "HEAD"), tree(repo)
    tools = tmp_path / "main" / "tools"
    tools.mkdir(parents=True)
    [led] = ledger(tmp_path, rows)
    (tools / lb.CROSS_LEDGER).write_text(led.read_text())
    hit = _fail_read(monkeypatch, repo, rows, words, how)
    res = rr.cap_check([led], repo, None, branch, head, tip_tree)
    assert hit, "the read was never made"
    assert res["ok"] is False and named in res["problem"] and "nothing sent" in res["problem"]
    with pytest.raises(rr.GitReadFailed, match=named):
        lb.review_round_check(tools, repo, branch, head, "main")


def test_a_reviewed_commit_git_has_pruned_is_not_a_failed_read(tmp_path, repo):
    rows = capped(repo, "gone")
    for r in rows:
        r["head"] = "%040x" % 7
    sh(repo, "checkout", "-q", "-b", "other", "main")
    commit(repo, "o.txt", "other\n")
    assert check(tmp_path, repo, rows, "other")["rounds"] == 1


def test_an_unrelated_history_is_not_a_failed_read(tmp_path, repo):
    sh(repo, "checkout", "-q", "--orphan", "island")
    commit(repo, "i.txt", "island\n")
    rows = [row(repo, "island")]
    sh(repo, "checkout", "-q", "-b", "other", "main")
    commit(repo, "o.txt", "other\n")
    assert check(tmp_path, repo, rows, "other")["rounds"] == 1


def test_a_repo_with_no_main_is_not_a_failed_read(tmp_path, repo):
    sh(repo, "branch", "-M", "trunk")
    assert check(tmp_path, repo, [], "trunk")["rounds"] == 1


@pytest.mark.parametrize("how,said", [
    ("nonzero exit", "exit 128"),
    ("timeout", f"timed out after {rr.GIT_TIMEOUT} s or could not start"),
    ("cannot start", f"timed out after {rr.GIT_TIMEOUT} s or could not start"),
])
def test_the_refusal_says_how_the_read_failed(tmp_path, repo, monkeypatch, how, said):
    rows, branch = case_squash(repo)
    _fail_read(monkeypatch, repo, rows, ("cherry",), how)
    assert f"(subcommand cherry: {said})" in check(tmp_path, repo, rows, branch)["problem"]


def test_a_same_name_row_counts_when_git_cannot_say_its_squash_landed(tmp_path, repo):
    """A pruned reviewed commit, and a repo with no main: the branch name alone counts the row."""
    rows = capped(repo)
    commit(repo, "f.txt", "v3\n")
    pruned = "%040x" % 7
    gone = [dict(rows[0], head=pruned)]
    assert check(tmp_path, repo, gone, "feat-x")["rounds"] == 2
    assert rr.Lineage(repo, rows[0]["head"]).squash_landed(pruned) is False
    assert rr.Lineage(repo, rows[0]["head"]).squash_landed(rows[0]["head"]) is False
    sh(repo, "branch", "-M", "main", "trunk")
    assert check(tmp_path, repo, rows, "feat-x")["rounds"] == 4


@pytest.mark.parametrize("build,rounds", [(case_same_name_recut_and_nothing_landed, 4),
                                          (case_shared, 2)], ids=["name reused", "shared commit"])
def test_one_count_makes_no_git_read_twice(tmp_path, repo, monkeypatch, build, rounds):
    rows, branch = build(repo)
    if build is case_shared:                       # a second reviewed line that holds the repair
        sh(repo, "checkout", "-q", "feat-x")
        commit(repo, "x3.txt", "x3\n")
        rows.append(row(repo, "feat-x"))
        sh(repo, "checkout", "-q", branch)
    seen, real = [], rr._run
    monkeypatch.setattr(rr, "_run", lambda root, *a, stdin=None: (
        seen.append((a, stdin)), real(root, *a, stdin=stdin))[1])
    assert check(tmp_path, repo, rows, branch)["rounds"] == rounds
    twice = [a for i, a in enumerate(seen) if a in seen[:i]]
    assert seen and twice == []


# ------------------------------------------------------------------- a folder that is no repo
def _name_only_rows():
    return [{"branch": "feat", "tree": c * 40, "head": None} for c in "ba"]


def test_a_folder_that_is_no_repo_counts_by_name(tmp_path):
    """No repo and no head: git has nothing to read, so the branch name is the whole answer."""
    count = rr.review_rounds(ledger(tmp_path, _name_only_rows()), tmp_path, "feat", None)
    assert count == ["a" * 40, "b" * 40]


@pytest.mark.parametrize("how", FAILURES)
def test_a_failed_read_with_no_head_still_refuses_in_a_repo(tmp_path, repo, monkeypatch, how):
    monkeypatch.setattr(rr.subprocess, "run", lambda cmd, **kw: FAILURES[how](cmd))
    with pytest.raises(rr.GitReadFailed, match="whether main exists"):
        rr.review_rounds(ledger(tmp_path, _name_only_rows()), repo, "feat", None)


def test_a_head_in_a_folder_that_is_no_repo_is_a_failed_read(tmp_path):
    with pytest.raises(rr.GitReadFailed, match="whether main exists"):
        rr.review_rounds(ledger(tmp_path, _name_only_rows()), tmp_path, "feat", "c" * 40)
