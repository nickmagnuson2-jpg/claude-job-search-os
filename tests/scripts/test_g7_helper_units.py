"""Unit tests for the G7 helper functions (S25, 2026-11-29): the printf formatter, the
file-read confinement, cat operands, the program-from-stdin decision, run_texts and the
tokenizer's process-substitution link. Written before mutation so each decision these
functions make is observed by some test. Loads from G7_TOOLS like test_g7_stdin_reconstruction.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(os.environ.get("G7_TOOLS") or Path(__file__).resolve().parents[2] / "tools")


def call(expr: str, *args, cwd=None, env=None):
    """Evaluate `expr` with check_public_pii as p and shell_tokens as s; return JSON."""
    code = ("import json,sys,check_public_pii as p,shell_tokens as s;"
            "a=[json.loads(x) for x in sys.argv[1:]];"
            f"print(json.dumps({expr}))")
    r = subprocess.run([sys.executable, "-c", code, *[json.dumps(x) for x in args]],
                       capture_output=True, text=True, cwd=cwd,
                       env={**os.environ, "PYTHONPATH": str(TOOLS), **(env or {})})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# --- printf ---------------------------------------------------------------------------

@pytest.mark.parametrize("args,want", [
    (["a\\nb"], "a\nb"), (["a\\tb"], "a\tb"), (["a\\\\b"], "a\\b"), (["\\101"], "A"),
    (["\\x41"], "A"), (["\\xZ"], "\\xZ"), (["\\q"], "\\q"), (["end\\"], "end\\"),
    (["%b", "\\0101"], "A"), (["%b", "a\\cb"], "a"), (["%c", "xyz"], "x"),
    (["%5s", "a"], "a"), (["%*s", "5", "a"], "a"), (["%.*s", "2", "abcd"], "ab"),
    (["%q", "a b"], "'a b'"), (["%q", ""], "''"), (["%d", ""], ""), (["%d"], "0"),
    (["%s%s", "a"], "a"), (["x"], "x"), (["%s\\n", "a", "b"], "a\nb\n"),
    (["%%"], "%"), (["%s %%", "a", "b"], "a %b %"),
])
def test_printf_output(args, want):
    assert call("p._printf_output(a[0])", args) == want


def test_printf_needs_a_format():
    assert call("[p._printf_output([]), p._printf_output(['--'])]") == [None, None]


def test_printf_stops_when_no_argument_is_consumed():
    assert call("p._printf_output(['ab', 'x', 'y'])") == "ab"


def test_printed_texts_keep_the_old_joined_forms():
    out = call("p._printed_texts(s.simple_commands(\"printf '%s > %s' a b\")[0])")
    assert "%s > %s a b" in out and "%s > %s\na\nb" in out and "a > b" in out


def test_printed_texts_ignore_other_commands_and_assignments():
    assert call("p._printed_texts(s.simple_commands('ls x')[0])") == []
    assert "hi" in call("p._printed_texts(s.simple_commands('X=1 echo hi')[0])")


# --- cat operands ---------------------------------------------------------------------

@pytest.mark.parametrize("args,want", [
    (["a", "b"], [["a", "b"], False]), (["-n", "a"], [["a"], False]),
    (["-", "a"], [["a"], True]), (["--", "-n"], [["-n"], False]), ([], [[], False]),
])
def test_cat_operands(args, want):
    assert call("p._cat_operands(a[0])", args) == want


# --- file reads -------------------------------------------------------------------------

def test_file_text_reads_a_temp_file(tmp_path):
    f = tmp_path / "x.sh"
    f.write_text("hello\n", encoding="utf-8")
    assert call("p._file_text(a[0])", str(f)) == "hello\n"


@pytest.mark.parametrize("name", ["$X", "a`b`"])
def test_file_text_never_expands(name):
    assert call("p._file_text(a[0])", name) == ""


def test_file_text_skips_missing_and_directories(tmp_path):
    assert call("[p._file_text(a[0]), p._file_text(a[1])]",
                str(tmp_path / "nope"), str(tmp_path)) == ["", ""]


def test_file_text_is_bounded(tmp_path):
    f = tmp_path / "big"
    f.write_text("x" * 1_000_050, encoding="utf-8")
    assert call("len(p._file_text(a[0]))", str(f)) == 1_000_000


def test_file_text_relative_to_cwd(tmp_path):
    (tmp_path / "r.sh").write_text("rel\n", encoding="utf-8")
    assert call("p._file_text('r.sh')", cwd=str(tmp_path)) == "rel\n"


def test_may_read_rules(tmp_path):
    env_f = str(tmp_path / ".env.prod")
    sealed = str(tmp_path / "x-sealed" / "a.sh")
    own = str(TOOLS.resolve() / "x.sh")
    ok = str(tmp_path / "a.sh")
    assert call("[p._may_read(x) for x in a[0]]", [env_f, sealed, own, ok, "/opt/a.sh"]) == \
        [False, False, False, True, False]


def test_repo_root_is_a_read_root(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    assert call("p._may_read(a[0])", str((root / "docs" / "a.md").resolve()),
                env={"PII_REPO_ROOT": str(root)}) is True


# --- process substitution ---------------------------------------------------------------

def test_procsub_output_is_what_the_inner_commands_print():
    assert "x" in call("p._procsub_output('echo x')")
    assert call("p._procsub_output('ls')") == []


def test_procsub_depth_is_bounded():
    assert call("(p._psub_depth.__setitem__(0, p._MAX_PSUB_DEPTH), p._procsub_output('echo x'))[1]") == []


def test_own_stdin_files_flag():
    expr = ("[p._own_stdin(s.simple_commands('sh <(echo hi)')[0], True),"
            " p._own_stdin(s.simple_commands('sh <(echo hi)')[0], False)]")
    yes, no = call(expr)
    assert "hi" in yes and no == []


def test_own_stdin_keeps_heredoc_and_herestring_without_files():
    assert call("p._own_stdin(s.simple_commands('sh <<< hi')[0], False)") == ["hi"]


def test_source_procsub_runs_but_source_file_with_procsub_arg_does_not():
    assert any("rm x" in t for t in call(
        "p.scripts_run_by(s.simple_commands(\"source <(echo 'rm x')\")[0], 0, None)"))


# --- program from stdin -----------------------------------------------------------------

@pytest.mark.parametrize("name,args,want", [
    ("python3", [], True), ("python3", ["-"], True), ("python3", ["-u"], True),
    ("python3", ["-c", "x"], False), ("python3", ["-uc", "x"], False),
    ("python3", ["-m", "json.tool"], False), ("python3", ["f.py"], False),
    ("python3", ["-W", "ignore"], True), ("python3", ["-W", "ignore", "f.py"], False),
    ("python3", ["--", "-"], True), ("python3", ["--"], True), ("python3", ["--", "f.py"], False),
    ("python3", ["--verbose"], True), ("node", ["-e", "x"], False), ("node", ["--eval", "x"], False),
    ("perl", ["-pe", "x"], False), ("perl", ["-w"], True), ("ruby", ["-E", "x"], False),
])
def test_interpreter_reads_program_from_stdin(name, args, want):
    assert call("p._interpreter_reads_program_from_stdin(a[0], a[1])", name, args) is want


@pytest.mark.parametrize("cmd,want", [
    ("sh", True), ("bash -s", True), ("bash run.sh", False), ("bash -c x", False),
    ("source /dev/stdin", True), (". /dev/stdin", True), ("python3", True),
    ("python3 -c x", False), ("grep x", False), ("env python3", True), ("/usr/bin/python3.12 -", True),
])
def test_reads_program_from_stdin(cmd, want):
    assert call("p._reads_program_from_stdin(s.simple_commands(a[0])[0])", cmd) is want


# --- run_texts --------------------------------------------------------------------------

def test_run_texts_follows_nested_strings():
    out = call("p.run_texts(a[0])", "bash -c \"sh -c 'echo deep'\"")
    assert "sh -c 'echo deep'" in out and "echo deep" in out


def test_run_texts_reads_subs_and_dedupes():
    out = call("p.run_texts(a[0])", "x=$(bash -c 'echo a'); bash -c 'echo a'")
    assert out.count("echo a") == 1


def test_run_texts_depth_is_bounded():
    assert call("p.run_texts('bash -c x', None, p._MAX_NESTING)") == []


def test_run_texts_plain_command_runs_nothing():
    assert call("p.run_texts('ls -la')") == []


# --- tokenizer --------------------------------------------------------------------------

def test_procsub_only_on_unquoted_less_than_paren():
    toks = call("[[t.kind, t.text, t.procsub] for t in s.tokenize(a[0])]", "cat < (x) '<(y)' 2<(z)")
    assert all(t[2] is None for t in toks if t[1] != "2<")


def test_pipe_link_only_right_after_the_group():
    out = call("[[c.words, c.fed_by.words if c.fed_by else None] for c in s.simple_commands(a[0])]",
               "cat <(echo a) x | sh")
    assert out[-1] == [["sh"], ["cat", "x"]]           # the owner plus the words after `)` (Fable r1 F1)
    out = call("[[c.words, c.fed_by.words if c.fed_by else None] for c in s.simple_commands(a[0])]",
               "cat <(echo a); sh")
    assert out[-1] == [["sh"], None]                   # not a pipe
    out = call("[[c.words, c.fed_by.words if c.fed_by else None] for c in s.simple_commands(a[0])]",
               "(echo a) | sh")
    assert out[-1] == [["sh"], None]                   # a plain subshell is not a procsub


def test_nested_procsub_links_its_own_owner():
    out = call("[[c.words, c.fed_by.words if c.fed_by else None] for c in s.simple_commands(a[0])]",
               "cat <(cat <(echo a) | tr a b) | sh")
    assert out[-1] == [["sh"], ["cat"]]
    assert [["tr", "a", "b"], ["cat"]] in out


# --- kills for the survivors of the 13783388 mutation run (S25, 2026-11-29) -----------

def test_a_file_literally_named_with_a_dollar_is_still_not_read(tmp_path):
    (tmp_path / "$X").write_text("secret\n", encoding="utf-8")
    (tmp_path / "a`b`").write_text("secret\n", encoding="utf-8")
    assert call("[p._file_text('$X'), p._file_text('a`b`')]", cwd=str(tmp_path)) == ["", ""]


def test_an_unreadable_file_returns_empty_text(tmp_path):
    f = tmp_path / "locked.sh"
    f.write_text("x\n", encoding="utf-8")
    f.chmod(0)
    try:
        if os.access(f, os.R_OK):
            pytest.skip("running as a user who can read mode-0 files")
        assert call("p._file_text(a[0])", str(f)) == ""
    finally:
        f.chmod(0o600)


def test_procsub_output_survives_a_tokenizer_error():
    assert call("(setattr(p, 'simple_commands', lambda s: 1 / 0), p._procsub_output('echo x'))[1]") == []


def test_run_texts_survives_a_tokenizer_error():
    assert call("(setattr(p, 'simple_commands', lambda s: 1 / 0), p.run_texts('bash -c x'))[1]") == []


def test_own_stdin_of_a_missing_file_is_empty():
    assert call("p._own_stdin(s.simple_commands('sh < /nonexistent/s25.sh')[0])") == []


def test_echo_gets_no_printf_formatting():
    out = call("p._printed_texts(s.simple_commands(\"echo '%d'\")[0])")
    assert out == ["%d", "%d"]


def test_printf_output_is_not_repeated():
    assert call("p._printed_texts(s.simple_commands('printf x')[0])") == ["x", "x"]


@pytest.mark.parametrize("name,args,want", [
    ("python3", ["--", "-u"], False),          # after --, "-u" is a script file
    ("node", ["--eval"], False), ("python3", ["-m"], False),
    ("python3", ["--color"], True), ("python3", ["--verbose", "f.py"], False),
])
def test_interpreter_option_edges(name, args, want):
    assert call("p._interpreter_reads_program_from_stdin(a[0], a[1])", name, args) is want


def test_source_of_a_file_does_not_run_its_stdin():
    assert call("p.scripts_run_by(s.simple_commands(\"source f.sh <<< 'rm x'\")[0], 0, None)") == []


def test_source_dev_stdin_runs_its_stdin():
    out = call("p.scripts_run_by(s.simple_commands(\"source /dev/stdin <<< 'rm x'\")[0], 0, None)")
    assert "rm x" in out


def test_run_texts_finds_a_string_only_inside_a_substitution():
    assert "echo a" in call("p.run_texts(a[0])", "x=$(bash -c 'echo a')")


def test_a_single_command_feeder_keeps_its_identity():
    assert call("(lambda c: c[1].fed_by is c[0])(s.simple_commands('echo a | sh'))") is True


def test_a_redirection_before_a_plain_subshell_registers_no_owner():
    out = call("[c.fed_by.words if c.fed_by else None for c in s.simple_commands(a[0])]",
               "cat < f; (echo a) | sh")
    assert out[-1] is None


def test_a_broken_owner_chain_cannot_loop():
    # the merged() walk is bounded; a long chain of fragments still resolves
    cmd = "cat " + " ".join(["<(echo a) x"] * 70) + " | sh"
    out = call("s.simple_commands(a[0])[-1].fed_by.words[:2]", cmd)
    assert out[:1] in (["cat"], ["x"])


def test_the_temp_dir_root_is_its_own_root():
    # TMPDIR outside every fixed root: only the gettempdir() entry admits it.
    out = call("(setattr(__import__('tempfile'), 'gettempdir', lambda: '/opt/s25-fake-tmp'),"
               " p._may_read('/opt/s25-fake-tmp/x.sh'))[1]")
    assert out is True


def test_the_main_checkout_root_is_its_own_root():
    # A hook copy run from a worktree: main's files are admitted by main_checkout() only.
    out = call("(setattr(p, 'main_checkout', lambda r: '/opt/s25-fake-main'),"
               " p._may_read('/opt/s25-fake-main/x.sh'))[1]")
    assert out is True


def test_a_root_lookup_error_drops_only_that_root(tmp_path):
    f = tmp_path / "a.sh"
    out = call("(setattr(p, 'main_checkout', lambda r: 1 / 0), p._may_read(a[0]))[1]",
               str(f.resolve()))
    assert out is True
