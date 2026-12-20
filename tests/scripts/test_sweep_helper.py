"""Tests for tools/sweep.py — the shared sweep helper.

Two memory rules hit their promotion gate on 2026-08-13 naming nearly the same
structural target, and this helper is the single fix for both:

  feedback_guard_must_hard_abort_on_empty_input (4 fires)
      -> an empty path list must ABORT, never print "no matches"
  feedback_sampled_check_needs_a_conservation_anchor (3 fires)
      -> every verdict carries its own denominator; a sampled check is not self-proving

Plus feedback_replace_all_substring_check (3 fires, already promoted): word-boundary
matching is the default, substring is opt-in and labelled.

The 2026-08-13 false-clean is reproduced as a fixture below
(test_empty_path_list_aborts_rather_than_reporting_clean).
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "sweep.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))

import sweep as sweep_mod  # noqa: E402
from sweep import EmptyScopeError, sweep  # noqa: E402


@pytest.fixture
def corpus(tmp_path):
    (tmp_path / "a.md").write_text("the Ace of spades\nplaced second\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("nothing to see\n", encoding="utf-8")
    (tmp_path / "c.py").write_text("# Ace appears here too\n", encoding="utf-8")
    return tmp_path


def run(*args, stdin: str | None = None) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, input=stdin,
    )
    return proc.returncode, json.loads(proc.stdout)


# --- Property 2: an empty scope is an error -------------------------------------------

def test_empty_path_list_aborts_rather_than_reporting_clean():
    """THE fixture. A scan over nothing printed 'no matches' and was read as a result."""
    with pytest.raises(EmptyScopeError):
        sweep([], "anything")


def test_cli_empty_scope_exits_two_and_never_says_clean():
    rc, report = run("--pattern", "anything")
    assert rc == 2
    assert report["status"] == "error"
    assert report["scanned"] == 0
    assert "clean" not in report, "an aborted sweep must not emit a verdict at all"


def test_all_paths_unreadable_is_also_an_empty_scope(tmp_path):
    """A non-empty list that reads zero files is the same defect wearing a disguise."""
    with pytest.raises(EmptyScopeError):
        sweep([tmp_path / "does-not-exist.md"], "x")
    rc, report = run("--pattern", "x", str(tmp_path / "nope.md"))
    assert rc == 2 and report["scanned"] == 0


def test_a_directory_in_the_path_list_does_not_count_as_scanned(corpus):
    result = sweep([corpus, corpus / "a.md"], "Ace")
    assert result["scanned"] == 1, "a directory must not inflate the denominator"
    assert result["given"] == 2
    assert len(result["skipped"]) == 1


# --- Property 3: the denominator travels with the verdict -----------------------------

def test_result_always_reports_its_own_denominator(corpus):
    result = sweep(sorted(corpus.glob("*")), "Ace")
    assert result["scanned"] == 3
    assert result["matched"] == 2
    assert set(result["paths"]) == {str(p) for p in sorted(corpus.glob("*"))}


def test_a_clean_result_still_reports_scanned(corpus):
    result = sweep(sorted(corpus.glob("*")), "zzz_absent_token")
    assert result["clean"] is True
    assert result["scanned"] == 3, "a negative result without a denominator is not a verdict"


# --- Property 4: word boundaries by default -------------------------------------------

def test_word_boundary_is_the_default(corpus):
    """'Ace' must not fire inside 'placed' — the ~190-false-hit shape from 2026-08-12."""
    result = sweep(sorted(corpus.glob("*")), "ace", ignore_case=True)
    hits = [m["text"] for m in result["matches"]]
    assert all("placed" not in h for h in hits)
    assert result["match_mode"] == "word-boundary"


def test_substring_is_opt_in_and_labelled(corpus):
    result = sweep(sorted(corpus.glob("*")), "ace", substring=True, ignore_case=True)
    assert any("placed" in m["text"] for m in result["matches"])
    assert result["match_mode"] == "substring", "the mode must be visible in the output"


def test_regex_mode_is_not_boundary_wrapped(corpus):
    result = sweep(sorted(corpus.glob("*")), r"pl.ced", regex=True)
    assert result["match_count"] == 1 and result["match_mode"] == "regex"


def test_substring_and_regex_together_are_refused(corpus):
    rc, report = run("--pattern", "x", "--substring", "--regex", str(corpus / "a.md"))
    assert rc == 2 and "mutually exclusive" in report["reason"]


# --- The positive control -------------------------------------------------------------

def test_control_failure_makes_a_negative_result_untrusted(corpus):
    """If a token known to be present does not match, the mechanism did not read the files."""
    result = sweep(sorted(corpus.glob("*")), "zzz_absent", control="zzz_also_absent")
    assert result["control_ok"] is False
    assert result["clean"] is False, "no clean verdict without a passing control"


def test_control_success_permits_a_clean_verdict(corpus):
    result = sweep(sorted(corpus.glob("*")), "zzz_absent", control="nothing")
    assert result["control_ok"] is True and result["clean"] is True


def test_cli_control_failure_exits_three(corpus):
    rc, report = run("--pattern", "zzz", "--control", "zzz_also_absent", str(corpus / "a.md"))
    assert rc == 3 and report["control_ok"] is False


# --- CLI plumbing ---------------------------------------------------------------------

def test_cli_reports_matches_with_exit_one(corpus):
    rc, report = run("--pattern", "Ace", str(corpus / "a.md"), str(corpus / "b.md"))
    assert rc == 1
    assert report["scanned"] == 2 and report["matched"] == 1


def test_cli_stdin_paths(corpus):
    paths = "\n".join(str(p) for p in sorted(corpus.glob("*")))
    rc, report = run("--pattern", "Ace", "--stdin-paths", stdin=paths)
    assert rc == 1 and report["scanned"] == 3


def test_binary_suffixes_are_skipped_not_counted(tmp_path):
    (tmp_path / "x.md").write_text("token here\n", encoding="utf-8")
    (tmp_path / "y.pyc").write_bytes(b"\x00\x01token\x02")
    result = sweep([tmp_path / "x.md", tmp_path / "y.pyc"], "token")
    assert result["scanned"] == 1 and result["matched"] == 1


# --- Guard: the helper's own invariants cannot be quietly removed ---------------------

def test_helper_exposes_the_four_properties_by_name():
    """A rename that drops one of these keys silently breaks every caller's verdict."""
    tmp = Path(__file__).parent
    result = sweep([tmp / "test_sweep_helper.py"], "sweep")
    for key in ("scanned", "matched", "paths", "match_mode", "clean", "given"):
        assert key in result, f"{key} missing — callers rely on it to state a denominator"


