#!/usr/bin/env python3
"""tools/suite_record.py: one full run over several pytest processes gives the row one process
would give, or no pass.

Origin (2026-12-27): the full suite took 44 minutes in one process and 11 min 40 s over 4, with
the same results. What a split adds to go wrong is pinned here: a test file in no list or in two,
a process that ends early or without its report, and processes that outlive the run.

Every repo here is a throwaway git repo with a few tiny test files.
"""
import importlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
LEDGER = Path("tools") / ".suite-ledger.jsonl"
PASSING = "def test_ok():\n    assert True\n"
FAILING = "def test_bad():\n    assert False\n"
SKIPS_ITSELF = "import pytest\npytest.skip('whole file', allow_module_level=True)\n"


@pytest.fixture
def sr(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    sys.path.insert(0, str(TOOLS))
    try:
        mod = importlib.import_module("suite_record")
        il = importlib.import_module("inbox_lock")
    finally:
        sys.path.remove(str(TOOLS))
    monkeypatch.setattr(il, "ACQUISITION_LOG", tmp_path / "acquisitions.jsonl")
    return mod


def _git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True, env=env).stdout


def _commit(repo, files, msg):
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path):
    """main holds no test, so each test's branch `b` names every test file there is."""
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "T")
    _git(r, "config", "commit.gpgsign", "false")
    _commit(r, {"README": "base\n", ".gitignore": f"{LEDGER}\n"}, "base")
    return r


@pytest.fixture
def tmp_parent(tmp_path, monkeypatch):
    d = tmp_path / "tmpparent"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


def _branch(repo, files):
    _git(repo, "checkout", "-q", "-b", "b", "main")
    _commit(repo, files, "on b")
    _git(repo, "checkout", "-q", "main")


def _run(sr, repo, capsys, *extra):
    """A minute at most, so a run that never sees its processes end fails and does not hang."""
    code = sr.main(["--repo-root", str(repo), "run", "--branch", "b", "--base", "main",
                    "--timeout", "60", *extra])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _rows(repo):
    return [json.loads(x) for x in (repo / LEDGER).read_text(encoding="utf-8").splitlines()]


def _logs(sr, repo):
    return sorted((sr.branches_dir(repo / LEDGER) / "logs").iterdir())


def _files(n, text=PASSING):
    return {f"tests/test_{c}.py": text for c in "abcdefgh"[:n]}


def _gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _sleeping(pidfile):
    return ("import os, time, pathlib\n"
            "def test_slow():\n"
            f"    pathlib.Path({str(pidfile)!r}).write_text(str(os.getpid()))\n"
            "    time.sleep(120)\n")


# ---------------------------------------------------------------- the lists

SPLITS = [
    # sizes, times of an earlier run, processes, the lists
    ({"a": 1, "b": 1, "c": 1, "d": 1}, {"a": 9, "b": 5, "c": 4, "d": 1}, 2,
     [["a", "d"], ["b", "c"]]),
    ({"a": 1, "b": 1, "c": 1, "d": 1}, {"a": 1, "b": 4, "c": 5, "d": 9}, 2,
     [["a", "d"], ["b", "c"]]),
    # no times at all: by size
    ({"a": 90, "b": 50, "c": 40, "d": 10}, {}, 2, [["a", "d"], ["b", "c"]]),
    # new: 30 bytes at 2 s for 10 bytes is 6 s, so it goes first and alone
    ({"a": 10, "b": 10, "new": 30}, {"a": 3, "b": 1}, 2, [["new"], ["a", "b"]]),
    # new: 1 byte is 0.2 s, so it joins the shorter list
    ({"a": 10, "b": 10, "new": 1}, {"a": 3, "b": 1}, 2, [["a"], ["b", "new"]]),
    # a time of a file that is gone changes nothing
    ({"a": 1, "b": 1}, {"a": 2, "b": 1, "gone": 50}, 2, [["a"], ["b"]]),
    # every known time is 0: still spread out
    ({"a": 1, "b": 1, "c": 1}, {"a": 0, "b": 0, "c": 0}, 3, [["a"], ["b"], ["c"]]),
    # fewer files than processes: no empty list, which pytest would read as "run everything"
    ({"a": 1, "b": 1}, {}, 4, [["a"], ["b"]]),
    ({"b": 1, "a": 2, "c": 3}, {}, 1, [["a", "b", "c"]]),
]


