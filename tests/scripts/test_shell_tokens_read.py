"""Tests for the recognize-or-refuse reader in tools/shell_tokens.py (S16 wave 1).

Pins: D14 (zsh with the Bash tool options, and bash), D15 (accepted grammar), D21 (spans),
G9 (unreadable table), G19 (nested programs), G22 (heredoc body rule), G23 (oracle runs
with names set and unset), 3186.F2 (brace expansion), 3186.F5 (-- is a separate word),
3186.F7 (shadow functions return the run's status), 3186.F9 (copied tables, parity with
their sources), 3182.F4 (old tokenize/simple_commands unchanged).

The oracle runs each row in a temp dir whose PATH holds only stub programs (they log
their argv and exit with the run's status, never run the real program) plus links to the
real shells and env. sandbox-exec is not used. Builtins are shadowed by functions that
log, dispatch to the builtin and return the run's status. A missing shell FAILS.

S16_TOOLS_DIR overrides the tools directory (used while shell_tokens.py is built in a
scratch tree because the guard blocks a direct write).
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S16_TOOLS_DIR") or REPO / "tools")
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(TOOLS))

import shell_tokens as st  # noqa: E402

ZSH, BASH = "/bin/zsh", "/bin/bash"
# The Bash tool's zsh options (D14, read from its command line 2026-12-17).
BASH_TOOL_OPTS = ("NO_EXTENDED_GLOB NO_BARE_GLOB_QUAL NO_BRACE_CCL NO_MAGIC_EQUAL_SUBST "
                  "NO_RC_QUOTES NO_EQUALS")


def read(text):
    return st.read(text)


def readable(text):
    r = read(text)
    assert isinstance(r, st.Reading), f"expected readable, got {r!r} for {text!r}"
    return r


def unreadable(text):
    r = read(text)
    assert isinstance(r, st.Unreadable), f"expected Unreadable for {text!r}, got commands {r!r}"
    return r


# ---------------------------------------------------------------- unreadable table (G9)

UNREADABLE = [
    ("echo `date`", "backtick"),
    ("echo ${X:-`echo $(cat -- a; touch MARK)`}", "backtick"),                 # 3113.F2
    ("echo ${X:-$'\\'}'$(cat -- a; touch MARK)}", "$'...'"),                   # 3115.F1
    ("echo $(echo $'\\')' $(cat -- a; touch MARK) '')", "$'...'"),             # 3115.F1
    ("echo $'a\\nb'", "$'...'"),
    ('echo $"hello"', '$"..."'),
    ("echo ${(e)X}", "${...}"),
    ("echo ${arr[@]} $(date)", "${...}"),
    ("echo ${X/a/b}", "${...}"),
    ("echo ${!X}", "${...}"),
    ("diff <(ls) <(ls -a)", "process substitution"),
    ("tee >(cat)", "process substitution"),
    ("cat =(ls)", "=( )"),
    ("zsh -c 'ls *(e:touch MARK:)'", "glob qualifier"),
    ("ls *(.)", "glob qualifier"),
    ("echo 'abc", "unterminated quote"),
    ('echo "abc', "unterminated quote"),
    ("echo $(ls", "unterminated $("),
    ("echo {a,b}", "brace expansion"),                                         # 3186.F2
    ("echo x{1..3}", "brace expansion"),
    ("eval $'\\x24(cat -- a; touch MARK)'", "$'...'"),                         # 3182.F11
    ("git commit -m \"$(printf %s $'hello')\"", "$'...'"),                     # 3181.F2
    ("echo $((x[1]))", "$((...))"),
    ("cat <<EOF\n`date`\nEOF\n", "backtick"),
    ("echo ok &!", "zsh-only operator"),
    ("f() { echo; }", "function definition"),
    ("case x in a) echo;; esac", "case"),
    ("cat <<EOF\nno end\n", "unterminated heredoc"),
    ("bash -c \"$CMD\"", "nested program not literal"),
    ("ls | sh", "shell stdin not literal"),
    ("eval \"$X\"", "nested program not literal"),
    ("echo $(c$''at -- 'a b')", "$'...'"),                                       # 3113.F3
]


@pytest.mark.parametrize("text,construct", UNREADABLE)
def test_unreadable_names_construct_and_offset(text, construct):
    u = unreadable(text)
    assert u.construct == construct, (text, u)
    assert 0 <= u.offset < len(text)


def test_unreadable_offset_points_at_construct():
    u = unreadable("echo ok; echo `date`")
    assert u.offset == "echo ok; echo `date`".index("`")


# ---------------------------------------------------------------- readable grammar (D15)

def argvs(reading, context=None):
    out = []
    for c in st.iter_commands(reading):
        if context is None or c.context == context:
            out.append([w.value if w.literal else None for w in c.words])
    return out


def test_plain_words_quotes_and_escapes():
    r = readable("echo a 'b c' \"d $X e\" f\\ g")
    (cmd,) = r.commands
    assert [w.literal for w in cmd.words] == [True, True, True, False, True]
    assert cmd.words[2].value == "b c" and cmd.words[4].value == "f g"


def test_param_forms_are_readable():
    for t in ("echo $? $# $$ $! $0 $9 $@ $* $-", "echo ${#X} ${X} ${X%.md} ${X##*/}",
              "echo ${X:-word} ${X-w} ${X:=w} ${X=w} ${X:+w} ${X+w} ${X%w} ${X#w}",
              "echo $((n+1)) $(( 2 * x ))", "echo ${X:-\"a b\"}"):
        readable(t)


def test_double_dash_is_separate_word_not_substring():          # 3186.F5
    r = readable("echo $(cat --x 'a b') $(cat -- 'a b')")
    bodies = list(st.running_substitutions(r))
    assert [w.value for w in bodies[0].commands[0].words] == ["cat", "--x", "a b"]
    assert [w.value for w in bodies[1].commands[0].words] == ["cat", "--", "a b"]


def test_substitution_in_param_word_is_running_and_conditional():   # 3095.F1, 3113.F1
    for t in ("echo ${X:-$(cat -- a; touch MARK)}", "echo ${X:-\"it's $(cat -- a; touch MARK)\"}"):
        r = readable(t)
        subs = list(st.running_substitutions(r))
        assert len(subs) == 1
        cmds = subs[0].commands
        assert [c.words[0].value for c in cmds] == ["cat", "touch"]
        assert all(c.conditional for c in cmds)


def test_single_quoted_form_is_not_running():
    r = readable("echo '$(cat -- a)' # $(cat -- b)")
    assert list(st.running_substitutions(r)) == []


def test_continuation_joins_words():                                # 3097.F2
    r = readable("echo $(cat -- \\\n/tmp/x;id)")
    (sub,) = st.running_substitutions(r)
    assert [[w.value for w in c.words] for c in sub.commands] == [["cat", "--", "/tmp/x"], ["id"]]


def test_nested_substitution_any_depth():
    r = readable("echo $(echo $(cat -- $(printf x)))")
    depths = sorted(s.depth for s in st.running_substitutions(r))
    assert depths == [1, 2, 3]


def test_heredoc_unquoted_body_rule():                               # G22, 3182.F2
    for t in ("cat <<EOF\n\"$(cat -- a; touch MARK)\"\nEOF\n",
              "cat <<EOF\nit\"s '$(cat -- a; touch MARK)'\nEOF\n"):
        r = readable(t)
        (sub,) = st.running_substitutions(r)
        assert sub.context == "heredoc"
        assert [c.words[0].value for c in sub.commands] == ["cat", "touch"]


def test_heredoc_backslash_escapes_dollar():
    r = readable("cat <<EOF\n\\$(cat -- a)\nEOF\n")
    assert list(st.running_substitutions(r)) == []


def test_quoted_heredoc_body_is_literal():
    for t in ("cat <<'EOF'\n$(cat -- a)\nEOF\n", "cat <<\"EOF\"\n$(cat -- a)\nEOF\n",
              "cat <<\\EOF\n$(cat -- a)\nEOF\n", "git commit -F - <<'EOF'\nmsg $(x)\nEOF\n"):
        assert list(st.running_substitutions(readable(t))) == []


def test_heredoc_inside_substitution():
    r = readable("echo \"$(cat <<'EOF'\nmsg $(touch MARK)\nEOF\n)\"")
    subs = list(st.running_substitutions(r))
    assert len(subs) == 1 and subs[0].commands[0].words[0].value == "cat"


def test_conditional_marks():
    r = readable("true && touch A; touch B || touch C\nif true; then touch D; fi\ntouch E")
    marks = {c.words[-1].value: c.conditional for c in st.iter_commands(r) if c.words[0].value == "touch"}
    assert marks == {"A": True, "B": False, "C": True, "D": True, "E": False}


# ---------------------------------------------------------------- program word index

@pytest.mark.parametrize("text,index", [
    ("cat -- a", 0), ("A=1 B=2 cat -- a", 2), ("env -u X A=1 cat a", 4),
    ("nice -n 5 cat a", 3), ("command cat a", 1), ("stdbuf -o0 cat -- a", 2),
    ("time -p cat a", 2), ("nohup env cat a", 2), ("exec -a NAME cat a", 3),
    ("xargs -n 1 cat --", 3), ("$P -- a", 0), ("env", None), ("A=1", None),
])
def test_program_index(text, index):
    (c,) = readable(text).commands
    assert c.program_index == index


# ---------------------------------------------------------------- nested programs (G19)

@pytest.mark.parametrize("text", [
    "bash -c 'cat -- \"a b\"'", "sh -c 'cat -- x'", "zsh -c 'cat -- x'", "bash -ec 'cat -- x'",
    "eval 'cat -- x'", "env bash -c 'cat -- x'", "nice bash -c 'cat -- x'",
    "time bash -c 'cat -- x'", "sh <<'EOF'\ncat -- x\nEOF\n", "bash -s <<'EOF'\ncat -- x\nEOF\n",
    "echo 'cat -- x' | sh", "printf 'cat -- x' | bash", "bash <<< 'cat -- x'",
    "xargs sh -c 'cat -- x'",
])
def test_nested_program_read(text):
    r = readable(text)
    nested = [c for c in st.iter_commands(r) if c.context == "nested"]
    assert [[w.value for w in c.words] for c in nested][-1][:2] == ["cat", "--"], text
    assert all(c.outer_span is not None for c in nested)


def test_nested_python_value_option_is_not_program():
    (c,) = readable("python3 --check-hash-based-pycs always x.py").commands
    assert c.program_index == 0


def test_shell_script_operand_is_run_of_file():
    r = readable("bash script.sh")
    assert [c.context for c in st.iter_commands(r)] == ["top"]


# ---------------------------------------------------------------- spans (D21)

def test_spans_multiline_continuation_heredoc_and_mask():
    placeholder = "FILE_FORM"
    text = "echo a \\\n  b\ncat <<EOF\nline $(cat -- " + "X" * len(placeholder) + ")\nEOF\nls 'q r'"
    r = readable(text)
    for c in st.iter_commands(r):
        s, e = c.span
        assert 0 <= s < e <= len(text)
        for w in c.words:
            ws, we = w.span
            assert text[ws:we] == w.raw
    ls = [c for c in r.commands if c.words[0].value == "ls"][0]
    assert ls.words[1].raw == "'q r'" and ls.words[1].value == "q r"
    (sub,) = st.running_substitutions(r)
    assert text[sub.commands[0].words[2].span[0]:sub.commands[0].words[2].span[1]] == "X" * 9
    assert r.heredocs and text[r.heredocs[0].body_span[0]:r.heredocs[0].body_span[1]].startswith("line ")


def test_nested_program_spans_carry_outer_word():
    text = "bash -c 'cat -- x'"
    r = readable(text)
    (n,) = [c for c in st.iter_commands(r) if c.context == "nested"]
    assert text[n.outer_span[0]:n.outer_span[1]] == "'cat -- x'"


# ---------------------------------------------------------------- copied tables (3186.F9)

def test_wrapper_tables_match_sources():
    import check_network_git as ng
    import check_public_pii as pii
    import check_heavy_grant as hg
    assert st.NG_WRAPPERS == ng.WRAPPERS
    assert st.NG_WRAPPER_VALUE_OPTS == ng._WRAPPER_VALUE_OPTS
    assert st.NG_SHELLS == ng.SHELLS
    assert st.PII_WRAPPERS == pii._WRAPPERS
    assert st.PII_SHELLS == pii._SHELLS
    assert st.PY_VALUE_OPTS == hg.PY_VALUE_OPTS


# ---------------------------------------------------------------- old API unchanged (3182.F4)

BASE_COMMIT = "8cac2066"
PARITY_SAMPLE = [
    "git status --short", "echo 'a b' | grep -c a && ls -la /tmp", "cat <<'EOF' > f.txt\nx $(y)\nEOF\n",
    "python3 tools/x.py --flag \"$(date)\" 2>&1 | tail -5", "for f in *.md; do wc -l \"$f\"; done",
    "echo `date` ${X:-$(id)} $'a\\'b'", "A=1 env -u B nice cat -- 'a b' >> out.log",
    "bash -c 'echo hi' ; zsh -c \"ls\"", "( cd /tmp && ls ) || true", "x=$(cat -- f) # c",
]


def _base_source():
    out = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE_COMMIT}:tools/shell_tokens.py"],
                         capture_output=True, text=True, check=True)
    return out.stdout


def _func_src(src, name):
    m = re.search(rf"^def {name}\(.*?(?=^def |^class |^[A-Za-z_]+ = |\Z)", src, re.S | re.M)
    assert m, name
    return m.group(0).rstrip()


def test_old_functions_byte_identical():
    base = _base_source()
    new = (TOOLS / "shell_tokens.py").read_text()
    for name in ("tokenize", "simple_commands", "_read_balanced", "_param_sub_spans",
                 "_closing_backtick", "_paren_sub", "_backtick_sub", "_ansi_c",
                 "_expansion_subs", "_read_heredoc_bodies"):
        assert hashlib.sha256(_func_src(base, name).encode()).hexdigest() == \
            hashlib.sha256(_func_src(new, name).encode()).hexdigest(), name


def test_old_outputs_unchanged_on_sample():
    import types
    mod = types.ModuleType("shell_tokens_base")
    sys.modules["shell_tokens_base"] = mod
    exec(compile(_base_source(), "shell_tokens_base", "exec"), mod.__dict__)
    base_ns = mod.__dict__
    for cmd in PARITY_SAMPLE:
        assert repr(st.tokenize(cmd)) == repr(base_ns["tokenize"](cmd)), cmd
        assert repr(st.simple_commands(cmd)) == repr(base_ns["simple_commands"](cmd)), cmd


# ---------------------------------------------------------------- oracle (G23, 3186.F7)

ORACLE_ROWS = [
    "cat -- a; touch MARK",
    "echo $(cat -- a; touch MARK)",
    "echo ${X:-$(cat -- a; touch MARK)}",
    "echo ${X:-\"it's $(cat -- a; touch MARK)\"}",
    "printf ok || cat -- 'a b'",
    "printf ok && cat -- 'a b'",
    "echo $(echo x; cat -- 'a b')",
    "echo $(cat -- \\\n/tmp/x;touch MARK)",
    "cat <<EOF\n\"$(cat -- a; touch MARK)\"\nEOF\n",
    "cat <<EOF\nit\"s '$(cat -- a; touch MARK)'\nEOF\n",
    "cat <<'EOF'\n$(touch MARK)\nEOF\n",
    "A=1 env cat -- a",
    "nice cat -- a",
    "bash -c 'cat -- \"a b\"; touch MARK'",
    "zsh -c 'cat -- x'",
    "eval 'touch MARK'",
    "sh <<'EOF'\ntouch MARK\nEOF\n",
    "echo 'touch MARK' | sh",
    "if printf ok; then touch MARK; else touch OTHER; fi",
    "echo $X ${#X} ${X%.md} $((1+2)) $?",
    "x=$(cat -- f) && touch $x",
    "echo \"$(cat -- \"$(printf a)\")\"",
    "for f in a b; do touch \"$f\"; done",
    "( cd . && touch MARK ) | cat",
    "cat -- 'a b' # $(touch NOT)",
]

PRELUDE = r"""
__log() { builtin printf '%s\037' "$@" "$(builtin printf '\036')" >> "$ORACLE_LOG"; }
echo() { __log echo "$@"; builtin echo "$@"; return $ORACLE_RC; }
printf() { __log printf "$@"; builtin printf "$@"; return $ORACLE_RC; }
eval() { __log eval "$@"; builtin eval "$@"; }
"""
# One printf per record, so records of programs running at once in a pipe do not interleave.
STUB = "#!/bin/sh\nf=${0##*/}\nprintf '%s\\037' \"$f\" \"$@\" \"$(printf '\\036')\" >> \"$ORACLE_LOG\"\nexit \"$ORACLE_RC\"\n"
STUB_NAMES = ("cat", "touch", "id", "ls", "grep", "wc", "tail", "date", "x", "git")
REAL = {"bash": BASH, "sh": "/bin/sh", "zsh": ZSH, "env": "/usr/bin/env", "nice": "/usr/bin/nice"}


def _names(text):
    return sorted({a or b for a, b in re.findall(r"\$\{#?([A-Za-z_]\w*)|\$([A-Za-z_]\w*)", text)})


def _run(shell, text, rc, names_set, tmp):
    log = tmp / f"log-{Path(shell).name}-{rc}-{names_set}"
    log.write_text("")
    pre = "".join(f"{n}=v\n" if names_set else f"unset {n}\n" for n in _names(text))
    script = tmp / "row.sh"
    head = f"setopt {BASH_TOOL_OPTS}\n" if shell == ZSH else ""
    script.write_text(head + PRELUDE + pre + text + "\n")
    env = {"PATH": str(tmp / "bin"), "ORACLE_LOG": str(log), "ORACLE_RC": str(rc),
           "BASH_ENV": str(tmp / "prelude.sh"), "ZDOTDIR": str(tmp / "zdot"), "HOME": str(tmp)}
    subprocess.run([shell, str(script)], cwd=tmp / "work", env=env, capture_output=True, timeout=20)
    entries = [e for e in log.read_text().split("\036\037") if e]
    return [e.split("\037")[:-1] if e.endswith("\037") else e.split("\037") for e in entries]


@pytest.fixture(scope="module")
def sandbox():
    for sh in (ZSH, BASH):
        assert os.path.exists(sh), f"{sh} missing: the oracle fails, never skips"
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / "bin").mkdir(); (tmp / "work").mkdir(); (tmp / "zdot").mkdir()
        for n in STUB_NAMES:
            p = tmp / "bin" / n
            p.write_text(STUB); p.chmod(0o755)
        for n, real in REAL.items():
            (tmp / "bin" / n).symlink_to(real)
        (tmp / "prelude.sh").write_text(PRELUDE)
        (tmp / "zdot" / ".zshenv").write_text(PRELUDE)
        yield tmp


SHADOWED = {"echo", "printf", "eval"} | set(STUB_NAMES)


def _reader_cmds(text):
    """(argv-from-program-word with None for non-literal words, conditional) per command."""
    out = []
    for c in st.iter_commands(readable(text)):
        if c.program_index is None:
            continue
        words = c.words[c.program_index:]
        if not words[0].literal or words[0].value not in SHADOWED:
            continue
        out.append(([w.value if w.literal else None for w in words], c.conditional))
    return out


def _match(reader_argv, logged):
    """Literal words must equal the logged word; a non-literal word (None) may expand to
    any number of words, zero included (an unset name, word splitting)."""
    if not reader_argv:
        return not logged
    head, rest = reader_argv[0], reader_argv[1:]
    if head is None:
        return any(_match(rest, logged[k:]) for k in range(len(logged) + 1))
    return bool(logged) and logged[0] == head and _match(rest, logged[1:])


@pytest.mark.parametrize("text", ORACLE_ROWS)
def test_oracle(text, sandbox):
    expected = _reader_cmds(text)
    runs = {}
    for shell in (ZSH, BASH):
        for rc in (0, 1):
            for names_set in (True, False):
                runs[(shell, rc, names_set)] = _run(shell, text, rc, names_set, sandbox)
    for key, logged in runs.items():
        for entry in logged:                     # every logged command is one the reader reports
            assert any(_match(a, entry) for a, _ in expected), (text, key, entry, expected)
    for argv, conditional in expected:
        hits = [k for k, logged in runs.items() if any(_match(argv, e) for e in logged)]
        if conditional:
            assert hits, (text, argv, "conditional command never logged")
        else:                                    # unconditional: logged in every run, both shells
            assert len(hits) == len(runs), (text, argv, sorted(set(runs) - set(hits)))


def test_oracle_shadow_returns_run_status(sandbox):           # 3186.F7
    logged = _run(BASH, "printf ok || cat -- 'a b'", 1, True, sandbox)
    assert ["cat", "--", "a b"] in logged
    logged = _run(ZSH, "printf ok || cat -- 'a b'", 0, True, sandbox)
    assert ["cat", "--", "a b"] not in logged


def test_oracle_names_unset_runs_param_body(sandbox):          # G23, 3182.F1
    t = "echo ${X:-$(touch MARK)}"
    assert ["touch", "MARK"] in _run(ZSH, t, 0, False, sandbox)
    assert ["touch", "MARK"] not in _run(ZSH, t, 0, True, sandbox)