def test_boundaries_apply_only_at_word_edges(tmp_path):
    """A token ending in punctuation or a space must still be matchable.

    Wrapping both edges unconditionally made `"def "` require a NON-word character after
    the space — i.e. it could never match a function definition, so it silently failed as
    a positive control. Found by dogfooding this helper on its own repo, 2026-08-13.
    """
    f = tmp_path / "m.py"
    f.write_text("def thing():\n    return 1\n", encoding="utf-8")
    assert sweep([f], "def ")["match_count"] == 1
    assert sweep([f], "():")["match_count"] == 1
    # the word-edge case still holds
    assert sweep([f], "thin")["match_count"] == 0


def test_compile_pattern_escapes_regex_metacharacters():
    """A token containing '.' or '(' must not silently widen the match."""
    pat = sweep_mod.compile_pattern("a.c")
    assert pat.search("a.c") and not pat.search("abc")


# --- A file that should have been read and was not (2026-10-13) -----------------------
# A missing or undecodable file used to sit in `skipped` beside the binaries, and the
# sweep reported clean and exited 0 as long as one other file was readable.

def test_a_missing_file_beside_a_readable_one_is_unreadable_and_not_clean(tmp_path):
    good = tmp_path / "a.md"
    good.write_text("nothing here\n", encoding="utf-8")
    result = sweep([good, tmp_path / "gone.md"], "Zorp")
    assert result["scanned"] == 1 and result["skipped"] == []
    assert [u["path"] for u in result["unreadable"]] == [str(tmp_path / "gone.md")]
    assert result["clean"] is False
    rc, report = run("--pattern", "Zorp", str(good), str(tmp_path / "gone.md"))
    assert rc == 3 and report["clean"] is False and len(report["unreadable"]) == 1


