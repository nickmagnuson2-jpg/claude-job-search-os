#!/usr/bin/env python3
"""L78 (owner-approved 2026-11-29, swarm 112926b S8): a clean /audit-pii record cannot rest on
"the token is already public" while another open branch is removing that token.

Origin: on 2026-11-28 a section added new instances of a token and recorded a clean pass with
a KEEP verdict because the token was already on main, while a sibling branch was removing it
from the repo (S5-8bb98d.md L14; ORG-67-f68688.md Org mistakes 8). The rule lived in the
skill as prose; here it is a check in the recorder: `record` refuses when a token it is told
was kept (--keep-public; --accept is not checked, 2026-12-02) is net-removed by another branch
not merged into main AND this tip adds instances against main. The refusal lists the lines this change ADDS apart
from the instances it only CARRIES.

Token fixtures are invented and never real: this file is a public artifact.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "tools" / "audit_pii_record.py"
sys.path.insert(0, str(ROOT / "tools"))
import audit_pii_record as apr  # noqa: E402

TOKEN = "Quorblex"


def _git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _commit(repo, rel, text, msg="c"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    """main carries the token in docs/a.md; `remover` deletes it; `feat` is this change."""
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "t")
    (r / ".gitignore").write_text("tools/.*\n")
    _commit(r, "docs/a.md", f"intro\nsee {TOKEN} here\n")
    _git(r, "checkout", "-qb", "remover")
    _commit(r, "docs/a.md", "intro\nsee the example here\n", "remove the token")
    _git(r, "checkout", "-q", "main")
    _git(r, "checkout", "-qb", "feat")
    return r


def _record(repo, *extra):
    tip = _git(repo, "rev-parse", "HEAD")
    p = subprocess.run([sys.executable, str(RECORD), "--repo-root", str(repo), "record",
                        "--tip", tip, *extra], capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout.strip().splitlines()[-1])


def _ledger(repo):
    f = repo / apr.LEDGER
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def test_refuses_keep_on_a_token_another_branch_removes_when_this_tip_adds_it(repo):
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    (c,) = out["conflicts"]
    assert c["token"] == TOKEN and c["removed_by"] == ["remover"]
    assert c["added"] == [f"docs/b.md:1: new line about {TOKEN}"]
    assert c["carried"] == 1                   # docs/a.md's instance, only carried
    assert _ledger(repo) == [], "a refused pass must write no record"


# --- --accept is an ordinary-word verdict, not "already public" (L2 fix unit, 2026-12-02) -------
# An --accept says "this word is not the private name", not "this token is already on main", so a
# branch removing the token does not undo it. The removal check runs on --keep-public only.

def test_an_accept_on_a_token_another_branch_removes_records(repo):
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")          # `remover` removes it
    code, out = _record(repo, "--accept", f"docs/b.md:{TOKEN}")
    assert code == 0 and out["status"] == "ok", out
    (row,) = _ledger(repo)
    assert row["accepted"] == [f"docs/b.md:{TOKEN}"] and row["keep_public"] == []
    assert row["removal_check"] == "no kept tokens"


def test_a_keep_public_beside_an_accept_is_still_refused(repo):
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\nthe Plinth word\n")
    code, out = _record(repo, "--accept", "docs/b.md:Plinth",
                        "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    assert [c["token"] for c in out["conflicts"]] == [TOKEN]
    assert _ledger(repo) == []


def test_the_same_token_as_accept_and_keep_public_is_still_refused(repo):
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--accept", f"docs/b.md:{TOKEN}",
                        "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    assert _ledger(repo) == []


def test_an_accept_at_a_tip_on_main_is_still_refused(repo):
    """keep_at_tip_on_main (r9 F2, ORG 23 ruling b) still covers ACCEPT entries."""
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--accept", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_at_tip_on_main", out
    assert _ledger(repo) == []


def test_match_is_word_bounded_and_case_insensitive(repo):
    _commit(repo, "docs/b.md", f"the {TOKEN.lower()} again\nand {TOKEN}ish is another word\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1, out
    assert out["conflicts"][0]["added"] == [f"docs/b.md:1: the {TOKEN.lower()} again"]


def test_records_when_this_tip_only_carries_the_token(repo):
    _commit(repo, "docs/c.md", "unrelated\n")
    code, out = _record(repo, "--keep-public", f"docs/a.md:{TOKEN}")
    assert code == 0, out
    (row,) = _ledger(repo)
    assert row["keep_public"] == [f"docs/a.md:{TOKEN}"]


def test_records_when_no_open_branch_removes_the_token(repo):
    _git(repo, "branch", "-D", "remover")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    assert _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")[0] == 0


def test_a_remover_already_merged_into_main_does_not_count(repo):
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "land remover", "remover")
    _git(repo, "checkout", "-q", "feat")
    _git(repo, "merge", "-q", "--no-ff", "-m", "sync", "main")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    assert _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")[0] == 0


def test_a_branch_that_contains_this_tip_is_not_another_branch(repo):
    _git(repo, "branch", "-D", "remover")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    _git(repo, "checkout", "-qb", "stacked")          # stacked on feat, removes nothing
    assert _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")[0] == 0


def test_a_branch_that_moves_the_token_is_not_removing_it(repo):
    _git(repo, "branch", "-D", "remover")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-qb", "mover")
    (repo / "docs" / "a.md").write_text("intro\n")
    _commit(repo, "docs/z.md", f"moved: {TOKEN}\n", "move")
    _git(repo, "checkout", "-q", "feat")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    assert _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")[0] == 0


def test_malformed_keep_entry_is_refused(repo):
    code, out = _record(repo, "--keep-public", "no-colon-here")
    assert code == 2 and out["code"] == "bad_entry", out


def test_the_row_says_whether_the_removal_check_ran(repo):
    _commit(repo, "docs/c.md", "unrelated\n")
    assert _record(repo, "--keep-public", f"docs/a.md:{TOKEN}")[0] == 0
    assert _record(repo)[0] == 0
    assert [r["removal_check"] for r in _ledger(repo)] == ["ran", "no kept tokens"]


def test_no_main_ref_records_and_says_the_check_did_not_run(repo):
    _git(repo, "branch", "-m", "main", "trunk")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    assert _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")[0] == 0
    assert _ledger(repo)[-1]["removal_check"] == "not run: no main ref"


# --- Fable r1 F2 (P1, 2026-11-29): an edited line that already carried the token is carried --

def test_editing_a_line_that_already_carries_the_token_is_not_an_addition(repo):
    _commit(repo, "docs/a.md", f"intro, edited\nsee {TOKEN} here, reflowed\n")
    code, out = _record(repo, "--keep-public", f"docs/a.md:{TOKEN}")
    assert code == 0, out


def test_an_edit_plus_a_new_line_lists_only_the_new_line(repo):
    _commit(repo, "docs/a.md", f"intro\nsee {TOKEN} here, reflowed\n")
    _commit(repo, "docs/b.md", f"brand new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    (c,) = out["conflicts"]
    assert c["added"] == [f"docs/b.md:1: brand new line about {TOKEN}"]
    assert c["carried"] == 1


# --- Fable r2 F3 (P1, 2026-11-29): a removed carried line cancels only an EDIT of itself ----

def test_moving_the_token_to_a_new_line_in_another_file_is_an_addition(repo):
    _commit(repo, "docs/a.md", "intro\nsee the example here\n")      # carried line removed
    _commit(repo, "docs/b.md", f"brand new line about {TOKEN}\n")    # new line elsewhere
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    assert out["conflicts"][0]["added"] == [f"docs/b.md:1: brand new line about {TOKEN}"]


def test_an_unrelated_new_line_in_the_same_file_is_an_addition(repo):
    _commit(repo, "docs/a.md", f"intro\n{TOKEN} launched a different product line today\n")
    code, out = _record(repo, "--keep-public", f"docs/a.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out


# --- mutation survivors, job A 2026-11-29 (S8): each test below kills one or more ----------

def test_diff_lines_raises_when_git_diff_fails(repo):
    with pytest.raises(apr.LedgerError):
        apr._diff_lines(repo, "main...no-such-ref")


def test_a_token_in_a_file_path_is_not_an_instance(repo):
    """Diff headers (`diff --git`, `--- a/`, `+++ b/`) name paths; a remover that only edits a
    file whose NAME holds the token removes no instance of it."""
    _git(repo, "branch", "-D", "remover")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, f"docs/{TOKEN}-notes.md", "one\n")
    _git(repo, "checkout", "-qb", "pathonly")
    _commit(repo, f"docs/{TOKEN}-notes.md", "two\n")
    _git(repo, "checkout", "-q", "feat")
    _git(repo, "merge", "-q", "--no-ff", "-m", "sync", "main")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 0, out


def test_net_added_stops_pairing_when_added_lines_run_out():
    pat = apr._token_re(TOKEN)
    rows = [("-", "a.md", 0, f"old {TOKEN} one"), ("-", "a.md", 0, f"old {TOKEN} two"),
            ("+", "a.md", 1, f"old {TOKEN} one, edited")]
    assert apr._net_added(rows, pat) == []


def test_open_branches_raises_without_a_main_ref(repo):
    _git(repo, "branch", "-m", "main", "trunk")
    with pytest.raises(apr.LedgerError):
        apr._open_branches(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_branch_stacked_on_this_tip_is_not_counted_as_a_remover(repo):
    _git(repo, "branch", "-D", "remover")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    _git(repo, "checkout", "-qb", "stacked")
    # later work on top of this tip drops every instance, so against main it net-removes one
    (repo / "docs" / "b.md").write_text("new line about the example\n")
    _commit(repo, "docs/a.md", "intro\nsee the example here\n", "later work drops it")
    _git(repo, "checkout", "-q", "feat")
    assert _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")[0] == 0


def test_no_tokens_returns_an_empty_list_without_reading_git(repo):
    _git(repo, "branch", "-m", "main", "trunk")          # a diff against main would fail
    assert apr.keep_conflicts(repo, _git(repo, "rev-parse", "HEAD"), []) == []


def test_tokens_this_tip_does_not_add_never_list_branches(repo, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("branches listed although nothing was added")
    monkeypatch.setattr(apr, "_open_branches", boom)
    assert apr.keep_conflicts(repo, _git(repo, "rev-parse", "HEAD"), [TOKEN]) == []


def test_a_failed_removal_check_exits_2_and_records_nothing(repo, monkeypatch, capsys):
    def fail(*a, **k):
        raise apr.LedgerError("git diff main...x failed")
    monkeypatch.setattr(apr, "keep_conflicts", fail)
    monkeypatch.setattr(apr, "resolve_main", lambda root: Path(root))
    tip = _git(repo, "rev-parse", "HEAD")
    rc = apr.main(["--repo-root", str(repo), "record", "--tip", tip,
                   "--keep-public", f"docs/a.md:{TOKEN}"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 2 and out["code"] == "removal_check_failed"
    assert _ledger(repo) == []


# --- A remover whose patch already landed on main under another sha (2026-11-30, ORG 02) ------
# infra-c's only commit was on main as a rebased copy (4d5ea3de), yet the ancestry check kept
# counting infra-c as a remover, so every record keeping its token was refused for a day.
# _open_branches now skips a branch whose commits `git cherry main <branch>` marks all "-".

def _land_copy_of(repo, branch_commit):
    """Cherry-pick `branch_commit` onto a main that has moved on: the same patch under a new
    sha (on an unmoved main the pick reproduces the identical commit)."""
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/other.md", "unrelated\n", "main moves on")
    _git(repo, "cherry-pick", branch_commit)
    _git(repo, "checkout", "-q", "feat")


def test_a_remover_whose_patch_landed_as_a_rebased_copy_does_not_count(repo):
    rm = _git(repo, "rev-parse", "remover")
    _land_copy_of(repo, rm)
    assert _git(repo, "rev-parse", "main") != rm         # landed under a new sha
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 0, out
    assert apr._open_branches(repo, _git(repo, "rev-parse", "HEAD")) == []


def test_a_partly_landed_remover_still_counts(repo):
    """One of the remover's two removal commits landed; the other did not."""
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/c.md", f"also {TOKEN}\n", "second carrier")
    _git(repo, "checkout", "-q", "-B", "remover2")
    first = _commit(repo, "docs/a.md", "intro\nsee the example here\n", "remove a")
    _commit(repo, "docs/c.md", "also the example\n", "remove c")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "cherry-pick", first)
    _git(repo, "checkout", "-q", "-B", "feat")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    assert "remover2" in out["conflicts"][0]["removed_by"]


