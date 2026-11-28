"""Three mutation_check follow-ups from the 11-29 swarm (S13o, mutation.md).

1. A stop signal must not leave the test run behind. S10, 2026-11-28 13:35: SIGTERM to an
   --in-worktree parent reached the child, the child exited, and its pytest (own session,
   so out of reach of any group kill but the runner's) ran on at ppid 1 and full CPU for
   about 16 minutes, inflating the load readings every slot grant depends on.
2. Any timed-out mutant fails the run (exit 2), and the allowlist never covers one; an
   entry whose key matches a timeout is named in allowlist_ignored_timeouts (org 67
   ruling, 11-28). Before: a run with only timeouts exited 0, and an entry for a timeout
   was inert yet read as an accepted survivor (Fable r4 F4 on S3, 11-28).
3. The JSON names the commit it ran on and the blob of every file it ran, so a record can
   be tied to a tree without a typed --run-commit (S1/S7 follow-up).

Every test here was run red against c4c0431f before the fix.
"""
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "mutation_check.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))
import mutation_check as mc  # noqa: E402


# --- shared helpers ------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_death(pid: int, seconds: float = 8.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def _read_pids(pidfile: Path, seconds: float = 15.0) -> list[int]:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if pidfile.exists():
            txt = pidfile.read_text(encoding="utf-8").strip()
            if txt.count(" ") == 1:
                return [int(p) for p in txt.split()]
        time.sleep(0.05)
    raise AssertionError("the stand-in test run never recorded its pids")


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                       env=env, check=True)
    return r.stdout.strip()


# --- 1. a stop signal reaches the test run ---------------------------------------------