@pytest.mark.parametrize("sizes,times,n,want", SPLITS)
def test_split_files(sr, sizes, times, n, want):
    assert sr.split_files(sizes, times, n) == want


def test_a_pass_leaves_the_times_the_next_run_divides_by(sr, repo, tmp_parent, capsys,
                                                         monkeypatch):
    slow = "import time\ndef test_a():\n    time.sleep(0.6)\n"
    _branch(repo, {**_files(3), "tests/test_c.py": slow})
    assert sr.read_times(repo / LEDGER) == {}
    assert _run(sr, repo, capsys)[0] == 0
    times = sr.read_times(repo / LEDGER)
    assert sorted(times) == ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]
    assert times["tests/test_c.py"] >= 0.5 > times["tests/test_a.py"]
    seen, real = [], sr.split_files
    monkeypatch.setattr(sr, "split_files",
                        lambda sizes, t, n: (seen.append((sizes, t, n)), real(sizes, t, n))[1])
    assert _run(sr, repo, capsys)[0] == 0
    (sizes, used, n), = seen
    assert used == times and n == 4
    assert sizes == {"tests/test_a.py": 31, "tests/test_b.py": 31, "tests/test_c.py": 46}


@pytest.mark.parametrize("text,want", [
    ("{broken", {}), ("[1]", {}), ('{"a": 1.5, "b": "x", "c": null, "d": true}', {"a": 1.5})])
def test_a_times_file_that_is_damaged_never_stops_a_run(sr, repo, text, want):
    p = sr.times_path(repo / LEDGER)
    p.parent.mkdir(parents=True)
    p.write_text(text, encoding="utf-8")
    assert sr.read_times(repo / LEDGER) == want


def test_times_that_cannot_be_written_do_not_undo_the_pass(sr, repo, tmp_parent, capsys):
    _branch(repo, _files(2))
    sr.times_path(repo / LEDGER).mkdir(parents=True)     # a folder where the file belongs
    code, out = _run(sr, repo, capsys)
    assert code == 0 and out["recorded"] is True
    # the half-written file is gone: only the folder in its place and the logs are left
    assert not list(sr.branches_dir(repo / LEDGER).glob("*.tmp"))


# ---------------------------------------------------------------- one row out of 4 reports

def test_four_processes_give_one_row_with_the_sums(sr, repo, tmp_parent, capsys):
    skipping = ("import pytest\n"
                "@pytest.mark.skip(reason='why')\ndef test_s():\n    pass\n"
                "@pytest.mark.parametrize('x', ['p::q', 'r s', 'u.v'])\ndef test_p(x):\n    pass\n"
                "class TestK:\n    def test_k(self):\n        pass\n")
    _branch(repo, {**_files(5), "tests/test_f.py": skipping, "tests/test_g.py": skipping,
                   "tests/test_h.py": SKIPS_ITSELF})
    code, out = _run(sr, repo, capsys)
    assert code == 0, out
    row, = _rows(repo)
    assert {k: row[k] for k in ("verdict", "collected", "passed", "failed", "errors", "skipped",
                                "processes")} == {
        "verdict": "pass", "collected": 16, "passed": 13, "failed": 0, "errors": 0, "skipped": 3,
        "processes": 4}
    assert row["skips_by_reason"] == [{"reason": "why", "count": 2},
                                      {"reason": "collection skipped", "count": 1}]
    assert len(row["process_s"]) == 4 and all(0 < s <= row["duration_s"] for s in row["process_s"])
    # in MB; a run this short is read once, while its processes start: no useful lower bound
    assert isinstance(row["peak_rss_mb"], int) and 0 < row["peak_rss_mb"] < 4000
    # every reader of the ledger takes it for a pass
    assert sr.is_pass_row(row) and sr.has_pass(repo / LEDGER, row["tree"])
    assert sr.find_pass(repo / LEDGER, sr.reuse_key(row["tree"], row["base_sha"])) == row
    assert sr.default_timeout(repo / LEDGER) == 3600
    assert _logs(sr, repo) == [] and list(tmp_parent.iterdir()) == []


