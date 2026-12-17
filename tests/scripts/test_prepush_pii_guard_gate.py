#!/usr/bin/env python3
"""Gate-behaviour tests for prepush_pii_guard.py — the last line before a PUBLIC push.

WHY THIS FILE EXISTS. The first corpus-wide mutation sweep (2026-08-26) measured this
tool at **38 survivors of 63 mutants, 60%**, on 5 tests. It is the highest-consequence
number in the corpus: this guard is the last automated check before code leaves the
machine for a public repo, and a leak is irreversible once pushed. Among the survivors:

  - `if found:` inverted           -> the guard NEVER blocks. Suite stays green.
  - `return 1` -> `return None`    -> sys.exit(None) is exit 0. Blocked becomes allowed.
  - every BLOCKED / clean / override message deletable, with nothing failing.
  - the whole `PUSH_PII_OVERRIDE` branch, untested in either direction.
  - the no-denylist path, untested (it failed open then; it blocks since 2026-12-11).
  - all four path filters in tracked_public_files and public_blobs_at.

The existing test file covers the 2026-07-07 regression (committed-blob vs working-tree
scan) and covers it well. It does not cover the gate's DECISION at all.

The rule these tests follow: for a gate, **the exit code is the behaviour**. Every test
pins the exit code, and separately pins the message the operator has to act on -- a block
with no explanation of what to fix is barely better than no block, because the next move
is to override it.

Token fixtures are invented (`Zorptech`, `Pat Zorp`) and never real, per the public-repo
PII rule -- this file is itself a public artifact.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[2] / "tools" / "prepush_pii_guard.py"
ZERO_SHA = "0" * 40
FIXTURE_DENYLIST = "# fixture\nZorptech\nPat Zorp\n"


def _git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, check=check)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    dl = tmp_path / "tools" / ".pii-denylist.txt"
    dl.parent.mkdir(parents=True, exist_ok=True)
    dl.write_text(FIXTURE_DENYLIST, encoding="utf-8")
    return tmp_path


def commit(repo, rel, content):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    _git(repo, "add", "-f", rel)
    _git(repo, "commit", "-q", "-m", f"add {rel}")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _record_pushed(repo, stdin):
    """This file pins the DETERMINISTIC scan's decision. Since 2026-11-05 a push also
    needs a clean /audit-pii record for each pushed tree (tested in
    test_prepush_audit_record.py), so record one for every pushed sha first."""
    import json
    ledger = repo / "tools" / ".audit-pii-ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    for line in stdin.splitlines():
        parts = line.split()
        if len(parts) >= 2 and set(parts[1]) != {"0"}:
            tree = _git(repo, "rev-parse", f"{parts[1]}^{{tree}}", check=False).stdout.strip()
            with ledger.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "audit", "verdict": "clean", "tree": tree,
                                    "tip": parts[1]}) + "\n")


def run(repo, stdin="", env=None, args=()):
    _record_pushed(repo, stdin)
    return subprocess.run(
        [sys.executable, str(GUARD), *args], input=stdin, capture_output=True, text=True,
        cwd=str(repo), env={**os.environ, **(env or {})})


def push_line(sha):
    return f"refs/heads/main {sha} refs/heads/main {ZERO_SHA}\n"


# --- 1. the decision itself -------------------------------------------------

def test_a_hit_blocks_with_a_nonzero_exit(repo):
    """`if found:` inverted, or `return 1` turned into `return None`, both leave the
    suite green and the gate open. Exit 0 from this tool means the push proceeds."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1, f"a denylist hit MUST block the push; got {r.returncode}"


def test_the_block_names_the_file_and_the_token(repo):
    """A block with no detail sends the operator straight to the override flag."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert "framework/leak.md" in r.stderr
    assert "Pat Zorp" in r.stderr
    assert "BLOCKED" in r.stderr


def test_the_block_says_how_to_fix_it_and_how_to_override(repo):
    """The remediation text is deletable with the suite green. It is the difference
    between a gate people fix and a gate people disable."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert "placeholder" in r.stderr.lower()
    assert "PUSH_PII_OVERRIDE=1" in r.stderr
    assert "/audit-pii" in r.stderr, "the semantic pass is the half this tool cannot do"


