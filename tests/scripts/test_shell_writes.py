"""Tests for tools/shell_writes.py, the Bash write-target walk the write gates share.

The gates' own behaviour after a `cd` is tested with each gate (test_eic_review_hardening.py,
test_check_build_log_present.py, and check_public_pii's cd tests). These pin the module's own
contract: which segments walk() yields, which directories it carries, and what resolve() and
bash_write_targets() return.
"""
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import shell_writes as sw  # noqa: E402


def segments(command, starts):
    # exact=False: no shell probe, so the test never sources the tester's own shell
    # snapshots (Fable r5 F4).
    return [(seg.strip(), cwds) for seg, _env, cwds in sw.walk(command, starts, exact=False)]


def test_walk_yields_every_segment_but_a_cd(tmp_path):
    got = [seg for seg, _ in segments(f"cd {tmp_path}; echo x > a.md; d=sub; cd \"$d\"; "
                                      "echo y > b.md", [str(tmp_path)])]
    assert got == ["echo x > a.md", "d=sub", "echo y > b.md"]


def test_walk_carries_the_directory_a_cd_moves_to(tmp_path):
    (tmp_path / "sub").mkdir()
    (_, cwds), = [s for s in segments("cd sub; echo x > a.md", [str(tmp_path)])]
    assert str(tmp_path / "sub") in cwds


def test_a_cd_to_an_unsafe_variable_value_adds_no_directory(tmp_path):
    got = segments('d="x*"; cd "$d"; echo y > b.md', [str(tmp_path)])
    assert got[-1] == ("echo y > b.md", [str(tmp_path)])


def test_walk_drops_relative_and_empty_starts(tmp_path):
    (_, cwds), = segments("echo x > a.md", ["", "relative/dir", str(tmp_path)])
    assert cwds == [str(tmp_path)]


def test_resolve_joins_relative_candidates_to_every_cwd_and_skips_empty_ones():
    assert sw.resolve(["", "a.md", "/abs/b.md"], ["/r1", "/r2"]) == [
        "/r1/a.md", "/r2/a.md", "/abs/b.md"]


