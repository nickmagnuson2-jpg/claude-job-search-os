"""Tests for tools/check_heredoc_quoting.py.

THE DEFECT, 2026-09-16: an unquoted heredoc delimiter enables shell expansion for the
whole document, so every backticked token in the body runs as a command and is replaced
by its (usually empty) output. Three memory files were corrupted that way. The write
succeeded, the script exited 0, and grepping for an empty backtick PAIR found nothing,
because the substitution leaves nothing at all.

The hook must be NARROW: quoted delimiters and $VAR-only bodies are legitimate and
common, and a hook that blocks them would be turned off within a day.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# STAGED_HOOKS_DIR runs these tests against a staged copy before install (rule 5).
HOOK = Path(os.environ.get("STAGED_HOOKS_DIR") or REPO / "tools") / "check_heredoc_quoting.py"
BT = chr(96)


def run(command: str) -> int:
    p = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"tool_input": {"command": command}}),
                       capture_output=True, text=True)
    return p.returncode


def test_unquoted_delimiter_with_a_backtick_is_blocked():
    """The exact 2026-09-16 shape."""
    assert run("cat <<EOF\n a " + BT + "token" + BT + " here\nEOF\n") == 2


def test_a_quoted_delimiter_is_never_blocked():
    """<<'EOF' disables expansion; the content is written literally. This is the FIX the
    hook tells you to make, so blocking it would be incoherent."""
    assert run("cat <<'EOF'\n a " + BT + "token" + BT + " here\nEOF\n") == 0
    assert run('cat <<"EOF"\n a ' + BT + "token" + BT + ' here\nEOF\n') == 0


def test_an_unquoted_delimiter_without_backticks_is_allowed():
    """$VAR interpolation is usually WHY the delimiter is bare. Blocking it would make
    the hook a nuisance, and $ alone does not corrupt content."""
    assert run("cat <<EOF\n plain $VAR and $HOME\nEOF\n") == 0


def test_a_here_string_is_not_a_heredoc():
    """<<< takes a word, not a document. It has no body to corrupt."""
    assert run('grep x <<< "a ' + BT + "b" + BT + ' c"') == 0


def test_a_dash_heredoc_terminator_may_be_tab_indented():
    """<<- strips leading tabs from the terminator. Missing that would run the body scan
    past the real end and produce a false positive on whatever followed."""
    assert run("cat <<-EOF\n\tplain body\n\tEOF\ncat " + BT + "date" + BT) == 0


def test_only_the_offending_heredoc_is_reported():
    cmd = ("cat <<'SAFE'\n" + BT + "x" + BT + "\nSAFE\n"
           "cat <<BAD\n" + BT + "y" + BT + "\nBAD\n")
    assert run(cmd) == 2


def test_no_heredoc_at_all_is_clean():
    assert run("echo hello && git status") == 0


def test_malformed_input_fails_OPEN():
    """A hook that blocks on its own parse failure stops all work. Fail-open is the only
    safe direction for a PreToolUse guard."""
    p = subprocess.run([sys.executable, str(HOOK)], input="not json",
                       capture_output=True, text=True)
    assert p.returncode == 0


def test_the_block_message_names_the_fix():
    """A BLOCK whose message does not carry the correction just costs a turn."""
    p = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"tool_input": {"command":
                           "cat <<EOF\n" + BT + "x" + BT + "\nEOF\n"}}),
                       capture_output=True, text=True)
    assert p.returncode == 2
    assert "<<'EOF'" in p.stderr
    assert "argument" in p.stderr


def test_the_hook_is_wired_into_settings():
    """An unwired hook is a file, not a guard."""
    s = (REPO / ".claude" / "settings.json").read_text()
    assert "check_heredoc_quoting.py" in s


# --- 2026-09-30: rebuilt on tools/shell_tokens.py ------------------------------------
# The regex version found an "opener" anywhere in the text, including inside a QUOTED
# heredoc's body and inside quoted strings, and then scanned the lines after it as if
# they were a body. It fired three times in one session on commands that wrote Python
# test code containing heredoc markers as string data.

def test_heredoc_marker_inside_a_QUOTED_heredoc_body_is_data():
    """The false positive, 3 fires on 2026-09-30."""
    cmd = ("cat >> t.py <<'EOF'\n"
           "src = 'cat <<A'\n"
           "print(" + BT + "g" + BT + ")\n"
           "A\n"
           "EOF\n")
    assert run(cmd) == 0


def test_heredoc_marker_inside_a_quoted_string_is_not_an_opener():
    assert run('echo "cat <<EOF"\necho ' + BT + "date" + BT) == 0


def test_an_escaped_delimiter_disables_expansion():
    assert run("cat <<\\EOF\n " + BT + "token" + BT + "\nEOF\n") == 0


def test_a_delimiter_with_punctuation_is_still_a_delimiter():
    assert run("cat <<END-MARK\n " + BT + "token" + BT + "\nEND-MARK\n") == 2
    assert run("cat <<'END-MARK'\n " + BT + "token" + BT + "\nEND-MARK\n") == 0


def test_backtick_AFTER_the_body_is_not_in_the_body():
    assert run("cat <<EOF > f\nplain\nEOF\necho " + BT + "date" + BT) == 0


def test_second_heredoc_on_one_line_is_checked_too():
    cmd = ("cat <<'A' > f; cat <<B > g\n" + BT + "x" + BT + "\nA\n"
           + BT + "y" + BT + "\nB\n")
    assert run(cmd) == 2


def test_the_block_message_names_the_offending_delimiter():
    """Each body is paired with ITS delimiter, in order, so the message names the right
    one (a fallback of "EOF" would hide a broken pairing)."""
    p = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"tool_input": {"command":
                           "cat <<'SAFE' > f; cat <<BAD > g\nx\nSAFE\n" + BT + "y" + BT + "\nBAD\n"}}),
                       capture_output=True, text=True)
    assert p.returncode == 2
    assert "<<BAD" in p.stderr
    assert "<<SAFE" not in p.stderr
    assert "<<'BAD'" in p.stderr


def test_a_descriptor_numbered_heredoc_is_still_a_heredoc():
    assert run("cat 0<<EOF\n " + BT + "token" + BT + "\nEOF\n") == 2


def test_an_even_run_of_backslashes_leaves_the_backtick_live():
    """Codex review of 68cf50a, F2: two backslashes escape each other, so the backtick
    after them runs."""
    assert run("cat <<A\n\\\\" + BT + "id\\\\" + BT + "\nA\n") == 2
    assert run("cat <<A\n\\" + BT + "id\\" + BT + "\nA\n") == 0
    assert run("cat <<A\n\\\\\\" + BT + "id\\\\\\" + BT + "\nA\n") == 0   # odd runs: escaped


def test_a_heredoc_inside_a_shell_string_is_checked():
    """Codex coverage run 2026-10-01 (2nd), F2: the nested heredoc runs too."""
    assert run("sh -c 'cat <<A\n" + BT + "id" + BT + "\nA'") == 2
    assert run("sh -c \"cat <<'A'\n" + BT + "id" + BT + "\nA\"") == 0
    assert run("x=$(cat <<A\n" + BT + "id" + BT + "\nA\n)") == 2


def test_a_heredoc_inside_a_script_on_stdin_is_checked():
    """Grok review of ffe38ab, F2 (P0): a quoted outer `sh <<'EOF'` still runs the
    unquoted inner heredoc, so its backticks expand one quoting layer down."""
    inner = "cat <<A\n" + BT + "id" + BT + "\nA\n"
    assert run("sh <<'EOF'\n" + inner + "EOF\n") == 2
    assert run("bash -s <<'EOF'\n" + inner + "EOF\n") == 2
    assert run("cat <<'EOF' | sh\n" + inner + "EOF\n") == 2
    assert run("bash -c \"$(cat <<'EOF'\n" + inner + "EOF\n)\"") == 2
    # the inner heredoc quoted: safe at every layer
    assert run("sh <<'EOF'\ncat <<'A'\n" + BT + "id" + BT + "\nA\nEOF\n") == 0
    # stdin of a script file is data, not commands
    assert run("bash tools/run.sh <<'EOF'\n" + inner + "EOF\n") == 0


def test_a_long_wrapper_option_chain_does_not_crash_or_hang():
    """Grok review of ffe38ab, F5: `sudo -n -n ...` raised RecursionError here, and
    this hook had no exception guard, so it died with a traceback."""
    import time
    t0 = time.monotonic()
    cmd = "sudo " + "-n " * 3000 + "cat <<A\n" + BT + "id" + BT + "\nA\n"
    assert run(cmd) == 2
    assert time.monotonic() - t0 < 10


def test_a_variable_held_script_on_stdin_is_checked():
    """Grok review of 88db514, F1."""
    assert run("c='cat <<A\n" + BT + "id" + BT + "\nA'; echo \"$c\" | sh") == 2
    assert run("c='cat <<A\n" + BT + "id" + BT + "\nA'; sh <<< \"$c\"") == 2


def test_a_self_referential_eval_does_not_recurse_forever():
    """The nesting cap: a string that re-expands itself through eval must end."""
    assert run('PGD=$(grep x f); PGD=$(eval echo "$PGD"); echo hi') == 0


def test_nested_command_strings_stop_at_the_depth_cap():
    sys.path.insert(0, str(HOOK.parent))
    import check_heredoc_quoting as chq
    cmd = "sh -c 'cat <<A\n" + BT + "id" + BT + "\nA'"
    assert chq.offenders(cmd) == ["A"]
    assert chq.offenders(cmd, _depth=8) == []


def test_a_heredoc_held_in_a_variable_is_checked():
    """Codex coverage run 2026-10-01 (3rd), F2."""
    assert run("c='cat <<A\n" + BT + "id" + BT + "\nA'; eval \"$c\"") == 2
    assert run("c='cat <<A\n" + BT + "id" + BT + "\nA'; sh -c \"$c\"") == 2


def test_a_non_string_command_fails_open_without_crashing():
    p = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"tool_input": {"command": ["cat", "<<A"]}}),
                       capture_output=True, text=True)
    assert p.returncode == 0
    assert "Traceback" not in p.stderr


def test_a_non_mapping_tool_input_fails_open_without_crashing():
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_input": ["x"]}),
                       capture_output=True, text=True)
    assert p.returncode == 0 and "Traceback" not in p.stderr


# --- swarm 122026 S5: the printed fix quotes the delimiter whatever it holds ----------------
# The delimiter comes from the session's own command, which may carry pasted outside text.
# The "Fix:" line must print it single-quoted (quoting turns expansion off) through
# outside_text.render_command, and the quoted heredoc it shows must write its body literally.
import ast  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402

import pytest  # noqa: E402

sys.path.insert(0, str(REPO / "tools"))
import shell_tokens  # noqa: E402

DELIMS = [
    ("plain", "EOF"),
    ("command substitution", "a$(touch PWN)"),
    ("parameter expansion", "a$HOME"),
    ("brace", "a${X}b"),
]


def _stderr(command: str) -> str:
    p = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"tool_input": {"command": command}}),
                       capture_output=True, text=True)
    assert p.returncode == 2, p.stderr
    return p.stderr


def _fix_word(err: str) -> str:
    m = re.search(r"^    <<(.+?)      # expansion OFF", err, re.M)
    assert m, err
    return m.group(1)


@pytest.mark.parametrize("name,d", DELIMS, ids=[n for n, _ in DELIMS])
def test_the_fix_prints_the_delimiter_single_quoted(name, d):
    word = _fix_word(_stderr("cat <<" + d + "\n" + BT + "x" + BT + "\n" + d + "\n"))
    assert word.startswith("'") and word.endswith("'"), word
    toks = shell_tokens.tokenize("cat <<" + word + "\nbody\n" + d + "\n")
    hd = [t for t in toks if t.kind == "heredoc"]
    assert len(hd) == 1 and hd[0].quoted, word


@pytest.mark.parametrize("shell", [s for s in ("bash", "zsh") if shutil.which(s)])
@pytest.mark.parametrize("name,d", DELIMS, ids=[n for n, _ in DELIMS])
def test_the_printed_fix_writes_the_body_literally(shell, name, d, tmp_path):
    body = "a " + BT + "touch PWN" + BT + " and $(touch PWN) and $HOME"
    word = _fix_word(_stderr("cat <<" + d + "\n" + BT + "x" + BT + "\n" + d + "\n"))
    script = "cat <<" + word + "\n" + body + "\n" + d + "\n"
    flags = {"bash": ["--norc", "--noprofile", "-c"], "zsh": ["-f", "-c"]}[shell]
    p = subprocess.run([shell, *flags, script], cwd=tmp_path, capture_output=True, text=True,
                       timeout=30)
    assert p.returncode == 0, p.stderr
    assert p.stdout == body + "\n"
    assert list(tmp_path.iterdir()) == []


def test_the_named_delimiter_is_one_inert_word():
    err = _stderr("cat <<a$(touch PWN)\n" + BT + "x" + BT + "\na$(touch PWN)\n")
    m = re.search(r"unquoted heredoc \(<<(.*?)\) whose body", err)
    assert m, err
    cmds = shell_tokens.simple_commands(m.group(1))
    assert len(cmds) == 1 and cmds[0].words == ["a$(touch PWN)"] and cmds[0].subs == []


# --- the four S5 files parse on Python 3.10 (CLAUDE.md: Python 3.10+) ------------------------
# ast.parse(feature_version=(3, 10)) does NOT catch PEP 701 f-strings (measured 2026-12-20 on
# 3.14.7: it accepts a nested same-quote f-string), so this walks every f-string and fails
# when a replacement field holds the enclosing quote or a backslash, both illegal before 3.12.

def pre312_fstring_problems(src: str) -> list[str]:
    tree = ast.parse(src)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.JoinedStr):
            continue
        seg = ast.get_source_segment(src, node)
        if seg is None:
            continue
        body = seg.lstrip("rRbBfFuU")
        quote = body[:3] if body[:3] in ('"""', "'''") else body[:1]
        for v in node.values:
            if not isinstance(v, ast.FormattedValue):
                continue
            expr = ast.get_source_segment(src, v.value) or ""
            if quote in expr:
                out.append(f"line {v.value.lineno}: {quote} inside {expr!r}")
            if "\\" in expr:
                out.append(f"line {v.value.lineno}: backslash inside {expr!r}")
    return out


@pytest.mark.parametrize("src,bad", [
    ('x = f"<<{d.replace(chr(39), "")}"\n', True),
    ("x = f'<<{d.replace(chr(39), \"\")}'\n", False),
    ('x = f"{a!r} {b}"\n', False),
    ('x = f"{\'\\\\n\'.join(a)}"\n', True),
    ('x = f"""{d["k"]}"""\n', False),
], ids=["same quote nested", "other quote", "plain", "backslash", "triple with single"])
def test_the_pre312_walk_sees_each_shape(src, bad):
    """The walk itself, so a clean result below is not a walk that sees nothing."""
    assert bool(pre312_fstring_problems(src)) is bad, pre312_fstring_problems(src)


@pytest.mark.parametrize("name", ["outside_text.py", "check_heavy_grant.py",
                                  "check_heredoc_quoting.py", "check_network_git.py"])
def test_the_s5_files_hold_no_fstring_that_python_310_refuses(name):
    """f-strings only: a quote or backslash that needs Python 3.12. Not a full 3.10 parse."""
    path = HOOK.parent / name
    assert pre312_fstring_problems(path.read_text()) == []