def test_an_undecodable_file_is_unreadable(tmp_path):
    good = tmp_path / "a.md"
    good.write_text("nothing here\n", encoding="utf-8")
    bad = tmp_path / "b.md"
    bad.write_bytes(b"\xff\xfe not utf-8 \xff")
    result = sweep([good, bad], "Zorp")
    assert [u["path"] for u in result["unreadable"]] == [str(bad)]
    assert "UnicodeDecodeError" in result["unreadable"][0]["why"]
    assert result["clean"] is False


def test_an_unread_file_does_not_hide_a_match_elsewhere(tmp_path):
    good = tmp_path / "a.md"
    good.write_text("Zorp was here\n", encoding="utf-8")
    rc, report = run("--pattern", "Zorp", str(good), str(tmp_path / "gone.md"))
    assert rc == 1 and report["matched"] == 1 and len(report["unreadable"]) == 1


def test_a_directory_or_binary_is_skipped_and_the_result_stays_clean(tmp_path):
    good = tmp_path / "a.md"
    good.write_text("nothing here\n", encoding="utf-8")
    pic = tmp_path / "p.PNG"
    pic.write_bytes(b"\x89PNG")
    result = sweep([good, tmp_path, pic], "Zorp")
    assert result["unreadable"] == [] and len(result["skipped"]) == 2
    assert result["clean"] is True
    rc, _ = run("--pattern", "Zorp", str(good), str(tmp_path), str(pic))
    assert rc == 0


def test_a_passing_control_does_not_make_an_unread_file_clean(tmp_path):
    good = tmp_path / "a.md"
    good.write_text("def f(): pass\n", encoding="utf-8")
    result = sweep([good, tmp_path / "gone.md"], "Zorp", control="def ")
    assert result["control_ok"] is True and result["clean"] is False


def test_an_all_unread_scope_names_the_files_in_its_error(tmp_path):
    with pytest.raises(EmptyScopeError, match="gone.md"):
        sweep([tmp_path / "gone.md"], "x")


def test_an_empty_path_list_is_refused_before_anything_is_read():
    with pytest.raises(EmptyScopeError, match="received ZERO paths"):
        sweep([], "x")


def test_stdin_is_read_only_when_asked_for(corpus):
    """Without --stdin-paths, text waiting on stdin is not a path list."""
    rc, report = run("--pattern", "Ace", str(corpus / "b.md"), stdin=str(corpus / "a.md") + "\n")
    assert rc == 0 and report["given"] == 1 and report["matched"] == 0


# --- --public / --history: the post-scrub sibling sweep -------------------------------
# feedback_pii_sweep_must_cover_siblings_and_history (7 fires): a scrub checked only the
# file just edited, and a sibling public file still carried the same token.

@pytest.fixture
def git_repo(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
                            "HOME": str(tmp_path), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    git("init", "-q")
    (tmp_path / ".gitignore").write_text("private/\n")
    (tmp_path / "edited.md").write_text("scrubbed: Placeholder Co\n")
    (tmp_path / "sibling.md").write_text("still names Zebracorp here\n")
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "notes.md").write_text("Zebracorp is fine in an ignored file\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    (tmp_path / "untracked.md").write_text("new public file naming Zebracorp\n")
    return tmp_path


def _run_in(cwd, *args):
    proc = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd,
                          capture_output=True, text=True)
    return proc.returncode, json.loads(proc.stdout)


def test_public_scope_finds_the_sibling_and_untracked_files_but_not_ignored_ones(git_repo):
    code, out = _run_in(git_repo, "--pattern", "Zebracorp", "--public")
    hit = sorted(Path(m["file"]).name for m in out["matches"])
    assert code == 1 and hit == ["sibling.md", "untracked.md"]
    assert str(git_repo / "private" / "notes.md") not in out["paths"], "a gitignored file is not public"
    assert str(git_repo / "sibling.md") in out["paths"]


