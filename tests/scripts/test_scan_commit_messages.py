"""Tests for tools/scan_commit_messages.py.

Each test builds a throwaway repo with its own fixture denylist and points the scanner at
it with --repo-root, so no test reads the real (gitignored) denylist and none can skip when
it is absent. The tokens are invented (Zorpcorp, Harbor, Quillfen); none is a real entity.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "scan_commit_messages.py"

sys.path.insert(0, str(REPO_ROOT / "tools"))
import scan_commit_messages as scm  # noqa: E402


def _env():
    e = {k: v for k, v in os.environ.items()
         if not k.startswith("GIT_") and not k.startswith("PII_")}
    e.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
              "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
              "PYTHONIOENCODING": "utf-8"})
    return e


def _git(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, env=_env(), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _commit(repo, message):
    p = repo / "note.md"
    p.write_text(p.read_text() + "x\n" if p.exists() else "x\n")
    _git(repo, "add", "--", "note.md")
    _git(repo, "commit", "-q", "--no-verify", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _run(repo, *args):
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(repo), *args],
                       env=_env(), capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("tools/.pii-denylist*.txt\n")
    (root / "tools" / ".pii-denylist.txt").write_text("Zorpcorp\n")
    (root / "tools" / ".pii-denylist-ambiguous.txt").write_text("Harbor\n")
    (root / "tools" / ".pii-denylist-targetwords.txt").write_text("Quillfen\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--no-verify", "-m", "seed")
    # The seed is "pushed": it sits under the destination remote's refs.
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


def test_a_denylisted_token_in_an_unpushed_message_blocks_with_its_sha(repo):
    bad = _commit(repo, "fix: the case Zorpcorp hit")
    rc, out, err = _run(repo)
    assert rc == 2
    report = json.loads(out)
    assert report["hits"] == [{"sha": bad, "tokens": ["Zorpcorp"]}]
    assert report["clean"] is False
    assert bad[:8] in err and "Zorpcorp" in err
    assert "scope: commit messages scanned, range HEAD --not --remotes=origin | population 1 | included 1 | excluded: none" in err


def test_a_token_in_the_body_after_a_blank_line_blocks(repo):
    _commit(repo, "fix: a case\n\nThe replay matched\n\nZorpcorp twice.")
    rc, out, _ = _run(repo)
    assert rc == 2 and json.loads(out)["hits"][0]["tokens"] == ["Zorpcorp"]


def test_only_the_offending_commit_is_named(repo):
    clean = _commit(repo, "fix: describe by kind")
    bad = _commit(repo, "fix: Zorpcorp case")
    rc, out, _ = _run(repo)
    report = json.loads(out)
    assert rc == 2 and report["scanned"] == 2
    assert [h["sha"] for h in report["hits"]] == [bad]
    assert clean not in out.split('"hits"')[1]


def test_a_clean_range_passes(repo):
    _commit(repo, "fix: describe the case by kind")
    _commit(repo, "test: a second clean message")
    rc, out, err = _run(repo)
    report = json.loads(out)
    assert rc == 0, err
    assert report["clean"] is True and report["hits"] == [] and report["scanned"] == 2
    assert "commit messages scanned" in err and "| population 2 | included 2 |" in err


def test_a_pushed_commit_is_not_rescanned(repo):
    _commit(repo, "fix: Zorpcorp case")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _commit(repo, "fix: clean")
    rc, out, _ = _run(repo)
    assert rc == 0 and json.loads(out)["scanned"] == 1


def test_a_commit_only_on_another_remote_is_still_scanned(repo):
    """A private mirror's ref does not mean the destination remote has the commit."""
    bad = _commit(repo, "fix: Zorpcorp case")
    _git(repo, "update-ref", "refs/remotes/mirror/main", "HEAD")
    rc, out, _ = _run(repo)
    assert rc == 2 and json.loads(out)["hits"][0]["sha"] == bad


def test_all_remotes_subtracts_every_remote_only_when_asked(repo):
    _commit(repo, "fix: Zorpcorp case")
    _git(repo, "update-ref", "refs/remotes/mirror/main", "HEAD")
    rc, out, err = _run(repo, "--all-remotes")
    assert rc == 0 and json.loads(out)["scanned"] == 0
    assert "--not --remotes " in err and "--remotes=" not in err


