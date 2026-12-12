"""Tests for tools/prior_art.py: which other open branches already change these files.

Every repo is a throwaway git repo with placeholder names. The incident the tool is built
for (D4, orchestration.md 2026-11-17): a branch is cut to change a file that another open
branch has already changed, and nobody is told.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import count_report  # noqa: E402
import prior_art as pa  # noqa: E402

A, B = "tools/alpha.py", "tools/beta.py"
SHARED = "tools/mutation-allow.json"
INDEXES = [SHARED, "docs/tools-reference.md", "docs/hooks.md"]     # a row per tool or hook


@pytest.fixture(autouse=True)
def _no_git_env(monkeypatch):
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)


def git(root, *args, date=None):
    env = dict(os.environ)
    if date:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = date
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args],
                       cwd=str(root), env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def put(root, rel, text):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def change(root, branch, files, date=None, start="main"):
    """Cut `branch` from `start`, commit {path: text} (None deletes), go back to main."""
    git(root, "checkout", "-q", "-b", branch, start)
    for rel, text in files.items():
        if text is None:
            git(root, "rm", "-q", rel)
        else:
            put(root, rel, text)
            git(root, "add", "--", rel)
    git(root, "commit", "-q", "-m", f"change on {branch}", date=date)
    git(root, "checkout", "-q", "main")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for rel in (A, B, "docs/guide.md", SHARED):
        put(root, rel, "".join(f"{rel} line {i}\n" for i in range(9)))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def named(report):
    return {o["branch"]: o["files"] for o in report["overlap"]}


# ------------------------------------------------------------------------- the incident

def test_two_open_branches_on_one_file_the_older_is_named(repo):
    change(repo, "first-try", {A: "first\n"})
    change(repo, "second-try", {A: "second\n"})
    report = pa.overlap(repo, "second-try")
    assert named(report) == {"first-try": [A]}
    assert report["overlap"][0]["commits"] == 1
    assert report["paths"] == [A]
    assert report["branches_checked"] == 1
    assert pa.exit_code(report) == 2


def test_the_branch_need_not_exist_yet_when_paths_are_given(repo):
    change(repo, "first-try", {A: "first\n"})
    report = pa.overlap(repo, "not-cut-yet", [A])
    assert named(report) == {"first-try": [A]}


# ------------------------------------------------------- what counts as a shared file

@pytest.mark.parametrize("theirs, paths, files", [
    ({A: "x\n"}, [A], [A]),
    ({A: None}, [A], [A]),                                       # their deletion
    ({A: "x\n", B: "x\n"}, [B, A], [A, B]),                      # every shared file
    ({A: "x\n", B: "x\n"}, ["tools/"], [A, B]),                  # a directory
    ({A: "x\n"}, ["tools"], [A]),                                # without the slash
    ({A: "x\n"}, ["."], [A]),                                    # the whole repository
    ({A: "x\n"}, ["./tools/../tools/alpha.py"], [A]),            # unnormalized
    ({"new/only_theirs.py": "x\n"}, ["new"], ["new/only_theirs.py"]),
    ({"tools/café x.py": "x\n"}, ["tools/café x.py"], ["tools/café x.py"]),
    ({A: "x\n"}, [B], None),                                     # another file
    ({"tools/alpha.pyx": "x\n"}, [A], None),                     # a name prefix is not a path
    ({SHARED: "{}\n"}, ["tools/"], None),                        # every branch edits it
    ({SHARED: "{}\n"}, [SHARED], [SHARED]),                      # unless asked for by name
    ({SHARED: "{}\n", A: "x\n"}, ["tools/", SHARED], [A, SHARED]),
])
def test_shared_files(repo, theirs, paths, files):
    change(repo, "theirs", theirs)
    report = pa.overlap(repo, "mine", paths)
    assert named(report) == ({"theirs": files} if files else {})
    assert pa.exit_code(report) == (2 if files else 0)


@pytest.mark.parametrize("index", INDEXES)
def test_an_index_file_counts_only_when_named(repo, index):
    """Two branches that each add their own row are not doing the same work."""
    change(repo, "theirs", {index: "their row\n"})
    change(repo, "mine", {index: "my row\n", B: "x\n"})
    report = pa.overlap(repo, "mine")
    assert named(report) == {} and report["not_compared"] == [index]
    report = pa.overlap(repo, "mine", [index])
    assert named(report) == {"theirs": [index]} and report["not_compared"] == []
    git(repo, "checkout", "-q", "-b", "third")
    assert pa.commit_note(repo, [index], 10) == ""


def test_an_index_file_is_left_off_the_row_of_a_real_overlap(repo):
    change(repo, "theirs", {**{i: "row\n" for i in INDEXES}, A: "x\n"})
    git(repo, "checkout", "-q", "-b", "mine")
    assert f"    theirs: {A}\n" in pa.commit_note(repo, [*INDEXES, A], 10)


def test_a_rename_on_their_side_still_counts_for_the_old_name(repo):
    git(repo, "checkout", "-q", "-b", "theirs")
    git(repo, "mv", A, "tools/renamed.py")
    git(repo, "commit", "-q", "-m", "rename")
    git(repo, "checkout", "-q", "main")
    assert named(pa.overlap(repo, "mine", [A])) == {"theirs": [A]}


def test_only_their_own_change_counts_not_what_main_did_since(repo):
    change(repo, "theirs", {B: "x\n"})
    put(repo, A, "main moved\n")
    git(repo, "commit", "-q", "-am", "main moves")
    assert named(pa.overlap(repo, "mine", [A])) == {}


@pytest.mark.parametrize("bad", ["../elsewhere.py", "/elsewhere/x.py", "", ".."])
def test_a_path_outside_the_repository_is_an_error(repo, bad):
    with pytest.raises(pa.CheckError, match="path"):
        pa.overlap(repo, "mine", [bad])


def test_an_absolute_path_in_either_checkout_names_the_same_file(repo, tmp_path):
    change(repo, "theirs", {A: "x\n"})
    wt = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "mine", str(wt))
    for path in (wt / A, repo / A):
        assert named(pa.overlap(wt, "mine", [str(path)])) == {"theirs": [A]}


def test_a_relative_path_is_read_from_the_repository_root_not_from_here(repo, monkeypatch):
    change(repo, "theirs", {A: "x\n"})
    monkeypatch.chdir(repo / "tools")
    assert named(pa.overlap(repo, "mine", [A])) == {"theirs": [A]}


# ---------------------------------------------------------------- which branches count

def test_a_merged_branch_is_not_open_work(repo):
    change(repo, "theirs", {A: "x\n"})
    git(repo, "merge", "-q", "--no-ff", "-m", "land", "theirs")
    report = pa.overlap(repo, "mine", [A])
    assert named(report) == {} and report["branches_checked"] == 0


def test_a_branch_whose_commits_were_picked_onto_main_is_not_open_work(repo):
    change(repo, "theirs", {A: "x\n"})
    put(repo, B, "main moved\n")
    git(repo, "commit", "-q", "-am", "main moves")
    git(repo, "cherry-pick", "theirs")
    assert named(pa.overlap(repo, "mine", [A])) == {}


def test_a_branch_with_one_picked_and_one_open_commit_is_open_work(repo):
    change(repo, "theirs", {A: "x\n"})
    put(repo, B, "main moved\n")
    git(repo, "commit", "-q", "-am", "main moves")
    git(repo, "cherry-pick", "theirs")
    git(repo, "checkout", "-q", "theirs")
    put(repo, A, "y\n")
    git(repo, "commit", "-q", "-am", "more")
    git(repo, "checkout", "-q", "main")
    report = pa.overlap(repo, "mine", [A])
    assert named(report) == {"theirs": [A]}
    assert report["overlap"][0]["commits"] == 1


def test_a_branch_this_one_is_built_on_is_not_named(repo):
    change(repo, "lower", {A: "x\n"})
    change(repo, "upper", {A: "y\n"}, start="lower")
    assert named(pa.overlap(repo, "upper")) == {}
    assert named(pa.overlap(repo, "lower")) == {"upper": [A]}


def test_the_newest_branch_comes_first(repo):
    change(repo, "aaa-old", {A: "1\n"}, date="2026-01-01T00:00:00+00:00")
    change(repo, "zzz-new", {A: "2\n"}, date="2026-03-01T00:00:00+00:00")
    change(repo, "mmm-mid", {A: "3\n"}, date="2026-02-01T00:00:00+00:00")
    report = pa.overlap(repo, "mine", [A])
    assert [o["branch"] for o in report["overlap"]] == ["zzz-new", "mmm-mid", "aaa-old"]


def test_a_tag_of_the_same_name_is_not_read_for_the_branch(repo):
    change(repo, "theirs", {A: "x\n"})
    git(repo, "tag", "theirs", "main")
    git(repo, "tag", "main", "theirs~0")
    assert named(pa.overlap(repo, "mine", [A])) == {"theirs": [A]}


# --------------------------------------------------- could not check is never "no overlap"

def test_a_repo_without_main_is_an_error(repo):
    change(repo, "theirs", {A: "x\n"})
    git(repo, "branch", "-m", "main", "trunk")
    with pytest.raises(pa.CheckError, match="no local branch 'main'"):
        pa.overlap(repo, "mine", [A])


def test_a_branch_that_does_not_exist_needs_paths(repo):
    change(repo, "theirs", {A: "x\n"})
    with pytest.raises(pa.CheckError, match="no branch 'mine'"):
        pa.overlap(repo, "mine")


def test_a_branch_with_no_common_history_is_reported_and_the_rest_are_still_read(repo):
    change(repo, "theirs", {A: "x\n"})
    git(repo, "checkout", "-q", "--orphan", "island")
    git(repo, "commit", "-q", "-m", "island")
    git(repo, "checkout", "-q", "main")
    report = pa.overlap(repo, "mine", [A])
    assert named(report) == {"theirs": [A]}
    assert len(report["errors"]) == 1 and "island" in report["errors"][0]
    assert pa.exit_code(report) == 1


def test_not_a_repository_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    with pytest.raises(pa.CheckError, match="git "):
        pa.overlap(tmp_path, "mine", [A])


def test_git_missing_is_an_error(repo, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(pa.CheckError, match="could not run"):
        pa.overlap(repo, "mine", [A])


@pytest.fixture
def slow_git(tmp_path, monkeypatch):
    """A git that sleeps on `diff`, so the deadline is met inside the branch loop too."""
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    d = tmp_path / "bin"
    d.mkdir()
    (d / "git").write_text('#!/bin/sh\ncase " $* " in *" diff "*) exec sleep 30;; esac\n'
                           f'exec {real} "$@"\n')
    (d / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{d}:{os.environ['PATH']}")


def test_the_time_limit_stops_a_slow_git(repo, slow_git):
    git(repo, "branch", "theirs")
    put(repo, B, "main moved\n")
    git(repo, "commit", "-q", "-am", "main moves")
    git(repo, "branch", "-f", "theirs", "HEAD")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    start = time.monotonic()
    with pytest.raises(pa.CheckError, match="time limit"):
        pa.overlap(repo, "mine", [A], seconds=2)
    assert time.monotonic() - start < 15


def test_a_spent_limit_stops_before_the_next_git_call(repo):
    with pytest.raises(pa.CheckError, match="time limit"):
        pa.overlap(repo, "mine", [A], seconds=0)


# ---------------------------------------------------------------------- the commit note

def on(repo, branch):
    git(repo, "checkout", "-q", branch)


def test_note_names_the_branch_and_the_file(repo):
    change(repo, "first-try", {A: "x\n", B: "x\n"})
    git(repo, "checkout", "-q", "-b", "second-try")
    note = pa.commit_note(repo, [A, "docs/guide.md"], 10)
    assert "NOTE (commit proceeds)" in note
    assert f"    first-try: {A}\n" in note
    assert B not in note and "second-try:" not in note and "guide.md" not in note
    assert note.startswith("\n") and note.endswith("\n")
    assert "more branch(es)" not in note


def test_note_is_given_once_per_file(repo):
    change(repo, "first-try", {A: "x\n", B: "x\n"})
    change(repo, "second-try", {A: "y\n"})
    on(repo, "second-try")
    assert pa.commit_note(repo, [A], 10) == ""
    note = pa.commit_note(repo, [A, B], 10)
    assert f"    first-try: {B}\n" in note


def test_note_is_empty_when_nothing_overlaps(repo):
    change(repo, "theirs", {A: "x\n"})
    git(repo, "checkout", "-q", "-b", "mine")
    assert pa.commit_note(repo, ["docs/guide.md"], 10) == ""
    assert pa.commit_note(repo, [], 10) == ""


def test_note_in_a_repo_with_one_branch_is_empty_even_before_the_first_commit(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    assert pa.commit_note(tmp_path, [A], 10) == ""


def test_note_is_empty_when_the_only_branch_is_not_main(repo):
    git(repo, "branch", "-m", "main", "trunk")
    assert pa.commit_note(repo, [A], 10) == ""


def test_note_is_empty_when_no_file_is_new_even_if_a_branch_cannot_be_compared(repo):
    git(repo, "checkout", "-q", "--orphan", "island")
    git(repo, "commit", "-q", "-m", "island")
    git(repo, "checkout", "-q", "-f", "main")
    change(repo, "mine", {A: "x\n"})
    on(repo, "mine")
    assert pa.commit_note(repo, [A], 10) == ""


def test_note_on_a_detached_head_says_it_did_not_check(repo):
    change(repo, "theirs", {A: "x\n"})
    git(repo, "checkout", "-q", "--detach")
    with pytest.raises(pa.CheckError, match="detached"):
        pa.commit_note(repo, [A], 10)


def test_note_reports_a_branch_it_could_not_compare(repo):
    git(repo, "checkout", "-q", "--orphan", "island")
    git(repo, "commit", "-q", "-m", "island")
    git(repo, "checkout", "-q", "-f", "main")
    git(repo, "checkout", "-q", "-b", "mine")
    note = pa.commit_note(repo, [A], 10)
    assert "could not be compared" in note and "island" in note
    assert len(note.strip().splitlines()) == 1


def test_note_length_is_capped_and_says_what_it_left_out(repo):
    many = {f"tools/f{i:02d}_{'n' * 80}.py": "x\n" for i in range(9)}
    for i in range(pa.MAX_BRANCHES + 3):
        change(repo, f"b{i:02d}", many)
    git(repo, "checkout", "-q", "-b", "mine")
    note = pa.commit_note(repo, sorted(many), 30)
    rows = [ln for ln in note.splitlines() if ln.startswith("    b")]
    assert len(rows) == pa.MAX_BRANCHES
    assert all(f"(+{9 - pa.MAX_FILES} more)" in ln for ln in rows)
    assert f"{pa.MAX_BRANCHES + 3} other open branch(es)" in note
    assert "3 more branch(es)" in note
    assert "tools/prior_art.py overlap --branch mine" in note


def test_note_prints_no_control_characters_from_a_file_name(repo):
    bad = "tools/a\nNOTE: fake\x1b[31m.py"
    change(repo, "theirs", {bad: "x\n"})
    git(repo, "checkout", "-q", "-b", "mine")
    note = pa.commit_note(repo, [bad], 10)
    assert "\x1b" not in note and "\nNOTE: fake" not in note and "theirs" in note


# --------------------------------------------------------------------------------- CLI

def cli(root, *args):
    """-I leaves the script's folder off sys.path, so the tool has to add it itself."""
    return subprocess.run([sys.executable, "-I", str(TOOLS / "prior_art.py"), *args,
                           "--repo-root", str(root)], capture_output=True, text=True)


