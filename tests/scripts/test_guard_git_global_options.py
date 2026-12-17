"""S14 (swarm 121326, 2026-12-15): a script that reads a guard file with git show is not an
edit in any spelling that puts git's global options before the subcommand, and a real edit of
a guard by git still is. The skip lives once, in shell_writes.git_subcommand, which
check_guard_edit_approval imports. -c passes only for a read-only key list (org ruling,
2026-12-15): config can run a program."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
SCRIPT = TOOLS / "check_guard_edit_approval.py"
sys.path.insert(0, str(TOOLS))

import shell_writes as sw  # noqa: E402

_G = "tools/check_public_pii.py"


def _bash(command):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    r = subprocess.run([sys.executable, str(SCRIPT)], input=payload,
                       capture_output=True, text=True)
    return r.returncode, r.stderr


# Each global spelling as python list items (quoted literal, or an unknown expression).
READS = {
    "plain": "",
    "-C literal": "'-C', '/private/tmp/r'",
    "-C unknown": "'-C', os.environ['R']",
    "--no-pager": "'--no-pager'",
    "-P": "'-P'",
    "-C and --no-pager": "'-C', '/private/tmp/r', '--no-pager'",
    "-c color.ui=never": "'-c', 'color.ui=never'",
    "-c color.ui=never with -C": "'-C', '/private/tmp/r', '-c', 'color.ui=never'",
    "-c core.quotepath=false": "'-c', 'core.quotepath=false'",
    "-c i18n.logOutputEncoding": "'-c', 'i18n.logOutputEncoding=utf-8'",
    "--git-dir glued": "'--git-dir=/private/tmp/r/.git'",
    "--git-dir separate unknown": "'--git-dir', os.environ['G']",
    "--work-tree separate": "'--work-tree', '/private/tmp/r'",
    "--literal-pathspecs": "'--literal-pathspecs'",
}
RUNS_A_PROGRAM = ["diff.x.textconv=cat", "core.pager=cat", "alias.x=!sh", "log.showSignature=true",
                  "core.fsmonitor=x", "color"]          # the last: a -c with no '='
BLOCKED_GLOBALS = {
    **{f"-c {k}": f"'-c', '{k}'" for k in RUNS_A_PROGRAM},
    **{f"-C then -c {k}": f"'-C', '/private/tmp/r', '-c', '{k}'" for k in RUNS_A_PROGRAM},
    "-c unknown value": "'-c', os.environ['K']",
    "-c dangling": "'-c'",
    "--exec-path glued": "'--exec-path=/private/tmp/bin'",
    "--config-env": "'--config-env', 'core.pager=P'",
    "unknown option": "'--frobnicate'",
    "-C dangling": "'-C'",
}


def _script(globals_: str, sub: str = "show") -> str:
    """A python script that runs `git <globals> <sub> HEAD:<guard>` and writes a report
    elsewhere: the shape the pre-filter sends to the script analysis."""
    items = ", ".join(x for x in ["'git'", globals_, f"'{sub}'", f"'HEAD:{_G}'"] if x)
    return (f"python3 - <<'PY'\nimport os, subprocess\nprint('{_G}')\n"
            f"subprocess.run([{items}])\nopen('/private/tmp/o.json', 'w')\nPY")


@pytest.mark.parametrize("name", sorted(READS))
def test_a_git_show_reader_is_not_an_edit(name):
    code, err = _bash(_script(READS[name]))
    assert code == 0, (name, err)


@pytest.mark.parametrize("name", sorted(BLOCKED_GLOBALS))
def test_a_global_option_that_can_run_a_program_still_blocks(name):
    code, _ = _bash(_script(BLOCKED_GLOBALS[name]))
    assert code == 2, name


@pytest.mark.parametrize("sub", ["checkout", "restore", "rm", "mv", "stash", "apply"])
@pytest.mark.parametrize("name", ["plain", "-C literal", "--no-pager", "-c color.ui=never"])
def test_a_script_that_runs_a_writing_git_subcommand_still_blocks(name, sub):
    code, _ = _bash(_script(READS[name], sub))
    assert code == 2, (name, sub)


EDITS = [f"git {g}{sub} {_G}" for sub in ("checkout", "restore", "rm", "mv", "stash push --")
         for g in ("", "-C . ", "--no-pager ", "-c color.ui=never ", "--git-dir .git ",
                   "--work-tree . ", "--namespace x ", "--attr-source HEAD ",
                   "--super-prefix x/ ", "--config-env a.b=E ", "-P ", "--exec-path ")]


@pytest.mark.parametrize("cmd", EDITS)
def test_a_real_git_edit_of_a_guard_still_blocks_in_every_spelling(cmd):
    code, _ = _bash(cmd)
    assert code == 2, cmd


@pytest.mark.parametrize("words,index,opts", [
    (["show"], 0, []),
    (["-C", "d", "show"], 2, [["-C", "d"]]),
    (["--no-pager", "-c", "k=v", "show"], 3, [["--no-pager"], ["-c", "k=v"]]),
    (["--git-dir=x", "show"], 1, [["--git-dir=x"]]),
    (["--exec-path", "checkout"], 1, [["--exec-path"]]),     # bare: no value
    (["--attr-source", "HEAD", "checkout"], 2, [["--attr-source", "HEAD"]]),
    (["-C"], 1, [["-C"]]),
])
def test_git_subcommand_table(words, index, opts):
    assert sw.git_subcommand(words) == (index, opts)


def test_one_definition_of_the_global_option_skip():
    hook = SCRIPT.read_text()
    code = "\n".join(ln.split("#", 1)[0] for ln in hook.splitlines())
    assert "git_subcommand(rest)" in code
    assert '"--git-dir", "--work-tree")' not in code and "while g < len(rest)" not in code
    lib = (TOOLS / "shell_writes.py").read_text()
    assert lib.count("def git_subcommand(") == 1


# ---- Codex r1 F1 / Grok r1 F2 (org ruling 2026-12-15): `--output` on a read-listed git command
# is a write to its value, judged by the normal target rules: a guard target blocks, a known
# non-guard target passes. -O / --open-files-in-pager run a program, so a script carrying one
# is judged as running an unknown program.
_NG = "/private/tmp/s14-out.txt"
PREFIXES = {
    "plain": "",
    "--no-pager": "'--no-pager'",
    "-P": "'-P'",
    "-C literal": "'-C', '.'",
    "-c color.ui=never": "'-c', 'color.ui=never'",
}
OUTPUT_FORMS = {"glued": lambda t: f"'--output={t}'", "separate": lambda t: f"'--output', '{t}'"}


def _out_script(globals_: str, sub: str, out: str) -> str:
    items = ", ".join(x for x in ["'git'", globals_, f"'{sub}'", out, "'HEAD'"] if x)
    return (f"python3 - <<'PY'\nimport os, subprocess\n"
            f"subprocess.run([{items}])\nopen('/private/tmp/o.json', 'w')\nPY")


OUTPUT_ROWS = [(p, s, f) for p in PREFIXES for s in ("show", "log", "diff") for f in OUTPUT_FORMS]


@pytest.mark.parametrize("prefix,sub,form", OUTPUT_ROWS)
def test_a_script_git_output_to_a_guard_blocks(prefix, sub, form):
    code, _ = _bash(_out_script(PREFIXES[prefix], sub, OUTPUT_FORMS[form](_G)))
    assert code == 2, (prefix, sub, form)


@pytest.mark.parametrize("prefix,sub,form", OUTPUT_ROWS)
def test_a_script_git_output_to_a_non_guard_still_passes(prefix, sub, form):
    code, err = _bash(_out_script(PREFIXES[prefix], sub, OUTPUT_FORMS[form](_NG)))
    assert code == 0, (prefix, sub, form, err)


def test_a_script_git_output_resolves_against_dash_c():
    """`git -C tools diff --output=check_public_pii.py` writes tools/check_public_pii.py."""
    code, _ = _bash(_out_script("'-C', 'tools'", "diff", "'--output=check_public_pii.py'"))
    assert code == 2


@pytest.mark.parametrize("opt", ["'-Ocat'", "'-O', 'cat'", "'--open-files-in-pager=cat'",
                                 "'--open-files-in-pager'"])
def test_a_script_git_grep_that_opens_a_pager_program_blocks(opt):
    """Judged as the hook judges any unknown program a script runs (org ruling): once the
    script names a guard, as _script's scripts do, the run is not a known read."""
    code, _ = _bash(_out_script("", "grep", f"{opt}, 'needle'").replace(
        "import os, subprocess\n", f"import os, subprocess\nprint('{_G}')\n"))
    assert code == 2, opt


