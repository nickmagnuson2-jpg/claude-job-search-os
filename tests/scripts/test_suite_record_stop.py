#!/usr/bin/env python3
"""tools/suite_record.py: a stopped run frees its lock, a running suite shows its progress, and a
run that does not pass leaves a row and its log.

Origin: a TERM to a run left its pytest alive holding the branch lock (2026-12-21); a suite ran
about 40 minutes after its first error before anyone saw it (2026-12-22); a suite stopped by the
3600 s limit left no failures and no counts, and failed runs left no row at all.

Every repo here is a throwaway git repo with a tiny pytest suite; the lock directory, which also
holds the live logs, is redirected to tmp_path.
"""
import importlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
TOOL = TOOLS / "suite_record.py"
LEDGER = Path("tools") / ".suite-ledger.jsonl"
PASSING = "def test_ok():\n    assert True\n"
MIXED = ("import pytest\n"
         "def test_a_good():\n    pass\n"
         "def test_b_bad():\n    assert False\n"
         "@pytest.fixture\n"
         "def broken():\n    yield\n    raise RuntimeError('teardown')\n"
         "def test_c_teardown(broken):\n    pass\n")
BAD_IDS = ["tests/test_mixed.py::test_b_bad", "tests/test_mixed.py::test_c_teardown"]


@pytest.fixture
def lockdir(tmp_path, monkeypatch):
    d = tmp_path / "locks"
    d.mkdir()
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(d))
    return d


@pytest.fixture
def sr(lockdir, monkeypatch):
    sys.path.insert(0, str(TOOLS))
    try:
        mod = importlib.import_module("suite_record")
        il = importlib.import_module("inbox_lock")
    finally:
        sys.path.remove(str(TOOLS))
    monkeypatch.setattr(il, "ACQUISITION_LOG", lockdir / "acquisitions.jsonl")
    return mod


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout


def _commit(repo, files, msg):
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "T")
    _git(r, "config", "commit.gpgsign", "false")
    _commit(r, {"tests/test_base.py": PASSING, "README": "base\n",
                ".gitignore": f"{LEDGER}\n"}, "base")
    return r


@pytest.fixture
def tmp_parent(tmp_path, monkeypatch):
    d = tmp_path / "tmpparent"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    monkeypatch.setenv("TMPDIR", str(d))
    return d


def _branch(repo, name, files):
    _git(repo, "checkout", "-q", "-b", name, "main")
    _commit(repo, files, f"on {name}")
    _git(repo, "checkout", "-q", "main")


def _main(sr, repo, capsys, *argv):
    code = sr.main(["--repo-root", str(repo), *argv])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _run(sr, repo, capsys, branch, *extra):
    return _main(sr, repo, capsys, "run", "--branch", branch, "--base", "main", *extra)


def _rows(repo):
    p = repo / LEDGER
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def _wait_for(cond, what, seconds=60):
    deadline = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < deadline, what
        time.sleep(0.05)


def _gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _sleeping(pidfile):
    """A test that names its pytest process, then sleeps. It sorts after test_mixed."""
    return ("import os, time, pathlib\n"
            "def test_slow():\n"
            f"    pathlib.Path({str(pidfile)!r}).write_text(str(os.getpid()))\n"
            "    time.sleep(120)\n")


