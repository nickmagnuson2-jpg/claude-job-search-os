"""G7: scripts a shell reads that the command line does not show (S25, 2026-11-28).

One shared helper (check_public_pii.scripts_run_by and _printed_texts) tells three hooks
what a shell runs: check_public_pii (public writes of denylisted names),
check_heredoc_quoting (live backticks in unquoted heredocs) and check_guard_edit_approval
(guard rewrites). It missed four shapes, each a parked P0:

  243.F2 / 243.F3  process substitution: `bash <(echo '...')`
  245.F1           a file piped in: `cat FILE | sh`
  246.F2           a file redirected in: `bash < FILE`, `python3 < FILE`
  249.F1-F3        printf formatting: `printf '%s > %s' 'echo x' docs/f | bash`

Each test below is the finding's probe; each one failed on main c6f5a4f1. Every hook
runs in a fresh subprocess with only G7_TOOLS (default: this repo's tools/) on sys.path,
so a staged copy can be tested without a module cache mixing two versions.

All names are invented fixtures. No test opens a real `.env` file or a sealed path: the
confinement tests create their own files with those shapes in tmp_path.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(os.environ.get("G7_TOOLS") or Path(__file__).resolve().parents[2] / "tools")
BT = chr(96)
NAME = "Zorptech"                      # fixture denylist token, not a real name
GUARD = "tools/" + "shell_tokens.py"   # a guard path, as the guard hook reports it
HEREDOC = "cat <<EOT\n" + BT + "date" + BT + "\nEOT\n"


def _py(code: str, *args: str, cwd: str | None = None) -> str:
    r = subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True,
                       cwd=cwd, env={**os.environ, "PYTHONPATH": str(TOOLS)})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def guard(command: str, _unused: str = "") -> list[str]:
    """The guard hook's verdict from the layout's own root, where its guard paths live."""
    cwd = str(TOOLS.parent)
    out = _py("import json,sys,check_guard_edit_approval as g;"
              "print(json.dumps(g.bash_guard_writes(sys.argv[1], sys.argv[2])))",
              command, cwd, cwd=cwd)
    return json.loads(out)


def heredoc(command: str, cwd: str | None = None) -> list[str]:
    out = _py("import json,sys,check_heredoc_quoting as h;"
              "print(json.dumps(h.offenders(sys.argv[1])))", command, cwd=cwd)
    return json.loads(out)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "tools" / ".pii-denylist.txt").write_text(f"# fixture\n{NAME}\n",
                                                          encoding="utf-8")
    return tmp_path


def pii(command: str, root: Path) -> tuple[int, str]:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command},
                          "cwd": str(root)})
    r = subprocess.run([sys.executable, str(TOOLS / "check_public_pii.py")], input=payload,
                       capture_output=True, text=True, cwd=str(root),
                       env={**os.environ, "PII_REPO_ROOT": str(root)})
    return r.returncode, r.stderr


WRITE = f"echo {NAME} > docs/zz-probe.md"


# --- controls: the shapes the helper already read on main --------------------------

def test_control_echo_pipe_blocks(repo):
    assert pii(f"echo '{WRITE}' | bash", repo)[0] == 2


def test_control_echo_pipe_heredoc_and_guard(repo):
    assert heredoc(f"echo '{HEREDOC}' | bash") == ["EOT"]
    assert guard(f"echo 'rm {GUARD}' | bash", str(repo)) == [GUARD]


# --- 243.F2 / 243.F3: process substitution -------------------------------------------

@pytest.mark.parametrize("shape", ["bash <(echo '{w}')", "bash < <(echo '{w}')",
                                   "source <(echo '{w}')", "cat <(echo '{w}') | sh"])
def test_243F2_process_substitution_script_is_scanned(repo, shape):
    assert pii(shape.format(w=WRITE), repo)[0] == 2


def test_243F3_process_substitution_heredoc_is_checked():
    assert heredoc(f"bash <(echo '{HEREDOC}')") == ["EOT"]


def test_243F2_process_substitution_into_a_guard(repo):
    assert guard(f"bash <(echo 'rm {GUARD}')", str(repo)) == [GUARD]


# --- 245.F1: cat FILE | sh -------------------------------------------------------------

def test_245F1_cat_file_into_shell_pii(repo):
    script = repo / "s.sh"
    script.write_text(WRITE + "\n", encoding="utf-8")
    code, err = pii(f"cat {script} | sh", repo)
    assert code == 2
    assert NAME in err


def test_245F1_cat_file_into_shell_guard(repo):
    script = repo / "g.sh"
    script.write_text(f"rm {GUARD}\n", encoding="utf-8")
    assert guard(f"cat {script} | bash", str(repo)) == [GUARD]


def test_245F1_cat_file_into_shell_heredoc(repo):
    script = repo / "h.sh"
    script.write_text(HEREDOC, encoding="utf-8")
    assert heredoc(f"cat {script} | bash", str(repo)) == ["EOT"]


# --- 246.F2: shell or python < FILE ----------------------------------------------------

def test_246F2_shell_redirected_from_file_pii(repo):
    script = repo / "s.sh"
    script.write_text(WRITE + "\n", encoding="utf-8")
    assert pii(f"bash < {script}", repo)[0] == 2


def test_246F2_shell_redirected_from_file_guard(repo):
    script = repo / "g.sh"
    script.write_text(f"rm {GUARD}\n", encoding="utf-8")
    assert guard(f"bash < {script}", str(repo)) == [GUARD]


def test_246F2_python_redirected_from_file_guard(repo):
    script = repo / "g.py"
    script.write_text(f"open('{GUARD}', 'w').write('x')\n", encoding="utf-8")
    assert guard(f"python3 < {script}", str(repo)) == ["python3 script naming a guard path"]


# --- 249.F1-F3: printf formatting ------------------------------------------------------

def test_249F1_printf_format_into_shell_pii(repo):
    assert pii(f"printf '%s > %s' 'echo {NAME}' docs/zz-probe.md | bash", repo)[0] == 2


def test_249F2_printf_format_heredoc():
    cmd = "printf 'cat <<EOT\\n%sdate%s\\nEOT\\n' '" + BT + "' '" + BT + "' | bash"
    assert heredoc(cmd) == ["EOT"]


def test_249F3_printf_format_into_a_guard(repo):
    assert guard(f"printf '%s {GUARD}' rm | bash", str(repo)) == [GUARD]


@pytest.mark.parametrize("args,want", [
    (["%s-%s\\n", "a", "b", "c"], "a-b\nc-\n"),       # format reused, missing arg empty
    (["%b", "x\\ty"], "x\ty"),
    (["%%%s", "a"], "%a"),
    (["--", "%s", "a"], "a"),
    (["%.2s", "abcd"], "ab"),
    (["%d-%s", "7"], "7-"),
    (["plain"], "plain"),
])
def test_printf_formatter(args, want):
    out = _py("import json,sys,check_public_pii as p;"
              "print(json.dumps(p._printf_output(json.loads(sys.argv[1]))))", json.dumps(args))
    assert json.loads(out) == want


def test_printf_v_prints_nothing():
    out = _py("import json,check_public_pii as p;print(json.dumps(p._printf_output(['-v','v','%s','x'])))")
    assert json.loads(out) is None


# --- restraint: what must still pass ---------------------------------------------------

@pytest.mark.parametrize("shape", [
    "bash run.sh <(echo '{w}')",        # the procsub is an argument to run.sh, not the script
    "bash -c 'true' < <(echo '{w}')",   # -c: stdin is data
    "diff <(echo '{w}') <(echo b)",     # not a shell
    "printf -v v '%s' '{w}'; echo hi",  # prints nothing
    "cat {f} | grep x",                 # file piped into a non-shell
    "bash < /dev/null",
])
def test_restraint_shapes_pass(repo, shape):
    f = repo / "s.sh"
    f.write_text(WRITE + "\n", encoding="utf-8")
    assert pii(shape.format(w=WRITE, f=f), repo)[0] == 0


# --- read confinement (ORG 38 condition 1) ---------------------------------------------

def test_env_file_is_never_read(repo):
    (repo / ".env").write_text(WRITE + "\n", encoding="utf-8")    # a fixture, not a real one
    ok = repo / "ok.sh"
    ok.write_text(WRITE + "\n", encoding="utf-8")
    assert pii(f"cat {ok} | sh", repo)[0] == 2                    # control: read and blocked
    assert pii(f"cat {repo / '.env'} | sh", repo)[0] == 0
    assert pii(f"sh < {repo / '.env.local'}", repo)[0] == 0


def test_sealed_directory_is_never_read(repo):
    sealed = repo / "fixture-sealed"
    sealed.mkdir()
    (sealed / "s.sh").write_text(WRITE + "\n", encoding="utf-8")
    assert pii(f"cat {sealed / 's.sh'} | sh", repo)[0] == 0
    assert pii(f"sh < {sealed / 's.sh'}", repo)[0] == 0


def test_may_read_refuses_outside_roots_without_opening():
    out = _py("import json,check_public_pii as p;"
              "print(json.dumps([p._may_read('/opt/nowhere/x.sh'), p._may_read('/etc/passwd')]))")
    assert json.loads(out) == [False, False]


def test_block_message_never_prints_the_file_text(repo):
    marker = "MarkerLine4471"
    script = repo / "s.sh"
    script.write_text(f"# {marker}\n{WRITE}\n", encoding="utf-8")
    code, err = pii(f"cat {script} | sh", repo)
    assert code == 2
    assert marker not in err


# --- shell_tokens: the token stream is unchanged ---------------------------------------

def test_procsub_token_stream_is_unchanged():
    out = _py("import json,shell_tokens as s;"
              "print(json.dumps([(t.kind,t.text,t.procsub) for t in s.tokenize('bash <(echo hi) x')]))")
    assert json.loads(out) == [["word", "bash", None], ["redir", "<", "echo hi"],
                               ["op", "(", None], ["word", "echo", None], ["word", "hi", None],
                               ["op", ")", None], ["word", "x", None]]


def test_pipe_after_procsub_group_is_fed_by_its_owner():
    out = _py("import json,shell_tokens as s;cs=s.simple_commands('cat <(echo hi) | sh');"
              "print(json.dumps([(c.words, c.fed_by.words if c.fed_by else None) for c in cs]))")
    assert json.loads(out) == [[["cat"], None], [["echo", "hi"], None], [["sh"], ["cat"]]]


# --- stdin that is DATA, not a program (replay of 2026-11-28, 2 false positives) -------

def _data_file(repo):
    f = repo / "allow.json"
    # Not Python (like the replayed JSON allowlist): the guard cannot analyse it, so if
    # it were judged as a program it would block on the guard path plus write() text.
    f.write_text('{"' + GUARD + '": "a reason that mentions .write(x)"} not python\n',
                 encoding="utf-8")
    return f


@pytest.mark.parametrize("shape", [
    "cat {f} | python3 -c \"import json,sys; d=json.load(sys.stdin)\"",   # the replayed shape
    "python3 -c \"import sys; sys.stdin.read()\" < {f}",
    "cat {f} | python3 -m json.tool",
    "cat {f} | python3 script_that_reads_stdin.py",
    "cat {f} | bash run.sh",
])
def test_file_piped_as_data_is_not_a_program(repo, shape):
    assert guard(shape.format(f=_data_file(repo)), str(repo)) == []


@pytest.mark.parametrize("shape", ["cat {f} | python3 -", "cat {f} | python3", "python3 - < {f}"])
def test_file_piped_as_the_program_still_blocks(repo, shape):
    f = repo / "g2.py"
    f.write_text(f"open('{GUARD}', 'w').write('x')\n", encoding="utf-8")
    assert guard(shape.format(f=f), str(repo)) == ["python3 script naming a guard path"]


# --- Grok r1 F1 (8d86deb9): a printer behind a wrapper or keyword ----------------------

@pytest.mark.parametrize("shape", ["timeout 5 cat {f} | sh", "if true; then cat {f} | sh; fi",
                                   "nice cat {f} | bash", "env X=1 cat {f} | sh",
                                   "timeout 5 printf '%s > %s' 'echo " + NAME + "' docs/zz-probe.md | bash"])
def test_wrapped_printer_into_shell_pii(repo, shape):
    f = repo / "s.sh"
    f.write_text(WRITE + "\n", encoding="utf-8")
    assert pii(shape.format(f=f), repo)[0] == 2


def test_wrapped_printer_into_shell_guard(repo):
    f = repo / "g.sh"
    f.write_text(f"rm {GUARD}\n", encoding="utf-8")
    assert guard(f"timeout 5 cat {f} | bash", str(repo)) == [GUARD]


# --- Fable r1 (8d86deb9): F1 operands after a procsub, F3 joined -m, F4 cat names ------

@pytest.mark.parametrize("shape", ["cat <(echo 'set -e') {f} | sh", "cat <(echo a) <(cat {f}) | sh",
                                   "cat <(cat {f}) - | sh", "cat <(echo a) {f} | bash"])
def test_operands_after_a_procsub_still_feed_the_shell(repo, shape):
    f = repo / "s.sh"
    f.write_text(WRITE + "\n", encoding="utf-8")
    assert pii(shape.format(f=f), repo)[0] == 2


@pytest.mark.parametrize("shape", ["cat {f} | python3 -mjson.tool", "cat {f} | python3 -um json.tool"])
def test_joined_module_flag_is_not_a_program_on_stdin(repo, shape):
    f = repo / "allow.json"
    f.write_text('{"' + GUARD + '": "a reason that mentions .write(x)"} not python\n',
                 encoding="utf-8")
    assert guard(shape.format(f=f), str(repo)) == []


def test_cat_never_reports_its_file_names_as_printed_text():
    out = _py("import json,check_public_pii as p,shell_tokens as s;"
              "c=s.simple_commands('cat a.txt b.txt | python3 -c x')[-1];"
              "print(json.dumps(p._stdin_texts(c)))")
    assert json.loads(out) == []