@pytest.mark.parametrize("opt", ["'-Ocat'", "'--open-files-in-pager=cat'"])
def test_a_script_git_log_or_diff_order_file_is_a_read(opt):
    """Only grep runs a program from -O; for diff, -O<file> reads an order file."""
    code, err = _bash(_out_script("", "diff", opt).replace(
        "import os, subprocess\n", f"import os, subprocess\nprint('{_G}')\n"))
    assert code == 0, (opt, err)


BASH_OUTPUT = [f"git {g}{sub} {o}" for g in ("", "--no-pager ", "-C . ", "-c color.ui=never ")
               for sub in ("show", "log -1", "diff")
               for o in (f"--output={_G}", f"--output {_G}")]


@pytest.mark.parametrize("cmd", BASH_OUTPUT)
def test_a_bash_git_output_to_a_guard_blocks(cmd):
    assert _bash(cmd)[0] == 2, cmd


@pytest.mark.parametrize("cmd", [c.replace(_G, _NG) for c in BASH_OUTPUT]
                         + ["git -C tools log -1 --output=/private/tmp/s14-out.txt"])
def test_a_bash_git_output_to_a_non_guard_passes(cmd):
    assert _bash(cmd)[0] == 0, cmd


def test_a_bash_git_output_resolves_against_dash_c():
    assert _bash("git -C tools diff --output=check_public_pii.py")[0] == 2


def test_after_a_double_dash_output_is_a_pathspec_not_an_option():
    code, err = _bash(_out_script("", "log", f"'--', '--output={_G}'"))
    assert code == 0, err


# ---- mutation survivor (shell_writes.py:409, IF_FALSE on `o[0] == "-C"`, run 3 at 1f6677a9):
# the hook-level -C rows above block for a second reason (the script names a guard), so they
# cannot see -C resolution. These rows assert the resolved targets directly.
@pytest.mark.parametrize("words,targets", [
    (["-C", "d", "diff", "--output=x"], ["d/x"]),
    (["-C", "d", "show", "--output", "x", "HEAD"], ["d/x"]),
    (["-C", "a", "-C", "b", "log", "--output=x"], ["a/b/x"]),
    (["-C", "d", "diff", "--output=/private/tmp/x"], ["/private/tmp/x"]),
    (["diff", "--output=x"], ["x"]),
])
def test_git_output_targets_resolve_against_dash_c(words, targets):
    assert sw.git_output_targets(words)[0] == targets
