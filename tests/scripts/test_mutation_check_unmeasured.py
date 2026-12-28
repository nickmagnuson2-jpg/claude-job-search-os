"""Tests that were ended, and did not fail, say nothing about a mutant (swarm 122726 S10).

2026-12-27: a mutant's endless loop held 25 GB before the time limit, and its test process,
ended by hand, was counted as a kill.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import mutation_check as mc  # noqa: E402

LIMIT_MB = 400
# Grows in steps to 700 MB and stops there, so a limit that does not work fails the test and
# does not fill the machine. Then it waits longer than the test may take.
HOG = ("import os, time; open('hog.pid', 'w').write(str(os.getpid()))\n"
       "held = []\n"
       "for _ in range(14):\n"
       "    held.append(bytearray(b'x') * (50 << 20)); time.sleep(0.05)\n"
       "time.sleep(20)\n")
MEMORY = f"exec({HOG!r}, {{}})"
MEMORY_IN_CHILD = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {HOG!r}])"
CRASH = "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)"
ENDED_FROM_OUTSIDE = ("import subprocess, sys; subprocess.run([sys.executable, '-c', "
                      "'import os, signal; os.kill(os.getppid(), signal.SIGKILL)'])")
FAILS = "assert False"
SOURCE = "def f(x):\n    return not x\n"


def _start(tmp_path, body, *args):
    """The real tool on a one-line target whose test runs `body` when the line is mutated
    (`body` alone, when it starts with "always:")."""
    always = body.startswith("always:")
    body = body.removeprefix("always:")
    shutil.copytree(REPO_ROOT / "tools", tmp_path / "tools",
                    ignore=lambda d, names: [n for n in names if not n.endswith(".py")])
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    (tmp_path / "tools" / "sample_tool.py").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "tests" / "scripts" / "test_sample_tool.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))\n"
        "import sample_tool\n\n\ndef test_f():\n"
        f"    if {always} or not sample_tool.f(0):\n        {body}\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MUTATION_", "GIT_")) and k != "CLAUDECODE"}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_RESULT_ROWS=str(tmp_path / "rows.jsonl"))
    driver = ("import sys; sys.path.insert(0, 'tools'); import mutation_check as mc; "
              f"mc.MEMORY_LIMIT_MB = {LIMIT_MB}; sys.exit(mc.main())")
    r = subprocess.run([sys.executable, "-c", driver, "tools/sample_tool.py", "--json",
                        "--tests", "tests/scripts/test_sample_tool.py", "--timeout", "60", *args],
                       cwd=str(tmp_path), env=env, capture_output=True, text=True)
    assert r.stdout.strip(), r.stderr[-1500:]
    return r, json.loads(r.stdout)


def _assert_hog_is_gone(tmp_path):
    pid = int((tmp_path / "hog.pid").read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise AssertionError(f"process {pid}, which held the memory, is still there")


@pytest.mark.parametrize("body, ended", [
    (MEMORY, {"ended_by": "memory"}),
    (MEMORY_IN_CHILD, {"ended_by": "memory"}),
    (CRASH, {"ended_by": "signal", "signal": 11}),
    (ENDED_FROM_OUTSIDE, {"ended_by": "signal", "signal": 9}),
], ids=["memory", "memory in a child process", "crash of its own", "ended from outside"])
def test_a_mutant_whose_tests_were_ended_is_not_measured(tmp_path, body, ended):
    r, d = _start(tmp_path, body, "--cache", "--line-map")
    assert (d["killed"], d["survived"], d["timed_out"]) == (0, 0, 1), d
    (entry,) = d["timed_out_mutants"]
    held = entry.pop("memory_mb", None)
    assert {k: entry[k] for k in ("ended_by", "signal") if k in entry} == ended
    assert (held is not None and held > LIMIT_MB) == (ended["ended_by"] == "memory")
    assert d["status"] == "mutants_timed_out" and r.returncode == 2
    cause = f"signal {ended['signal']}" if "signal" in ended else "memory"
    assert "until the code or the test is changed" in r.stderr
    assert f"{entry['key']} ({cause})" in r.stderr, r.stderr[-500:]
    assert d["cache"]["enabled"] and d["cache"]["writes"] == 0
    # The first tier's subset of tests was ended too: that is no kill to look at again.
    assert d["selection"]["subset_runs"] == 1 and d["selection"]["subsets_validated"] == 0
    assert (tmp_path / "tools" / "sample_tool.py").read_text(encoding="utf-8") == SOURCE
    if ended["ended_by"] == "memory":
        _assert_hog_is_gone(tmp_path)


def test_a_mutant_whose_test_fails_below_the_limit_is_killed_as_before(tmp_path):
    r, d = _start(tmp_path, FAILS, "--cache", "--line-map")
    assert (d["killed"], d["survived"], d["timed_out"]) == (1, 0, 0), d
    assert d["status"] == "ok" and r.returncode == 0 and d["cache"]["writes"] == 1
    assert "not measured" not in r.stderr
    assert d["selection"]["subset_kills"] == 1


@pytest.mark.parametrize("end, kind, ended", [
    (mc._MemoryExceeded(5000), "memory", {"ended_by": "memory", "memory_mb": 5000}),
    (subprocess.TimeoutExpired("pytest", 5), "timeout", {"ended_by": "time"}),
    (-15, "signal", {"ended_by": "signal", "signal": 15}),
])
def test_run_tests_says_how_the_tests_were_ended(monkeypatch, tmp_path, end, kind, ended):
    def run(cmd, *_, **__):
        if isinstance(end, Exception):
            raise end
        return subprocess.CompletedProcess(cmd, end, "E   AssertionError: seen before the end", "")
    monkeypatch.setattr(mc, "_run_reaping_descendants", run)
    details = {}
    assert mc.run_tests([tmp_path / "t.py"], 5, details=details) == (False, kind)
    assert details["ended"] == ended and details["timed_out"] is (kind == "timeout")
    assert mc.run_tests([tmp_path / "t.py"], 5) == (False, kind)      # and without details


@pytest.mark.parametrize("body, code, said", [
    (MEMORY, "baseline_memory", f"over the limit of {LIMIT_MB} MB"),
    (CRASH, "baseline_signal", "signal 11 ended"),
    (FAILS, "baseline_red", "fix that first"),
], ids=["memory", "signal", "red"])
def test_tests_that_end_so_without_a_mutant_stop_the_run_and_say_why(tmp_path, body, code, said):
    r, d = _start(tmp_path, "always:" + body)
    assert (d["status"], d["code"], r.returncode) == ("error", code, 1)
    assert said in d["message"], d["message"]


def test_a_caller_that_names_no_limit_is_not_read(monkeypatch):
    """mutation_sweep.py starts whole runs through the same function."""
    monkeypatch.setattr(mc, "MEMORY_READ_EVERY", 0.01)
    monkeypatch.setattr(mc, "_group_memory_mb", lambda pgid: 10 ** 6)
    cmd = [sys.executable, "-c", "import time; time.sleep(0.5); print('done')"]
    assert mc._run_reaping_descendants(cmd, dict(os.environ), 30).stdout == "done\n"
    with pytest.raises(mc._MemoryExceeded):
        mc._run_reaping_descendants(cmd, dict(os.environ), 30, memory_limit_mb=1)


def test_the_time_limit_still_holds_while_memory_is_read(monkeypatch):
    monkeypatch.setattr(mc, "MEMORY_READ_EVERY", 0.05)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        mc._run_reaping_descendants([sys.executable, "-c", "import time; time.sleep(5)"],
                                    dict(os.environ), 1, memory_limit_mb=4096)
    assert time.monotonic() - started > 0.9


def test_a_slow_reading_does_not_make_a_finished_run_a_timeout(monkeypatch):
    monkeypatch.setattr(mc, "MEMORY_READ_EVERY", 0.1)
    monkeypatch.setattr(mc, "_group_memory_mb", lambda pgid: time.sleep(1.5) or 1)
    cmd = [sys.executable, "-c", "import time; time.sleep(0.3); print('done')"]
    assert mc._run_reaping_descendants(cmd, dict(os.environ), 1,
                                       memory_limit_mb=4096).stdout == "done\n"


@pytest.mark.parametrize("answer", [
    OSError("no ps"), subprocess.TimeoutExpired("ps", 10), "", "garbage\n7 x\n"])
def test_a_reading_without_an_answer_ends_nothing(monkeypatch, answer):
    def ps(cmd, **_):
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(cmd, 0, answer, "")
    monkeypatch.setattr(mc.subprocess, "run", ps)
    assert mc._group_memory_mb(7) == 0


def test_the_memory_of_the_whole_group_is_added_up_and_no_other(monkeypatch):
    """macOS compresses memory and ps then no longer counts it: 9 MB for a process that held 707
    (2026-12-27). The larger of the two readings counts, for each process."""
    monkeypatch.setattr(mc.subprocess, "run", lambda cmd, **_: subprocess.CompletedProcess(
        cmd, 0, "  7 70 2048\n  7 71 3072\n 77 72 9999999\n", ""))
    monkeypatch.setattr(mc, "_footprint_kb", {70: 0, 71: 0, 72: 0}.get)
    assert mc._group_memory_mb(7) == 5
    monkeypatch.setattr(mc, "_footprint_kb", {70: 700 << 10, 71: 1024}.get)
    assert mc._group_memory_mb(7) == 703


@pytest.mark.skipif(sys.platform != "darwin", reason="libproc is part of macOS")
def test_the_footprint_is_the_memory_a_process_holds():
    before = mc._footprint_kb(os.getpid())
    held = bytearray(b"x") * (100 << 20)
    assert 95 << 10 < mc._footprint_kb(os.getpid()) - before < 130 << 10, len(held)


def test_a_process_without_a_footprint_reads_as_nothing(monkeypatch):
    assert mc._footprint_kb(2 ** 31 - 1) == 0            # no such process

    def no_library(name):
        raise OSError(name)
    monkeypatch.setattr(mc.ctypes, "CDLL", no_library)   # not macOS
    assert mc._footprint_kb(os.getpid()) == 0
