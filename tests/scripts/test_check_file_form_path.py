"""Tests for tools/check_file_form_path.py and outside_text.file_form_refusals (S16 wave 1).

The hook is a PreToolUse Bash hook. It reads the command with the recognize-or-refuse
reader in tools/shell_tokens.py and refuses (exit 2):

* a command the reader returns Unreadable, when it stops at a backtick or its text may hold
  a form (cat with a later separate --, in any quoting); another Unreadable command passes;
* every running substitution, at any depth, that holds a simple command with a literal word
  whose basename is cat and a later literal word -- (G21 class 2, narrowed by RULING Q289 b:
  a non-literal program word followed by -- that is not cat is class 3 and passes);
* a body that is exactly `cat -- PATH` whose PATH is not a path write_value made
  (RULING Q288 a): PATH must be one unquoted word naming a file in outside_text.VALUE_DIR
  with write_value's generated name.

Every other command exits 0. A payload that is not a JSON tool call exits 0; the hook
never exits 1. Placeholder paths only.

S16_TOOLS_DIR overrides the tools directory (the guarded files are built in a scratch tree
until the owner installs them).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S16_TOOLS_DIR") or REPO / "tools")
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(TOOLS))
# A conftest may have imported the worktree copy of shell_tokens first; the reader under
# test is the one in TOOLS.
if "shell_tokens" in sys.modules and Path(sys.modules["shell_tokens"].__file__).parent != TOOLS:
    del sys.modules["shell_tokens"]
import shell_tokens  # noqa: E402,F401  (pins the TOOLS copy in sys.modules)

import outside_text  # noqa: E402
from outside_text import file_form_refusals  # noqa: E402

HOOK = TOOLS / "check_file_form_path.py"
MADE = str(outside_text.VALUE_DIR / ("v-" + "0123456789abcdef" * 2 + ".txt"))
MADE2 = str(outside_text.VALUE_DIR / ("v-" + "fedcba9876543210" * 2 + ".txt"))

UNREADABLE = "unreadable"
CAT = "cat_bearing"
NOT_MADE = "path_not_from_write_value"


def _run(payload) -> subprocess.CompletedProcess:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    env = dict(os.environ, PYTHONPATH=str(REPO / "tools"), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, str(HOOK)], input=data, capture_output=True,
                          text=True, timeout=60, env=env)


def _cmd(command: str) -> subprocess.CompletedProcess:
    return _run({"tool_name": "Bash", "tool_input": {"command": command}})


def _reasons(command: str) -> list[str]:
    return [r.reason for r in file_form_refusals(command)]


# (name, command, reason classes in order)
BLOCK = [
    # G21 class 2: a literal cat with a later literal -- in a running body.
    ("cat_then_command", 'echo "$(cat -- a; touch MARK)"', [CAT]),
    ("command_then_cat", "echo \"$(echo x; cat -- 'a b')\"", [CAT]),
    ("cat_in_middle", "echo \"$(printf ok; cat -- 'a b'; touch MARK)\"", [CAT]),
    ("cat_with_sub_path", 'echo "$(cat -- $(x))"', [CAT]),
    ("command_wrapper", "echo \"$(command cat -- 'a b')\"", [CAT]),
    ("stdbuf_wrapper", "echo \"$(stdbuf -o0 cat -- 'a b')\"", [CAT]),
    ("cat_option_before_dashdash", "echo \"$(cat -n -- 'a b')\"", [CAT]),
    ("backslash_cat", "echo \"$(\\cat -- 'a b')\"", [CAT]),
    ("quoted_cat", "echo \"$('cat' -- 'a b')\"", [CAT]),
    ("cat_semicolon", 'echo "$(cat --;id)"', [CAT]),
    ("bin_cat_basename", "x=$(/bin/cat -- 'a b')", [CAT]),                   # 3186.F10
    # /usr/bin/cat has basename cat, so the body has the one accepted shape; its PATH a is
    # not write_value-made.
    ("usr_bin_cat_basename", 'echo "$(/usr/bin/cat -- a)"', [NOT_MADE]),
    ("quoted_dashdash", "echo \"$(cat '--' 'a b')\"", [CAT]),
    ("param_word_unquoted", "echo ${X:-$(cat -- a;id)}", [CAT]),             # 3095.F1
    ("param_word_dq_apostrophe", "echo ${X:-\"it's $(cat -- a; touch MARK)\"}", [CAT]),  # 3113.F1
    ("continuation_after_dashdash", 'echo "$(cat -- \\\n/tmp/x;id)"', [CAT]),   # 3097.F2
    ("nested_bash_c", "bash -c 'echo \"$(cat -- a; touch MARK)\"'", [CAT]),
    ("nested_program_in_body", "echo \"$(bash -c 'cat -- \"a b\"')\"", [CAT]),
    ("pipe_in_body", 'echo "$(cat -- a | wc -c)"', [CAT]),
    # sh reading a pipe from cat: shell stdin not literal (G19), Unreadable.
    ("pipe_to_sh_in_body", 'echo "$(cat -- a | sh)"', [UNREADABLE]),
    ("redirect_in_body", 'echo "$(cat -- a >out)"', [CAT]),
    ("assignment_in_body", 'echo "$(X=1 cat -- ' + MADE + ')"', [CAT]),
    ("two_paths", 'echo "$(cat -- ' + MADE + ' ' + MADE2 + ')"', [CAT]),
    ("second_form_bad", 'echo "$(cat -- ' + MADE + ')$(cat -- b;id)"', [CAT]),
    # Q288 a: the one accepted shape, with a PATH write_value did not make.
    ("relative_path", 'echo "$(cat -- out.txt)"', [NOT_MADE]),
    ("tmp_path", 'echo "$(cat -- /tmp/v.txt)"', [NOT_MADE]),
    ("made_name_other_folder", 'echo "$(cat -- /tmp/v-' + "0" * 32 + '.txt)"', [NOT_MADE]),
    ("value_dir_other_name", 'echo "$(cat -- ' + str(outside_text.VALUE_DIR / "x.txt") + ')"',
     [NOT_MADE]),
    ("value_dir_dotdot", 'echo "$(cat -- ' + str(outside_text.VALUE_DIR) + '/../x.txt)"',
     [NOT_MADE]),
    ("made_path_quoted", "echo \"$(cat -- '" + MADE + "')\"", [CAT]),
    ("variable_path", 'echo "$(cat -- $T)"', [CAT]),
    ("by_file_spaced", 'echo "' + outside_text.by_file("/tmp/a b") + '"', [CAT]),  # 3113.F5
    ("by_file_closing_path", 'echo "' + outside_text.by_file('a"); touch MARK; echo "') + '"',
     [CAT]),                                                                 # 3182.F5
    # G22: an unquoted heredoc body runs its substitutions; quotes there are text.
    ("heredoc_dq_form", 'cat <<EOF\n"$(cat -- a; touch MARK)"\nEOF', [CAT]),
    ("heredoc_odd_dq", "cat <<EOF\nit\"s '$(cat -- a; touch MARK)'\nEOF", [CAT]),
    ("heredoc_not_made", "cat <<EOF\n$(cat -- out.txt)\nEOF", [NOT_MADE]),
    # Unreadable, and it stops at a backtick or its text may hold a form.
    ("backtick_form", "echo `cat -- a;id`", [UNREADABLE]),
    ("backtick_no_form", "echo `date`", [UNREADABLE]),
    ("ansi_c_cat", "echo \"$(c$''at -- 'a b')\"", [UNREADABLE]),               # 3113.F3
    ("eval_ansi_c", "eval $'\\x24(cat -- a; touch MARK)'", [UNREADABLE]),     # 3182.F11
    ("brace_cat_dashdash", "echo $({cat,--,/tmp/x})", [UNREADABLE]),         # 3186.F2
    ("ansi_c_hex_cat", "echo \"$($'\\x63at' -- a)\"", [UNREADABLE]),
    ("function_body_form", 'f(){ t --title "$(cat -- $1)"; }; f /tmp/a', [UNREADABLE]),
    ("function_then_form", 'f(){ :; }; t "$(cat -- /tmp/a)"', [UNREADABLE]),
    ("brace_then_injected_path", 'ls {a,b}; t "$(cat -- ' + MADE + '; touch MARK)"', [UNREADABLE]),
    ("brace_made_then_bad", 'ls {a,b}; t "$(cat -- ' + MADE + ')" "$(cat -- b)"', [UNREADABLE]),
    ("procsub_quoted_words", "diff <(ls) x; t \"$('cat' \"--\" a)\"", [UNREADABLE]),
    ("procsub_quoted_separator", "diff <(ls) x; t \"$(cat 'a;b' -- c)\"", [UNREADABLE]),
    ("procsub_continuation", 'diff <(ls) x; t "$(cat \\\n-- c)"', [UNREADABLE]),
    ("procsub_option", 'diff <(ls) x; t "$(/bin/cat -u -- c)"', [UNREADABLE]),
    ("file_write_then_form", "cat > x.py <<'E'\nx=1\nE\nls {a,b}; t \"$(cat -- a)\"", [UNREADABLE]),
    ("second_heredoc_form", "ls {a,b}\ncat > x.py <<'E'\n$(cat -- a)\nE", [UNREADABLE]),
    ("unquoted_file_write", "cat > x.txt <<E\n$(cat -- a)\nE\nls {a,b}", [UNREADABLE]),
    ("backtick_in_param", "echo ${X:-`echo $(cat -- a; touch MARK)`}", [UNREADABLE]),  # 3113.F2
    ("unterminated", 'echo "$(cat -- /tmp/x;id', [UNREADABLE]),
    # \$( leaves an unquoted ( : bash and zsh both refuse to parse it.
    ("escaped_dollar", "echo \\$(cat -- a\\;id)", [UNREADABLE]),
]

PASS = [
    ("made_path", 'echo "$(cat -- ' + MADE + ')"'),
    ("made_path_tool", 'python3 tools/x.py --name "$(cat -- ' + MADE + ')"'),
    ("made_path_unquoted_sub", "x=$(cat -- " + MADE + ")"),
    ("by_file_made", 'echo "' + outside_text.by_file(MADE) + '"'),
    ("two_made_forms", 'echo "$(cat -- ' + MADE + ')" "$(cat -- ' + MADE2 + ')"'),
    ("heredoc_made", "cat <<EOF\n$(cat -- " + MADE + ")\nEOF"),
    ("empty_form", 'echo "$(cat --)"'),
    ("no_form", "ls -la; echo hi"),
    ("single_quoted_form", "echo '$(cat -- a; touch MARK)'"),
    ("single_quoted_backtick", "echo '`cat -- a;id`'"),                      # 3112.F1
    ("comment_backtick", "echo hi # `cat -- a;id`"),                        # 3113.F4
    ("comment_after_made", 'echo "$(cat -- ' + MADE + ')" # $(cat -- b;id)'),  # 3114.F1
    ("quoted_heredoc_form", "cat <<'EOF'\n$(cat -- a; touch MARK)\nEOF"),
    ("plain_cat_outside_sub", "cat -- 'a b'"),
    ("cat_without_dashdash", "echo \"$(cat 'a b')\""),                       # class 3
    ("cat_help", 'echo "$(cat --help)"'),                                    # 3186.F5
    ("dashdash_substring", 'echo "$(git log --oneline -1)"'),                # 3186.F5
    ("grep_dashdash", 'echo "$(grep -n -- x f.txt)"'),
    ("variable_program", 'P=printf; echo "$($P -- a)"'),                     # Q289 b
    ("variable_program_c", 'echo "$($C -- a)"'),                             # Q289 b
    # Unreadable, and the text holds no form.
    ("brace_expansion", "echo {a,b}"),
    ("process_substitution", "diff <(ls) <(ls)"),
    ("printf_ansi_c", "git commit -m \"$(printf %s $'hello')\""),            # 3181.F2
    ("array_word", "echo ${arr[@]} $(date)"),                                # 3182.F3
    ("function_definition", 'g(){ grep -n "$1" "$2" | head; }; g a b'),
    ("function_cat", 'q(){ cat "$1" | cut -c1-9; }; q a; git diff -- docs/'),
    ("dashdash_before_cat", "ls {a,b}; git log -- cat"),
    ("pipestatus",'ls | tail -1; echo "rc ${pipestatus[1]}"'),
    ("case", "case $f in *.txt) cat $f;; esac"),
    ("script_in_variable", "bash $D/t.sh"),
    ("arith_substitution", "echo $(( $(date +%s) / 60 ))"),
    ("function_with_made_form", 'f(){ :; }; t "$(cat -- ' + MADE + ')"'),
    ("file_write_holding_form", "cat > x.py <<'E'\n$(cat -- a)\nE\nls {a,b}"),
    ("status", "echo $?"),
    ("arith", "echo $((n+1))"),
    ("param_strip", "echo ${x%.md}"),
    ("git_commit_heredoc", "git commit -m \"$(cat <<'EOF'\nsubject\n\nbody $(x)\nEOF\n)\""),
    ("other_substitutions", 'echo "$(date +%s) $(git rev-parse HEAD)"'),
]


@pytest.mark.parametrize("name,command,reasons", BLOCK, ids=[r[0] for r in BLOCK])
def test_predicate_block_reasons(name, command, reasons):
    assert _reasons(command) == reasons


@pytest.mark.parametrize("name,command", PASS, ids=[r[0] for r in PASS])
def test_predicate_pass(name, command):
    assert file_form_refusals(command) == []


@pytest.mark.parametrize("name,command,reasons", BLOCK, ids=[r[0] for r in BLOCK])
def test_hook_blocks(name, command, reasons):
    r = _cmd(command)
    assert r.returncode == 2, r.stderr
    assert "BLOCKED check_file_form_path" in r.stderr
    assert reasons[0] in r.stderr


@pytest.mark.parametrize("name,command", PASS, ids=[r[0] for r in PASS])
def test_hook_passes(name, command):
    r = _cmd(command)
    assert (r.returncode, r.stderr) == (0, "")


def test_heredoc_rows_are_refused():
    # Done-when line `-k heredoc`: the two G22 spellings exit 2.
    for cmd in ('cat <<EOF\n"$(cat -- a; touch MARK)"\nEOF',
                "cat <<EOF\nit\"s '$(cat -- a; touch MARK)'\nEOF"):
        assert _cmd(cmd).returncode == 2


def test_unreadable_message_names_construct_and_offset():
    r = _cmd("echo `date`")
    assert r.returncode == 2
    assert "backtick" in r.stderr and "offset 5" in r.stderr


def test_refusal_carries_offset_of_the_body():
    [ref] = file_form_refusals('echo "$(cat -- a; touch MARK)"')
    assert ref.offset == 6


def test_block_message_cuts_long_detail():
    long_path = "/tmp/" + "a" * 300
    r = _cmd('echo "$(cat -- ' + long_path + ')"')
    assert r.returncode == 2
    assert long_path not in r.stderr


@pytest.mark.parametrize("payload", ["", "not json", "[1, 2]", "{", json.dumps({"tool_input": {}}),
                                     json.dumps({"tool_input": {"command": ""}}),
                                     json.dumps({"tool_input": "x"}),
                                     json.dumps({"tool_input": {"command": 5}})])
def test_hook_exits_0_on_payload_it_cannot_use(payload):
    r = _run(payload)
    assert (r.returncode, r.stderr) == (0, "")


def test_hook_never_exits_1_on_odd_commands():
    for cmd in ["\x00", "$(", ")", "'", '"', "\\", "<<", "<<EOF", "${", "$((", "\n" * 3]:
        assert _cmd(cmd).returncode in (0, 2), repr(cmd)


def test_importing_the_hook_does_not_run_it():
    payload = json.dumps({"tool_input": {"command": "echo `date`"}})
    env = dict(os.environ, PYTHONPATH=str(REPO / "tools"))
    r = subprocess.run([sys.executable, "-c", "import check_file_form_path"], input=payload,
                       capture_output=True, text=True, timeout=60, cwd=TOOLS, env=env)
    assert (r.returncode, r.stderr) == (0, "")


def test_hook_refuses_a_payload_cut_off_at_the_size_limit():
    # hook_runtime stops reading at MAX_STDIN_BYTES and marks the payload truncated; the
    # command could not be seen, so a BLOCK-tier hook refuses it.
    import hook_runtime
    big = json.dumps({"tool_name": "Bash",
                      "tool_input": {"command": "echo " + "a" * hook_runtime.MAX_STDIN_BYTES}})
    r = _run(big)
    assert r.returncode == 2
    assert "cut off" in r.stderr
    assert "check failed" not in r.stderr


def test_hook_refuses_when_the_check_raises():
    # An error inside the check on a real command is a refusal (exit 2), never exit 1.
    code = ("import runpy, sys\n"
            f"sys.path.insert(0, {str(TOOLS)!r})\n"
            "import outside_text\n"
            "def boom(_):\n    raise RuntimeError('x')\n"
            "outside_text.file_form_refusals = boom\n"
            f"sys.argv = [{str(HOOK)!r}]\n"
            f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n")
    env = dict(os.environ, PYTHONPATH=str(REPO / "tools"))
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}})
    r = subprocess.run([sys.executable, "-c", code], input=payload, capture_output=True,
                       text=True, timeout=60, env=env)
    assert r.returncode == 2, r.stderr
    assert "check failed on this command (RuntimeError)" in r.stderr