def test_every_offending_file_is_reported_not_just_the_first(repo):
    """Fixing one and re-pushing into a second block is how a gate loses its reader."""
    commit(repo, "framework/a.md", "Contact: Pat Zorp\n")
    sha = commit(repo, "docs/b.md", "Vendor: Zorptech\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1
    assert "framework/a.md" in r.stderr and "docs/b.md" in r.stderr


def test_every_token_in_one_file_is_reported(repo):
    sha = commit(repo, "framework/leak.md", "Pat Zorp works at Zorptech\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1
    assert "Pat Zorp" in r.stderr and "Zorptech" in r.stderr


def test_a_clean_push_exits_zero_and_says_what_it_checked(repo):
    """`(N tokens)` is the denominator. A clean report that does not say how much it
    knew about is the shape of a scan that checked nothing."""
    sha = commit(repo, "framework/ok.md", "Vendor: Acme (placeholder)\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 0, r.stderr
    assert "clean" in r.stderr
    assert "2 tokens" in r.stderr, "the token count is the denominator of the claim"
    assert "/audit-pii" in r.stderr, "clean here is not clean overall; say so"


# --- 2. the override, in both directions ------------------------------------

def test_the_override_allows_the_push(repo):
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha), env={"PUSH_PII_OVERRIDE": "1"})
    assert r.returncode == 0, "an explicit override must allow the push"


def test_the_override_announces_itself_before_listing_hits(repo):
    """Two separate lines, two separate mutants: the banner saying an override is in
    effect, and the per-file list. Losing the banner leaves a list of hits above a
    successful push with nothing saying why it was allowed."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha), env={"PUSH_PII_OVERRIDE": "1"})
    assert "PUSH_PII_OVERRIDE=1" in r.stderr
    assert "allowing" in r.stderr.lower()


def test_the_override_still_names_every_hit_it_waved_through(repo):
    """Silent override is indistinguishable from a clean scan in a terminal scrollback,
    and this is the one path where real PII is knowingly shipped."""
    sha = commit(repo, "framework/leak.md", "Pat Zorp at Zorptech\n")
    r = run(repo, push_line(sha), env={"PUSH_PII_OVERRIDE": "1"})
    assert "overridden" in r.stderr.lower()
    assert "framework/leak.md" in r.stderr
    assert "Pat Zorp" in r.stderr and "Zorptech" in r.stderr


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "2", "TRUE"])
def test_only_the_exact_value_1_overrides(repo, value):
    """A loose truthiness check here means a stray PUSH_PII_OVERRIDE=0 in a shell
    profile disables the gate permanently and invisibly."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha), env={"PUSH_PII_OVERRIDE": value})
    assert r.returncode == 1, f"PUSH_PII_OVERRIDE={value!r} must NOT disable the gate"


def test_the_override_does_not_rescue_a_clean_run_into_a_block(repo):
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    r = run(repo, push_line(sha), env={"PUSH_PII_OVERRIDE": "1"})
    assert r.returncode == 0
    assert "overridden" not in r.stderr.lower(), "nothing was overridden; do not say so"


# --- 3. the denylist ---------------------------------------------------------

# Every spelling of "this denylist holds no tokens". None means the file is absent.
NO_TOKENS = {
    "missing": None,
    "empty": "",
    "comments-only": "# nothing\n\n",
    "blank-lines": "\n  \n\t\n",
}


def _set_denylist(repo, content):
    dl = repo / "tools" / ".pii-denylist.txt"
    dl.unlink() if content is None else dl.write_text(content, encoding="utf-8")


@pytest.mark.parametrize("content", NO_TOKENS.values(), ids=NO_TOKENS.keys())
@pytest.mark.parametrize("pushed", [True, False], ids=["push", "manual-run"])
def test_no_denylist_tokens_blocks_and_names_the_regenerate_command(repo, content, pushed):
    """Fails CLOSED. It used to warn and skip, so the push went out with no deterministic
    scan at all. The file is clean on purpose: the block is for the missing list."""
    _set_denylist(repo, content)
    sha = commit(repo, "framework/fine.md", "nothing here\n")
    r = run(repo, push_line(sha) if pushed else "")
    assert r.returncode == 1, r.stderr
    assert "BLOCKED" in r.stderr and "no denylist tokens" in r.stderr
    assert str(repo.resolve() / "tools" / ".pii-denylist.txt") in r.stderr, "name the file read"
    assert ("python3 tools/gen_pii_denylist.py --repo-root "
            f"{repo.resolve()}") in r.stderr, "name the fix, not just the problem"
    assert "scan clean" not in r.stderr


def test_a_fork_with_no_contacts_can_clear_the_block_as_the_message_says(repo):
    """A fresh clone has no data/, so the generator writes 0 tokens and regenerating alone
    never clears the block. Follow the printed steps with the real generator."""
    _set_denylist(repo, None)
    sha = commit(repo, "framework/fine.md", "nothing here\n")
    gen = [sys.executable, str(GUARD.parent / "gen_pii_denylist.py"), "--repo-root", str(repo)]
    subprocess.run(gen, check=True, capture_output=True)
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "tools/.pii-manual-additions.txt" in r.stderr, r.stderr
    assert "[block]" in r.stderr
    with (repo / "tools" / ".pii-manual-additions.txt").open("a", encoding="utf-8") as f:
        f.write("Pat Zorp\n")          # [block] is the template's last section
    subprocess.run(gen, check=True, capture_output=True)
    r = run(repo, push_line(sha))
    assert r.returncode == 0 and "scan clean (1 tokens)" in r.stderr, r.stderr


def test_a_missing_denylist_passes_only_with_the_override(repo):
    _set_denylist(repo, None)
    sha = commit(repo, "framework/fine.md", "nothing here\n")
    r = run(repo, push_line(sha), env={"PUSH_PII_OVERRIDE": "1"})
    assert r.returncode == 0, r.stderr
    assert "UNSCANNED" in r.stderr and "scan clean" not in r.stderr


def test_a_deletion_only_push_passes_with_no_denylist(repo):
    """Nothing is sent, so nothing needs a scan: a branch deletion is never refused."""
    _set_denylist(repo, None)
    commit(repo, "README.md", "x\n")
    r = run(repo, f"refs/heads/gone {ZERO_SHA} refs/heads/gone {'ab' * 20}\n")
    assert r.returncode == 0, r.stderr
    assert "BLOCKED" not in r.stderr and "scan clean" not in r.stderr


def test_a_linked_worktree_without_lists_scans_with_the_main_checkouts(repo, tmp_path):
    """F6 / process gap #5: the push from a worktree with no lists used to print `no
    denylist` and skip the scan."""
    commit(repo, "README.md", "x\n")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(wt))
    assert not (wt / "tools" / ".pii-denylist.txt").exists()
    sha = commit(wt, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(wt, push_line(sha))
    assert r.returncode == 1, r.stderr
    assert "no denylist" not in r.stderr


def test_a_clean_push_from_a_linked_worktree_passes(repo, tmp_path):
    """A worktree has no lists of its own and reads the main checkout's, so failing closed
    must not refuse it."""
    commit(repo, "README.md", "x\n")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(wt))
    sha = commit(wt, "framework/fine.md", "nothing here\n")
    r = run(wt, push_line(sha))
    assert r.returncode == 0, r.stderr
    assert "scan clean" in r.stderr