def test_the_remote_flag_names_the_destination(repo):
    bad = _commit(repo, "fix: Zorpcorp case")
    _git(repo, "update-ref", "refs/remotes/mirror/main", "HEAD")
    rc, _, _ = _run(repo, "--remote", "mirror")
    assert rc == 0
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    rc, out, _ = _run(repo, "--remote", "nowhere")
    assert rc == 2 and bad in out


def test_an_explicit_base_sets_the_range(repo):
    seed = _git(repo, "rev-parse", "HEAD")
    first = _commit(repo, "fix: Zorpcorp case")
    _commit(repo, "fix: clean")
    rc, out, err = _run(repo, "--base", first)
    assert rc == 0 and json.loads(out)["scanned"] == 1
    assert f"{first}..HEAD" in err
    # origin now has everything, so the default range is empty; --base must override it.
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert _run(repo)[0] == 0
    rc, out, _ = _run(repo, "--base", seed)
    assert rc == 2 and json.loads(out)["scanned"] == 2


def test_an_empty_range_passes_and_says_so(repo):
    rc, out, err = _run(repo, "--base", "HEAD")
    assert rc == 0
    assert json.loads(out)["scanned"] == 0
    assert "scope: commit messages scanned, range HEAD..HEAD (empty) | population 0 | included 0" in err


@pytest.mark.parametrize("flag", ["--base", "--tip"])
def test_a_rev_that_does_not_resolve_fails(repo, flag):
    rc, out, err = _run(repo, flag, "no-such-ref")
    assert rc == 1
    assert json.loads(out)["clean"] is False
    assert "no-such-ref" in err


def test_a_rev_that_looks_like_an_option_fails_not_reads_as_one(repo):
    """`--all` as a bare rev-list argument would select every ref; the ^{commit} suffix
    in resolve_commit makes it a bad rev instead."""
    rc, _, err = _run(repo, "--base=--all")
    assert rc == 1 and "--all" in err


def test_a_missing_denylist_fails_closed(repo):
    _commit(repo, "fix: clean")
    (repo / "tools" / ".pii-denylist.txt").unlink()
    rc, out, err = _run(repo)
    assert rc == 1
    assert json.loads(out)["clean"] is False
    assert "gen_pii_denylist" in err


def test_an_empty_denylist_fails_closed(repo):
    _commit(repo, "fix: clean")
    (repo / "tools" / ".pii-denylist.txt").write_text("# only a comment\n\n")
    rc, _, err = _run(repo)
    assert rc == 1 and "empty" in err


def test_the_warn_tiers_warn_and_pass(repo):
    sha = _commit(repo, "fix: Harbor and Quillfen cases")
    rc, out, err = _run(repo)
    report = json.loads(out)
    assert rc == 0
    assert report["warned"] == [{"sha": sha, "tokens": ["Harbor", "Quillfen"]}]
    assert sha[:8] in err and "Harbor" in err


def test_a_token_inside_a_longer_word_does_not_block(repo):
    _commit(repo, "fix: the Zorpcorps plural is another word")
    rc, _, _ = _run(repo)
    assert rc == 0


def test_messages_out_is_written_on_a_hit_too(repo, tmp_path):
    bad = _commit(repo, "fix: Zorpcorp case")
    out_file = tmp_path / "msgs.txt"
    rc, _, _ = _run(repo, "--messages-out", str(out_file))
    assert rc == 2
    assert out_file.read_text() == f"--- {bad}\nfix: Zorpcorp case\n\n"


def test_a_usage_error_exits_1_not_the_hit_code(repo):
    rc, out, _ = _run(repo, "--no-such-flag")
    assert rc == 1 and json.loads(out)["clean"] is False


def test_a_non_commit_object_is_refused_by_the_reader(repo):
    tree = _git(repo, "rev-parse", "HEAD^{tree}")
    with pytest.raises(scm.ScanError):
        scm.read_messages(repo, [tree])


def test_messages_out_writes_every_message_for_the_semantic_pass(repo, tmp_path):
    a = _commit(repo, "fix: first\n\nbody line")
    b = _commit(repo, "fix: second")
    out_file = tmp_path / "msgs.txt"
    rc, out, _ = _run(repo, "--messages-out", str(out_file))
    assert rc == 0
    text = out_file.read_text()
    assert f"--- {a}\nfix: first\n\nbody line" in text
    assert f"--- {b}\nfix: second" in text
    assert "messages" not in json.loads(out)


