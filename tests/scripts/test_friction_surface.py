"""Tests for tools/friction_surface.py — shared friction surface/nature derivation.

Covers the existing behavior (tools/*.py extraction, env-prefix fallback) AND the
2026-06-02 improvements (PreToolUse-block attribution + inline `python3 -c`
attribution) that replace coarse bash:cd / bash:git buckets.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))

import pytest  # noqa: E402
import friction_surface as fs  # noqa: E402


# --- existing behavior must be preserved ---

def test_explicit_tools_script():
    cmd = "cd ~/proj && PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update"
    assert fs.derive_surface("Bash", cmd, "") == "pipe_write.py"


def test_env_prefix_fallback_to_first_real_token():
    cmd = "PYTHONIOENCODING=utf-8 git status"
    assert fs.derive_surface("Bash", cmd, "") == "bash:git"


def test_non_bash_tool():
    assert fs.derive_surface("Edit", "", "anything") == "tool:Edit"


def test_excluded_script_does_not_become_surface():
    cmd = "cd ~/proj && python3 tools/friction_log.py append x y"
    # friction_log.py is excluded; falls through to first-token (cd).
    assert fs.derive_surface("Bash", cmd, "") == "bash:cd"


# --- NEW: PreToolUse block attribution (was bash:git / bash:cd) ---

def test_block_attributes_to_operand_script():
    err = (
        "PreToolUse:Bash hook error: [python3 /Users/x/tools/check_todo_write_kwargs.py]: "
        "BLOCKED: todo_write.py invoked with --priority (kwarg). Argparse will reject this."
    )
    # Compound command whose first token is git, so tools/ parse misses.
    cmd = "cd ~/proj && git rev-parse && python3 todo_write.py add 'x' --priority High"
    # RULING Q9 (2026-11-16): a hook that blocked as designed is filed on its own
    # block:<hook> surface (model-habit ladder); the operand stays in the nature text.
    assert fs.derive_surface("Bash", cmd, err) == "block:check_todo_write_kwargs.py"


def test_block_falls_back_to_check_script():
    err = (
        "PreToolUse:Bash hook error: [python3 /Users/x/tools/check_bare_python.py]: "
        "BLOCKED: bare `python` invocation detected."
    )
    cmd = "cd ~/proj && python tools/pipeline_staleness.py"
    # RULING Q10 (2026-11-16): the harness header names the hook and wins over a
    # tools/*.py named in the command (SCRIPT_RE used to win).
    assert fs.derive_surface("Bash", cmd, err) == "block:check_bare_python.py"


def test_block_check_script_when_no_tools_in_command():
    err = (
        "PreToolUse:Bash hook error: [python3 /Users/x/tools/check_bare_python.py]: "
        "BLOCKED: bare `python` invocation detected."
    )
    cmd = "python somescript.py"  # no tools/, no BLOCKED operand .py
    assert fs.derive_surface("Bash", cmd, err) == "block:check_bare_python.py"


# --- NEW: inline python -c attribution (was bash:cd Traceback) ---

def test_inline_c_attributes_to_imported_module():
    cmd = (
        "cd ~/.claude/skills/ss/scripts && PYTHONIOENCODING=utf-8 python3 -c "
        '"import ss_log_append as L; L.append_entry(event=1)"'
    )
    err = (
        "Traceback (most recent call last):\n"
        '  File "<string>", line 1, in <module>\n'
        "TypeError: append_entry() got an unexpected keyword argument 'event'"
    )
    assert fs.derive_surface("Bash", cmd, err) == "ss_log_append.py"


def test_inline_c_prefers_real_pyfile_in_traceback():
    cmd = 'cd ~/x && python3 -c "import ss_log_append as L; L.mark_seen()"'
    err = (
        "Traceback (most recent call last):\n"
        '  File "<string>", line 1, in <module>\n'
        '  File "/Users/x/skills/ss/scripts/ss_log_append.py", line 40, in mark_seen\n'
        "FileNotFoundError: [Errno 2] No such file"
    )
    assert fs.derive_surface("Bash", cmd, err) == "ss_log_append.py"


def test_inline_c_stdlib_only_import_is_not_a_fake_surface():
    cmd = 'python3 -c "import os; print(1/0)"'
    err = "ZeroDivisionError: division by zero"
    # os is stdlib noise -> inline:os, not os.py
    assert fs.derive_surface("Bash", cmd, err) == "inline:os"


def test_inline_c_no_import():
    cmd = "python3 -c \"print(1/0)\""
    err = "ZeroDivisionError: division by zero"
    assert fs.derive_surface("Bash", cmd, err) == "inline-python"


# --- NEW: comma-separated import list prefers first non-stdlib (Defect B, 2026-06-05) ---

def test_inline_c_comma_import_prefers_non_stdlib():
    # Real 2026-06-05 shape: traceback has only <string>/<frozen> frames, and the
    # -c body leads with stdlib imports before the real module. Must NOT log inline:os.
    cmd = (
        "cd ~/x && PYTHONIOENCODING=utf-8 python3 -c "
        '"import os, glob, shutil, ss_log_append as s; s.mark_seen(1,2,3)"'
    )
    err = (
        "Traceback (most recent call last):\n"
        '  File "<string>", line 1, in <module>\n'
        '  File "<frozen genericpath>", line 91, in getmtime\n'
        "FileNotFoundError: [Errno 2] No such file"
    )
    assert fs.derive_surface("Bash", cmd, err) == "ss_log_append.py"


def test_inline_c_all_stdlib_comma_import_still_inline():
    cmd = 'python3 -c "import os, sys, json; print(1/0)"'
    err = "ZeroDivisionError: division by zero"
    assert fs.derive_surface("Bash", cmd, err) == "inline:os"


# --- NEW: python heredoc attribution (2026-07-08 friction-log audit) -------
# `python3 <<EOF ... EOF` was falling through every check to the generic
# bash:<first-token> fallback (e.g. "bash:cd"), and the short/truncated
# traceback text these tend to produce ("File \"<string>\", line 4" with no
# exception line) is generic enough that unrelated heredoc scripts collide at
# Jaccard 1.0 in dedup — silently merging distinct one-off failures into one
# wrongly-promoted row.

def test_heredoc_attributes_to_imported_module():
    cmd = "cd /repo && python3 <<'EOF'\nimport ss_log_append\nss_log_append.mark_seen('x')\nEOF"
    err = 'File "<string>", line 2\nAttributeError: nope'
    assert fs.derive_surface("Bash", cmd, err) == "ss_log_append.py"


def test_heredoc_unquoted_delimiter():
    cmd = "cd /repo && python3 <<EOF\nimport pipeline_staleness\nEOF"
    err = "File \"<string>\", line 1\nImportError: bad"
    assert fs.derive_surface("Bash", cmd, err) == "pipeline_staleness.py"


def test_heredoc_prefers_real_pyfile_in_traceback():
    cmd = "python3 <<'EOF'\nimport ss_log_append\nss_log_append.mark_seen('x')\nEOF"
    err = (
        'File "<string>", line 2, in <module>\n'
        '  File "/Users/x/tools/ss_log_append.py", line 40, in mark_seen\n'
        "FileNotFoundError: [Errno 2] No such file"
    )
    assert fs.derive_surface("Bash", cmd, err) == "ss_log_append.py"


def test_heredoc_no_import_falls_back_to_heredoc_label():
    # Truncated/generic traceback with no importable module and no real .py
    # frame — must NOT collide with the -c fallback label (distinguishable
    # so a -c failure and a heredoc failure don't merge into one row either).
    cmd = "cd /repo && python3 <<'EOF'\nx = 1/0\nEOF"
    err = 'File "<string>", line 1'
    assert fs.derive_surface("Bash", cmd, err) == "inline-python-heredoc"


def test_heredoc_stdlib_only_import_is_not_a_fake_surface():
    cmd = "python3 <<'EOF'\nimport os\nprint(1/0)\nEOF"
    err = "ZeroDivisionError: division by zero"
    assert fs.derive_surface("Bash", cmd, err) == "inline:os"


# --- NEW: heredoc unbounded-fallback hardening (code review, 2026-07-08) ---
# _heredoc_body() no longer sweeps the unbounded command remainder into "the
# body" when no closing delimiter is found — it returns "" (safe generic
# fallback) instead of scanning unrelated later text for imports.

def test_heredoc_unterminated_falls_back_to_generic_label_not_unrelated_import():
    # No closing "EOF" line anywhere in the captured text; a later unrelated
    # "import numpy" must NOT get picked up as the surface.
    cmd = (
        "python3 <<EOF\n"
        "import json\n"
        'data = json.loads(open("foo.json").read())\n'
        "print(data)\n"
        "\n"
        "import numpy\n"
        "print(numpy.__version__)"
    )
    err = 'FileNotFoundError: foo.json'
    assert fs.derive_surface("Bash", cmd, err) == "inline-python-heredoc"


def test_heredoc_body_isolated_stops_at_unterminated_point():
    cmd = (
        "python3 <<EOF\n"
        "import json\n"
        "\n"
        "import numpy\n"
    )
    assert fs._heredoc_body(cmd) == ""


def test_heredoc_closing_delimiter_with_trailing_command_substitution_syntax():
    # "EOF)" closes a heredoc feeding a $(...) command substitution — a
    # common idiom (x=$(python3 <<EOF ... EOF)). The closing-line regex must
    # recognize this, not just a bare "EOF" alone on its line.
    cmd = (
        'x=$(python3 <<EOF\n'
        "import json\n"
        'data = json.loads(open("foo.json").read())\n'
        "EOF)"
    )
    body = fs._heredoc_body(cmd)
    assert "json" in body
    assert "EOF" not in body


def test_plain_cd_without_python_still_falls_back_to_bash_cd():
    # Sanity: the heredoc path must not fire on unrelated cd commands.
    cmd = "cd /repo && ls"
    err = "ls: cannot access 'x': No such file or directory"
    assert fs.derive_surface("Bash", cmd, err) == "bash:cd"


# --- NEW: python_invoked command-position detection (masked-failure support, 2026-06-05) ---

def test_python_invoked_at_start():
    assert fs.python_invoked('python3 -c "x"') is True


def test_python_invoked_after_env_and_cd():
    assert fs.python_invoked('cd ~/x && PYTHONIOENCODING=utf-8 python3 -c "x"') is True


def test_python_invoked_after_pipe():
    assert fs.python_invoked("cat f | python3 script.py") is True


def test_python_invoked_with_real_masking_pipe():
    # The exact 2026-06-05 shape, including 2>&1 (& triggers a split) and | head.
    cmd = 'cd ~/x && PYTHONIOENCODING=utf-8 python3 -c "import x" 2>&1 | head -20'
    assert fs.python_invoked(cmd) is True


def test_python_invoked_path_prefixed():
    assert fs.python_invoked("/usr/bin/python3 foo.py") is True


def test_python_invoked_false_for_grep_substring():
    assert fs.python_invoked("grep -n python3 memory/friction-log.md") is False


def test_python_invoked_false_for_string_mention():
    assert fs.python_invoked('echo "run python3 now" | head') is False


def test_python_invoked_false_for_empty():
    assert fs.python_invoked("") is False


# --- nature ---

def test_nature_prefers_json_message():
    err = '{"status": "error", "message": "Unknown flag: --due"}'
    assert fs.derive_nature(err, "auto") == "[auto] Unknown flag: --due"


def test_nature_tag_is_configurable():
    err = "Traceback (most recent call last):\nTypeError: boom"
    out = fs.derive_nature(err, "auto-stop")
    assert out.startswith("[auto-stop] ")
    assert "|" not in out


def test_nature_strips_pipes_and_newlines():
    err = "bad | thing\nsecond line"
    out = fs.derive_nature(err)
    assert "|" not in out and "\n" not in out


def test_nature_traceback_strips_harness_footer():
    # The harness appends "Shell cwd was reset ..." after a cd; the nature must be
    # the exception line, not the footer (2026-06-05 regression).
    err = (
        "Traceback (most recent call last):\n"
        '  File "<string>", line 3, in <module>\n'
        "TypeError: append_entry() got an unexpected keyword argument 'event'\n"
        "Shell cwd was reset to /Users/someone/projects/example-repo"
    )
    out = fs.derive_nature(err, "auto-stop")
    assert out.startswith("[auto-stop] TypeError: append_entry()")
    assert "Shell cwd was reset" not in out


def test_nature_traceback_uses_exception_line_not_header():
    err = (
        "Traceback (most recent call last):\n"
        '  File "<string>", line 1, in <module>\n'
        "TypeError: append_entry() got an unexpected keyword argument 'event'"
    )
    out = fs.derive_nature(err, "auto")
    assert out.startswith("[auto] TypeError: append_entry()")
    assert "Traceback (most recent" not in out


# --- looks_like_real_error (2026-07-08 masked-benign PostToolUseFailure guard) ---
# Gates the exit=? fallback: a chained/piped bash command can report a real
# nonzero exit driven by a benign downstream stage, while the only text we can
# extract is an EARLIER stage's successful stdout (no error signal in it).

def test_masked_benign_git_status_stdout():
    assert fs.looks_like_real_error("On branch main") is False


def test_masked_benign_shebang_line():
    assert fs.looks_like_real_error("#!/usr/bin/env python3") is False


def test_masked_benign_markdown_header():
    assert fs.looks_like_real_error("# Job Search To-Dos") is False


def test_real_error_traceback():
    assert fs.looks_like_real_error("Traceback (most recent call last):") is True


def test_real_error_pascalcase_exception():
    assert fs.looks_like_real_error(
        "FileNotFoundError: [Errno 2] No such file or directory"
    ) is True


def test_real_error_command_not_found():
    assert fs.looks_like_real_error("bash: python: command not found") is True


def test_real_error_permission_denied():
    assert fs.looks_like_real_error("Permission denied") is True


def test_real_error_gitignore_message():
    assert fs.looks_like_real_error(
        "ignored by one of your .gitignore files"
    ) is True


def test_empty_and_none_text_not_real_error():
    assert fs.looks_like_real_error("") is False
    assert fs.looks_like_real_error(None) is False


def test_substring_terror_does_not_false_match():
    # Lowercase "error" as a substring of an unrelated word must not match —
    # only PascalCase Python exception names or the bare word "error".
    assert fs.looks_like_real_error("Terror management theory") is False


def test_usage_line_is_a_real_error():
    # Regression: "usage:" always ends in a non-word char (the colon), so a
    # trailing \b right after it can never be satisfied (colon-to-space and
    # colon-to-end-of-string are not word-boundary transitions). This must be
    # its own alternative with only a leading \b, not folded into the
    # shared-trailing-\b group.
    assert fs.looks_like_real_error("usage: todo_write.py [-h]") is True
    assert fs.looks_like_real_error("usage:") is True


# --- is_excluded_bash: each exclusion on its own ------------------------------

def _bash(cmd):
    return {"input": {"command": cmd}}


def test_a_help_call_of_an_ordinary_script_is_excluded():
    assert fs.is_excluded_bash(_bash("python3 tools/pipe_write.py --help")) is True


def test_an_infrastructure_script_without_help_is_excluded():
    assert fs.is_excluded_bash(_bash("python3 tools/log_tool_failure.py x")) is True


def test_infrastructure_plus_an_ordinary_script_is_not_excluded():
    """Only an ALL-infrastructure command is skipped; a real script beside it still logs."""
    cmd = "python3 tools/friction_log.py list; python3 tools/pipe_write.py add x"
    assert fs.is_excluded_bash(_bash(cmd)) is False


# --- traceback_blame: who raised it, not who was named first (2026-11-25, S6 triage s.3) ---

_PY = "/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14"
# S6's live shape: pipe_write's usage error goes to stdout as JSON and usage text to stderr;
# `2>&1` merges them and the CALLER's json.load fails on the merged text.
S6_COMMAND = ('PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update Acme --bogus 2>&1 '
              '| python3 -c "import json,sys; print(json.load(sys.stdin))"')
S6_OUTPUT = (
    'usage: pipe_write.py [-h] [--repo-root REPO_ROOT] [--dry-run] {add,update,note,remove,restage} ...\n'
    'Traceback (most recent call last):\n'
    '  File "<string>", line 1, in <module>\n'
    f'  File "{_PY}/json/__init__.py", line 293, in load\n'
    f'  File "{_PY}/json/decoder.py", line 361, in raw_decode\n'
    'json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n')
PIPE_WRITE_OWN = (
    'Traceback (most recent call last):\n'
    '  File "/Users/someone/repo/tools/pipe_write.py", line 610, in <module>\n'
    '  File "/Users/someone/repo/tools/pipe_write.py", line 402, in cmd_update\n'
    'KeyError: \'Stage\'\n')
PIPE_WRITE_VIA_LIBRARY = (
    'Traceback (most recent call last):\n'
    '  File "/Users/someone/repo/tools/pipe_write.py", line 610, in <module>\n'
    '  File "/Users/someone/repo/tools/md_table.py", line 88, in write_atomic\n'
    'OSError: [Errno 28] No space left on device\n')


def test_s6_live_shape_blames_the_inline_caller_not_pipe_write():
    assert fs.derive_surface("Bash", S6_COMMAND, S6_OUTPUT) == "inline python3 (with pipe_write.py)"


def test_a_traceback_raised_inside_pipe_write_still_blames_pipe_write():
    cmd = "PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update Acme Applied"
    assert fs.derive_surface("Bash", cmd, PIPE_WRITE_OWN) == "pipe_write.py"
    # piped onward WITHOUT 2>&1, the tool's traceback stays on stderr, which the logger sees
    # next to the caller's own failure: the tool's frame is visible, so the tool keeps the blame
    piped = ('python3 tools/pipe_write.py update Acme Applied '
             '| python3 -c "import json,sys; json.load(sys.stdin)"')
    both = PIPE_WRITE_OWN + S6_OUTPUT.split("\n", 1)[1]
    assert fs.derive_surface("Bash", piped, both) == "pipe_write.py"


def test_with_2to1_a_tool_crash_is_not_visible_and_the_surface_keeps_the_tool_name():
    """Codex/Grok s4c F1, org ruling 2026-11-25: with `2>&1 |` the pipe consumes the tool's
    own traceback, so the logger sees only the caller's frames. A real crash and a usage error
    look identical there; S6's evidence favours the caller, and the surface still names the
    tool, so a grep for it finds every such row. Ambiguity pinned on purpose."""
    caller_only = S6_OUTPUT.split("\n", 1)[1]          # what the logger sees either way
    assert fs.derive_surface("Bash", S6_COMMAND, caller_only) == "inline python3 (with pipe_write.py)"
    assert "pipe_write.py" in fs.derive_surface("Bash", S6_COMMAND, caller_only)


def test_a_library_frame_under_the_named_tool_blames_the_named_tool():
    cmd = "python3 tools/pipe_write.py update Acme Applied"
    assert fs.traceback_blame(["pipe_write.py"], PIPE_WRITE_VIA_LIBRARY) == "pipe_write.py"
    assert fs.derive_surface("Bash", cmd, PIPE_WRITE_VIA_LIBRARY) == "pipe_write.py"


def test_no_traceback_keeps_the_first_named_script():
    out = '{"status": "error", "message": "no row matches Acme"}'
    assert fs.traceback_blame(["pipe_write.py", "todo_write.py"], out) == "pipe_write.py"
    assert fs.traceback_blame(["pipe_write.py"], "") == "pipe_write.py"


def test_the_deepest_named_script_wins_when_two_are_named():
    out = ('Traceback (most recent call last):\n  File "tools/todo_write.py", line 1, in <module>\n'
           'ValueError: x\n')
    assert fs.traceback_blame(["pipe_write.py", "todo_write.py"], out) == "todo_write.py"


def test_a_tools_module_the_caller_imported_is_blamed_over_the_label():
    out = ('Traceback (most recent call last):\n  File "<string>", line 1, in <module>\n'
           '  File "tools/md_table.py", line 40, in read_file\nFileNotFoundError: x\n')
    assert fs.traceback_blame(["pipe_write.py"], out) == "md_table.py"
    # an excluded logger frame is never the blame
    out2 = out.replace("md_table.py", "friction_log.py")
    assert fs.traceback_blame(["pipe_write.py"], out2) == "inline python3 (with pipe_write.py)"
    # a module named tools.py outside a tools/ directory is not a tools/ frame
    out3 = out.replace("tools/md_table.py", "lib/notools/x.py")
    assert fs.traceback_blame(["pipe_write.py"], out3) == "inline python3 (with pipe_write.py)"


def test_no_named_script_returns_empty():
    assert fs.traceback_blame([], S6_OUTPUT) == ""


def test_a_traceback_with_no_frame_lines_keeps_the_named_script():
    # nothing shows who raised it (truncated output, or only the exception line), so keep the tool
    out = "Exit code 1\nTraceback (most recent call last):\nRuntimeError: boom\n"
    assert fs.traceback_blame(["pipe_write.py"], out) == "pipe_write.py"
    # one <string> frame IS evidence: the caller's code ran and raised
    out2 = out.replace("RuntimeError", '  File "<string>", line 1, in <module>\nRuntimeError')
    assert fs.traceback_blame(["pipe_write.py"], out2) == "inline python3 (with pipe_write.py)"


# --- L3 unit 1 (swarm 120226): capture fixes C1 and C4 from
# output/swarm-120226/inventory/learning-friction-due.md section 2.1. ---

SAFETY_DENIAL = ("Permission for this command was denied by a built-in Claude Code safety "
                 "check, not by the user. The command was not run.")


def test_c1_safety_check_denial_is_a_harness_permission_event():
    assert fs.harness_kind(SAFETY_DENIAL) == "permission"
    assert fs.derive_surface("Bash", "python3 tools/mutation_check.py x", SAFETY_DENIAL) \
        == "harness:permission"


def test_c1_a_bash_result_quoting_the_phrase_is_still_not_harness():
    text = "Exit code 1\n" + SAFETY_DENIAL
    assert fs.harness_kind(text) == ""


def test_c4_nature_comes_from_the_error_line_not_a_benign_first_line():
    text = "Exit code 1\nSat Nov 28 22:02:45 EST 2026\nls: x: No such file or directory"
    assert "No such file" in fs.derive_nature(text)


def test_c4_no_error_line_falls_back_to_the_first_line():
    text = "Exit code 1\nHEAD detached at b74fc31f\nnothing to commit"
    assert fs.derive_nature(text) == "[auto] HEAD detached at b74fc31f"


def test_c4_footer_lines_are_not_the_nature():
    text = "Exit code 2\nShell cwd was reset to /x\n"
    assert "Shell cwd" not in fs.derive_nature(text)


# --- G150: a script in a folder under tools/ is a surface, named by its repo path ---

_NESTED = "tools/career_scanner/cli.py"


def _tb(*frames):
    return ("Traceback (most recent call last):\n"
            + "".join(f'  File "{f}", line 10, in <module>\n' for f in frames)
            + "ValueError: boom\n")


@pytest.mark.parametrize("cmd, err, surface", [
    # nested, with and without a traceback, in each way a command is written
    (f"python3 {_NESTED} --repo-root .", _tb(_NESTED), _NESTED),
    (f"PYTHONIOENCODING=utf-8 python3 {_NESTED} --repo-root .", "error: bad flag", _NESTED),
    (f"cd ~/proj && python3 {_NESTED}", _tb(f"/repo/{_NESTED}"), _NESTED),
    (f"python3 /repo/{_NESTED}", "", _NESTED),
    ("python3 tools/a/b-c/deep.py", "", "tools/a/b-c/deep.py"),
    # the named script called a nested module that raised: the named script keeps the blame
    ("python3 tools/scan_jobs.py", _tb("/repo/tools/scan_jobs.py",
                                       "/repo/tools/career_scanner/ashby.py"), "scan_jobs.py"),
    # the caller's own code imported a nested module, which raised
    ('python3 tools/pipe_write.py x | python3 -c "import career_scanner"',
     _tb("<string>", "/repo/tools/career_scanner/ashby.py"), "tools/career_scanner/ashby.py"),
    ('python3 -c "from career_scanner import ashby"',
     _tb("<string>", "/repo/tools/career_scanner/ashby.py"), "tools/career_scanner/ashby.py"),
    # a nested script and a top-level script of the same file name stay apart, both ways
    ("python3 tools/dedup.py", "", "dedup.py"),
    ("python3 tools/career_scanner/dedup.py", "", "tools/career_scanner/dedup.py"),
    ("python3 tools/dedup.py; python3 tools/career_scanner/dedup.py",
     _tb("/repo/tools/career_scanner/dedup.py"), "tools/career_scanner/dedup.py"),
    ("python3 tools/career_scanner/dedup.py; python3 tools/dedup.py",
     _tb("/repo/tools/dedup.py"), "dedup.py"),
    # a nested name that equals a capture script's is not that capture script
    ("python3 tools/extra/friction_log.py", "", "tools/extra/friction_log.py"),
    # unchanged: top-level scripts, also when the checkout sits under a folder named tools
    ("python3 tools/pipe_write.py x", "", "pipe_write.py"),
    ("python3 /home/tools/repo/tools/pipe_write.py x", "", "pipe_write.py"),
    ("python3 tools/pipe_write.py x", _tb("/home/tools/repo/tools/pipe_write.py"),
     "pipe_write.py"),
    ("python3 tools/career_scanner/data.json tools/pipe_write.py", "", "pipe_write.py"),
    ("grep -n x tools/career_scanner/cli.py", "", "bash:grep"),
    # unchanged: library code installed below a folder named tools is not a tool
    ("python3 tools/pipe_write.py | python3 -c 'import json'",
     _tb("<string>", "/home/tools/env/lib/python3.12/json/decoder.py"),
     "inline python3 (with pipe_write.py)"),
])
def test_nested_tool_surface(cmd, err, surface):
    assert fs.derive_surface("Bash", cmd, err) == surface


@pytest.mark.parametrize("cmd, excluded", [
    ("python3 tools/friction_log.py list", True),
    ("python3 tools/friction_log.py list && python3 tools/career_scanner/cli.py", False),
    ("python3 tools/extra/friction_log.py list", False),
])
def test_only_the_top_level_capture_scripts_are_excluded(cmd, excluded):
    assert fs.is_excluded_bash({"input": {"command": cmd}}) is excluded