def test_a_worktree_push_with_no_main_denylist_names_the_main_checkout(repo, tmp_path):
    """The regenerate command must write where the guard reads: the main checkout."""
    commit(repo, "README.md", "x\n")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(wt))
    _set_denylist(repo, None)
    sha = commit(wt, "framework/fine.md", "nothing here\n")
    r = run(wt, push_line(sha))
    assert r.returncode == 1, r.stderr
    assert f"--repo-root {repo.resolve()}" in r.stderr


def test_a_worktree_user_can_clear_the_block_as_the_message_says(repo, tmp_path):
    """The generator reads the main checkout's manual additions. The message must name that
    file: an edit to a file of the same name in the worktree never clears the block."""
    commit(repo, "README.md", "x\n")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(wt))
    _set_denylist(repo, None)
    sha = commit(wt, "framework/fine.md", "nothing here\n")
    gen = [sys.executable, str(GUARD.parent / "gen_pii_denylist.py"), "--repo-root", str(repo)]
    subprocess.run(gen, check=True, capture_output=True)
    r = run(wt, push_line(sha))
    assert r.returncode == 1, r.stderr
    named = re.search(r"under \[block\] in (\S+\.txt)", r.stderr)
    assert named, r.stderr
    # A relative path resolves against the worktree, where the user is standing.
    with (wt / named.group(1)).open("a", encoding="utf-8") as f:
        f.write("Pat Zorp\n")          # [block] is the template's last section
    subprocess.run(gen, check=True, capture_output=True)
    r = run(wt, push_line(sha))
    assert r.returncode == 0 and "scan clean (1 tokens)" in r.stderr, r.stderr


# --- 4. what gets scanned ----------------------------------------------------

def test_an_ignored_untracked_file_is_never_in_the_pushed_tree(repo):
    """This is how data/ and output/ are actually protected, and it is worth pinning
    because it is NOT the is_gitignored() call that does it.

    `git check-ignore` reports a TRACKED path as not-ignored, and both scan sources
    (ls-tree, ls-files) yield only tracked paths -- so that filter can never fire. What
    keeps ignored content out of the scan is that it is not in the tree at all. Verified
    empirically 2026-08-26; the two is_gitignored branches are allowlisted as dead with
    that reason rather than papered over with a test that passes for another reason.
    """
    commit(repo, ".gitignore", "framework/ignored.md\n")
    (repo / "framework").mkdir(exist_ok=True)
    (repo / "framework" / "ignored.md").write_text("Contact: Pat Zorp\n", encoding="utf-8")
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    names = _git(repo, "ls-tree", "-r", "--name-only", sha).stdout.split()
    assert "framework/ignored.md" not in names, "an ignored file must not enter the tree"
    r = run(repo, push_line(sha))
    assert r.returncode == 0


def test_a_force_added_ignored_file_IS_scanned(repo):
    """The consequence of the above, stated so nobody relies on the filter: `git add -f`
    makes an ignored path tracked, git then stops calling it ignored, and it is scanned
    like any other public file. That is the SAFE direction -- it ships, so it is scanned
    -- but it is the opposite of what the is_gitignored() line implies."""
    commit(repo, ".gitignore", "framework/ignored.md\n")
    sha = commit(repo, "framework/ignored.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1, "force-added means tracked means public means scanned"


def test_binary_files_are_skipped(repo):
    """A png whose bytes happen to decode into a token is a false positive that costs
    real trust in the gate. Binary means a NUL byte in the blob (review 322.F2)."""
    sha = commit(repo, "docs/img.png", "\x00Zorptech\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 0, "binary content (a NUL byte) is not scanned as text"


# --- 5. the pre-push stdin protocol -----------------------------------------

def test_every_pushed_sha_is_scanned_not_only_the_first(repo):
    """`git push` with several refs sends several lines. Scanning only one leaves the
    others unchecked while the run still reports clean."""
    clean_sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    dirty_sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(clean_sha) + push_line(dirty_sha))
    assert r.returncode == 1, "a later ref carrying PII must still block"


def test_a_deletion_only_push_is_allowed_without_a_worktree_fallback(repo):
    """All-zero shas mean nothing is being added. Falling back to the working-tree scan
    here would block a branch deletion on PII that is not being pushed at all."""
    commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(ZERO_SHA))
    assert r.returncode == 0


def test_malformed_stdin_lines_do_not_crash_the_guard(repo):
    """A guard that crashes blocks every push. It must survive junk on stdin."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, "garbage\n\n" + push_line(sha) + "one-field\n")
    assert r.returncode == 1, "the valid line must still be scanned"
    assert "Traceback" not in r.stderr


def test_an_empty_pipe_falls_back_to_the_working_tree(repo):
    """Manual invocation. The fallback is what makes this runnable by hand before a
    commit, and it must actually scan something."""
    commit(repo, "framework/ok.md", "Vendor: Acme\n")
    (repo / "framework" / "leak.md").write_text("Contact: Pat Zorp\n", encoding="utf-8")
    _git(repo, "add", "-f", "framework/leak.md")
    r = run(repo, "")
    assert r.returncode == 1, "the worktree fallback must scan tracked public files"


# --- 6. the working-tree fallback filters the same way -----------------------
#
# The fallback is a SECOND implementation of the same filtering (tracked_public_files
# vs public_blobs_at). Both had every filter branch surviving, and a filter that only
# works on one of the two paths is a filter you cannot reason about.

def test_the_fallback_skips_binary_paths(repo):
    """Binary extensions only. A committed data/ file ships and IS scanned (review 313;
    see test_a_force_added_file_under_data_is_scanned_in_a_manual_run)."""
    commit(repo, "framework/ok.md", "Vendor: Acme\n")
    commit(repo, "docs/img.png", "\x00Pat Zorp\n")
    r = run(repo, "")
    assert r.returncode == 0, "binary content (a NUL byte) is not scanned"


def test_the_fallback_still_blocks_a_real_public_hit(repo):
    """The counterpart, so the filters above cannot be satisfied by scanning nothing."""
    commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    r = run(repo, "")
    assert r.returncode == 1
    assert "framework/leak.md" in r.stderr


def test_a_tracked_file_missing_from_disk_does_not_crash_the_fallback(repo):
    """`git ls-files` lists what is tracked, not what is present. A deleted-but-tracked
    file must be skipped, not read."""
    commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    commit(repo, "framework/gone.md", "Vendor: Acme\n")
    (repo / "framework" / "gone.md").unlink()
    r = run(repo, "")
    assert r.returncode == 1, "the surviving file is still scanned"
    assert "Traceback" not in r.stderr


# --- 7. fail-closed, and says why (Nick, 2026-10-13; was fail-open) -----------

def test_an_infrastructure_failure_blocks_the_push_and_says_why(repo):
    """A scan that could not run has not shown the push is clean. With git absent,
    every subprocess call raises."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    empty_bin = repo / "emptybin"
    empty_bin.mkdir()
    r = run(repo, push_line(sha), env={"PATH": str(empty_bin)})
    assert r.returncode == 1, "a guard that could not run must block the push"
    assert "could not scan this push" in r.stderr