def test_one_process_and_four_give_the_same_counts(sr, repo, tmp_parent, capsys):
    _branch(repo, {**_files(4), "tests/test_h.py": SKIPS_ITSELF})
    assert _run(sr, repo, capsys, "--processes", "1")[0] == 0
    assert _run(sr, repo, capsys)[0] == 0
    one, four = _rows(repo)
    assert (one["processes"], four["processes"]) == (1, 4)
    same = ("tree", "collected", "passed", "failed", "errors", "skipped", "skips_by_reason")
    assert {k: one[k] for k in same} == {k: four[k] for k in same}
    assert (one["collected"], one["passed"], one["skipped"]) == (5, 4, 1)


@pytest.mark.parametrize("files,processes,collected", [
    (_files(1), 1, 1),
    (_files(3), 3, 3),
    # A list that holds only a file that skips itself: pytest exits 5 there, and the run passes.
    ({**_files(1), "tests/test_h.py": SKIPS_ITSELF}, 2, 2),
])
def test_a_tree_with_fewer_test_files_than_processes(sr, repo, tmp_parent, capsys, files,
                                                     processes, collected):
    _branch(repo, files)
    code, out = _run(sr, repo, capsys)
    assert code == 0, out
    assert out["processes"] == processes and out["collected"] == collected


def test_only_files_that_skip_themselves_is_no_pass(sr, repo, tmp_parent, capsys):
    _branch(repo, _files(2, SKIPS_ITSELF))
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "pytest_exit_5" and out["recorded"] is False


@pytest.mark.parametrize("n", ["0", "9", "-1", "two"])
def test_processes_is_1_to_8(sr, repo, n):
    with pytest.raises(SystemExit) as e:
        sr.main(["--repo-root", str(repo), "run", "--branch", "b", "--processes", n])
    assert e.value.code == 2


def test_each_process_has_its_own_temp_folder(sr, repo, tmp_path, tmp_parent, capsys):
    notes = tmp_path / "notes"
    notes.mkdir()
    probe = ("import os, tempfile, pathlib\n"
             "def test_note(tmp_path):\n"
             f"    n = pathlib.Path({str(notes)!r}) / pathlib.Path(__file__).stem\n"
             "    n.write_text(tempfile.gettempdir() + '\\n' + str(tmp_path))\n")
    _branch(repo, _files(4, probe))
    assert _run(sr, repo, capsys)[0] == 0
    temp, own = zip(*(p.read_text().split("\n") for p in notes.iterdir()))
    assert len(set(temp)) == 4
    for t, o in zip(temp, own):
        assert Path(t).parent.parent == tmp_parent
        assert Path(o).resolve().is_relative_to(Path(t).resolve())


def test_a_failure_in_one_process_names_every_failure_of_all(sr, repo, tmp_parent, capsys):
    """Exit 1 stops nothing: the other lists finish."""
    late = "import time\ndef test_late():\n    time.sleep(2)\n    assert False\n"
    _branch(repo, {"tests/test_a.py": FAILING, "tests/test_b.py": late, **{
        "tests/test_c.py": PASSING}})
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "tests_failed" and out["returncode"] == 1
    assert (out["collected"], out["passed"], out["failed"]) == (3, 1, 2)
    assert sorted(out["failing"]) == ["tests.test_a::test_bad", "tests.test_b::test_late"]
    assert out["processes"] == 3
    row, = _rows(repo)
    assert [Path(x) for x in row["logs"]] == _logs(sr, repo) and len(row["logs"]) == 3
    # The longest list comes first, so the first log with a failure is that of test_b.
    assert "test_late FAILED" in Path(row["log"]).read_text(encoding="utf-8")
    assert "1 failed" in out["output_tail"]


# ---------------------------------------------------------------- a pass needs every test, once

def _drop(lists):
    return [lists[0][1:], *lists[1:]] if len(lists[0]) > 1 else lists[1:]


BROKEN_SPLITS = [
    ("a file in no list", _drop, ["tests/test_a.py: 0 of 1"]),
    ("a file in two lists", lambda ls: [*ls[:-1], ls[-1] + ["tests/test_a.py"]],
     ["tests/test_a.py: 2 of 1"]),
    ("a list run twice", lambda ls: [*ls, ls[1]], ["tests/test_b.py: 2 of 1"]),
    ("one file for another", lambda ls: [["tests/test_b.py"], *ls[1:]],
     ["tests/test_a.py: 0 of 1", "tests/test_b.py: 2 of 1"]),
]


@pytest.mark.parametrize("breakage,wrong", [b[1:] for b in BROKEN_SPLITS],
                         ids=[b[0] for b in BROKEN_SPLITS])