def test_scan_range_works_as_a_library_call(repo):
    """The importable contract another tool relies on (the pre-push wiring is a separate
    branch; this test does not claim any push runs it)."""
    bad = _commit(repo, "fix: Zorpcorp case")
    result = scm.scan_range(repo)
    assert result["hits"] == [{"sha": bad, "tokens": ["Zorpcorp"]}]
    assert result["messages"][0]["sha"] == bad
    with pytest.raises(scm.ScanError):
        scm.scan_range(repo, tip="no-such-ref")


def test_a_message_with_a_newline_pattern_like_a_cat_file_header_reads_whole(repo):
    tricky = "fix: one\n\nabc123 commit 99\n--- deadbeef\nZorpcorp at the end"
    bad = _commit(repo, tricky)
    rc, out, _ = _run(repo)
    assert rc == 2 and json.loads(out)["hits"][0]["sha"] == bad
    assert scm.read_messages(repo, [bad])[0][1].rstrip("\n") == tricky


def test_an_annotated_tag_tip_resolves_to_its_commit(repo):
    sha = _commit(repo, "fix: clean")
    _git(repo, "tag", "-a", "-m", "a tag", "v1")
    assert _git(repo, "rev-parse", "v1") != sha          # the tag object is not the commit
    rc, out, _ = _run(repo, "--tip", "v1")
    assert rc == 0 and json.loads(out)["tip"] == sha