# --- 8. a terminal is not a hook ---------------------------------------------

def test_a_tty_stdin_ignores_the_pipe_and_scans_the_working_tree(repo):
    """`sys.stdin.isatty()` is how a human run is told apart from a hook run.

    Distinguishing the two needs a real terminal, so this opens a pty. The setup is
    deliberately asymmetric -- the pushed commit is CLEAN and the working tree is DIRTY
    -- because that is the only arrangement where the two branches give different exit
    codes. Feed a valid push line down the pty: honouring isatty means ignore it and
    scan the tree (block); ignoring isatty means trust the line and scan the clean sha
    (allow).
    """
    import pty
    clean_sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    (repo / "framework" / "leak.md").write_text("Contact: Pat Zorp\n", encoding="utf-8")
    _git(repo, "add", "-f", "framework/leak.md")

    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            [sys.executable, str(GUARD)], stdin=slave,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(repo))
        os.close(slave)
        os.write(master, push_line(clean_sha).encode())
        try:
            _, err = proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            pytest.fail("the guard blocked reading a tty it should never have read")
    finally:
        os.close(master)

    assert proc.returncode == 1, (
        "a tty means a manual run: the working tree must be scanned, not the piped sha")
    assert "framework/leak.md" in err


# --- tracked files outside the prefix list (Grok finding, 2026-10-13) ---

OUTSIDE_PREFIXES = [".claude/settings.json", "config/notes.txt", ".editorconfig"]