def test_a_pass_needs_every_test_file_in_exactly_one_list(sr, repo, tmp_parent, capsys,
                                                          monkeypatch, breakage, wrong):
    _branch(repo, _files(4))
    real = sr.split_files
    monkeypatch.setattr(sr, "split_files", lambda *a: breakage(real(*a)))
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "split_mismatch" and out["recorded"] is False
    assert out["files"] == wrong
    assert wrong[0] in out["message"]
    assert [r["verdict"] for r in _rows(repo)] == ["fail"]


def test_a_test_that_only_the_split_run_loses_is_no_pass(sr, repo, tmp_parent, capsys):
    """Every process passes and every file is in one list; one test was never run."""
    lose = ("import sys\n"
            "def pytest_collection_modifyitems(items):\n"
            "    if '--collect-only' not in sys.argv:\n"
            "        items[:] = [i for i in items if i.name != 'test_two']\n")
    _branch(repo, {**_files(3), "conftest.py": lose,
                   "tests/test_d.py": PASSING + "def test_two():\n    pass\n"})
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "split_mismatch"
    assert out["files"] == ["tests/test_d.py: 1 of 2"]
    assert out["message"] == ("tests in the reports against tests listed by pytest, 1 files "
                              "differ, 4 listed: tests/test_d.py: 1 of 2")


def test_a_process_that_loses_its_whole_list_is_no_pass(sr, repo, tmp_parent, capsys):
    """It exits 5, which a list of files that skip themselves may do."""
    lose = ("import sys\n"
            "def pytest_collection_modifyitems(items):\n"
            "    if '--collect-only' not in sys.argv:\n"
            "        items[:] = [i for i in items if 'test_c' not in i.nodeid]\n")
    _branch(repo, {**_files(3), "conftest.py": lose})
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "split_mismatch"
    assert out["files"] == ["tests/test_c.py: 0 of 1"]


@pytest.mark.parametrize("text", ["", "<nope"])
def test_a_process_whose_report_cannot_be_read_is_no_pass(sr, repo, tmp_parent, capsys, text):
    """Exit 0 and a report file, but no report in it."""
    spoil = ("import atexit, sys\n"
             "def pytest_configure(config):\n"
             "    if 'tests/test_b.py' in sys.argv:\n"
             "        x = config.option.xmlpath\n"
             f"        atexit.register(lambda: open(x, 'w').write({text!r}))\n")
    _branch(repo, {**_files(3), "conftest.py": spoil})
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "no_report" and out["recorded"] is False


def test_an_import_error_ends_the_run_before_any_test(sr, repo, tmp_path, tmp_parent, capsys):
    """As in one process: pytest exits 2 and runs nothing."""
    ran = tmp_path / "ran"
    _branch(repo, {"tests/test_a.py": f"def test_a():\n    open({str(ran)!r}, 'w')\n",
                   "tests/test_b.py": "import no_such_module\n"})
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "tests_failed" and out["returncode"] == 2
    assert out["errors"] == 1 and out["failing"] == ["::tests.test_b"]
    assert "no_such_module" in Path(out["log"]).read_text(encoding="utf-8")
    assert not ran.exists()


# ---------------------------------------------------------------- no process outlives the run

DIES = [
    ("killed", "import os, signal\ndef test_x():\n    {wait}\n    os.kill(os.getpid(), signal.SIGKILL)\n",
     -9, "no_report"),
    ("exits 0 with no report", "import os\ndef test_x():\n    {wait}\n    os._exit(0)\n",
     0, "no_report"),
    ("exits 1 with no report", "import os\ndef test_x():\n    {wait}\n    os._exit(1)\n",
     1, "no_report"),
    ("exits 5 with no report", "import os\ndef test_x():\n    {wait}\n    os._exit(5)\n",
     5, "no_report"),
    ("pytest stopped by a test", "import pytest\ndef test_x():\n    {wait}\n    pytest.exit('x', 7)\n",
     7, "pytest_exit_7"),
]