def _runner_script(tmp_path: Path, pidfile: Path, handler: str) -> Path:
    """A process that calls mutation_check's test runner on a stand-in for pytest.

    The stand-in records its own pid and the pid of a grandchild it starts, then sleeps,
    as a pytest running a tool that spawns its own subprocess does. `handler` is
    'raising' (what arm_restore installs: SIGTERM raises SystemExit) or 'default' (no
    handler yet: the window before arm_restore, e.g. line mapping)."""
    standin = tmp_path / "standin.py"
    standin.write_text(textwrap.dedent(f"""
        import os, subprocess, sys, time
        gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        open({str(pidfile)!r}, "w").write(f"{{os.getpid()}} {{gc.pid}}")
        time.sleep(600)
    """), encoding="utf-8")
    script = tmp_path / "runner.py"
    script.write_text(textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(REPO_ROOT / 'tools')!r})
        import mutation_check as mc
        if {handler!r} == "raising":
            def stop(signum, _frame):
                raise SystemExit(128 + signum)
            signal.signal(signal.SIGTERM, stop)
        mc._run_reaping_descendants([sys.executable, {str(standin)!r}],
                                    dict(os.environ), 600)
    """), encoding="utf-8")
    return script


@pytest.mark.parametrize("handler", ["raising", "default"])
def test_a_stopped_runner_takes_its_test_run_and_grandchildren_with_it(tmp_path, handler):
    pidfile = tmp_path / "pids"
    script = _runner_script(tmp_path, pidfile, handler)
    proc = subprocess.Popen([sys.executable, str(script)])
    pids: list[int] = []
    try:
        pids = _read_pids(pidfile)
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=20)
        left = [p for p in pids if not _wait_for_death(p)]
        assert not left, (
            f"handler={handler}: {left} outlived the stopped runner (pytest stand-in, "
            f"grandchild): they reparent to launchd and hold a core, S10 11-28")
        assert proc.returncode != 0, "a stopped run must not exit 0"
    finally:
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if proc.poll() is None:
            proc.kill()


def test_the_runner_leaves_the_signal_handlers_as_it_found_them(tmp_path):
    """The default-handler case is closed by a handler held only while the test run is
    alive; it must be put back, or a later SIGTERM in the same process is swallowed."""
    held = [s for s in mc._HELD_SIGNALS]
    before = {s: signal.getsignal(s) for s in held}
    mc._run_reaping_descendants([sys.executable, "-c", "pass"], dict(os.environ), 30,
                                cwd=tmp_path)
    assert {s: signal.getsignal(s) for s in held} == before


def test_a_normal_run_still_returns_its_output(tmp_path):
    r = mc._run_reaping_descendants([sys.executable, "-c", "print('hi')"],
                                    dict(os.environ), 30, cwd=tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == "hi"


# --- 2. a timed-out mutant fails the run; the allowlist never covers it -----------------------------------------

def _tiny_repo(tmp_path: Path, source: str) -> Path:
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    tool = tmp_path / "tools" / "sample_tool.py"
    tool.write_text(source, encoding="utf-8")
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(
        "import sample_tool\n\n\ndef test_f():\n    assert sample_tool.f(2) is True\n",
        encoding="utf-8")
    return tool


def _run_where_mutants_stall(tool: Path, tmp_path: Path, monkeypatch, capsys,
                             allow: dict | None = None) -> tuple[int, dict]:
    """main() in-process with the runner replaced: the real source passes, every mutant
    times out (no wall clock, as in test_mutation_check's harness). Returns (rc, JSON)."""
    original = tool.read_text(encoding="utf-8")

    class _Passed:
        returncode, stdout, stderr = 0, "", ""

    def fake_run(cmd, env=None, timeout=None, cwd=None):
        if tool.read_text(encoding="utf-8") == original:
            return _Passed()
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

    def fake_files_that_run(_target, _original, files, _timeout, kills=None):
        if kills is not None:
            kills.update({str(f): 1 for f in files})
        return list(files)

    allow_file = tmp_path / "tools" / "mutation-allow.json"
    allow_file.write_text(json.dumps(allow or {}), encoding="utf-8")
    monkeypatch.setattr(mc, "ALLOW_FILE", allow_file)
    monkeypatch.setattr(mc, "_run_reaping_descendants", fake_run)
    monkeypatch.setattr(mc, "files_that_run", fake_files_that_run)
    monkeypatch.setattr(mc, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    test_file = tmp_path / "tests" / "scripts" / "test_sample_tool.py"
    monkeypatch.setattr(mc.sys, "argv", ["mutation_check.py", str(tool), "--tests",
                                         str(test_file), "--json", "--timeout", "3"])
    capsys.readouterr()
    try:
        rc = mc.main()
    except SystemExit as e:
        rc = e.code
    finally:
        mc.release_run_lock()
    assert tool.read_text(encoding="utf-8") == original, "the source was not restored"
    return rc, json.loads(capsys.readouterr().out)


ONE_MUTANT = "def f(x):\n    return not x\n"


def _keys(tool: Path, tmp_path: Path, monkeypatch, capsys) -> list[str]:
    _, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    return [m["key"] for m in d["timed_out_mutants"]]


def test_a_timeout_without_an_entry_fails_the_run(tmp_path, monkeypatch, capsys):
    tool = _tiny_repo(tmp_path, ONE_MUTANT)
    rc, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert d["timed_out"] >= 1, "no mutant stalled; the fixture proves nothing"
    assert d["status"] == "mutants_timed_out"
    assert rc == 2, f"an unexplained timeout exited {rc}: it reads as a pass"


def test_an_allowlist_entry_never_covers_a_timeout(tmp_path, monkeypatch, capsys):
    """Org 67 ruling, 2026-11-28 (on the org 1e 15:13 precedent): a timeout is fixed by
    bounding the loop in code, never by an entry. The entry is named, not obeyed."""
    tool = _tiny_repo(tmp_path, ONE_MUTANT)
    keys = _keys(tool, tmp_path, monkeypatch, capsys)
    assert keys, "no mutant stalled; the fixture proves nothing"
    reason = "a hang no test can convert. EXECUTED: run -> hangs"
    rc, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys,
                                     allow={k: reason for k in keys})
    assert [m["key"] for m in d["timed_out_mutants"]] == keys, "the entry hid the timeout"
    assert d["timed_out"] == len(keys)
    assert d["status"] == "mutants_timed_out" and rc == 2, (rc, d["status"])
    assert [(a["key"], a["reason"]) for a in d["allowlist_ignored_timeouts"]] == \
        [(k, reason) for k in keys]


def test_only_the_matching_keys_are_named_as_ignored(tmp_path, monkeypatch, capsys):
    tool = _tiny_repo(tmp_path, "def f(x):\n    if x > 1:\n        return True\n"
                                "    return False\n")
    keys = _keys(tool, tmp_path, monkeypatch, capsys)
    assert len(keys) >= 2, "the fixture needs two stalled mutants"
    rc, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys,
                                     allow={keys[0]: "EXECUTED: run -> hangs"})
    assert [a["key"] for a in d["allowlist_ignored_timeouts"]] == [keys[0]]
    assert [m["key"] for m in d["timed_out_mutants"]] == keys
    assert rc == 2