def test_public_scope_clean_after_every_sibling_is_scrubbed(git_repo):
    for f in ("sibling.md", "untracked.md"):
        (git_repo / f).write_text("generic placeholder\n")
    code, out = _run_in(git_repo, "--pattern", "Zebracorp", "--public")
    assert code == 0 and out["scanned"] >= 3


def test_history_covers_every_ref_not_only_the_current_branch(git_repo):
    """The token is committed on a side branch only; `git log -S` without --all misses it."""
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(git_repo),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        subprocess.run(["git", *a], cwd=git_repo, check=True, capture_output=True, env=env)
    git("checkout", "-q", "-b", "side")
    (git_repo / "side.md").write_text("Quokkaware only on a side branch\n")
    git("add", "side.md"); git("commit", "-qm", "side only")
    git("checkout", "-q", "-")
    _, out = _run_in(git_repo, "--pattern", "Quokkaware", "--public", "--history")
    assert [c.split(" ", 2)[2] for c in out["history_commits"]] == ["side only"]


def test_a_tracked_symlink_is_not_read_through(git_repo):
    """Reading through a public link would scan its (possibly gitignored) target."""
    (git_repo / "link.md").symlink_to(git_repo / "private" / "notes.md")
    code, out = _run_in(git_repo, "--pattern", "Zebracorp", "--public")
    assert str(git_repo / "link.md") not in out["paths"]


def test_ignore_case_reaches_the_history_query(git_repo):
    """-i on the tree but not on history would miss a commit with another capitalization."""
    _, out = _run_in(git_repo, "--pattern", "ZEBRACORP", "-i", "--public", "--history")
    assert [c.split(" ", 2)[2] for c in out["history_commits"]] == ["base"]
    _, out = _run_in(git_repo, "--pattern", "ZEBRACORP", "--public", "--history")
    assert out["history_commits"] == [], "without -i the pickaxe stays case-sensitive"


# --- history covers merge commits (round 2c-3 item 8) -----------------------------------
# `git log --all -S` shows no diff for a merge commit, so a token typed only while resolving a
# merge conflict is not listed. The old audit-pii text searched every commit's content.

def _gitter(path):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def git(*a, check=True):
        return subprocess.run(["git", *a], cwd=path, check=check, capture_output=True, text=True, env=env)
    return git


@pytest.fixture
def merge_repo(tmp_path):
    """main and side change the same line; the conflict is resolved by hand into text holding
    the token Quokkaware. Neither parent holds it."""
    git = _gitter(tmp_path)
    git("init", "-q", "-b", "main")
    (tmp_path / "f.txt").write_text("base\nline\n")
    git("add", "f.txt"); git("commit", "-qm", "base")
    git("checkout", "-q", "-b", "side")
    (tmp_path / "f.txt").write_text("base\nside change\n")
    git("commit", "-qam", "side change")
    git("checkout", "-q", "main")
    (tmp_path / "f.txt").write_text("base\nmain change\n")
    git("commit", "-qam", "main change")
    git("merge", "side", check=False)
    (tmp_path / "f.txt").write_text("base\nresolved with Quokkaware here\n")
    git("add", "f.txt"); git("commit", "-qm", "resolve conflict")
    return tmp_path, git


def _subjects(out):
    return [c.split(" ", 2)[2] for c in out["history_commits"]]


def test_plain_pickaxe_misses_a_token_added_only_in_a_merge_resolution(merge_repo):
    """The proof: git log --all -S alone lists nothing, though the merge commit added the token."""
    path, git = merge_repo
    assert git("log", "--all", "--format=%s", "-S", "Quokkaware").stdout == ""
    assert "Quokkaware" in git("show", "--cc", "HEAD").stdout


def test_history_lists_a_merge_that_added_the_token_by_resolving_a_conflict(merge_repo):
    path, _ = merge_repo
    _, out = _run_in(path, "--pattern", "Quokkaware", "--history", str(path / "f.txt"))
    assert _subjects(out) == ["resolve conflict"]