@pytest.mark.parametrize("text,rc,name", [d[1:] for d in DIES], ids=[d[0] for d in DIES])
def test_one_process_that_dies_stops_the_others(sr, repo, tmp_path, tmp_parent, capsys, text, rc,
                                                name):
    pidfiles = [tmp_path / "p1", tmp_path / "p2"]
    wait = (f"import pathlib, time\n    while not all(pathlib.Path(p).exists() for p in "
            f"{[str(p) for p in pidfiles]!r}): time.sleep(0.05)")
    _branch(repo, {"tests/test_a.py": _sleeping(pidfiles[0]),
                   "tests/test_b.py": _sleeping(pidfiles[1]),
                   "tests/test_c.py": text.format(wait=wait)})
    start = time.monotonic()
    code, out = _run(sr, repo, capsys)
    assert time.monotonic() - start < 60
    assert code == 1 and out["code"] == name and out["returncode"] == rc
    assert "in process 1 of 3" in out["message"]
    assert all(_gone(int(p.read_text())) for p in pidfiles)
    row, = _rows(repo)
    assert row["verdict"] == "fail" and row["failing_from"] == "log" and len(row["logs"]) == 3
    assert list(tmp_parent.iterdir()) == []


@pytest.fixture
def three_sleeping(repo, tmp_path):
    pidfiles = [tmp_path / f"p{i}" for i in range(3)]
    _branch(repo, {f"tests/test_{i}.py": _sleeping(p) for i, p in enumerate(pidfiles)})
    return pidfiles


def test_the_time_limit_stops_every_process(sr, repo, three_sleeping, tmp_parent, capsys):
    code, out = _run(sr, repo, capsys, "--timeout", "8")
    assert code == 1 and out["code"] == "timeout" and out["message"] == "timeout after 8 s"
    assert 8 <= out["duration_s"] < 40
    # a process that was stopped has its seconds too
    assert len(out["process_s"]) == 3 and all(0 < s <= out["duration_s"] for s in out["process_s"])
    assert all(_gone(int(p.read_text())) for p in three_sleeping)
    assert list(tmp_parent.iterdir()) == []


def test_the_time_limit_covers_the_listing_of_the_tests(sr, repo, tmp_parent, capsys):
    _branch(repo, {"tests/test_a.py": "import time\ntime.sleep(60)\n" + PASSING})
    code, out = _run(sr, repo, capsys, "--timeout", "3")
    assert code == 1 and out["code"] == "timeout" and out["duration_s"] < 40


def test_term_stops_every_process_and_status_names_them(sr, repo, three_sleeping, tmp_path,
                                                        tmp_parent, capsys):
    p = subprocess.Popen([sys.executable, str(TOOLS / "suite_record.py"), "--repo-root",
                          str(repo), "run", "--branch", "b", "--base", "main"],
                         stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "TMPDIR": str(tmp_parent),
                              "PYTHONIOENCODING": "utf-8"})
    try:
        deadline = time.monotonic() + 60
        while not all(f.exists() and f.read_text() for f in three_sleeping):
            assert time.monotonic() < deadline, "the processes never started"
            time.sleep(0.05)
        pids = [int(f.read_text()) for f in three_sleeping]
        holder = sr.read_holder(repo / LEDGER, "b")
        assert holder["pytest_pids"] == pids and holder["pytest_pid"] == pids[0]
        assert sr.main(["--repo-root", str(repo), "status", "--branch", "b"]) == 1
        got = json.loads(capsys.readouterr().out)["progress"]
        assert len(got["logs"]) == 3 and got["percent"] == 0 and got["failing"] == []
        p.send_signal(signal.SIGTERM)
        out = json.loads(p.communicate(timeout=20)[0].strip().splitlines()[-1])
    finally:
        p.kill()
        p.wait()
        for f in three_sleeping:
            if f.exists() and f.read_text() and not _gone(int(f.read_text())):
                os.kill(int(f.read_text()), signal.SIGKILL)
    assert out["code"] == "interrupted"
    assert all(_gone(pid) for pid in pids)
    assert sr.main(["--repo-root", str(repo), "status", "--branch", "b"]) == 0
    assert list(tmp_parent.iterdir()) == []


def test_a_process_that_cannot_start_stops_the_ones_that_did(sr, repo, tmp_path, monkeypatch):
    real, started = subprocess.Popen, []

    def second_fails(*a, **k):
        if started:
            raise OSError("no more processes")
        started.append(real([sys.executable, "-c", "import time; time.sleep(60)"],
                            start_new_session=True))
        return started[0]
    monkeypatch.setattr(sr.subprocess, "Popen", second_fails)
    procs = [sr._Proc(["x"], tmp_path / str(i), tmp_path / f"{i}.log") for i in range(2)]
    with pytest.raises(OSError, match="no more processes"):
        sr._run_pytest(tmp_path, procs, 30)
    assert started[0].returncode == -signal.SIGKILL
    assert (procs[0].rc, procs[0].stopped, procs[1].rc) == (-9, True, None)


