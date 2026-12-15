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