def test_a_failed_patch_check_fails_closed(repo, monkeypatch):
    real = apr._run_git

    def no_cherry(root, *args):
        return (128, "") if args and args[0] == "cherry" else real(root, *args)
    _commit(repo, "docs/b.md", "feat work\n")      # feat must not be an ancestor of remover
    monkeypatch.setattr(apr, "_run_git", no_cherry)
    with pytest.raises(apr.LedgerError):
        apr._open_branches(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_merge_only_remover_still_counts(repo):
    """r8 F2 (ruled P0 by ORG 23, 2026-12-01): `git cherry` omits merge commits, so a branch
    whose only commits over main are merges prints nothing. An evil merge that drops the
    token in its resolution must still count as a remover (landing-rehearsal-1122-r3 has this
    shape on the real repo: 2 merges, 0 other commits)."""
    _git(repo, "branch", "-D", "remover")                # isolate the merge-only branch
    _git(repo, "checkout", "-q", "-b", "evil", "main")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/other.md", "unrelated\n", "main moves on")
    _git(repo, "checkout", "-q", "evil")
    _git(repo, "merge", "-q", "--no-ff", "--no-commit", "main")
    (repo / "docs/a.md").write_text("intro\nsee the example here\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "merge main (resolution drops the token)")
    assert _git(repo, "cherry", "main", "evil") == ""     # the shape: cherry sees nothing
    assert _git(repo, "rev-list", "--count", "--no-merges", "main..evil") == "0"
    _git(repo, "checkout", "-q", "-B", "feat", "main")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    assert out["conflicts"][0]["removed_by"] == ["evil"]
    assert _ledger(repo) == []


# --- Fable r9 (round 2), ORG 23 rulings 2026-12-01 ----------------------------------------------

def test_a_landed_commit_beside_a_token_dropping_merge_still_counts(repo):
    """r9 F1 (P0): the branch's one non-merge commit landed on main as a rebased copy, and a
    sync merge on the branch dropped the token in its resolution. `git cherry` prints "- A"
    (it omits the merge), yet main...branch still removes the token."""
    _git(repo, "branch", "-D", "remover")
    _git(repo, "checkout", "-q", "-b", "x", "main")
    a = _commit(repo, "docs/x.md", "x work\n", "A")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/other.md", "unrelated\n", "main moves on")
    _git(repo, "checkout", "-q", "x")
    _git(repo, "merge", "-q", "--no-ff", "--no-commit", "main")
    (repo / "docs/a.md").write_text("intro\nsee the example here\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "sync merge (resolution drops the token)")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "cherry-pick", a)                         # A lands as A', the merge does not
    cherry = _git(repo, "cherry", "main", "x").splitlines()
    assert cherry and all(ln.startswith("-") for ln in cherry), cherry   # the shape
    assert _git(repo, "rev-list", "--count", "--merges", "main..x") == "1"
    _git(repo, "checkout", "-q", "-B", "feat", "main")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_under_removal", out
    assert out["conflicts"][0]["removed_by"] == ["x"]
    assert _ledger(repo) == []


def test_keep_public_at_a_tip_on_main_is_refused(repo):
    """r9 F2 (P0): at a tip that is main's HEAD or an ancestor of main, main...tip is empty,
    so the removal check is vacuous. A KEEP there is refused, never recorded as checked."""
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")      # `remover` still removes it
    code, out = _record(repo, "--keep-public", f"docs/b.md:{TOKEN}")
    assert code == 1 and out["code"] == "keep_at_tip_on_main", out
    assert "branch" in out["message"]
    assert _ledger(repo) == []


def test_a_git_failure_looking_up_main_records_nothing(repo, monkeypatch, capsys):
    """r9 F3: exit 1 from rev-parse --verify means no main ref; any other exit (128) is a
    git failure, which must exit 2 with nothing recorded, not skip the check."""
    real = apr._run_git

    def broken(root, *args):
        return (128, "") if args[:2] == ("rev-parse", "--verify") else real(root, *args)
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    monkeypatch.setattr(apr, "_run_git", broken)
    monkeypatch.setattr(apr, "resolve_main", lambda root: Path(root))
    rc = apr.main(["--repo-root", str(repo), "record", "--tip", _git(repo, "rev-parse", "HEAD"),
                   "--keep-public", f"docs/b.md:{TOKEN}"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 2 and out["code"] == "removal_check_failed", out
    assert _ledger(repo) == []


# --- Mutation survivors on fdece57f's new git calls (2026-12-01, ORG 23 OK) ----------------------

def _record_in_process(repo, monkeypatch, capsys, fail_args, stdout=""):
    """Record a KEEP in-process with every git call whose leading args match `fail_args`
    exiting 128 and printing `stdout`; returns (exit code, output json)."""
    real = apr._run_git

    def broken(root, *args):
        return (128, stdout) if args[:len(fail_args)] == fail_args else real(root, *args)
    monkeypatch.setattr(apr, "_run_git", broken)
    monkeypatch.setattr(apr, "resolve_main", lambda root: Path(root))
    rc = apr.main(["--repo-root", str(repo), "record", "--tip", _git(repo, "rev-parse", "HEAD"),
                   "--keep-public", f"docs/b.md:{TOKEN}"])
    return rc, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_a_failed_merge_count_fails_closed(repo, monkeypatch, capsys):
    """_patch_landed's `git rev-list --count --merges` failing must not be read as 0 merges."""
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    # stdout "0": a run that ignored the exit code would read 0 merges and go on, so the
    # assertion (not a crash on int("")) is what catches it.
    rc, out = _record_in_process(repo, monkeypatch, capsys, ("rev-list", "--count", "--merges"),
                                 stdout="0")
    assert rc == 2 and out["code"] == "removal_check_failed", out
    assert _ledger(repo) == []


def test_a_failed_tip_on_main_check_fails_closed(repo, monkeypatch, capsys):
    """`git merge-base --is-ancestor <tip> main` exiting 128 is a git failure, not 'not on
    main', so the record exits 2 with nothing written. The test deletes `remover` first, so no
    conflict is found and the tip-on-main check is reached. Its fail_args match every
    `merge-base --is-ancestor <tip> ...` call, so _open_branches' call for `feat` also exits
    128 and `feat` is read as another open branch; `feat` adds the token rather than removing
    it, so that does not change the outcome. The test kills the mutant that drops the
    `on_main not in (0, 1)` raise."""
    _commit(repo, "docs/b.md", f"new line about {TOKEN}\n")
    _git(repo, "branch", "-D", "remover")              # no conflict, so the check is reached
    tip = _git(repo, "rev-parse", "HEAD")
    rc, out = _record_in_process(repo, monkeypatch, capsys,
                                 ("merge-base", "--is-ancestor", tip))
    assert rc == 2 and out["code"] == "removal_check_failed", out
    assert _ledger(repo) == []