def test_a_term_while_the_processes_start_loses_none_of_them(sr, tmp_path, monkeypatch):
    """TERM arrives when the first runs and its pid is not stored yet."""
    real, started = subprocess.Popen, []

    def start(*a, **k):
        started.append(real([sys.executable, "-c", "import time; time.sleep(60)"],
                            start_new_session=True))
        if len(started) == 1:
            os.kill(os.getpid(), signal.SIGTERM)
        return started[-1]
    monkeypatch.setattr(sr.subprocess, "Popen", start)
    procs = [sr._Proc(["x"], tmp_path / str(i), tmp_path / f"{i}.log") for i in range(2)]
    try:
        with sr._TERM.installed(), pytest.raises(sr.Terminated):
            sr._run_pytest(tmp_path, procs, 30)
        assert [p.returncode for p in started] == [-9, -9]
    finally:
        for p in started:
            p.kill()
            p.wait()


@pytest.mark.parametrize("first,second,want", [
    (None, signal.SIGTERM, "Terminated"),                   # the time limit, then a TERM
    (None, signal.SIGINT, "KeyboardInterrupt"),             # the time limit, then Ctrl-C
    (signal.SIGTERM, signal.SIGTERM, "Terminated"),
    (signal.SIGINT, signal.SIGINT, "KeyboardInterrupt")])
def test_a_signal_while_the_processes_are_stopped_leaves_none_of_them(sr, tmp_path, monkeypatch,
                                                                      first, second, want):
    # An earlier test file can leave its own SIGINT handler, and a run started with & has none.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    real, started, kill, sent = subprocess.Popen, [], os.killpg, []

    def start(*a, **k):
        started.append(real([sys.executable, "-c", "import time; time.sleep(60)"],
                            start_new_session=True))
        return started[-1]

    def killpg(pid, sig):
        if not sent:
            sent.append(pid)
            os.kill(os.getpid(), second)
        kill(pid, sig)
    monkeypatch.setattr(sr.subprocess, "Popen", start)
    monkeypatch.setattr(sr.os, "killpg", killpg)
    monkeypatch.setattr(sr, "_rss_mb", lambda groups: None)     # ps would be started like them
    procs = [sr._Proc(["x"], tmp_path / str(i), tmp_path / f"{i}.log") for i in range(3)]
    ended_by = None
    try:
        with sr._TERM.installed():
            sr._run_pytest(tmp_path, procs, 1 if first is None else 30,
                           on_start=lambda pids: first and os.kill(os.getpid(), first))
    except BaseException as e:
        ended_by = type(e).__name__
    finally:
        codes = [p.returncode for p in started]
        signal.signal(signal.SIGINT, before)
        for p in started:
            p.kill()
            p.wait()
    assert (ended_by, codes) == (want, [-9, -9, -9])
    assert signal.pthread_sigmask(signal.SIG_BLOCK, []) == set()


@pytest.mark.parametrize("last", [PASSING, "import os\ndef test_x():\n    os._exit(0)\n"],
                         ids=["all ended", "one died"])
def test_a_term_after_the_last_look_is_no_pass(sr, repo, tmp_parent, capsys, monkeypatch, last):
    """The processes are being stopped, or have all ended: the TERM still ends the run."""
    _branch(repo, {**_files(2), "tests/test_z.py": last})
    real, calls = sr._stop, []

    def stop(procs):
        calls.append(procs)
        if len(calls) == 2:         # the run; the first is the listing
            os.kill(os.getpid(), signal.SIGTERM)
        real(procs)
    monkeypatch.setattr(sr, "_stop", stop)
    code, out = _run(sr, repo, capsys)
    assert code == 1 and out["code"] == "interrupted" and out["recorded"] is False
    assert [r["verdict"] for r in _rows(repo)] == ["interrupted"]
    assert all(p.rc is not None for p in calls[1])
    assert list(tmp_parent.iterdir()) == []


@pytest.mark.parametrize("alive,stale", [([], True), ([0], False), ([1], False), ([2], False)])
def test_a_record_is_stale_only_when_the_run_and_every_pytest_are_gone(sr, monkeypatch, alive,
                                                                       stale):
    monkeypatch.setattr(sr, "_alive", lambda pid: pid in [(11, 12, 13)[i] for i in alive])
    assert sr._stale({"pid": 11, "pytest_pid": 12, "pytest_pids": [12, 13]}) is stale


