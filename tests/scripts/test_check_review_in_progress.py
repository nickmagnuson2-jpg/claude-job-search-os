#!/usr/bin/env python3
"""tools/check_review_in_progress.py (staged by swarm 112926b S8): no Write/Edit inside a
checkout while a codex_verify.py review of it is running.

The tests start a real dummy `codex_verify.py` process, so the hook reads the real process
table and lsof, the same wiring it uses live. Install path:
tests/scripts/test_check_review_in_progress.py. Before install, set STAGED_HOOKS_DIR=<staging
dir> and S8_TOOLS=<worktree>/tools.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S8_TOOLS", ROOT / "tools"))
HOOK = Path(os.environ.get("STAGED_HOOKS_DIR", TOOLS)) / "check_review_in_progress.py"


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")
    (main / ".gitignore").write_text("output/\n")
    (main / "tools").mkdir()
    (main / "tools" / "x.py").write_text("x = 1\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "c")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "b", str(wt))
    fake = tmp_path / "bin" / "tools" / "codex_verify.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("import time\ntime.sleep(60)\n")
    return {"main": main.resolve(), "wt": wt.resolve(), "fake": fake}


@pytest.fixture
def review(repo):
    """Start a dummy review: review(cwd, *args) -> Popen; all are killed at teardown."""
    procs = []

    def start(cwd, *args):
        p = subprocess.Popen([sys.executable, str(repo["fake"]), "--target", "t", *args],
                             cwd=str(cwd))
        procs.append(p)
        for _ in range(50):                      # bounded wait for ps to list it
            out = subprocess.run(["ps", "-p", str(p.pid), "-o", "command="],
                                 capture_output=True, text=True).stdout
            if "codex_verify.py" in out:
                break
            time.sleep(0.05)
        return p

    yield start
    for p in procs:
        p.kill()
        p.wait()


def hook(path, tool="Write", raw=None, cwd="/"):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    payload = raw if raw is not None else json.dumps(
        {"tool_name": tool, "tool_input": {key: str(path), "content": "y"}, "cwd": str(cwd)})
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True,
                       text=True, env=env, timeout=60)
    return p.returncode, p.stderr


# ------------------------------------------------------------------ blocks (the control)

@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_blocks_an_edit_in_the_checkout_a_review_is_reading(repo, review, tool):
    p = review(repo["wt"])
    code, err = hook(repo["wt"] / "tools" / "x.py", tool=tool)
    assert code == 2, err
    assert str(p.pid) in err and str(repo["wt"]) in err


def test_blocks_a_new_file_in_a_new_directory_of_that_checkout(repo, review):
    review(repo["wt"])
    assert hook(repo["wt"] / "tools" / "new" / "deep" / "y.py")[0] == 2


def test_a_relative_path_is_resolved_against_the_session_cwd(repo, review):
    review(repo["wt"])
    assert hook("tools/x.py", cwd=repo["wt"])[0] == 2


def test_repo_root_argument_names_the_checkout(repo, review):
    review(repo["main"], "--repo-root", str(repo["wt"]))
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 2
    assert hook(repo["main"] / "tools" / "x.py")[0] == 0


# ------------------------------------------------------------------ passes (restraint)

def test_no_review_running_passes(repo):
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_a_review_of_another_checkout_does_not_block(repo, review):
    review(repo["main"])
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_gitignored_files_in_the_reviewed_checkout_pass(repo, review):
    review(repo["main"])
    assert hook(repo["main"] / "output" / "staging" / "notes.md")[0] == 0


def test_the_review_ending_lifts_the_block(repo, review):
    p = review(repo["wt"])
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 2
    p.kill()
    p.wait()
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_a_process_that_only_mentions_the_name_is_not_a_review(repo, tmp_path):
    p = subprocess.Popen(["sleep", "30", "codex_verify.py"], cwd=str(repo["wt"]))
    try:
        assert hook(repo["wt"] / "tools" / "x.py")[0] == 0
    finally:
        p.kill()
        p.wait()


def test_outside_a_checkout_other_tools_and_bad_payloads_pass(repo, review, tmp_path):
    review(repo["wt"])
    assert hook(tmp_path / "loose.txt")[0] == 0
    assert hook(repo["wt"] / "tools" / "x.py", tool="Bash")[0] == 0
    assert hook("", raw="not json")[0] == 0


# --- Mutation survivors (rerun on 77b5fad2, 2026-11-29 22:01): the first mutation run on this
# hook. In-process unit tests replace the process-table calls (_run) with fakes, so the
# failure paths a live ps/lsof never takes are exercised; each test fails on the engine's
# mutant named in its docstring (red proof run on a scratch copy).

import importlib.util  # noqa: E402


def _load_hook():
    """Import the hook as a module. Importing must not run main() (the __main__ guard)."""
    spec = importlib.util.spec_from_file_location("crp_under_test", HOOK)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(TOOLS))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(TOOLS))
    return mod


@pytest.fixture
def crp():
    return _load_hook()


def test_importing_the_hook_does_not_run_it(crp):
    """<module> IF_TRUE dd9abcf0: with the __main__ guard forced true, importing reads stdin
    and exits; the import must give a module with main() not yet run."""
    assert callable(crp.main) and crp.REVIEWER == "codex_verify.py"


def test_run_reports_a_command_that_cannot_start(crp, monkeypatch):
    """_run RETURN_NONE e849fc38: an OSError from subprocess.run is (1, ""), not None."""
    def boom(*a, **k):
        raise OSError("no such binary")
    monkeypatch.setattr(crp.subprocess, "run", boom)
    assert crp._run(["no-such-binary"]) == (1, "")


def test_toplevel_of_a_file_path_64_levels_below_a_checkout(crp, repo):
    """toplevel IF_FALSE 676ec812: a file path steps to its directory before the bounded
    64-step walk; skipping that step leaves a path 65 levels deep one level short."""
    deep = repo["wt"].joinpath(*["n"] * 64, "f.py")       # none of it exists
    assert crp.toplevel(deep) == repo["wt"]


PS_OUT = "\n".join([
    "  PID COMMAND",                                         # header: no pid
    " 11 /usr/bin/python3 /x/tools/codex_verify.py --target t",
    " 12 /usr/bin/python3 /x/tools/helper.py --note codex_verify.py",
    " 13 grep codex_verify.py",
    " 14 zsh -c codex_verify.py",
    "",
])


def test_review_processes_keeps_only_the_reviewer(crp, monkeypatch):
    """A header line, a script that only passes the name as an argument, and a grep or shell
    naming it are not reviews; only pid 11 is."""
    monkeypatch.setattr(crp, "_run", lambda args, cwd=None: (0, PS_OUT))
    got = crp.review_processes()
    assert [pid for pid, _ in got] == [11], got


MAC_PYTHON = ("/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/"
              "Resources/Python.app/Contents/MacOS/Python")
# A command as ps lists it, and whether it is a review.
PS_COMMANDS = [
    ("python3 tools/codex_verify.py --model codex", True),
    (f"{MAC_PYTHON} tools/codex_verify.py --sweep", True),
    ("/usr/bin/python3.12 /x/tools/codex_verify.py --model grok", True),
    ("python codex_verify.py", True),
    ("python3 -u -I tools/codex_verify.py --model codex", True),
    ("python3 -X dev -W ignore tools/codex_verify.py --model codex", True),
    ("python3 -Xdev -Wignore tools/codex_verify.py --model codex", True),
    ("python3 tools/codex_verify.py --target the branch's third round", True),   # lone quote
    ("python3 tools/codex_verify.py --paths tools/mutation_check.py", True),
    # the fault of 2026-12-27: the target of a mutation run, before and after its options
    ("python3 tools/mutation_check.py tools/codex_verify.py --changed-lines-only", False),
    (f"{MAC_PYTHON} tools/mutation_check.py tools/codex_verify.py --in-worktree", False),
    ("python3 tools/mutation_check.py --changed-lines-only tools/codex_verify.py", False),
    ("python3 tools/mutation_check.py python3 tools/codex_verify.py", False),
    ("python3 -m pytest tools/codex_verify.py", False),
    ("python3 -c pass tools/codex_verify.py", False),
    ("python3 -uc pass tools/codex_verify.py", False),
    ("python3 - tools/codex_verify.py", False),
    ("git diff tools/codex_verify.py", False),
    ("vim tools/codex_verify.py", False),
    # the wrapper; the review it started has its own line
    ("caffeinate python3 tools/codex_verify.py --model codex", False),
    ("/bin/zsh -c python3 tools/codex_verify.py --model codex", False),
]


@pytest.mark.parametrize("command,is_review", PS_COMMANDS, ids=[c for c, _ in PS_COMMANDS])
def test_only_the_script_that_python_runs_is_a_review(crp, monkeypatch, command, is_review):
    monkeypatch.setattr(crp, "_run", lambda args, cwd=None: (0, f" 21 {command}\n"))
    got = crp.review_processes()
    assert [pid for pid, _ in got] == ([21] if is_review else []), got


@pytest.fixture
def started(repo):
    """Start a command in the worktree in its own process group; the group is killed at
    teardown. Returns once ps shows a Python process of that group."""
    procs = []

    def start(*argv):
        p = subprocess.Popen(argv, cwd=str(repo["wt"]), start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        for _ in range(100):                     # bounded wait for the interpreter to start
            out = subprocess.run(["ps", "-axww", "-o", "pgid=,command="],
                                 capture_output=True, text=True).stdout
            rows = [ln.split() for ln in out.splitlines()]
            if any(r[0] == str(p.pid) and "python" in os.path.basename(r[1]).lower()
                   for r in rows if len(r) > 1):
                return
            time.sleep(0.05)
        pytest.fail(f"no Python process in the group of {argv}")

    yield start
    for p in procs:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()


@pytest.mark.parametrize("before", [
    (), ("env", "A=1"), ("nohup",), ("nice", "-n", "5"), ("timeout", "60"), ("caffeinate", "-i"),
], ids=lambda b: b[0] if b else "plain")
def test_a_review_started_through_a_wrapper_blocks(repo, started, before):
    if before and shutil.which(before[0]) is None:
        pytest.skip(f"no {before[0]} on this machine")
    started(*before, "python3", "-u", str(repo["fake"]), "--target", "t")
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 2


@pytest.mark.parametrize("shell", [False, True], ids=["shebang", "sh -c"])
def test_a_review_started_as_a_program_or_by_a_shell_blocks(repo, started, shell):
    repo["fake"].write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(60)\n")
    repo["fake"].chmod(0o755)
    started(*(("sh", "-c", f"A=1 python3 {repo['fake']} --target t; true") if shell
              else (str(repo["fake"]),)))
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 2


def test_a_mutation_run_of_the_reviewer_is_not_a_review(repo, started):
    """2026-12-27: `mutation_check.py tools/codex_verify.py` refused itself as a live review."""
    runner = repo["fake"].with_name("mutation_check.py")
    runner.write_text(repo["fake"].read_text())
    started("python3", str(runner), "tools/codex_verify.py", "--changed-lines-only")
    assert hook(repo["wt"] / "tools" / "x.py")[0] == 0


def test_review_processes_is_none_when_ps_fails(crp, monkeypatch):
    """review_processes IF_FALSE e16d9302: a failed ps is None (unknown), even if it printed."""
    monkeypatch.setattr(crp, "_run", lambda args, cwd=None: (1, PS_OUT))
    assert crp.review_processes() is None


def test_process_cwd_is_none_when_lsof_fails(crp, monkeypatch):
    """process_cwd IF_FALSE e16d9302: a failed lsof is None, even if it printed a name."""
    monkeypatch.setattr(crp, "_run", lambda args, cwd=None: (1, "p1\nn/some/dir\n"))
    assert crp.process_cwd(1) is None


def test_repo_root_equals_form_names_the_checkout(crp, repo, monkeypatch):
    """review_checkout IF_FALSE 320094db / RETURN_NONE 91bc997a.2: `--repo-root=<dir>` names
    the reviewed checkout, as the two-word form does."""
    monkeypatch.setattr(crp, "process_cwd", lambda pid: "/")
    argv = ["python3", "codex_verify.py", f"--repo-root={repo['wt']}"]
    assert crp.review_checkout(1, argv) == repo["wt"]


def test_blocking_review_outside_a_checkout_is_none(crp, monkeypatch, tmp_path):
    """blocking_review IF_FALSE f038cd41: a target in no checkout is never blocked, even when
    a review whose checkout cannot be found (None) is running."""
    monkeypatch.setattr(crp, "toplevel", lambda p: None)
    monkeypatch.setattr(crp, "review_processes", lambda: [(5, ["python3", "codex_verify.py"])])
    monkeypatch.setattr(crp, "review_checkout", lambda pid, argv: None)
    assert crp.blocking_review(str(tmp_path / "loose.txt")) is None


def test_blocking_review_when_ps_fails_is_none(crp, repo, monkeypatch):
    """blocking_review IF_FALSE 35fdbef4: an unreadable process table (None) passes, it does
    not crash the hook."""
    monkeypatch.setattr(crp, "review_processes", lambda: None)
    assert crp.blocking_review(str(repo["wt"] / "tools" / "x.py")) is None


def test_a_write_with_an_empty_path_passes_while_a_review_runs(repo, review):
    """main IF_FALSE 5fc68376 / DROP_CALL a5b711fb.2: an empty file_path is not the session
    directory; it passes even when a review reads that checkout."""
    review(repo["wt"])
    raw = json.dumps({"tool_name": "Write", "tool_input": {"file_path": "", "content": "y"},
                      "cwd": str(repo["wt"])})
    assert hook("", raw=raw, cwd=repo["wt"])[0] == 0


def test_the_hook_imports_its_helpers_under_safe_path_mode(tmp_path):
    """<module> DROP_CALL 16811be8: under `python3 -P` (or PYTHONSAFEPATH) the script's own
    directory is not on sys.path, so the hook's own sys.path.insert is what lets it import
    hook_runtime. Run from outside tools/ with no PYTHONPATH, it must still pass a write."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")}
    payload = json.dumps({"tool_name": "Write", "cwd": str(tmp_path),
                          "tool_input": {"file_path": str(tmp_path / "x.txt"), "content": "y"}})
    p = subprocess.run([sys.executable, "-P", str(HOOK)], input=payload, capture_output=True,
                       text=True, env=env, cwd="/", timeout=60)
    assert p.returncode == 0, p.stderr