def test_the_gate_walk_keeps_the_start_directory_after_a_cd(tmp_path):
    """Simplification A: the blocking gates skip the cd-landing probe, so a cd only ADDS a
    candidate. After `cd <existing dir>;` the write is still judged from the repo root too."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root = tmp_path / "repo"
    root.mkdir()
    got = sw.bash_write_targets(f"cd {elsewhere}; echo x > a.md", "", root)
    assert str(root / "a.md") in got and str(elsewhere / "a.md") in got


def test_bash_write_targets_includes_copy_destinations(tmp_path):
    got = sw.bash_write_targets("cp /tmp/p.md out/q.md", "", tmp_path)
    assert str(tmp_path / "out" / "q.md") in got


# Codex eic-review r2 F1: the segment parser keeps a ( ) or { } group whole, so a cd inside
# one was never seen. walk() now walks the group's body.

def test_a_cd_inside_a_subshell_or_brace_group_is_followed(tmp_path):
    (tmp_path / "sub").mkdir()
    for cmd in ("(cd sub; echo x > a.md)", "{ cd sub; echo x > a.md; }", "(cd sub && echo x > a.md)"):
        got = sw.bash_write_targets(cmd, "", tmp_path)
        assert str(tmp_path / "sub" / "a.md") in got, cmd


def test_a_group_s_own_redirect_is_judged_from_outside_it(tmp_path):
    (tmp_path / "sub").mkdir()
    got = sw.bash_write_targets("(cd sub; cat x) > out.md", "", tmp_path)
    assert str(tmp_path / "out.md") in got


def test_a_cd_in_a_brace_group_stays_a_candidate_after_it(tmp_path):
    (tmp_path / "sub").mkdir()
    got = sw.bash_write_targets("{ cd sub; }; echo x > a.md", "", tmp_path)
    assert str(tmp_path / "sub" / "a.md") in got and str(tmp_path / "a.md") in got


def test_nested_groups_are_followed(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    got = sw.bash_write_targets("(cd a && (cd b; echo x > f.md))", "", tmp_path)
    assert str(tmp_path / "a" / "b" / "f.md") in got


def test_a_command_substitution_or_plain_segment_is_not_a_group():
    assert sw._group_body("echo $(cd x; pwd) > f") is None
    assert sw._group_body("{x} > f") is None
    assert sw._group_body("( cd a; ls )") == " cd a; ls "
    assert sw._group_body("{ cd a; }") == " cd a; "


def test_walk_yields_a_group_once_after_its_body(tmp_path):
    (tmp_path / "sub").mkdir()
    got = segments("(cd sub; echo x > a.md)", [str(tmp_path)])
    assert [seg for seg, _ in got] == ["echo x > a.md", "(cd sub; echo x > a.md)"]


# Round 3 (Codex F1, Fable F1-F4, F11): prefixes, compound bodies, pushd, ~, a cd with a
# redirect, subshell scope, and a nesting cap.

def _hits(cmd, root, rel):
    return str(root / rel) in sw.bash_write_targets(cmd, "", root)


def test_a_group_after_bang_or_time_is_followed(tmp_path):
    (tmp_path / "sub").mkdir()
    for cmd in ("! (cd sub; echo x > a.md)", "time (cd sub; echo x > a.md)",
                "time -p { cd sub; echo x > a.md; }"):
        assert _hits(cmd, tmp_path, "sub/a.md"), cmd


def test_a_cd_inside_if_for_while_bodies_and_pushd_is_followed(tmp_path):
    (tmp_path / "sub").mkdir()
    for cmd in ("if true; then cd sub; echo x > a.md; fi",
                "for i in 1; do cd sub; echo x > a.md; done",
                "if false; then :; else cd sub; echo x > a.md; fi",
                "while true; do cd sub; echo x > a.md; break; done",
                "pushd sub; echo x > a.md",
                # Round 4 (Codex 14.F1, Fable 16.F1, 16.F3, 17.F3): a case arm's label and elif.
                "case x in x) cd sub; echo x > a.md;; esac",
                "case x in (x|y) :;; *) cd sub; echo x > a.md;; esac",
                "if false; then :; elif cd sub; then echo x > a.md; fi"):
        assert _hits(cmd, tmp_path, "sub/a.md"), cmd


def test_only_a_case_body_loses_its_arm_labels(tmp_path):
    # An if body that opens with a subshell is not a case arm: stripping `(...)` as a label
    # would drop the write inside it (q16 mutation survivor, line 101).
    # The cd makes the target visible only to the walk into the subshell; the whole if
    # segment, judged from outside, finds a.md only at the root.
    (tmp_path / "sub").mkdir()
    assert _hits("if (cd sub && echo x > a.md); then :; fi", tmp_path, "sub/a.md")


def test_an_unterminated_compound_is_one_plain_segment(tmp_path):
    # No closing fi/done: there is no body to walk (q16 mutation survivor, line 98).
    assert [seg for seg, _ in segments("if true", [str(tmp_path)])] == ["if true"]


def test_a_cd_to_home_or_with_a_redirect_is_followed(tmp_path, monkeypatch):
    home = tmp_path / "h"
    (home / "sub").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    assert str(home / "sub" / "a.md") in sw.bash_write_targets("cd ~/sub && echo x > a.md", "", tmp_path)
    # A cd to ~ is a cd: walk() does not yield it as a segment that may write.
    assert [seg for seg, _ in segments("cd ~/sub && echo x > a.md", [str(tmp_path)])] == [
        "echo x > a.md"]
    (tmp_path / "d").mkdir()
    for cmd in ("cd d 2>/dev/null && echo x > a.md", "cd d >/dev/null && echo x > a.md",
                # Round 4 (Codex 14.F2, Fable 16.F2): &> and >& forms, and no space before >.
                "cd d &>/dev/null && echo x > a.md", "cd d &>>/dev/null && echo x > a.md",
                "cd d >&/dev/null && echo x > a.md", "cd d>/dev/null && echo x > a.md"):
        assert _hits(cmd, tmp_path, "d/a.md"), cmd


def test_a_subshell_cd_does_not_outlive_the_subshell_but_a_brace_cd_does(tmp_path):
    (tmp_path / "sub").mkdir()
    assert not _hits("(cd sub; true); echo x > a.md", tmp_path, "sub/a.md")
    assert _hits("(cd sub; true); echo x > a.md", tmp_path, "a.md")
    assert _hits("{ cd sub; }; echo x > a.md", tmp_path, "sub/a.md")


def test_deep_nesting_does_not_crash(tmp_path):
    # Deeper than Python's default recursion limit, so it fails without _MAX_DEPTH (Fable 16.F4).
    cmd = "(" * 1500 + "echo x > a.md" + ")" * 1500
    assert isinstance(sw.bash_write_targets(cmd, "", tmp_path), list)


# Round 5 (Codex 18.F1, Fable 21.F1, 21.F3).

def test_an_escaped_paren_in_a_case_pattern_is_part_of_the_label(tmp_path):
    (tmp_path / "sub").mkdir()
    assert _hits("case x in a\\)) cd sub; echo x > a.md;; esac", tmp_path, "sub/a.md")


def test_a_cd_inside_a_select_body_is_followed(tmp_path):
    (tmp_path / "sub").mkdir()
    assert _hits("select x in a; do cd sub; echo x > a.md; break; done", tmp_path, "sub/a.md")


def test_a_copy_or_tee_that_opens_a_compound_body_is_seen(tmp_path):
    for cmd, rel in (("if true; then cp draft.md out/p.md; fi", "out/p.md"),
                     ("for f in a; do mv draft.md out/p.md; done", "out/p.md"),
                     ("if true; then echo x | tee out/t.md; fi", "out/t.md")):
        assert _hits(cmd, tmp_path, rel), cmd



# --- D7 / N19 (Nick 2026-11-29): one simple command's write targets, unjoined -----------

def _one(command):
    from shell_tokens import simple_commands
    cmds = simple_commands(command)
    assert len(cmds) == 1, cmds
    return sw.simple_command_write_targets(cmds[0], {})


def test_command_write_targets_cover_the_shared_extractor_forms():
    assert _one("echo x > ../tools/g.py") == ["../tools/g.py"]
    assert _one("echo x >> a.md") == ["a.md"]
    assert _one("echo x 2> err.log") == ["err.log"]
    assert _one("tee -a one.md two.md") == ["one.md", "two.md"]
    assert _one("sed -i '' s/a/b/ f.py") == ["f.py"]
    assert _one("dd if=/dev/zero of=out.bin") == ["out.bin"]


def test_command_write_targets_are_not_joined_to_a_directory():
    """Relative stays relative: the caller joins it to the directory it tracked."""
    assert _one("echo x > rel/a.md") == ["rel/a.md"]


def test_command_write_targets_skip_reads_heredocs_and_fd_dups():
    assert _one("cat < in.md") == []
    assert _one("cat <<'EOF' > out.md\nbody\nEOF") == ["out.md"]
    assert _one("echo x >&2") == []
    assert _one("grep -n 'cp ' tools/g.py") == []        # replay 1: a pattern is not a copy


def test_write_targets_keep_their_three_starts(tmp_path, monkeypatch):
    """bash_write_targets is unchanged: process cwd, root and the payload cwd."""
    a, b, c = (tmp_path / n for n in "abc")
    for d in (a, b, c):
        d.mkdir()
    monkeypatch.chdir(a)
    got = sw.bash_write_targets("echo x > f.md", str(c), str(b))
    assert got == [str(a / "f.md"), str(b / "f.md"), str(c / "f.md")]


# --- D4 (Nick 2026-11-29): this repo's tools/ in a linked worktree ---------------------
import subprocess  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture
def repo_and_worktrees(tmp_path):
    """A real main checkout with two linked worktrees, made by git itself."""
    main = tmp_path / "main"
    (main / "tools").mkdir(parents=True)
    (main / "tools" / "t.py").write_text("x = 1\n", encoding="utf-8")
    git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run(git + ["init", "-q", str(main)], check=True)
    subprocess.run(git + ["-C", str(main), "add", "."], check=True)
    subprocess.run(git + ["-C", str(main), "commit", "-q", "-m", "init"], check=True)
    wts = []
    for n in ("wt1", "wt2"):
        wt = tmp_path / n
        subprocess.run(git + ["-C", str(main), "worktree", "add", "-q", "-b", n, str(wt)],
                       check=True)
        wts.append(wt)
    return main, wts[0], wts[1]


def test_repo_tools_dir_accepts_main_and_its_worktrees(repo_and_worktrees):
    main, wt1, wt2 = repo_and_worktrees
    assert sw.is_repo_tools_dir(main / "tools", main / "tools")
    assert sw.is_repo_tools_dir(wt1 / "tools", main / "tools")
    # a hook running from a worktree accepts main and the sibling worktrees
    assert sw.is_repo_tools_dir(main / "tools", wt1 / "tools")
    assert sw.is_repo_tools_dir(wt2 / "tools", wt1 / "tools")


def test_repo_tools_dir_refuses_other_folders(repo_and_worktrees, tmp_path):
    main, wt1, _ = repo_and_worktrees
    assert not sw.is_repo_tools_dir(wt1 / "scripts", main / "tools")     # not tools/
    (tmp_path / "other" / "tools").mkdir(parents=True)
    assert not sw.is_repo_tools_dir(tmp_path / "other" / "tools", main / "tools")
    assert not sw.is_repo_tools_dir(wt1, main / "tools")


def test_repo_tools_dir_refuses_a_forged_worktree(repo_and_worktrees, tmp_path):
    """A one-line .git file pointing into main's worktree list is not a worktree: the
    entry's own gitdir file must point back at it."""
    main, wt1, _ = repo_and_worktrees
    entry = next((main / ".git" / "worktrees").iterdir())
    forged = tmp_path / "forged"
    (forged / "tools").mkdir(parents=True)
    (forged / ".git").write_text(f"gitdir: {entry}\n", encoding="utf-8")
    assert not sw.is_repo_tools_dir(forged / "tools", main / "tools")
    # an entry under another repo's worktrees/ is refused too
    other = tmp_path / "other"
    (other / ".git" / "worktrees" / "x").mkdir(parents=True)
    (other / ".git" / "worktrees" / "x" / "gitdir").write_text(
        str(forged / ".git") + "\n", encoding="utf-8")
    (forged / ".git").write_text(f"gitdir: {other}/.git/worktrees/x\n", encoding="utf-8")
    assert not sw.is_repo_tools_dir(forged / "tools", main / "tools")