def test_the_tool_imports_as_a_package_from_the_repo_root():
    """`import tools.scan_commit_messages` from the repo root, PYTHONPATH unset: the
    module's own sys.path insert is what lets it import check_public_pii."""
    env = {k: v for k, v in _env().items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", "import tools.scan_commit_messages"],
                       cwd=REPO_ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_an_empty_sha_list_starts_no_git_process(monkeypatch, repo):
    def no_git(*_a, **_k):
        raise AssertionError("git called for an empty list")
    monkeypatch.setattr(scm, "_git", no_git)
    assert scm.read_messages(repo, []) == []


def test_the_default_range_names_the_destination_remote(repo):
    _commit(repo, "fix: clean")
    rc, out, err = _run(repo)
    assert rc == 0
    assert json.loads(out)["range"] == "HEAD --not --remotes=origin"
    assert "--remotes=origin" in err


def test_help_exits_0():
    r = subprocess.run([sys.executable, str(SCRIPT), "--help"], env=_env(),
                       capture_output=True, text=True)
    assert r.returncode == 0 and "--messages-out" in r.stdout


def test_main_returns_0_on_a_clean_range(repo, capsys):
    _commit(repo, "fix: clean")
    assert scm.main(["--repo-root", str(repo)]) == 0


def test_messages_out_inside_the_checkout_and_not_ignored_is_refused(repo):
    _commit(repo, "fix: clean")
    target = repo / "msgs.txt"
    rc, out, err = _run(repo, "--messages-out", str(target))
    assert rc == 1 and json.loads(out)["clean"] is False
    assert "not ignored" in err
    assert not target.exists()


def test_messages_out_at_an_ignored_path_inside_the_checkout_is_allowed(repo):
    sha = _commit(repo, "fix: clean")
    with open(repo / ".gitignore", "a") as fh:
        fh.write("*.msgs\n")
    target = repo / "audit.msgs"
    rc, _, err = _run(repo, "--messages-out", str(target))
    assert rc == 0, err
    assert target.read_text().startswith(f"--- {sha}\n")


def test_an_unwritable_messages_out_exits_1_with_the_report(repo, tmp_path):
    _commit(repo, "fix: clean")
    rc, out, err = _run(repo, "--messages-out", str(tmp_path / "no-such-dir" / "m.txt"))
    report = json.loads(out)
    assert rc == 1
    assert report["scanned"] == 1 and report["clean"] is False
    assert "could not write" in report["error"] and "Traceback" not in err
    assert "BLOCKED: could not write --messages-out" in err


def test_an_unwritable_messages_out_still_reports_a_hit_as_2(repo, tmp_path):
    bad = _commit(repo, "fix: Zorpcorp case")
    rc, out, _ = _run(repo, "--messages-out", str(tmp_path / "no-such-dir" / "m.txt"))
    assert rc == 2 and json.loads(out)["hits"][0]["sha"] == bad


def test_messages_out_inside_the_git_dir_is_allowed(repo):
    """git reports .git/ as not inside the work tree (rc 0, "false"); nothing there is
    committed, so the refusal must read the answer, not only the exit code."""
    _commit(repo, "fix: clean")
    target = repo / ".git" / "audit-msgs.txt"
    rc, _, err = _run(repo, "--messages-out", str(target))
    assert rc == 0, err
    assert target.exists()


def test_messages_out_expands_a_tilde(repo, tmp_path):
    sha = _commit(repo, "fix: clean")
    home = tmp_path / "home"
    home.mkdir()
    env = {**_env(), "HOME": str(home)}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(repo),
                        "--messages-out", "~/m.txt"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (home / "m.txt").read_text().startswith(f"--- {sha}\n")


# --- the landing description is the merge commit's message (items b0407c2116b0, 2598b9ba29e0) ---

def _describe(repo, branch, text):
    p = repo / "output" / "landing-descriptions" / f"{branch}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def branch(repo):
    _git(repo, "checkout", "-q", "-b", "fix-1")
    _commit(repo, "fix: a case")
    return repo


def test_a_token_in_the_landing_description_blocks(branch):
    _describe(branch, "fix-1", "A title\n\nThe case Zorpcorp hit.\n")
    rc, out, err = _run(branch)
    assert rc == 2
    report = json.loads(out)
    assert report["hits"] == [{"sha": "landing description fix-1", "tokens": ["Zorpcorp"]}]
    assert report["landing_description"] == "output/landing-descriptions/fix-1.md"
    assert report["scanned"] == 1          # the count stays the number of commits
    assert "BLOCKED: landing description fix-1 names Zorpcorp" in err


def test_the_landing_description_reaches_the_semantic_pass(branch, tmp_path):
    _describe(branch, "fix-1", "A title\n\nIt covers 12 rows.\n")
    target = tmp_path / "m.txt"
    rc, _, err = _run(branch, "--messages-out", str(target))
    assert rc == 0
    assert "--- landing description fix-1\nA title\n\nIt covers 12 rows.\n" in target.read_text()
    assert "landing description scanned: output/landing-descriptions/fix-1.md" in err


def test_a_warn_word_in_the_landing_description_warns(branch):
    _describe(branch, "fix-1", "Harbor\n")
    rc, out, err = _run(branch)
    assert rc == 0
    assert json.loads(out)["warned"] == [{"sha": "landing description fix-1", "tokens": ["Harbor"]}]
    assert "landing description fix-1: ordinary words" in err


def test_no_landing_description_is_said_not_silent(branch):
    _describe(branch, "other", "Zorpcorp\n")
    rc, out, err = _run(branch)
    assert rc == 0 and json.loads(out)["landing_description"] is None
    assert "landing description: none at output/landing-descriptions/fix-1.md" in err


def test_a_linked_worktree_reads_the_main_checkouts_description(branch, tmp_path):
    _describe(branch, "wt-1", "Zorpcorp\n")
    wt = tmp_path / "wt"
    _git(branch, "worktree", "add", "-q", "-b", "wt-1", str(wt))
    rc, out, _ = _run(wt)
    assert rc == 2 and json.loads(out)["hits"][0]["sha"] == "landing description wt-1"


def test_a_named_tip_reads_that_branchs_description(branch):
    _git(branch, "checkout", "-q", "main")
    _describe(branch, "fix-1", "Zorpcorp\n")
    assert _run(branch)[0] == 0
    assert _run(branch, "--tip", "fix-1")[0] == 2


def test_a_detached_head_has_no_landing_description(branch):
    _describe(branch, "HEAD", "Zorpcorp\n")
    _git(branch, "checkout", "-q", "--detach")
    rc, out, err = _run(branch)
    assert rc == 0 and json.loads(out)["landing_description"] is None
    assert "landing description: none, HEAD is not a branch" in err


def test_an_unreadable_landing_description_fails_closed(branch):
    _describe(branch, "fix-1", "x").write_bytes(b"\xff\xfe\xff")
    rc, out, _ = _run(branch)
    assert rc == 1 and json.loads(out)["clean"] is False


def test_the_description_folder_is_the_one_land_branch_publishes_from():
    import land_branch
    assert scm.DESC_DIR == land_branch.DESC_DIR.as_posix()