def test_cli_reports_the_overlap_and_its_denominator(repo):
    change(repo, "first-try", {A: "x\n"})
    change(repo, "second-try", {A: "y\n", SHARED: "{}\n"})
    git(repo, "branch", "landed", "main")
    r = cli(repo, "overlap", "--branch", "second-try")
    assert r.returncode == 2, r.stderr
    assert f"first-try: {A} (1 commit(s) not in main)" in r.stdout
    assert "second-try: 2 path(s)" in r.stdout
    assert count_report.format_line("other local branches", 2, 1,
                                    {"already in main or in this branch": 1}) in r.stdout
    assert f"not compared: {SHARED}" in r.stdout


def test_cli_json_and_clean_exit(repo):
    change(repo, "first-try", {A: "x\n"})
    r = cli(repo, "overlap", "--branch", "mine", "--json", "--paths", B)
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["overlap"] == [] and d["branches_checked"] == 1 and d["paths"] == [B]
    r = cli(repo, "overlap", "--branch", "mine", "--paths", B)
    assert "no other open branch" in r.stdout


@pytest.mark.parametrize("args", [["overlap", "--branch", "gone"], ["overlap"], [],
                                  ["overlap", "--branch", "mine", "--paths", "../x"]])
def test_cli_exits_1_never_2_when_it_could_not_check(repo, args):
    change(repo, "theirs", {A: "x\n"})
    r = cli(repo, *args) if args else subprocess.run(
        [sys.executable, str(TOOLS / "prior_art.py")], capture_output=True, text=True)
    assert r.returncode == 1
    assert "could not check" in r.stderr


def test_cli_prints_a_branch_it_could_not_compare(repo):
    git(repo, "checkout", "-q", "--orphan", "island")
    git(repo, "commit", "-q", "-m", "island")
    r = cli(repo, "overlap", "--branch", "mine", "--paths", A)
    assert r.returncode == 1
    assert "could not compare island" in r.stdout
    assert "no other open branch" not in r.stdout


def test_the_cli_writes_nothing(repo):
    change(repo, "first-try", {A: "x\n"})
    before = git(repo, "status", "--porcelain", "--ignored")
    cli(repo, "overlap", "--branch", "mine", "--paths", A)
    assert git(repo, "status", "--porcelain", "--ignored") == before