def test_repo_tools_dir_refuses_a_broken_marker(repo_and_worktrees, tmp_path):
    main, _, _ = repo_and_worktrees
    bad = tmp_path / "bad"
    (bad / "tools").mkdir(parents=True)
    (bad / ".git").write_text("not a gitdir line\n", encoding="utf-8")
    assert not sw.is_repo_tools_dir(bad / "tools", main / "tools")
    (bad / ".git").write_bytes(b"\xff\xfe")
    assert not sw.is_repo_tools_dir(bad / "tools", main / "tools")


def test_repo_tools_dir_refuses_with_false_not_none(repo_and_worktrees, tmp_path):
    """`-> bool` is the contract the two hooks importing it rely on: every refusal is the
    value False (long B (e) 2026-12-01 survivors: lines 252, 254, 258, 263, 279)."""
    main, wt1, _ = repo_and_worktrees
    assert sw.is_repo_tools_dir(wt1 / "scripts", main / "tools") is False      # not tools/
    nogit = tmp_path / "nogit"
    (nogit / "tools").mkdir(parents=True)
    assert sw.is_repo_tools_dir(nogit / "tools", main / "tools") is False      # no .git file
    bad = tmp_path / "bad"
    (bad / "tools").mkdir(parents=True)
    (bad / ".git").write_text("not a gitdir line\n", encoding="utf-8")
    assert sw.is_repo_tools_dir(bad / "tools", main / "tools") is False        # no gitdir:
    other = tmp_path / "other"
    (other / ".git" / "worktrees" / "x").mkdir(parents=True)
    (bad / ".git").write_text(f"gitdir: {other}/.git/worktrees/x\n", encoding="utf-8")
    assert sw.is_repo_tools_dir(bad / "tools", main / "tools") is False        # another repo
    (bad / ".git").write_text(f"gitdir: {main}/.git/worktrees/ghost\n", encoding="utf-8")
    assert sw.is_repo_tools_dir(bad / "tools", main / "tools") is False        # no back-pointer


