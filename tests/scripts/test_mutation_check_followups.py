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

    def fake_run(cmd, env=None, timeout=None, cwd=None, **_):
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


def test_a_crlf_target_blob_is_what_git_hash_object_gives(tmp_path, monkeypatch, capsys):
    """Fable r1 F4 on S13o (ported from 1afa798a): the blob was hashed from
    newline-translated text, so a CRLF target's id was not git's."""
    tool = _tiny_repo(tmp_path, "def f(x):\r\n    return not x\r\n")
    expected = subprocess.run(["git", "hash-object", "--no-filters", str(tool)],
                              capture_output=True, text=True, check=True).stdout.strip()
    _, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys)
    assert d["blobs"]["tools/sample_tool.py"] == expected


def test_a_blank_reason_is_not_named_as_an_ignored_entry(tmp_path, monkeypatch, capsys):
    """A blank reason is no entry at all (ported from S13o 0329b8fe)."""
    tool = _tiny_repo(tmp_path, ONE_MUTANT)
    keys = _keys(tool, tmp_path, monkeypatch, capsys)
    rc, d = _run_where_mutants_stall(tool, tmp_path, monkeypatch, capsys,
                                     allow={k: "   " for k in keys})
    assert d["allowlist_ignored_timeouts"] == []
    assert [m["key"] for m in d["timed_out_mutants"]] == keys and rc == 2


# --- 1b. a stop asks the child to stop; only a timeout SIGKILLs at once (S4 hybrid) -------
# mutation_sweep.py runs mutation_check through this same runner, and its handler
# (mutation_sweep.py, _on_signal) raises SystemExit in the sweep while it waits. S13's
# item 1 (ec6d2f31) SIGKILLed the group on that path: the mutation_check child died
# mid-mutant with no restore, a live tool stayed mutated and its pytest was orphaned
# (twins-value-analysis.md; mutation.md 09:48 RULING). The tests below reproduce it.

def test_the_test_run_starts_with_no_signal_blocked(tmp_path):
    """The child must not inherit a blocked mask (it survives exec): the pytest it starts
    and the tools pytest runs must see SIGTERM and SIGINT. Ported from S13o."""
    probe = ("import signal; print(sorted(int(s) for s in "
             "signal.pthread_sigmask(signal.SIG_BLOCK, [])))")
    r = mc._run_reaping_descendants([sys.executable, "-c", probe], dict(os.environ), 30,
                                    cwd=tmp_path)
    blocked = set(json.loads(r.stdout))
    assert not blocked & {int(signal.SIGTERM), int(signal.SIGINT), int(signal.SIGHUP)}