def test_history_does_not_list_a_merge_that_only_brings_a_branch_in(merge_repo):
    path, git = merge_repo
    git("checkout", "-q", "-b", "feature", "main")
    (path / "g.txt").write_text("Zebracorp only on the feature branch\n")
    git("add", "g.txt"); git("commit", "-qm", "feature adds token")
    git("checkout", "-q", "main")
    git("merge", "--no-ff", "-qm", "merge feature", "feature")
    _, out = _run_in(path, "--pattern", "Zebracorp", "--history", str(path / "f.txt"))
    assert _subjects(out) == ["feature adds token"], "the merge itself added nothing"


def test_history_merge_check_honours_ignore_case_and_regex(merge_repo):
    path, _ = merge_repo
    _, out = _run_in(path, "--pattern", "QUOKKAWARE", "-i", "--history", str(path / "f.txt"))
    assert _subjects(out) == ["resolve conflict"]
    _, out = _run_in(path, "--pattern", "QUOKKAWARE", "--history", str(path / "f.txt"))
    assert out["history_commits"] == []
    _, out = _run_in(path, "--pattern", "Quokka[w]are", "--regex", "--history", str(path / "f.txt"))
    assert _subjects(out) == ["resolve conflict"]


def test_history_does_not_list_a_merge_that_only_removed_the_token(merge_repo):
    path, git = merge_repo
    git("checkout", "-q", "-b", "cleanup")
    (path / "f.txt").write_text("base\nclean\n")
    git("commit", "-qam", "remove token")
    git("checkout", "-q", "main")
    git("merge", "--no-ff", "-qm", "merge cleanup", "cleanup")
    _, out = _run_in(path, "--pattern", "Quokkaware", "--history", str(path / "f.txt"))
    assert _subjects(out) == ["remove token", "resolve conflict"]


# ---- mutation survivors of 03f61c3a: sweep.py lines 212 and 236 ----

class _Done:
    returncode = 0

    def __init__(self, out):
        self.stdout = out


def test_merge_added_does_not_read_file_names_of_the_next_file_as_added_lines(monkeypatch):
    """A hunk header sets the width; the next file's `+++ b/<name>` line must not count as an added
    line, so a token that appears only in a file name is not a hit."""
    out = "\n".join([
        "@@COMMIT aaa1111",
        "diff --cc first.txt",
        "--- a/first.txt",
        "+++ b/first.txt",
        "@@@ -1,1 -1,1 +1,1 @@@",
        "  unchanged",
        "diff --cc secretname.txt",
        "--- a/secretname.txt",
        "+++ b/secretname.txt",
        "@@COMMIT bbb2222",
        "diff --cc other.txt",
        "@@@ -1,1 -1,1 +1,2 @@@",
        "++secretname typed in the resolution",
    ])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Done(out))
    assert sweep_mod._merge_added("secretname", False, False) == {"bbb2222"}


def test_history_commits_without_merge_hits_returns_the_pickaxe_result_untouched(monkeypatch):
    calls = []

    def fake_git(*args):
        calls.append(args)
        return ["abc1234 2026-01-01 picked"] if "-S" in args else ["zzz9999 2026-01-02 everything"]
    monkeypatch.setattr(sweep_mod, "_git", fake_git)
    monkeypatch.setattr(sweep_mod, "_merge_added", lambda *a: set())
    assert sweep_mod.history_commits("tok") == ["abc1234 2026-01-01 picked"]
    assert len(calls) == 1, "no second walk of the whole history when no merge added the token"


def test_history_commits_with_a_merge_hit_lists_picked_and_merge_commits_in_log_order(monkeypatch):
    def fake_git(*args):
        if "-S" in args:
            return ["ccc3333 2026-01-03 picked"]
        return ["mmm1111 2026-01-04 merge", "ccc3333 2026-01-03 picked", "ddd4444 2026-01-02 other"]
    monkeypatch.setattr(sweep_mod, "_git", fake_git)
    monkeypatch.setattr(sweep_mod, "_merge_added", lambda *a: {"mmm1111"})
    assert sweep_mod.history_commits("tok") == ["mmm1111 2026-01-04 merge", "ccc3333 2026-01-03 picked"]