@pytest.mark.parametrize("rel", OUTSIDE_PREFIXES)
def test_a_tracked_file_outside_the_prefix_list_is_scanned_at_push(repo, rel):
    """is_public_path was called without root, so its gitignore fallback never ran and
    these files were treated as private and skipped."""
    sha = commit(repo, rel, "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1, (rel, r.returncode, r.stderr)
    assert rel in r.stderr and "Pat Zorp" in r.stderr


@pytest.mark.parametrize("rel", OUTSIDE_PREFIXES)
def test_a_tracked_file_outside_the_prefix_list_is_scanned_in_a_manual_run(repo, rel):
    commit(repo, rel, "Contact: Pat Zorp\n")
    r = run(repo, "")
    assert r.returncode == 1, (rel, r.returncode, r.stderr)
    assert rel in r.stderr and "Pat Zorp" in r.stderr


def test_a_force_added_file_under_an_ignored_path_is_scanned_because_it_ships(repo):
    """Matching a .gitignore pattern does not keep a tracked file off the remote."""
    (repo / ".gitignore").write_text("private/\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    sha = commit(repo, "private/notes.txt", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "private/notes.txt" in r.stderr, r.stderr


# --- the pushed tree is the scope (Codex review of 9a0b77b, 2026-10-13) ---

def test_a_force_added_file_under_data_is_scanned_at_push(repo):
    """data/ was excluded before any other check, so a force-added file shipped unscanned."""
    sha = commit(repo, "data/contacts.txt", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "data/contacts.txt" in r.stderr, r.stderr


def test_a_force_added_file_under_data_is_scanned_in_a_manual_run(repo):
    commit(repo, "data/contacts.txt", "Contact: Pat Zorp\n")
    r = run(repo, "")
    assert r.returncode == 1 and "data/contacts.txt" in r.stderr, r.stderr


def test_a_pushed_ref_that_is_not_checked_out_is_judged_by_its_own_tree(repo):
    """Gitignore was read from the checked-out branch. Here the pushed ref tracks
    secret/notes.txt while the checked-out branch ignores secret/ and lacks the file."""
    base = commit(repo, "README.md", "hello\n")
    _git(repo, "checkout", "-q", "-b", "side")
    sha = commit(repo, "secret/notes.txt", "Contact: Pat Zorp\n")
    _git(repo, "checkout", "-q", base)
    (repo / ".gitignore").write_text("secret/\n", encoding="utf-8")
    assert _git(repo, "check-ignore", "-q", "secret/notes.txt", check=False).returncode == 0
    r = run(repo, f"refs/heads/side {sha} refs/heads/side {ZERO_SHA}\n")
    assert r.returncode == 1 and "secret/notes.txt" in r.stderr, r.stderr



# --- every pushed commit, not only each tip (review 316, 2026-10-13) ---

def test_a_name_added_then_removed_in_the_same_push_blocks(repo):
    """316.F1 (P0): only the tip tree was scanned, so the add-then-delete pair
    published the name while the scan reported clean."""
    commit(repo, "framework/a.md", "clean\n")
    commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    _git(repo, "rm", "-q", "framework/leak.md")
    _git(repo, "commit", "-q", "-m", "remove")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr


def test_a_name_overwritten_by_a_clean_edit_in_the_same_push_blocks(repo):
    commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    sha = commit(repo, "framework/leak.md", "Contact: Jordan Sample\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


def test_what_the_remote_already_has_is_not_rescanned(repo):
    """The remote's tip bounds the scan. Without the bound, every push would re-block on
    anything already public."""
    old = commit(repo, "framework/old.md", "Contact: Pat Zorp\n")
    new = commit(repo, "framework/new.md", "clean\n")
    r = run(repo, f"refs/heads/main {new} refs/heads/main {old}\n")
    assert r.returncode == 0, r.stderr
    newer = commit(repo, "framework/newer.md", "Zorptech\n")
    r = run(repo, f"refs/heads/main {newer} refs/heads/main {old}\n")
    assert r.returncode == 1 and "framework/newer.md" in r.stderr
    assert "framework/old.md" not in r.stderr


def test_a_remote_tip_this_clone_does_not_have_falls_back_to_scanning_everything(repo):
    commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    sha = commit(repo, "framework/b.md", "clean\n")
    r = run(repo, f"refs/heads/main {sha} refs/heads/main {'1' * 40}\n")
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr


def test_a_git_failure_blocks_the_push(repo):
    """Nick, 2026-10-13: a scan that could not run blocks the push until it is fixed."""
    commit(repo, "framework/a.md", "clean\n")
    r = run(repo, push_line("f" * 40))
    assert r.returncode == 1, r.stderr
    assert "BLOCKED: prepush_pii_guard could not scan this push" in r.stderr
    assert "scan clean" not in r.stderr


def test_the_override_lets_an_unscanned_push_past_the_scan_only(repo):
    """Since 2026-11-05 (Codex pushgate r2 F1, P0) the override covers the deterministic
    scan ONLY: the /audit-pii record check still runs after it. This sha is not a commit,
    so the record check blocks it. The real-commit case is in test_prepush_audit_record.py."""
    commit(repo, "framework/a.md", "clean\n")
    r = run(repo, push_line("f" * 40), env={"PUSH_PII_OVERRIDE": "1"})
    assert "allowing UNSCANNED push" in r.stderr
    assert r.returncode == 1 and "is not a commit" in r.stderr


@pytest.mark.parametrize("value", ["0", "", "true", "yes"])
def test_only_the_exact_override_value_lets_an_unscanned_push_through(repo, value):
    commit(repo, "framework/a.md", "clean\n")
    r = run(repo, push_line("f" * 40), env={"PUSH_PII_OVERRIDE": value})
    assert r.returncode == 1, r.stderr


# --- legal names that used to be mangled (review 316.F2/F3) ---

NEWLINE_NAME = "framework/odd\nname.md"


def test_a_name_with_a_newline_is_scanned_at_push(repo):
    sha = commit(repo, NEWLINE_NAME, "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


def test_a_name_with_a_leading_space_is_scanned_at_push(repo):
    sha = commit(repo, " lead.md", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


def test_a_name_with_a_newline_is_scanned_in_a_manual_run(repo):
    commit(repo, NEWLINE_NAME, "Contact: Pat Zorp\n")
    r = run(repo, "")
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


def test_a_manual_run_scans_a_symlink_as_its_link_text(repo, tmp_path_factory):
    """Git commits a symlink as its target path, so that text is what ships. Following
    the link scanned a file that never ships, and missed a name in the link text."""
    outside = tmp_path_factory.mktemp("outside") / "private.md"
    outside.write_text("Contact: Pat Zorp\n", encoding="utf-8")
    (repo / "framework").mkdir(exist_ok=True)
    (repo / "framework" / "link.md").symlink_to(outside)
    _git(repo, "add", "framework/link.md")
    _git(repo, "commit", "-q", "-m", "link")
    assert run(repo, "").returncode == 0
    (repo / "framework" / "Zorptech.md").symlink_to("nowhere")
    _git(repo, "add", "framework/Zorptech.md")
    _git(repo, "commit", "-q", "-m", "named link")
    (repo / "framework" / "Zorptech.md").unlink()
    (repo / "framework" / "Zorptech.md").symlink_to("Zorptech/target")
    r = run(repo, "")
    assert r.returncode == 1 and "Zorptech" in r.stderr, r.stderr


# --- review 322 (F1-F4): what the destination already has, and binary by content ----
#
# The hook passes the remote's name ($1) and the push URL ($2). Each ref's own old tip is
# excluded when this clone knows it. Only when some ref's old tip is unknown (a new
# branch) does the guard ask the destination what it advertises (git ls-remote <url>) and
# exclude that too. Local refs/remotes/ never count (round 2: they track the FETCH url,
# and other remotes can write into them). Destinations here are local bare repos reached
# by file:// URLs; no test touches a network remote.

PUBLIC = "https://example.invalid/claude-job-search-os.git"
FULL = "scanning the full history"


def _dest(repo, name="dest", have=None):
    """A bare repo standing in for the public remote, holding `have` (sha -> branch)."""
    bare = repo.parent / f"{repo.name}-{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    for sha, branch in (have or {}).items():
        subprocess.run(["git", "-C", str(bare), "fetch", "-q", repo.as_uri(),
                        f"{sha}:refs/heads/{branch}"], check=True, capture_output=True)
    return bare.as_uri()


def test_F1_a_new_branch_scans_an_object_only_a_different_remote_has(repo):
    """322.F1 (P0). A new branch used to subtract EVERY remote-tracking ref, so a commit
    known only to a private remote reached the public one unscanned."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    _git(repo, "update-ref", "refs/remotes/private/main", sha)
    r = run(repo, push_line(sha), args=("origin", _dest(repo)))
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr


def test_F1_local_tracking_refs_of_the_destination_name_are_not_trusted(repo):
    """Round 2 (Grok F1/F2, Fable F1/F2/F6). refs/remotes/origin/ can hold what the
    FETCH url had (pushurl, set-url, insteadOf) or what another remote wrote there. The
    destination itself does not have this commit, so it is scanned."""
    sha = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    _git(repo, "update-ref", "refs/remotes/origin/main", sha)
    tip = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    r = run(repo, push_line(tip), args=("origin", _dest(repo)))
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr


def test_F1_what_the_destination_advertises_is_not_rescanned(repo):
    """Control: content the destination already has is public, and a new branch built on
    it must not be blocked by it. Also closes 322.F3 for new branches: the leak sits on a
    destination branch other than the one being pushed."""
    old = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    url = _dest(repo, have={old: "other"})
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    r = run(repo, push_line(sha), args=("origin", url))
    assert r.returncode == 0, r.stderr
    assert FULL not in r.stderr


def test_a_known_old_tip_needs_no_connection(repo):
    """An update whose old tip is known here (the normal merge-push to main) excludes that
    tip and does NOT run ls-remote: each connection is a Touch ID prompt on this machine.
    The URL here does not exist, so a connection attempt would print the fallback."""
    old = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    bad = (repo.parent / "no-such-dest.git").as_uri()
    r = run(repo, f"refs/heads/main {sha} refs/heads/main {old}\n", args=("origin", bad))
    assert r.returncode == 0, r.stderr
    assert FULL not in r.stderr, r.stderr


def test_F1_the_old_tip_alone_is_still_excluded_without_a_url(repo):
    old = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    r = run(repo, f"refs/heads/main {sha} refs/heads/main {old}\n")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("args", [(), ("origin",)], ids=["old-hook-no-args", "round-1-hook-name-only"])
def test_F1_without_a_url_a_new_ref_is_scanned_in_full_and_says_so(repo, args):
    """An installed hook older than this guard passes no URL. Nothing is known to be on
    the destination, so the whole history is scanned, and the output says why."""
    old = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    _git(repo, "update-ref", "refs/remotes/origin/main", old)
    tip = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    r = run(repo, push_line(tip), args=args)
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr
    assert FULL in r.stderr and "no push URL" in r.stderr, r.stderr


def test_F1_an_unreachable_destination_falls_back_to_a_full_scan(repo):
    old = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    tip = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    bad = (repo.parent / "no-such-dest.git").as_uri()
    r = run(repo, push_line(tip), args=("origin", bad))
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr
    assert FULL in r.stderr and "ls-remote exited" in r.stderr, r.stderr


def test_F1_an_insteadOf_rewrite_falls_back_to_a_full_scan(repo):
    """ls-remote applies url.*.insteadOf, so it would read a repository other than the
    one named. Here the alias resolves to a destination that HAS the leak, which would
    wrongly excuse it."""
    old = commit(repo, "framework/leak.md", "Contact: Pat Zorp\n")
    real = _dest(repo, have={old: "main"})
    alias = "https://example.invalid/alias.git"
    _git(repo, "config", f"url.{real}.insteadOf", alias)
    tip = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    r = run(repo, push_line(tip), args=("origin", alias))
    assert r.returncode == 1 and "framework/leak.md" in r.stderr, r.stderr
    assert FULL in r.stderr and "insteadOf" in r.stderr, r.stderr


def _guard_module():
    import importlib
    sys.path.insert(0, str(GUARD.parent))
    return importlib.import_module("prepush_pii_guard")


def test_F1_an_ls_remote_timeout_is_a_fallback_not_an_exclusion(repo, monkeypatch):
    g = _guard_module()
    real = subprocess.run

    def fake(cmd, *a, **k):
        if "ls-remote" in cmd and "--get-url" not in cmd:
            assert k.get("timeout") == g.LS_REMOTE_TIMEOUT
            raise subprocess.TimeoutExpired(cmd, k.get("timeout"))
        return real(cmd, *a, **k)
    monkeypatch.setattr(g.subprocess, "run", fake)
    res = g.advertised(repo, _dest(repo))
    assert isinstance(res, tuple) and res[0] is None and "timed out" in res[1], res


def test_F1_a_url_git_cannot_resolve_is_a_fallback_with_its_own_reason(repo, monkeypatch):
    """`ls-remote --get-url` only resolves a URL and almost never fails, so no real setup
    reaches this branch (mutation survivors, 2026-11-28). If it does fail, the guard must
    say so rather than report an insteadOf rewrite, and must exclude nothing."""
    g = _guard_module()
    real = subprocess.run

    def fake(cmd, *a, **k):
        if "--get-url" in cmd:
            return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: bad url")
        return real(cmd, *a, **k)
    monkeypatch.setattr(g.subprocess, "run", fake)
    res = g.advertised(repo, _dest(repo))
    assert res == (None, "git ls-remote --get-url exited 128"), res


def test_F1_advertised_keeps_only_objects_this_clone_has(repo):
    """An advertised commit this clone lacks cannot be passed to rev-list --not (it
    errors); it is dropped, which only widens the scan."""
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    url = _dest(repo, have={sha: "main"})
    bare = repo.parent / f"{repo.name}-dest.git"
    empty = subprocess.run(["git", "-C", str(bare), "mktree"], input="", capture_output=True,
                           text=True, check=True).stdout.strip()
    foreign = subprocess.run(["git", "-C", str(bare), "-c", "user.name=t", "-c",
                              "user.email=t@example.com", "commit-tree", empty, "-m", "f"],
                             capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(bare), "update-ref", "refs/heads/foreign", foreign],
                   check=True)
    g = _guard_module()
    oids, why = g.advertised(repo, url)
    assert why == "" and oids == [sha], (oids, foreign)


def test_F3_a_pushed_blob_with_no_path_is_scanned(repo):
    """Round 2, Fable F3. A lightweight tag on a blob: rev-list prints the blob with no
    path= token, and the old parser dropped it with no output."""
    oid = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
                         input=b"Contact: Pat Zorp\n", capture_output=True,
                         check=True).stdout.decode().strip()
    r = run(repo, f"refs/tags/t {oid} refs/tags/t {ZERO_SHA}\n")
    assert "carries real PII" in r.stderr and oid in r.stderr, r.stderr


def test_F3_an_annotated_tag_on_a_blob_is_scanned(repo):
    """rev-list gives the TAG a path= token and the blob none. Reading the tag object as
    a blob used to raise; now each object's type decides."""
    oid = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
                         input=b"Contact: Pat Zorp\n", capture_output=True,
                         check=True).stdout.decode().strip()
    _git(repo, "tag", "-a", "-m", "x", "bt", oid)
    tag = _git(repo, "rev-parse", "bt").stdout.strip()
    r = run(repo, f"refs/tags/bt {tag} refs/tags/bt {ZERO_SHA}\n")
    assert "carries real PII" in r.stderr and "Pat Zorp" in r.stderr, r.stderr


@pytest.mark.parametrize("codec", ["utf-16", "utf-32"])
def test_F4_text_with_a_utf16_or_utf32_bom_is_scanned(repo, codec):
    """Round 2, Fable F4. UTF-16/32 text always holds NUL bytes. With a byte-order mark
    it is decoded and scanned."""
    p = repo / "framework" / "wide.md"
    p.parent.mkdir(parents=True)
    p.write_bytes("Contact: Pat Zorp\n".encode(codec))   # Python writes the BOM
    _git(repo, "add", "-f", "framework/wide.md")
    _git(repo, "commit", "-q", "-m", "wide")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "framework/wide.md" in r.stderr, r.stderr


def test_F4_utf16_without_a_bom_is_skipped_and_named(repo):
    p = repo / "framework" / "wide.md"
    p.parent.mkdir(parents=True)
    p.write_bytes("Contact: Pat Zorp\n".encode("utf-16-le"))
    _git(repo, "add", "-f", "framework/wide.md")
    _git(repo, "commit", "-q", "-m", "wide")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    r = run(repo, push_line(sha))
    assert r.returncode == 0
    assert "skipped as binary" in r.stderr and "framework/wide.md" in r.stderr, r.stderr


# The prefilter decides only WHETHER find_pii runs. Parity is the whole contract: a text
# find_pii flags that the prefilter misses would ship unscanned.
PARITY_TOKENS = ["Zorp", "Zorptech", "Pat Zorp", "C++ Labs", "a.b", "@zorp.example",
                 "(Zorp)", "Zorpé", "O'Zorp", "x"]
PARITY_TEXTS = [
    "", "Zorp", "Zorped", "theZorp", "Zorp.", "(Zorp)", "x(Zorp)y", "Zorptech", "Zorptechx",
    "Zorptechx Zorptech", "Zorpx Zorp", "Pat Zorpe", "Pat Zorp", "Pat  Zorp", "Pat\nZorp",
    "C++ Labs", "C++ Labsx", "aXb", "a.b", "ba.b", "me@zorp.example", "me@zorp.examplex",
    "Zorpé", "Zorpéa", "O'Zorp", "x", "xy", "y x y", "_x", "x_", "é x é", "Zorp\u00e9",
    "ZORP", "zorp", "\tZorp\t", "Zorp\n", "1Zorp", "Zorp1",
]


@pytest.mark.parametrize("text", PARITY_TEXTS)
def test_the_prefilter_matches_exactly_when_find_pii_reports_a_token(text):
    g = _guard_module()
    pf = g.prefilter(PARITY_TOKENS)
    for n in range(1, len(PARITY_TOKENS) + 1):
        toks = PARITY_TOKENS[:n]
        pf = g.prefilter(toks)
        assert bool(pf.search(text)) == bool(g.cp.find_pii(text, toks)), (text, toks)


def test_the_prefilter_skips_find_pii_only_on_a_text_with_no_token(repo, monkeypatch):
    """The decision still belongs to find_pii: a hit is reported with find_pii's tokens."""
    sha = commit(repo, "framework/leak.md", "Pat Zorp and Zorptech\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "Pat Zorp, Zorptech" in r.stderr, r.stderr


def test_an_empty_denylist_token_list_has_no_prefilter():
    g = _guard_module()
    assert g.prefilter([]) is None and g.prefilter([""]) is None


def test_F2_a_text_blob_that_also_has_a_binary_name_is_scanned(repo):
    """322.F2 (P0). rev-list names each blob ONCE. When that one name is img.png, the
    extension check skipped the same bytes that ship as framework/notes.md."""
    for rel in ("docs/img.png", "framework/notes.md"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("Contact: Pat Zorp\n", encoding="utf-8")
    _git(repo, "add", "-f", "docs/img.png", "framework/notes.md")
    _git(repo, "commit", "-q", "-m", "alias")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


def test_F2_a_binary_extension_with_text_content_is_scanned(repo):
    """The renamed-to-.png case: a text history under a binary name."""
    sha = commit(repo, "docs/img.png", "Contact: Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "docs/img.png" in r.stderr, r.stderr


def test_F2_a_nul_past_the_first_8000_bytes_is_still_binary(repo):
    """git's own test reads only the first 8000 bytes. A shipped PDF here has its first
    NUL later than that and a token-like run in its stream bytes; the guard reads the
    whole blob, so it judges the whole blob."""
    sha = commit(repo, "examples/sample.pdf", "%PDF-1.4\n" + "x" * 9000 + "\x00Zorptech\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 0, r.stderr


def test_every_blob_skipped_as_binary_is_named_in_the_output(repo):
    """Org c9 condition (1): a skip is never silent. A text file skipped because it
    carries a NUL must be visible to whoever reads the push output."""
    sha = commit(repo, "framework/odd.md", "Contact:\x00 Pat Zorp\n")
    r = run(repo, push_line(sha))
    assert r.returncode == 0
    assert "skipped as binary" in r.stderr and "framework/odd.md" in r.stderr, r.stderr
    assert "(19 bytes)" in r.stderr, r.stderr


def test_a_manual_run_names_a_skipped_binary_file(repo):
    commit(repo, "framework/odd.md", "Contact:\x00 Pat Zorp\n")
    r = run(repo, "")
    assert r.returncode == 0
    assert "skipped as binary" in r.stderr and "framework/odd.md" in r.stderr, r.stderr


def _add_index_only(repo, raw_name: bytes, data: bytes):
    oid = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
                         input=data, capture_output=True, check=True).stdout.decode().strip()
    subprocess.run([b"git", b"-C", str(repo).encode(), b"update-index", b"--add",
                    b"--cacheinfo", b"100644," + oid.encode() + b"," + raw_name], check=True)


def test_F4_a_manual_run_names_a_tracked_file_it_could_not_read(repo):
    """322.F4 (P1). A tracked path the manual scan cannot open (here: not on disk) was
    skipped with no output, so the run reported clean."""
    commit(repo, "framework/ok.md", "Vendor: Acme\n")
    _add_index_only(repo, b"framework/gone.md", b"Contact: Pat Zorp\n")
    r = run(repo, "")
    assert "could not read" in r.stderr and "framework/gone.md" in r.stderr, r.stderr


def test_F4_a_manual_run_opens_a_name_that_is_not_utf8(repo):
    """The name is opened by its raw bytes, not a lossy decode. Some filesystems (APFS)
    refuse such names outright; there the case cannot arise and the test skips."""
    raw = b"framework/caf\xe9.md"
    (repo / "framework").mkdir()
    try:
        fd = os.open(os.fsencode(str(repo)) + b"/" + raw, os.O_WRONLY | os.O_CREAT, 0o644)
    except OSError as e:
        pytest.skip(f"filesystem refuses a non-UTF-8 name: {e}")
    os.write(fd, b"Contact: Pat Zorp\n")
    os.close(fd)
    subprocess.run([b"git", b"-C", str(repo).encode(), b"add", b"-f", b"--", raw], check=True)
    r = run(repo, "")
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


def test_a_name_that_is_not_utf8_is_scanned_at_push(repo):
    _add_index_only(repo, b"framework/caf\xe9.md", b"Contact: Pat Zorp\n")
    _git(repo, "commit", "-q", "-m", "latin-1 name")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    r = run(repo, push_line(sha))
    assert r.returncode == 1 and "Pat Zorp" in r.stderr, r.stderr


# --- the hook hands the destination name to the guard -------------------------

HOOK = Path(__file__).resolve().parents[2] / "tools" / "hooks" / "pre-push"


def test_the_hook_passes_the_remote_name_to_the_guard(tmp_path):
    """The exclusion is only as good as the name it is given. A stub guard records its
    argv and blocks, so the hook stops before the cross-model gate."""
    _git(tmp_path, "init", "-q")
    stub = tmp_path / "tools" / "prepush_pii_guard.py"
    stub.parent.mkdir(parents=True)
    out = tmp_path / "argv.json"
    stub.write_text("import json, sys\n"
                    f"json.dump(sys.argv[1:], open({str(out)!r}, 'w'))\n"
                    "sys.exit(1)\n", encoding="utf-8")
    r = subprocess.run(["bash", str(HOOK), "origin", PUBLIC],
                       input=f"refs/heads/x {'1' * 40} refs/heads/x {ZERO_SHA}\n",
                       capture_output=True, text=True, cwd=str(tmp_path))
    assert r.returncode == 1
    import json
    assert json.loads(out.read_text()) == ["origin", PUBLIC]


# --- the object-stream parsers, directly ------------------------------------
# Real git output never takes these branches, so only a direct test can see them.

def test_records_ignores_empty_tokens_and_attaches_each_path_to_its_oid():
    g = _guard_module()
    assert g._records(b"aaa\0\0bbb\0path=x/y.md\0\0") == [("aaa", None), ("bbb", b"x/y.md")]


def test_records_drops_a_path_with_no_oid_before_it():
    g = _guard_module()
    assert g._records(b"path=orphan\0ccc\0") == [("ccc", None)]


def test_batch_check_makes_no_git_call_for_no_oids(repo, monkeypatch):
    g = _guard_module()

    def boom(*_a, **_k):
        raise AssertionError("git called for an empty list")
    monkeypatch.setattr(g, "_git_bytes", boom)
    assert g._batch_check(repo, []) == {}
    assert list(g._read_blobs(repo, [])) == []


def test_batch_check_skips_a_line_with_fewer_than_two_fields(repo, monkeypatch):
    g = _guard_module()
    monkeypatch.setattr(g, "_git_bytes", lambda *_a, **_k: b"abc blob 3\nweird\n")
    assert g._batch_check(repo, ["abc"]) == {"abc": "blob"}


@pytest.mark.parametrize("kind", ["commit", "missing"])
def test_read_blobs_refuses_anything_but_a_blob(repo, kind):
    """Fail closed: a commit, or an object this clone lacks, is never read as text."""
    sha = commit(repo, "framework/ok.md", "Vendor: Acme\n")
    oid = sha if kind == "commit" else "f" * 40
    g = _guard_module()
    with pytest.raises(g.GitReadError):
        list(g._read_blobs(repo, [oid]))


def test_read_blobs_returns_each_blob_exactly_in_order(repo):
    """Contents holding newlines and a fake batch header must not shift the parse."""
    datas = [b"one\n", b"a b 3\nblob\n\n", b"", b"\x00\x01tail"]
    oids = [subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=d,
                           capture_output=True, check=True).stdout.decode().strip()
            for d in datas]
    g = _guard_module()
    assert list(g._read_blobs(repo, oids)) == list(zip(oids, datas))