def _sweep_shaped_runner(tmp_path: Path, child_body: str, grace: float | None = None):
    """A parent shaped like mutation_sweep (a SIGTERM handler that raises SystemExit)
    running `child_body` through the runner. Ported from S13o 1afa798a."""
    pidfile = tmp_path / "pids"
    child = tmp_path / "child.py"
    child.write_text(textwrap.dedent(f"""
        import os, signal, sys, time
        {child_body}
        open({str(pidfile)!r}, "w").write(f"{{os.getpid()}} {{os.getpid()}}")
        time.sleep(600)
    """), encoding="utf-8")
    runner = tmp_path / "runner.py"
    runner.write_text(textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(REPO_ROOT / 'tools')!r})
        import mutation_check as mc
        if {grace!r} is not None:
            mc.STOP_GRACE = {grace!r}
        def stop(signum, _frame):
            raise SystemExit(128 + signum)
        signal.signal(signal.SIGTERM, stop)
        mc._run_reaping_descendants([sys.executable, {str(child)!r}], dict(os.environ), 600)
    """), encoding="utf-8")
    return runner, pidfile


def _stop_and_collect(runner: Path, pidfile: Path, wait: float = 60):
    proc = subprocess.Popen([sys.executable, str(runner)])
    pid = None
    try:
        pid = _read_pids(pidfile)[0]
        t0 = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=wait)
        return pid, proc.returncode, time.monotonic() - t0
    finally:
        if pid and _pid_alive(pid):
            os.kill(pid, signal.SIGKILL)
        if proc.poll() is None:
            proc.kill()


def test_a_stop_lets_a_mutation_check_child_restore_before_it_dies(tmp_path):
    """The child stands in for mutation_check: on SIGTERM it 'restores' (writes a marker)
    and exits. Under SIGKILL it can do neither."""
    marker = tmp_path / "restored"
    body = ("def restore(s, f):\n"
            "            open(%r, 'w').write('restored'); sys.exit(128 + s)\n"
            "        signal.signal(signal.SIGTERM, restore)" % str(marker))
    runner, pidfile = _sweep_shaped_runner(tmp_path, body)
    pid, rc, _ = _stop_and_collect(runner, pidfile)
    assert marker.exists(), "the child was killed without a chance to restore"
    assert _wait_for_death(pid)
    assert rc == 128 + signal.SIGTERM


def test_a_child_that_ignores_the_stop_is_killed_after_the_grace(tmp_path):
    runner, pidfile = _sweep_shaped_runner(
        tmp_path, "signal.signal(signal.SIGTERM, signal.SIG_IGN)", grace=1)
    pid, rc, took = _stop_and_collect(runner, pidfile)
    assert _wait_for_death(pid), "a child that ignores SIGTERM outlived the grace"
    assert 0.5 < took < 20, took
    assert rc == 128 + signal.SIGTERM


def test_a_stop_reaches_the_whole_group_not_only_the_child(tmp_path):
    """The stand-in's grandchild holds the output pipe. SIGTERM to the child alone leaves
    it running and the wait sits out the whole grace. Ported from S13o 0329b8fe."""
    pidfile = tmp_path / "pids"
    script = _runner_script(tmp_path, pidfile, "raising")
    script.write_text(script.read_text(encoding="utf-8").replace(
        "import mutation_check as mc\n", "import mutation_check as mc\nmc.STOP_GRACE = 25\n"),
        encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(script)])
    pids: list[int] = []
    try:
        pids = _read_pids(pidfile)
        t0 = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=60)
        assert time.monotonic() - t0 < 10, "the stop waited out the grace"
        assert all(_wait_for_death(p) for p in pids)
    finally:
        for p in pids:
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if proc.poll() is None:
            proc.kill()


class _FakeProc:
    """communicate() raises the queued exceptions in order, then returns."""
    pid = 999999
    returncode = -9

    def __init__(self, raises):
        self.raises = list(raises)
        self.waits: list = []

    def communicate(self, timeout=None):
        self.waits.append(timeout)
        if self.raises:
            raise self.raises.pop(0)
        return "", ""

    def poll(self):
        return self.returncode

    def kill(self):
        pass


def _record_signals(monkeypatch, fake) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(mc.subprocess, "Popen", lambda *a, **k: fake)
    monkeypatch.setattr(mc.os, "killpg",
                        lambda pg, s: sent.append(f"{signal.Signals(s).name}:{pg}"))
    monkeypatch.setattr(mc, "STOP_GRACE", 7)
    return sent


def test_a_timeout_is_sigkilled_at_once_never_asked(monkeypatch, tmp_path):
    fake = _FakeProc([subprocess.TimeoutExpired("x", 1)])
    sent = _record_signals(monkeypatch, fake)
    with pytest.raises(subprocess.TimeoutExpired):
        mc._run_reaping_descendants(["x"], {}, 1, cwd=tmp_path)
    assert sent == ["SIGKILL:999999"], sent


def test_a_stop_is_asked_first_then_killed_exactly_once(monkeypatch, tmp_path):
    """TERM to the group, a wait of STOP_GRACE, then one KILL to the group and a bounded
    drain; the caller gets its own SystemExit back."""
    fake = _FakeProc([SystemExit(143), subprocess.TimeoutExpired("x", 7)])
    sent = _record_signals(monkeypatch, fake)
    with pytest.raises(SystemExit) as e:
        mc._run_reaping_descendants(["x"], {}, 600, cwd=tmp_path)
    assert e.value.code == 143
    assert sent == ["SIGTERM:999999", "SIGKILL:999999"], sent
    assert fake.waits == [600, 7, 10], fake.waits


def test_a_second_stop_in_the_grace_still_kills_and_keeps_the_first(monkeypatch, tmp_path):
    class _Later(BaseException):     # not KeyboardInterrupt: that would end pytest itself
        pass

    fake = _FakeProc([SystemExit(143), _Later()])
    sent = _record_signals(monkeypatch, fake)
    with pytest.raises(SystemExit) as e:
        mc._run_reaping_descendants(["x"], {}, 600, cwd=tmp_path)
    assert e.value.code == 143
    assert sent == ["SIGTERM:999999", "SIGKILL:999999"], sent


def test_a_stop_during_the_drain_after_a_timeout_is_not_swallowed(monkeypatch, tmp_path):
    """Grok r1 F3 on S13o: a stop that lands while a timeout drains must reach the
    caller as the stop, or main() writes the next mutant with no handler armed."""
    fake = _FakeProc([subprocess.TimeoutExpired("x", 1), SystemExit(143)])
    _record_signals(monkeypatch, fake)
    with pytest.raises(SystemExit) as e:
        mc._run_reaping_descendants(["x"], {}, 1, cwd=tmp_path)
    assert e.value.code == 143


def test_a_handler_python_did_not_install_is_left_alone(monkeypatch):
    """getsignal() is None for a handler installed outside Python; it must be neither
    replaced nor 'restored' as SIG_DFL (Fable r1 F2 on S13o)."""
    calls = []
    monkeypatch.setattr(mc.signal, "getsignal", lambda _s: None)
    monkeypatch.setattr(mc.signal, "signal", lambda s, h: calls.append((s, h)))
    assert mc._hold_stop_handlers() == {}
    assert calls == []


def test_release_leaves_a_handler_installed_meanwhile_alone():
    """arm_restore may install its own handler while the test run is alive; putting
    SIG_DFL back over it would disarm the restore."""
    prev = {s: signal.getsignal(s) for s in mc._HELD_SIGNALS}
    if any(h is None for h in prev.values()):
        pytest.skip("a stop signal has a non-Python handler; not ours to replace")

    def mine(_s, _f):
        pass

    try:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        held = mc._hold_stop_handlers()
        assert signal.getsignal(signal.SIGTERM) is mc._raise_stop
        assert held.get(signal.SIGTERM) == signal.SIG_DFL
        signal.signal(signal.SIGTERM, mine)
        mc._release_stop_handlers(held)
        assert signal.getsignal(signal.SIGTERM) is mine
    finally:
        for s, h in prev.items():
            signal.signal(s, h)


def test_a_stopped_sweep_leaves_its_mutation_check_target_restored_and_no_pytest(tmp_path):
    """THE REGRESSION TEST (mutation.md 09:48 RULING). A sweep-shaped parent runs a REAL
    mutation_check through the runner. The mapped test records its pytest pid and hangs
    only once the source is a mutant, so the stop lands mid-mutant. On ec6d2f31 (S13's
    item 1, SIGKILL on any exception) the mutant stays on disk and pytest runs on at
    ppid 1. Reproduction designed by org 67 for S13o (1afa798a), ported here."""
    original = "def f(x):\n    return x > 1\n"
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    tool = tmp_path / "tools" / "sample_tool.py"
    tool.write_text(original, encoding="utf-8")
    pidfile = tmp_path / "pytest.pid"
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(textwrap.dedent(f"""
        import os, time
        from pathlib import Path
        import sample_tool

        def test_f():
            if Path({str(tool)!r}).read_text(encoding="utf-8") != {original!r}:
                open({str(pidfile)!r}, "w").write(f"{{os.getpid()}} {{os.getpid()}}")
                time.sleep(600)
            assert sample_tool.f(2) is True
    """), encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_bytes(
        (REPO_ROOT / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tools" / "conftest_guard.py").write_bytes(
        (REPO_ROOT / "tools" / "conftest_guard.py").read_bytes())
    runner = tmp_path / "sweep.py"
    runner.write_text(textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(REPO_ROOT / 'tools')!r})
        import mutation_check as mc
        def stop(signum, _frame):
            raise SystemExit(128 + signum)
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        env = {{k: v for k, v in os.environ.items()
               if not k.startswith(("MUTATION_", "GIT_")) and k != "CLAUDECODE"}}
        env.update(PYTHONIOENCODING="utf-8", MUTATION_REPO_ROOT={str(tmp_path)!r},
                   MUTATION_BACKUP_DIR={str(tmp_path / 'store')!r})
        mc._run_reaping_descendants(
            [sys.executable, {str(TOOL)!r}, {str(tool)!r}, "--tests",
             {str(tmp_path / 'tests' / 'scripts' / 'test_sample_tool.py')!r},
             "--json", "--timeout", "600"], env, 900, cwd={str(tmp_path)!r})
    """), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(runner)], cwd=str(tmp_path))
    pid = None
    try:
        pid = _read_pids(pidfile, seconds=120)[0]
        assert tool.read_text(encoding="utf-8") != original, "the stop is not mid-mutant"
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=60)
        assert _wait_for_death(pid), f"pytest {pid} outlived the stopped sweep"
        assert tool.read_text(encoding="utf-8") == original, "the mutant was left on disk"
    finally:
        if pid and _pid_alive(pid):
            os.kill(pid, signal.SIGKILL)
        if proc.poll() is None:
            proc.kill()
        if tool.read_text(encoding="utf-8") != original:
            tool.write_text(original, encoding="utf-8")