def test_no_entry_means_an_empty_ignored_list(tmp_path, monkeypatch, capsys):
    tool = _tiny_repo(tmp_path, ONE_MUTANT)
    _, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert d["allowlist_ignored_timeouts"] == []


def test_an_entry_for_a_timeout_is_not_counted_as_an_allowlisted_survivor(
        tmp_path, monkeypatch, capsys):
    """A survivor entry says the tests ran and passed; a timeout says they never finished.
    Counting the one as the other is how the entry read as an accepted survivor."""
    tool = _tiny_repo(tmp_path, ONE_MUTANT)
    keys = _keys(tool, tmp_path, monkeypatch, capsys)
    _, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys,
                                    allow={k: "EXECUTED: run -> hangs" for k in keys})
    assert d["allowlisted"] == 0 and d["allowlisted_detail"] == []


# --- 3. the JSON names its commit and blobs --------------------------------------------

def _git_repo(tmp_path: Path) -> Path:
    tool = _tiny_repo(tmp_path, "def f(x):\n    return x > 1\n")
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "commit", "-qm", "init")
    return tool


def _run(args, cwd: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE", "CLAUDECODE",
                        "MUTATION_CACHE_DIR") and not k.startswith("GIT_")}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_REPO_ROOT=str(cwd))
    r = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                       cwd=str(cwd), env=env)
    return json.loads(r.stdout)


def test_the_json_names_the_commit_and_the_blob_of_every_file_it_ran(tmp_path):
    tool = _git_repo(tmp_path)
    test = tmp_path / "tests" / "scripts" / "test_sample_tool.py"
    d = _run([str(tool), "--tests", str(test), "--json", "--timeout", "60"], cwd=tmp_path)
    assert d.get("status") in ("ok", "survivors"), d
    assert d["run_commit"] == _git(tmp_path, "rev-parse", "HEAD")
    assert d["blobs"] == {
        "tools/sample_tool.py": _git(tmp_path, "hash-object", "tools/sample_tool.py"),
        "tests/scripts/test_sample_tool.py":
            _git(tmp_path, "hash-object", "tests/scripts/test_sample_tool.py"),
    }


def test_the_target_blob_is_the_content_the_run_measured_not_head(tmp_path):
    """An uncommitted edit is measured (the tool restores the pre-run content, not HEAD),
    so the blob must be of that content; a consumer compares it with HEAD's to see that."""
    tool = _git_repo(tmp_path)
    tool.write_text("def f(x):\n    return x >= 2\n", encoding="utf-8")
    test = tmp_path / "tests" / "scripts" / "test_sample_tool.py"
    d = _run([str(tool), "--tests", str(test), "--json", "--timeout", "60"], cwd=tmp_path)
    head_blob = _git(tmp_path, "rev-parse", "HEAD:tools/sample_tool.py")
    assert d["blobs"]["tools/sample_tool.py"] == \
        _git(tmp_path, "hash-object", "tools/sample_tool.py")
    assert d["blobs"]["tools/sample_tool.py"] != head_blob


def test_outside_git_the_commit_is_null_not_a_guess(tmp_path, monkeypatch, capsys):
    tool = _tiny_repo(tmp_path, ONE_MUTANT)
    _, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert d["run_commit"] is None
    assert set(d["blobs"]) == {"tools/sample_tool.py", "tests/scripts/test_sample_tool.py"}