# ---------------------------------------------------------------- progress out of several logs

def test_live_progress_joins_the_logs(sr, tmp_path):
    a, b, c = (tmp_path / f"{n}.log" for n in "abc")
    a.write_text("t/a.py::x PASSED [ 50%]\nt/a.py::y PASSED [100%]\n")
    b.write_text("t/b.py::x PASSED [ 25%]\nt/b.py::y FAILED [ 50%]\n")
    want = {"passed": 3, "failing": ["t/b.py::y"], "log": str(b)}
    assert sr.live_progress([a, b]) == {**want, "percent": 75, "logs": [str(a), str(b)]}
    # a process that has written nothing yet counts as 0 percent
    assert sr.live_progress([a, b, c]) == {**want, "percent": 50,
                                           "logs": [str(a), str(b), str(c)]}
    assert sr.live_progress([a, c])["log"] == str(a)
    assert sr.live_progress([c]) is None and sr.live_progress([]) is None


# ---------------------------------------------------------------- memory

PS = "  7  1024\n  7  2048\n  8  1024\n  9 99999\n"


@pytest.mark.parametrize("stdout,want", [(PS, 4), ("  9 5000\n", None), ("", None),
                                         ("7 x\n", None), ("7\n", None)])
def test_rss_is_the_sum_of_the_process_groups(sr, monkeypatch, stdout, want):
    monkeypatch.setattr(sr.subprocess, "run",
                        lambda a, **k: subprocess.CompletedProcess(a, 0, stdout, ""))
    assert sr._rss_mb({7, 8}) == want


@pytest.mark.parametrize("error", [OSError("no ps"), subprocess.TimeoutExpired("ps", 2),
                                   UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")])
def test_a_ps_that_cannot_be_read_never_fails_a_run(sr, repo, tmp_parent, capsys, monkeypatch,
                                                    error):
    _branch(repo, _files(2))
    real = subprocess.run

    def run(argv, *a, **k):
        if argv[0] == "ps":
            raise error
        return real(argv, *a, **k)
    monkeypatch.setattr(sr.subprocess, "run", run)
    code, out = _run(sr, repo, capsys)
    assert code == 0, out
    assert out["peak_rss_mb"] is None and _rows(repo)[0]["peak_rss_mb"] is None


def test_the_highest_reading_is_kept_and_a_failed_one_ignored(sr, repo, tmp_parent, capsys,
                                                              monkeypatch):
    _branch(repo, {"tests/test_a.py": "import time\ndef test_a():\n    time.sleep(1)\n"})
    readings = iter([5, 300, None, 40])
    monkeypatch.setattr(sr, "RSS_EVERY_S", 0)
    monkeypatch.setattr(sr, "_rss_mb", lambda groups: next(readings, None))
    # the listing step takes readings of its own, which must not reach the row
    real = sr._run_pytest

    def spy(wt, procs, timeout, **k):
        if not procs[0].files:
            with monkeypatch.context() as m:
                m.setattr(sr, "_rss_mb", lambda groups: 9999)
                return real(wt, procs, timeout, **k)
        return real(wt, procs, timeout, **k)
    monkeypatch.setattr(sr, "_run_pytest", spy)
    code, out = _run(sr, repo, capsys)
    assert code == 0 and out["peak_rss_mb"] == 300


def test_the_wait_pauses_between_looks_and_reads_the_memory_only_when_due(sr, repo, tmp_parent,
                                                                          capsys, monkeypatch):
    _branch(repo, {"tests/test_a.py": "import time\ndef test_a():\n    time.sleep(1)\n"})
    pauses, readings, real = [], [], time.sleep

    def sleep(s):
        pauses.append(s)
        real(s)
    monkeypatch.setattr(sr, "POLL_S", 0.0625)
    monkeypatch.setattr(sr, "RSS_EVERY_S", 3600)
    monkeypatch.setattr(sr.time, "sleep", sleep)
    monkeypatch.setattr(sr, "_rss_mb", lambda groups: readings.append(groups) or 7)
    code, out = _run(sr, repo, capsys)
    assert code == 0, out
    assert len(readings) == 2                   # the listing and the run, one at the start of each
    assert pauses.count(0.0625) > 5             # the test alone takes a second