# --- Fable r1 on S4 (org 11 ruling 2026-11-29: fix F1 and F3) ----------------------------

def test_a_timeout_kills_the_group_when_the_leader_is_already_a_zombie(tmp_path):
    """F3. pytest has exited but a grandchild still holds stdout, so the leader is an
    unreaped zombie when the timeout fires. os.getpgid raises ESRCH for it on macOS and
    the old fallback (proc.kill) reaped it and sent nothing: the grandchild lived on."""
    pidfile = tmp_path / "gc.pid"
    leader = textwrap.dedent(f"""
        import subprocess, sys
        gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        open({str(pidfile)!r}, "w").write(str(gc.pid))
    """)
    gc_pid = None
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            mc._run_reaping_descendants([sys.executable, "-c", leader], dict(os.environ),
                                        3, cwd=tmp_path)
        gc_pid = int(pidfile.read_text(encoding="utf-8"))
        assert _wait_for_death(gc_pid), f"grandchild {gc_pid} outlived the timeout kill"
    finally:
        if gc_pid and _pid_alive(gc_pid):
            os.kill(gc_pid, signal.SIGKILL)


def test_a_nested_runner_is_outwaited_so_its_own_kill_reaches_its_pytest(tmp_path):
    """F1. sweep -> mutation_check -> pytest, each a runner, pytest in its own session.
    The innermost ignores SIGTERM, so only the middle runner's late SIGKILL can end it.
    If the outer runner kills the middle one first (equal or shorter grace), that kill
    never reaches the innermost group and it is orphaned. The middle grace is set longer
    than the outer STOP_GRACE here so the ordering is deterministic, not a race."""
    pidfile = tmp_path / "inner.pid"
    inner = tmp_path / "inner.py"
    inner.write_text(textwrap.dedent(f"""
        import os, signal, time
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        open({str(pidfile)!r}, "w").write(f"{{os.getpid()}} {{os.getpid()}}")
        time.sleep(600)
    """), encoding="utf-8")
    middle = tmp_path / "middle.py"
    middle.write_text(textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(REPO_ROOT / 'tools')!r})
        import mutation_check as mc
        mc.STOP_GRACE = 2
        def stop(signum, _frame):           # mutation_check's _on_signal shape
            raise SystemExit(128 + signum)
        signal.signal(signal.SIGTERM, stop)
        mc._run_reaping_descendants([sys.executable, {str(inner)!r}], dict(os.environ), 600)
    """), encoding="utf-8")
    outer = tmp_path / "outer.py"
    outer.write_text(textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(REPO_ROOT / 'tools')!r})
        import mutation_check as mc
        mc.STOP_GRACE = 1
        def stop(signum, _frame):           # mutation_sweep's _on_signal shape
            raise SystemExit(128 + signum)
        signal.signal(signal.SIGTERM, stop)
        kw = ({{"stop_grace": mc.NESTED_STOP_GRACE}}
              if hasattr(mc, "NESTED_STOP_GRACE") else {{}})
        mc._run_reaping_descendants([sys.executable, {str(middle)!r}], dict(os.environ),
                                    600, **kw)
    """), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(outer)])
    pid = None
    try:
        pid = _read_pids(pidfile)[0]
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=60)
        assert _wait_for_death(pid), f"innermost {pid} orphaned: outer killed middle first"
    finally:
        if pid and _pid_alive(pid):
            os.kill(pid, signal.SIGKILL)
        if proc.poll() is None:
            proc.kill()


def test_the_nested_grace_outwaits_a_childs_grace_and_drain():
    assert mc.NESTED_STOP_GRACE > mc.STOP_GRACE + mc.STOP_DRAIN


def test_a_test_file_outside_the_repo_is_keyed_by_its_absolute_path(tmp_path):
    """run_identity keys a file outside the repo by its absolute path, never by None
    (the one survivor of S4's mutation_self run on 9d94984e: RETURN_NONE in key())."""
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    target = root / "tools" / "sample_tool.py"
    target.write_text(ONE_MUTANT, encoding="utf-8")
    outside = tmp_path / "elsewhere" / "test_sample_tool.py"
    outside.parent.mkdir()
    outside.write_text("def test_f():\n    pass\n", encoding="utf-8")
    _, blobs = mc.run_identity(target, ONE_MUTANT, [outside], root=root)
    assert blobs == {
        "tools/sample_tool.py": mc.git_blob_id(target.read_bytes()),
        str(outside.resolve()): mc.git_blob_id(outside.read_bytes()),
    }