@pytest.fixture
def running(sr, repo, tmp_path, tmp_parent):
    """A real `run` of branch slow: one pytest is in its sleeping test, the others are done."""
    pidfile = tmp_path / "pytest.pid"
    _branch(repo, "slow", {"tests/test_mixed.py": MIXED,
                           "tests/test_zz_slow.py": _sleeping(pidfile)})
    p = subprocess.Popen([sys.executable, str(TOOL), "--repo-root", str(repo), "run", "--branch",
                          "slow", "--base", "main"], stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        _wait_for(lambda: pidfile.exists() and pidfile.read_text(), "pytest never started")
        p.pytest_pid = int(pidfile.read_text())

        def others_done():
            got = sr.live_progress(sr.read_holder(repo / LEDGER, "slow").get("logs")) or {}
            return got.get("percent") == 66 and got["failing"] == BAD_IDS
        _wait_for(others_done, "the other lists never ended")
        yield p
    finally:
        for kill in (p.kill, lambda: os.kill(int(pidfile.read_text()), signal.SIGKILL)):
            try:
                kill()
            except (OSError, ValueError):
                pass
        p.wait()


# ---------------------------------------------------------------- TERM

def test_term_ends_pytest_and_frees_the_lock(sr, repo, running, tmp_parent, capsys):
    assert _main(sr, repo, capsys, "status", "--branch", "slow")[0] == 1
    start = time.monotonic()
    running.terminate()
    out, _ = running.communicate(timeout=10)
    _wait_for(lambda: _gone(running.pytest_pid), "pytest outlived the TERM", 5)
    assert _main(sr, repo, capsys, "status", "--branch", "slow")[0] == 0
    assert time.monotonic() - start < 10
    assert running.returncode == 1
    out = json.loads(out.strip().splitlines()[-1])
    assert out["code"] == "interrupted" and out["recorded"] is False
    row, = _rows(repo)
    assert row["verdict"] == "interrupted" and row["branch"] == "slow"
    assert row["failing"] == BAD_IDS and row["passed"] == 2 and row["failing_from"] == "log"
    assert Path(row["log"]).is_file()
    assert list(tmp_parent.glob("suite-record-*")) == []
    assert _git(repo, "worktree", "list").count("\n") == 1


@pytest.fixture(autouse=True)
def _own_term_handler():
    """These tests TERM their own process. If the run under test does not take the signal, it
    must fail one test and not end the whole pytest."""
    before = signal.signal(signal.SIGTERM, lambda *a: None)
    yield
    signal.signal(signal.SIGTERM, before)
    mod = sys.modules.get("suite_record")
    if mod is not None:         # a TERM noted by a run would be raised in a later test
        mod._TERM.held = mod._TERM.noted = False


def _send_term():
    os.kill(os.getpid(), signal.SIGTERM)


def test_a_term_while_pytest_starts_is_raised_once_its_pid_is_known(sr, repo, tmp_path,
                                                                    tmp_parent, capsys,
                                                                    monkeypatch):
    """The TERM lands inside the worktree step: git finishes, pytest starts, then both go."""
    _branch(repo, "slow", {"tests/test_zz_slow.py": _sleeping(tmp_path / "pid")})
    real, pids = sr._git, []

    def git(root, *args, **kw):
        if args[:2] == ("worktree", "add"):
            _send_term()
        return real(root, *args, **kw)
    note = sr._note_pytest_pids
    monkeypatch.setattr(sr, "_git", git)
    monkeypatch.setattr(sr, "_note_pytest_pids",
                        lambda ledger, new, *a: (pids.extend(new), note(ledger, new, *a)))
    start = time.monotonic()
    code, out = _run(sr, repo, capsys, "slow")
    assert code == 1 and out["code"] == "interrupted"
    assert time.monotonic() - start < 60
    assert len(pids) == 1 and _gone(pids[0])
    assert list(tmp_parent.iterdir()) == []


def test_a_term_after_pytest_ended_lets_the_pass_be_recorded(sr, repo, tmp_parent, capsys,
                                                             monkeypatch):
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    real = sr.parse_junit
    monkeypatch.setattr(sr, "parse_junit", lambda p: (_send_term(), real(p))[1])
    code, out = _run(sr, repo, capsys, "feat")
    assert code == 0 and out["recorded"] is True
    assert [r["verdict"] for r in _rows(repo)] == ["pass"]


def test_a_term_before_pytest_leaves_an_interrupted_row_with_no_log(sr, repo, tmp_parent, capsys,
                                                                    monkeypatch):
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    monkeypatch.setattr(sr, "merged_tree", lambda *a: _send_term())
    code, out = _run(sr, repo, capsys, "feat")
    assert code == 1 and out["code"] == "interrupted"
    row, = _rows(repo)
    assert row["verdict"] == "interrupted" and "log" not in row
    assert _main(sr, repo, capsys, "status", "--branch", "feat")[0] == 0


def test_a_term_while_a_failure_is_recorded_adds_no_second_row(sr, repo, tmp_parent, capsys,
                                                               monkeypatch):
    real = sr.append_row
    monkeypatch.setattr(sr, "append_row", lambda *a: (_send_term(), real(*a)))
    code, out = _run(sr, repo, capsys, "nosuch")
    assert code == 1 and out["code"] == "git_error"
    assert [r["code"] for r in _rows(repo)] == ["git_error"]


def test_a_second_term_does_not_interrupt_the_cleanup(sr, repo, tmp_parent, capsys, monkeypatch):
    """The first TERM arrives while pytest runs, sent by the suite itself; the second when the
    temp worktree is about to be removed."""
    _branch(repo, "feat", {"tests/test_feat.py": (
        "import os, time\n"
        "def test_term():\n"
        f"    os.kill({os.getpid()}, {int(signal.SIGTERM)})\n"
        "    time.sleep(120)\n")})
    real, sent = shutil.rmtree, []

    def rmtree(path, **kw):
        if not sent:
            sent.append(path)
            _send_term()
        return real(path, **kw)
    monkeypatch.setattr(sr.shutil, "rmtree", rmtree)
    code, out = _run(sr, repo, capsys, "feat")
    assert code == 1 and out["code"] == "interrupted" and len(_rows(repo)) == 1
    assert len(sent) == 1
    assert list(tmp_parent.iterdir()) == []
    assert _git(repo, "worktree", "list").count("\n") == 1


def test_run_puts_the_callers_term_handler_back(sr, repo, tmp_parent, capsys):
    before = signal.getsignal(signal.SIGTERM)
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    _run(sr, repo, capsys, "feat")
    assert signal.getsignal(signal.SIGTERM) is before


def test_run_works_off_the_main_thread(sr, repo, tmp_parent, capsys):
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    codes = []
    t = threading.Thread(target=lambda: codes.append(sr.cmd_run(repo, "feat", "main")))
    t.start()
    t.join()
    assert codes == [0]


# ---------------------------------------------------------------- progress of a running suite

def test_status_shows_the_progress_and_the_failed_tests_of_a_running_suite(sr, repo, running,
                                                                           capsys):
    code, one = _main(sr, repo, capsys, "status", "--branch", "slow")
    assert code == 1
    got = one["progress"]
    # Three processes: test_base and test_mixed are done, test_zz_slow is at 0 percent.
    assert got["percent"] == 66 and got["passed"] == 2 and got["failing"] == BAD_IDS
    assert Path(got["log"]).is_file()
    code, every = _main(sr, repo, capsys, "status")
    assert code == 1 and every["held"][0]["progress"] == got


LOG_ROWS = [
    ("t.py::a PASSED                     [ 10%]", (10, 1, [])),
    ("t.py::a PASSED [100%]", (100, 1, [])),
    ("t.py::a FAILED                     [  7%]", (7, 0, ["t.py::a"])),
    ("t.py::a ERROR                      [ 50%]", (50, 0, ["t.py::a"])),
    ("t.py::K::a[x y] FAILED             [ 50%]", (50, 0, ["t.py::K::a[x y]"])),
    ("t.py::a[was FAILED once] PASSED    [ 50%]", (50, 1, [])),
    ("t.py::a SKIPPED (needs: a (b))     [ 50%]", (50, 0, [])),
    ("t.py::a XFAIL (known)              [ 50%]", (50, 0, [])),
    ("t.py::a XPASS                      [ 50%]", (50, 0, [])),
    ("t.py::a PASSED [ 50%]\nt.py::a ERROR [ 50%]", (50, 0, ["t.py::a"])),
    ("t.py::a FAILED [ 50%]\nt.py::a ERROR [ 50%]", (50, 0, ["t.py::a"])),
    ("t.py::b FAILED [ 40%]\nt.py::a FAILED [ 50%]", (50, 0, ["t.py::b", "t.py::a"])),
    ("t.py::a PASSED [ 50%]\nt.py::b ", (50, 1, [])),
    ("FAILED t.py::a - assert 0", (0, 0, [])),
    ("collected 3 items", (0, 0, [])),
    ("", (0, 0, [])),
]


@pytest.mark.parametrize("text,want", LOG_ROWS)
def test_live_progress_reads_one_log(sr, tmp_path, text, want):
    log = tmp_path / "x.log"
    log.write_text(text, encoding="utf-8")
    percent, passed, failing = want
    assert sr.live_progress(log) == {"percent": percent, "passed": passed, "failing": failing,
                                     "log": str(log)}


def test_live_progress_of_a_log_cut_inside_a_character_reads_the_whole_lines(sr, tmp_path):
    log = tmp_path / "x.log"
    log.write_bytes(b"t.py::a FAILED [ 50%]\nt.py::b[\xc3")
    got = sr.live_progress(log)
    assert (got["percent"], got["passed"], got["failing"]) == (50, 0, ["t.py::a"])


@pytest.mark.parametrize("log", [None, "", "/nonexistent/x.log"])
def test_live_progress_without_a_log_is_none(sr, log):
    assert sr.live_progress(log) is None


# ---------------------------------------------------------------- a run that is no pass leaves a row

def test_a_failing_suite_leaves_a_failed_row_that_is_no_pass(sr, repo, tmp_parent, capsys):
    _branch(repo, "bad", {"tests/test_mixed.py": MIXED})
    code, out = _run(sr, repo, capsys, "bad")
    assert code == 1 and out["code"] == "tests_failed"
    row, = _rows(repo)
    assert row["kind"] == "suite" and row["verdict"] == "fail" and row["code"] == "tests_failed"
    assert row["failing"] == ["tests.test_mixed::test_b_bad", "tests.test_mixed::test_c_teardown"]
    assert row["failing_from"] == "junit"
    assert (row["failed"], row["errors"]) == (1, 1) and row["collected"] == out["collected"]
    assert row["duration_s"] > 0 and row["branch_tip"] and row["tree"] == out["tree"]
    assert "1 failed" in Path(row["log"]).read_text(encoding="utf-8")
    assert out["log"] == row["log"] and "output_tail" not in row
    # No reader takes it for a pass.
    assert sr.is_pass_row(row) is False
    assert sr.has_pass(repo / LEDGER, row["tree"]) is False
    assert sr.find_pass(repo / LEDGER, sr.reuse_key(row["tree"], row["base_sha"])) is None
    assert _main(sr, repo, capsys, "check", "--tip", "bad", "--base", "main")[0] == 1


def test_a_failed_row_that_carries_every_pass_field_is_still_no_pass(sr, tmp_path):
    good = {"kind": "suite", "verdict": "pass", "tree": "t", "branch": "b", "base": "main",
            "base_sha": "s", "branch_tip": "x", "merged_commit": "m", "recorded_at": "now",
            "tool_version": "1", "collected": 2, "passed": 2, "failed": 0, "errors": 0,
            "skipped": 0, "duration_s": 1.0}
    assert sr.is_pass_row(good) is True
    for verdict in ("fail", "timeout", "interrupted", "refused"):
        ledger = tmp_path / f"{verdict}.jsonl"
        sr.append_row(ledger, {**good, "verdict": verdict})
        assert sr.has_pass(ledger, "t") is False, verdict


def test_a_timed_out_suite_keeps_its_log_its_failures_and_its_passed_count(sr, repo, tmp_path,
                                                                           tmp_parent, capsys):
    _branch(repo, "slow", {"tests/test_mixed.py": MIXED,
                           "tests/test_zz_slow.py": _sleeping(tmp_path / "pid")})
    code, out = _run(sr, repo, capsys, "slow", "--timeout", "10")
    assert code == 1 and out["code"] == "timeout"
    row, = _rows(repo)
    assert row["verdict"] == "timeout" and row["failing_from"] == "log"
    for got in (out, row):
        assert got["failing"] == BAD_IDS and got["passed"] == 2 and got["percent"] == 66
        assert "test_b_bad FAILED" in Path(got["log"]).read_text(encoding="utf-8")
    assert list(tmp_parent.iterdir()) == []


def test_a_passing_suite_leaves_no_log(sr, repo, tmp_parent, capsys):
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    code, out = _run(sr, repo, capsys, "feat")
    assert code == 0 and "log" not in out
    assert list((sr.branches_dir(repo / LEDGER) / "logs").iterdir()) == []


def _conflict(repo):
    _branch(repo, "b", {"README": "theirs\n"})
    _commit(repo, {"README": "ours\n"}, "main moves")


def _locked(sr, repo):
    _branch(repo, "b", {"tests/test_b.py": PASSING})
    return sr.suite_lock(repo / LEDGER, "b", 0)


def test_refused_runs_leave_a_row_that_names_why(sr, repo, tmp_parent, capsys, monkeypatch):
    code, out = _run(sr, repo, capsys, "nosuch")
    assert code == 1 and out["code"] == "git_error"
    _conflict(repo)
    assert _run(sr, repo, capsys, "b")[1]["code"] == "merge_conflict"
    _branch(repo, "c", {"tests/test_c.py": PASSING})
    monkeypatch.setattr(sr, "gate_verdict", lambda *a: ("gate_would_refuse", "x" * 900))
    assert _run(sr, repo, capsys, "c")[1]["message"] == "x" * 900
    got = [(r["verdict"], r["code"], r["branch"]) for r in _rows(repo)]
    assert got == [("refused", "git_error", "nosuch"), ("refused", "merge_conflict", "b"),
                   ("refused", "gate_would_refuse", "c")]
    assert _rows(repo)[2]["message"] == "x" * 500 and _rows(repo)[2]["tree"]
    assert not any("log" in r or "failing_from" in r for r in _rows(repo))


def test_a_branch_stacked_on_an_older_parent_is_refused_with_a_row(sr, repo, tmp_parent, capsys):
    _branch(repo, "parent", {"tests/test_p.py": PASSING})
    _git(repo, "checkout", "-q", "-b", "child", "parent")
    _commit(repo, {"tests/test_c.py": PASSING}, "on child")
    _git(repo, "checkout", "-q", "parent")
    _commit(repo, {"tests/test_p2.py": PASSING}, "the parent moves on")
    _git(repo, "checkout", "-q", "main")
    code, out = _run(sr, repo, capsys, "child")
    assert code == 1 and out["code"] == "stale_stack" and out["parents"] == ["parent"]
    row, = _rows(repo)
    assert (row["verdict"], row["code"], row["branch"]) == ("refused", "stale_stack", "child")


def test_a_run_refused_by_the_lock_leaves_a_row(sr, repo, lockdir, running, capsys):
    code, out = _run(sr, repo, capsys, "slow")
    assert code == 1 and out["code"] == "suite_locked" and out["holder"]["branch"] == "slow"
    row, = _rows(repo)
    assert (row["verdict"], row["code"]) == ("refused", "suite_locked") and "holder" not in row


def test_an_unreadable_ledger_gets_no_row(sr, repo, tmp_parent, capsys):
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    ledger = repo / LEDGER
    ledger.parent.mkdir()
    ledger.write_text("{not json", encoding="utf-8")
    code, out = _run(sr, repo, capsys, "feat", "--reuse")
    assert code == 1 and out["code"] == "ledger_unreadable"
    assert ledger.read_text(encoding="utf-8") == "{not json"


def test_a_row_that_cannot_be_written_does_not_hide_the_failure(sr, repo, tmp_parent, capsys,
                                                                monkeypatch):
    _branch(repo, "bad", {"tests/test_mixed.py": MIXED})

    def full(*a):
        raise OSError("disk full")
    monkeypatch.setattr(sr, "append_row", full)
    code, out = _run(sr, repo, capsys, "bad")
    assert code == 1 and out["code"] == "tests_failed" and out["row_error"] == "disk full"


def test_append_row_writes_a_long_row_in_one_write(sr, tmp_path, monkeypatch):
    """Readers take no lock, so a row split over two writes could be read half written."""
    ledger = tmp_path / "tools" / "l.jsonl"
    writes, real = [], Path.open

    def spy(self, *a, **k):
        f = real(self, *a, **k)
        if self != ledger:
            return f

        class F:
            def __enter__(self):
                return self

            def __exit__(self, *e):
                f.close()

            def write(self, data):
                writes.append((len(data), k.get("buffering")))
                return f.write(data)
        return F()
    monkeypatch.setattr(Path, "open", spy)
    row = {"failing": [f"tests/test_é.py::test_{i}" for i in range(5000)]}
    sr.append_row(ledger, row)
    monkeypatch.undo()
    assert len(writes) == 1 and writes[0][1] == 0
    assert sr.read_rows(ledger) == [row]


def test_prune_logs_keeps_the_newest(sr, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    for i, name in enumerate(["c", "a", "d", "b"]):
        f = logs / f"{name}.log"
        f.write_text("x")
        os.utime(f, (1000 + i, 1000 + i))
    (logs / "other.txt").write_text("x")
    # A log another run deletes between the listing and the read of its time.
    (logs / "gone.log").symlink_to(logs / "deleted")
    sr.prune_logs(logs, 2)
    assert sorted(p.name for p in logs.iterdir()) == ["b.log", "d.log", "other.txt"]


def test_a_run_prunes_to_the_limit_with_its_own_log_counted(sr, repo, tmp_parent, capsys,
                                                            monkeypatch):
    monkeypatch.setattr(sr, "KEEP_LOGS", 5)     # one more than the processes
    _branch(repo, "bad", {"tests/test_mixed.py": MIXED})
    logs = sr.branches_dir(repo / LEDGER) / "logs"
    logs.mkdir(parents=True)
    for i in range(3):
        (logs / f"old{i}.log").write_text("x")
        os.utime(logs / f"old{i}.log", (1000 + i, 1000 + i))
    _, out = _run(sr, repo, capsys, "bad")
    assert sorted(logs.iterdir()) == sorted([logs / "old2.log", *map(Path, out["logs"])])


# ---------------------------------------------------------------- the default time limit

def _pass_row(duration, **over):
    return {"kind": "suite", "verdict": "pass", "tree": "t", "branch": "b", "base": "main",
            "base_sha": "s", "branch_tip": "x", "merged_commit": "m", "recorded_at": "now",
            "tool_version": "1", "collected": 2, "passed": 2, "failed": 0, "errors": 0,
            "skipped": 0, "duration_s": duration, **over}


@pytest.mark.parametrize("rows,want", [
    ([], 3600),
    ([_pass_row(100.0)], 3600),
    ([_pass_row(2400.0)], 3600),
    ([_pass_row(2401.0)], 3602),
    ([_pass_row(4282.6), _pass_row(2900.0)], 6424),
    ([_pass_row(4000.0), _pass_row(9000.0, verdict="fail", failed=1)], 6000),
    ([_pass_row(9000.0)] + [_pass_row(4000.0)] * 20, 6000),
    ([_pass_row(9000.0)] + [_pass_row(4000.0)] * 19, 13500),
])
def test_default_timeout_is_above_the_longest_recent_pass(sr, tmp_path, rows, want):
    ledger = tmp_path / "l.jsonl"
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert sr.default_timeout(ledger) == want


def test_default_timeout_of_an_unreadable_ledger_is_the_floor(sr, tmp_path):
    (tmp_path / "l.jsonl").write_text("{not json", encoding="utf-8")
    assert sr.default_timeout(tmp_path / "l.jsonl") == sr.DEFAULT_TIMEOUT


@pytest.mark.parametrize("extra,want", [((), 7500), (("--timeout", "50"), 50)])
def test_run_uses_the_ledgers_limit_unless_one_is_given(sr, repo, tmp_parent, capsys,
                                                        monkeypatch, extra, want):
    _branch(repo, "feat", {"tests/test_feat.py": PASSING})
    sr.append_row(repo / LEDGER, _pass_row(5000.0))
    seen, real = [], sr._run_pytest

    def spy(wt, procs, timeout, **kw):
        seen.append(timeout)
        return real(wt, procs, timeout, **kw)
    monkeypatch.setattr(sr, "_run_pytest", spy)
    assert _run(sr, repo, capsys, "feat", *extra)[0] == 0
    listing, tests = seen           # the two steps share one limit
    assert want - 1 < listing <= want and want - 30 < tests < listing