def test_a_worktree_marker_must_start_with_lowercase_gitdir(repo_and_worktrees):
    """git reads a .git file only when it starts with `gitdir: `; a marker spelled any
    other way is not a worktree even when the rest of it points back correctly (long B (e)
    2026-12-01 survivor: line 253 IF_FALSE)."""
    main, wt1, _ = repo_and_worktrees
    marker = wt1 / ".git"
    line = marker.read_text(encoding="utf-8")
    assert line.startswith("gitdir:")
    assert sw.is_repo_tools_dir(wt1 / "tools", main / "tools")
    marker.write_text("GITDIR:" + line[len("gitdir:"):], encoding="utf-8")
    assert sw.is_repo_tools_dir(wt1 / "tools", main / "tools") is False


# --- D6 (Nick 2026-11-29): which checkout of this repo holds a path ---------------------

def test_checkout_root_of_ends_its_walk_at_the_filesystem_root(repo_and_worktrees, tmp_path):
    """A path in no checkout walks up to / and stops there. A walk that never stops is a
    hang, which a mutation run can only time out on; the alarm turns it into a failure.
    Keep this test FIRST in the D6 block: mutation_check runs with -x in file order, and
    the tests below also reach the walk (long B (e) 2026-12-01, line 301 IF_FALSE)."""
    import signal

    def hung(*_):
        raise TimeoutError("checkout_root_of did not stop at the filesystem root")

    main, _, _ = repo_and_worktrees
    old = signal.signal(signal.SIGALRM, hung)
    signal.setitimer(signal.ITIMER_REAL, 10)
    try:
        assert sw.checkout_root_of(tmp_path / "elsewhere" / "x.py", main / "tools") is None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def test_checkout_root_of_finds_main_and_worktrees(repo_and_worktrees, tmp_path):
    import os
    main, wt1, wt2 = repo_and_worktrees
    real = os.path.realpath
    assert sw.checkout_root_of(main / "tools" / "x.py", main / "tools") == real(main)
    assert sw.checkout_root_of(wt1 / "a" / "b" / "c.py", main / "tools") == real(wt1)
    assert sw.checkout_root_of(wt2 / "x.py", wt1 / "tools") == real(wt2)
    assert sw.checkout_root_of(tmp_path / "elsewhere" / "x.py", main / "tools") is None


def test_checkout_root_of_refuses_a_forged_worktree(repo_and_worktrees, tmp_path):
    main, _, _ = repo_and_worktrees
    entry = next((main / ".git" / "worktrees").iterdir())
    forged = tmp_path / "forged"
    forged.mkdir()
    (forged / ".git").write_text(f"gitdir: {entry}\n", encoding="utf-8")
    assert sw.checkout_root_of(forged / "tools" / "x.py", main / "tools") is None


def test_checkout_root_of_prefers_the_nearest_checkout(repo_and_worktrees):
    """A worktree placed inside the main checkout's folder is judged as itself."""
    import os
    import subprocess as sp
    main, _, _ = repo_and_worktrees
    inner = main / "nested-wt"
    sp.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "inner", str(inner)],
           check=True)
    assert sw.checkout_root_of(inner / "tools" / "x.py", main / "tools") == \
        os.path.realpath(inner)


# --- _PyWrites: rows for the long B (e) survivors of 2026-12-01 ---------------------------

def _py_targets(src, fold_temp_dirs=False):
    import ast
    return sw._PyWrites(ast.parse(src), [], fold_temp_dirs=fold_temp_dirs).targets("/tmp/cwd")


def _fresh(rest):
    import tempfile
    return tempfile.gettempdir().rstrip("/") + "/" + sw._FRESH_TEMP_DIR + rest


def test_an_f_string_with_too_many_values_is_unknown():
    """Past _PY_MAX_VALUES combinations an f-string is one unknown target, never 81
    guesses and never a crash (lines 416 IF_FALSE, 417 RETURN_NONE)."""
    src = "".join(f"a = 'a{i}'\nb = 'b{i}'\n" for i in range(9)) + "open(f'{a}{b}', 'w')\n"
    assert _py_targets(src) == [sw._UNKNOWN]


def test_a_second_import_under_the_same_name_is_not_trusted():
    """A name imported twice with different meanings is rebound: fold() may not trust a
    path constructor called through it (lines 457/458 Import, 469/470 ImportFrom)."""
    assert _py_targets("import posixpath\nimport os.path as posixpath\n"
                       "open(posixpath.join('a', 'b'), 'w')\n") is None
    assert _py_targets("from os.path import join\nfrom posixpath import join\n"
                       "open(join('a', 'b'), 'w')\n") is None
    # control: one import of the same constructor folds
    assert _py_targets("import posixpath\nopen(posixpath.join('a', 'b'), 'w')\n") == ["a/b"]


def test_a_parameter_named_like_a_module_is_not_trusted():
    """`def f(os)` rebinds os, so os.path.join is not followed (lines 473 IF_FALSE,
    474 DROP_CALL)."""
    assert _py_targets("import os\ndef f(os):\n    pass\n"
                       "open(os.path.join('a', 'b'), 'w')\n") is None


def test_with_temporary_directory_as_d_folds_to_a_fresh_directory():
    """With fold_temp_dirs, `with TemporaryDirectory() as d` binds d to a fresh directory
    under the temp dir (lines 483 IF_FALSE, 487 DROP_CALL, 491 NEGATE_CMP); without it, d
    is unknown as before."""
    src = "import tempfile\nwith tempfile.TemporaryDirectory() as d:\n    open(f'{d}/x.md', 'w')\n"
    assert _py_targets(src, fold_temp_dirs=True) == [_fresh("/x.md")]
    assert _py_targets(src) == [sw._UNKNOWN + "/x.md"]


def test_mkdtemp_with_star_args_or_kwargs_is_unknown():
    """`mkdtemp(*a)` and `mkdtemp(**kw)` may pass dir=, so the directory is unknown, not
    the fresh default (lines 531 IF_FALSE, 532 NEGATE_CMP, 533 RETURN_NONE)."""
    star = "import tempfile\na = []\nd = tempfile.mkdtemp(*a)\nopen(f'{d}/x', 'w')\n"
    kw = "import tempfile\nkw = {}\nd = tempfile.mkdtemp(**kw)\nopen(f'{d}/x', 'w')\n"
    assert _py_targets(star, fold_temp_dirs=True) == [sw._UNKNOWN + "/x"]
    assert _py_targets(kw, fold_temp_dirs=True) == [sw._UNKNOWN + "/x"]
    # control: no arguments is the fresh default
    plain = "import tempfile\nd = tempfile.mkdtemp()\nopen(f'{d}/x', 'w')\n"
    assert _py_targets(plain, fold_temp_dirs=True) == [_fresh("/x")]


def test_mkdtemp_with_dir_folds_to_an_unknown_name_in_that_dir():
    """`mkdtemp(dir='/tmp/q')` is some new folder inside /tmp/q (line 540 RETURN_NONE)."""
    src = "import tempfile\nd = tempfile.mkdtemp(dir='/tmp/q')\nopen(f'{d}/x', 'w')\n"
    assert _py_targets(src, fold_temp_dirs=True) == ["/tmp/q/" + sw._UNKNOWN + "/x"]


def test_inside_answers_false_when_no_parent_is_of_the_kinds():
    """`_inside -> bool`: a node with no parent of the given kinds is False (line 691)."""
    import ast
    w = sw._PyWrites(ast.parse("x = 1\n"), [])
    assert w._inside(w.tree.body[0].value, (ast.For,)) is False


def test_mkstemp_with_dir_writes_inside_that_dir():
    """mkstemp's dir= places the new file; without it the place is unknown (line 654
    NEGATE_CMP)."""
    assert _py_targets("import tempfile\ntempfile.mkstemp(dir='/tmp/q')\n") == \
        ["/tmp/q/" + sw._UNKNOWN]
    assert _py_targets("import tempfile\ntempfile.mkstemp(suffix='.md')\n") == \
        [sw._UNKNOWN + "/" + sw._UNKNOWN]


# --- long B (e) 2026-12-01, survivor 222: `>&file` and `<>` are writes -------------------

def test_command_write_targets_see_ampersand_greater_file_and_read_write():
    """`>&word` whose word is a file writes stdout and stderr to it, and `<>` opens the
    file read-write, creating it. Both reported no write target before this fix, so
    `echo x >&tools/g.py` passed the guard unseen."""
    assert _one("echo x >&out.md") == ["out.md"]
    assert _one("echo x 1>&out.md") == ["out.md"]
    assert _one("echo x 2>&err.log") == ["err.log"]
    assert _one("echo x >&../tools/g.py") == ["../tools/g.py"]
    assert _one("cat <> rw.md") == ["rw.md"]
    assert _one("cat 3<> rw.md") == ["rw.md"]


def test_command_write_targets_still_skip_descriptor_dups_and_reads():
    """A descriptor word (`2`, `2-`, `-`) after `>&` is a dup or a close, not a file."""
    for c in ("echo x >&2", "echo x 2>&1", "cmd >&-", "cmd 1>&2-", "cat <&0",
              "cat < in.md", "cat <<< word", "cat 9< f", "cat <<EOF\nbody\nEOF"):
        assert _one(c) == [], c


# H33 (2026-11-28): a copy into a destination held in a shell variable reported no target,
# while the same variable in a redirect did, so check_build_log_present let
# `D=output/x/sub; cp a.py $D/` through and blocked the literal form. The copy path now
# gets the segment with its variables expanded, as the redirect path already does.

def test_a_copy_to_a_variable_destination_is_resolved(tmp_path):
    for cmd in ("D=out/sub; cp /tmp/a.py $D/", 'D=out/sub; cp /tmp/a.py "$D/a.py"',
                "D=out/sub; mv /tmp/a.py ${D}/a.py", "cp /tmp/a.py ${D:-out/sub}/a.py",
                "D=out/sub; rsync /tmp/a.py $D/a.py", "D=out/sub; install /tmp/a.py $D/a.py"):
        got = sw.bash_write_targets(cmd, "", tmp_path)
        assert str(tmp_path / "out" / "sub" / "a.py") in got, cmd


def test_a_copy_and_a_redirect_to_the_same_variable_agree(tmp_path):
    cp = sw.bash_write_targets("D=out/sub; cp /tmp/a.py $D/a.py", "", tmp_path)
    redirect = sw.bash_write_targets("D=out/sub; echo x > $D/a.py", "", tmp_path)
    assert str(tmp_path / "out" / "sub" / "a.py") in cp and set(redirect) <= set(cp)


def test_every_value_a_copy_variable_may_hold_is_a_target(tmp_path):
    got = sw.bash_write_targets("D=docs; D=out/sub; cp /tmp/a.py $D/a.py", "", tmp_path)
    assert {str(tmp_path / "docs" / "a.py"), str(tmp_path / "out" / "sub" / "a.py")} <= set(got)


def test_an_unresolvable_copy_destination_still_reports_no_invented_path(tmp_path):
    got = sw.bash_write_targets("cp /tmp/a.py $(pick)/a.py", "", tmp_path)
    assert not any("pick" in g or "$" in g for g in got)


def test_a_known_variable_beside_an_unresolvable_one_still_expands():
    """Batch-2 mutation m001 (expand_known_vars `if values:` forced true), org rule
    2026-12-02: a reference the hook cannot resolve ($1) must stay as written, and must not
    erase the expansion of a known one beside it. Without the expansion, a write under
    $ROOT/$1 is judged only as the literal text, and the target under ROOT is not seen."""
    assert sw.expand_known_vars("$ROOT/$1/x", {"ROOT": ["/r"]}) == ["/r/$1/x"]
    assert sw.expand_known_vars("$1/$ROOT", {"ROOT": ["/r"]}) == ["$1//r"]
    assert sw.expand_known_vars("$1/x", {"ROOT": ["/r"]}) == []
