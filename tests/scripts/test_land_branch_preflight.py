"""land_branch's live-data preflight: the write jail, the one re-run and the refusals. Split
from test_land_branch.py on 2026-12-22, so a mutation run reaches these tests first."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import land_branch as lb  # noqa: E402
from test_land_branch import (  # noqa: E402,F401
    PF_OK, _rep, mp, ready_branch, repo, run_mp,
)


# ================================================================ live-data preflight (S3, 2026-11-24)
# Two merge-push suites ran 846 s and 917 s on 11-24 before failing on a stale live workstream
# header. The preflight runs the live-data tests in the main checkout first, in seconds.
PF_CONFTEST = ("def pytest_configure(config):\n"
               "    config.addinivalue_line('markers', 'live_data: reads live data')\n")
PF_LIVE = ("import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_live_reads_data():\n"
           "    assert pathlib.Path('data/notes.md').read_text() == 'ok\\n'\n\n\n"
           "def test_unmarked_not_selected():\n    raise AssertionError('-m live_data ran me')\n")
PF_BACKLOG = ("import pathlib\n\n\ndef test_every_live_workstream_has_a_valid_header():\n"
              "    for p in sorted(pathlib.Path('data/workstreams').glob('*.md')):\n"
              "        assert p.read_text().startswith('STATUS: active'), p.name\n")


@pytest.fixture
def pf_main(tmp_path):
    """A stand-in main checkout: the two preflight selections, and live data that passes."""
    m = tmp_path / "main"
    files = {"tests/conftest.py": PF_CONFTEST, "tests/test_live.py": PF_LIVE,
             "tests/scripts/test_workstream_backlog.py": PF_BACKLOG,
             "data/notes.md": "ok\n", "data/workstreams/a.md": "STATUS: active\n",
             "memory/lessons.md": "x\n"}
    for rel, text in files.items():
        (m / rel).parent.mkdir(parents=True, exist_ok=True)
        (m / rel).write_text(text)
    # A git checkout with tests/ committed: the preflight refuses dirt under tests/ (Grok F2).
    (m / ".gitignore").write_text("__pycache__/\ndata/\nmemory/\n")
    _pf_commit(m, init=True)
    return m


def _pf_commit(m, init=False):
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    if init:
        subprocess.run(["git", "init", "-q", str(m)], check=True)
    subprocess.run([*g, "-C", str(m), "add", "-A"], check=True)
    subprocess.run([*g, "-C", str(m), "commit", "-q", "-m", "c"], check=True)


def test_preflight_selects_live_data_tests_and_the_backlog_file(pf_main):
    assert lb.PREFLIGHT_RUNS == (("-m", "live_data", "tests"),
                                 ("tests/scripts/test_workstream_backlog.py",))
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf
    assert [(r["select"], r["rc"], r["collected"], r["passed"]) for r in pf["runs"]] == [
        ("-m live_data tests", 0, 1, 1),
        ("tests/scripts/test_workstream_backlog.py", 0, 1, 1)]
    assert pf["failing"] == [] and pf["problem"] is None


def test_preflight_stops_on_a_stale_header_in_under_60_s(pf_main):
    (pf_main / "data" / "workstreams" / "b.md").write_text("STATUS: stale header\n")
    pf = lb.preflight(pf_main)
    assert not pf["ok"]
    assert pf["duration_s"] < 60
    assert pf["problem"] == "tests/scripts/test_workstream_backlog.py: pytest exit 1"
    assert pf["failing"] == [
        "tests.scripts.test_workstream_backlog::test_every_live_workstream_has_a_valid_header"]
    assert "b.md" in pf["tail"]
    msg = lb.preflight_refusal(pf)
    assert "the failure is on main, not this branch" in msg
    assert "test_every_live_workstream_has_a_valid_header" in msg


def test_preflight_stops_at_the_first_failing_run(pf_main):
    (pf_main / "data" / "notes.md").write_text("broken\n")
    (pf_main / "data" / "workstreams" / "b.md").write_text("stale\n")
    pf = lb.preflight(pf_main)
    assert [r["select"] for r in pf["runs"]] == ["-m live_data tests"]
    assert pf["failing"] == ["tests.test_live::test_live_reads_data"]


def test_preflight_runs_the_live_data_tests_a_linked_worktree_skips(pf_main):
    """In the main checkout (.git a directory, or none) a live_data test RUNS: collected 1,
    passed 1, skipped 0 (conftest only skips when .git is a file)."""
    pf = lb.preflight(pf_main)
    assert pf["runs"][0]["skipped"] == 0 and pf["runs"][0]["passed"] == 1


def test_preflight_zero_collected_and_no_report_are_failures(pf_main):
    pf = lb.preflight(pf_main, runs=(("-m", "no_such_marker", "tests"),))
    assert not pf["ok"] and pf["problem"] == "-m no_such_marker tests: pytest exit 5"
    pf = lb.preflight(pf_main, runs=(("tests/absent.py",),))
    assert not pf["ok"] and pf["problem"].startswith("tests/absent.py: pytest exit 4")


def test_preflight_timeout_is_a_failure(pf_main):
    (pf_main / "tests" / "scripts" / "test_workstream_backlog.py").write_text(
        "import time\n\ndef test_slow():\n    time.sleep(30)\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main, runs=(("tests/scripts/test_workstream_backlog.py",),),
                      timeout=2)
    assert not pf["ok"] and pf["problem"].endswith("timeout after 2 s")
    assert pf["retried"] == [] and len(pf["runs"]) == 1       # not run a second time


def test_preflight_ignores_caller_pytest_addopts(pf_main, monkeypatch):
    """The child gets suite_record's kept env, so PYTEST_ADDOPTS cannot deselect tests."""
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing_matches")
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf


WRITERS = [
    ("new data file", "pathlib.Path('data/written.md').write_text('x')", "data/written.md"),
    ("memory file", "pathlib.Path('memory/other.md').write_text('longer')", "memory/other.md"),
    ("append", "open('data/notes.md', 'a').write('x')", "data/notes.md"),
    ("delete", "pathlib.Path('data/notes.md').unlink()", "data/notes.md"),
    ("rename over", "pathlib.Path('scratch').write_text('x'); "
                    "pathlib.Path('scratch').rename('data/notes.md')", "data/notes.md"),
    ("child process", "import subprocess; subprocess.run(['/bin/sh', '-c', "
                      "'echo x > data/notes.md'], check=True, capture_output=True)",
     "data/notes.md"),
]


@pytest.mark.parametrize("act,target", [w[1:] for w in WRITERS], ids=[w[0] for w in WRITERS])
def test_preflight_denies_a_test_that_writes_live_data(pf_main, act, target):
    """The write fails, the test is named, and the live file is as it was."""
    (pf_main / "tests" / "test_writer.py").write_text(
        "import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_writes():\n"
        f"    {act}\n")
    _pf_commit(pf_main)
    f = pf_main / target
    before = f.read_text() if f.exists() else None
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["failing"] == ["tests.test_writer::test_writes"]
    assert (f.read_text() if f.exists() else None) == before


def test_preflight_refusal_says_when_a_test_writes_live_data(pf_main):
    (pf_main / "tests" / "test_writer.py").write_text(
        "import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_writes():\n"
        "    pathlib.Path('data/written.md').write_text('x')\n")
    _pf_commit(pf_main)
    msg = lb.preflight_refusal(lb.preflight(pf_main))
    assert "test_writes" in msg and "A preflight test writes live data" in msg
    (pf_main / "tests" / "test_writer.py").unlink()
    _pf_commit(pf_main)
    (pf_main / "data" / "notes.md").write_text("broken\n")
    assert "writes live data" not in lb.preflight_refusal(lb.preflight(pf_main))


def _real_tables():
    """The table names tests/conftest.py guards. Loaded by path: tests/scripts has a conftest too."""
    path = Path(__file__).resolve().parents[1] / "conftest.py"
    spec = importlib.util.spec_from_file_location("root_conftest", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.REAL_TABLES


REAL_TABLES = _real_tables()


@pytest.fixture
def pf_real_conftest(pf_main):
    """pf_main with this repo's own tests/conftest.py, whose autouse fixture compares the real
    tables before and after every test, and the tools that conftest imports."""
    repo = Path(__file__).resolve().parents[2]
    shutil.copy(repo / "tests" / "conftest.py", pf_main / "tests" / "conftest.py")
    (pf_main / "tools").mkdir()
    for tool in ("conftest_guard.py", "hook_runtime.py", "vault_paths.py"):
        shutil.copy(repo / "tools" / tool, pf_main / "tools" / tool)
    live = pf_main / "tests" / "test_live.py"
    live.write_text(live.read_text().replace("mark.live_data", "mark.live_data('data/notes.md')"))
    for name in REAL_TABLES:
        (pf_main / "data" / name).write_text("row\n")
    _pf_commit(pf_main)
    return pf_main


@pytest.mark.parametrize("rel", [*(f"data/{t}" for t in REAL_TABLES), "data/workstreams/a.md",
                                 "memory/other.md", "memory/canonical-sidecar/x.md"])
def test_preflight_passes_while_another_session_writes_live_data(pf_real_conftest, rel):
    """Root fix 2 (orchestration.md, 2026-12-21): mail capture wrote data/networking.md during
    the preflight and the landing was refused. Runs under the real conftest (Grok 3372.F1):
    its real-table comparison failed the waiting test for the other session's write."""
    m = pf_real_conftest
    f = m / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("STATUS: active\n")
    (m / "tests" / "test_wait.py").write_text(
        f"import pathlib, time, pytest\n\n\n@pytest.mark.live_data({rel!r})\ndef test_waits():\n"
        f"    p = pathlib.Path({rel!r})\n    end = time.monotonic() + 20\n"
        "    pathlib.Path('running').touch()\n"
        "    while 'other session' not in p.read_text():\n"
        "        assert time.monotonic() < end\n        time.sleep(0.02)\n")
    _pf_commit(m)
    # The write waits for the test to be running, so it always falls inside the comparison.
    other = subprocess.Popen(["/bin/sh", "-c", 'i=0; while [ ! -e "$2" ] && [ $i -lt 600 ]; do '
                              'sleep 0.1; i=$((i+1)); done; echo "other session" >> "$1"', "sh",
                              str(f), str(m / "running")])
    try:
        pf = lb.preflight(m)
    finally:
        other.wait()
    assert pf["ok"], pf
    assert pf["retried"] == [] and "other session" in f.read_text()


# The other side: the conftest check goes quiet only where a sandbox refuses writes to EVERY
# real table. (id, tables the jail denies, tables made read-only, what the test does)
WRITE = "pathlib.Path('data/{}').write_text('x')"
STILL_CHECKED = [
    ("no jail", (), (), WRITE.format("job-todos.md")),
    ("jail on all but the first", REAL_TABLES[1:], (), WRITE.format("job-todos.md")),
    ("jail on all but the last", REAL_TABLES[:-1], (), WRITE.format("networking.md")),
    ("read-only files, one replaced", (), REAL_TABLES,
     "n = pathlib.Path('new'); n.write_text('x'); n.chmod(0o444); n.replace('data/job-todos.md')"),
    ("no jail, every table deleted", (), (),
     f"[pathlib.Path('data', t).unlink() for t in {REAL_TABLES!r}]"),
]


@pytest.mark.parametrize("denied,read_only,act", [c[1:] for c in STILL_CHECKED],
                         ids=[c[0] for c in STILL_CHECKED])
def test_a_test_that_can_write_a_real_table_still_fails(pf_real_conftest, denied, read_only, act):
    m = pf_real_conftest
    (m / "tests" / "test_writer.py").write_text(
        f"import pathlib\n\n\ndef test_writes():\n    {act}\n")
    for name in read_only:
        (m / "data" / name).chmod(0o444)
    jail = lb.write_jail([m / "data" / n for n in denied]) if denied else []
    r = subprocess.run([*jail, sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_writer.py"], cwd=m, capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "test_writes changed the real data/" in r.stdout


@pytest.mark.parametrize("name", REAL_TABLES)
def test_asking_whether_writes_are_denied_changes_no_table(pf_real_conftest, name):
    """Outside a sandbox the question opens the owner's real file for writing: it must leave
    the content, size and mtime alone, and must not create a table that is missing."""
    m = pf_real_conftest
    for other in REAL_TABLES:
        if other != name:
            (m / "data" / other).unlink()
    f = m / "data" / name
    os.utime(f, ns=(10**18, 10**18))
    r = subprocess.run([sys.executable, "-B", "-c",
                        "import conftest; print(conftest._table_writes_are_denied())"],
                       cwd=m / "tests", capture_output=True, text=True)
    assert r.stdout == "False\n", r.stdout + r.stderr
    st = f.stat()
    assert (f.read_text(), st.st_size, st.st_mtime_ns) == ("row\n", 4, 10**18)
    assert [t for t in REAL_TABLES if (m / "data" / t).exists()] == [name]


def _fails_until(pf_main, runs):
    """A live test that fails its first `runs` runs (counted outside data/ and memory/)."""
    (pf_main / "tests" / "test_racy.py").write_text(
        "import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_racy():\n"
        f"    p = pathlib.Path({str(pf_main.parent / 'count')!r})\n"
        "    n = len(p.read_text()) if p.exists() else 0\n    p.write_text('x' * (n + 1))\n"
        f"    assert n >= {runs}\n")
    _pf_commit(pf_main)
    return pf_main.parent / "count"


def test_preflight_runs_a_failing_selection_once_more(pf_main):
    count = _fails_until(pf_main, 1)
    pf = lb.preflight(pf_main)
    assert pf["ok"] and pf["failing"] == [] and "tail" not in pf
    assert pf["retried"] == [{"problem": "-m live_data tests: pytest exit 1",
                              "failing": ["tests.test_racy::test_racy"]}]
    assert [r["rc"] for r in pf["runs"]] == [0, 0] and count.read_text() == "xx"
    text = lb.render_merge_push(_rep(preflight=pf))
    assert ("  passed only when run again; first run: -m live_data tests: pytest exit 1"
            in text.splitlines())


def test_preflight_refuses_after_the_second_failure(pf_main):
    count = _fails_until(pf_main, 2)
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and count.read_text() == "xx"
    assert pf["failing"] == ["tests.test_racy::test_racy"] and len(pf["runs"]) == 1
    assert "passed only when run again" not in lb.render_merge_push(_rep(preflight=pf))


@pytest.mark.parametrize("fake,why", [
    (None, "sandbox-exec cannot deny writes"),                       # not on PATH
    ("#!/bin/sh\nexit 71\n", "(rc 71)"),                             # cannot be applied
    ("#!/bin/sh\nshift 2\nexec \"$@\"\n", "sandbox-exec cannot deny writes"),   # denies nothing
])
def test_preflight_refuses_when_the_jail_does_not_hold(pf_main, tmp_path, monkeypatch, fake, why):
    d = tmp_path / "bin"
    d.mkdir()
    if fake:
        (d / "sandbox-exec").write_text(fake)
        (d / "sandbox-exec").chmod(0o755)
    git_dir = str(Path(shutil.which("git")).parent) if fake else str(d)
    if not fake:
        (d / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", f"{d}:{git_dir}")
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["runs"] == []
    msg = lb.preflight_refusal(pf)
    assert msg.startswith("live-data preflight refused before running: ") and why in msg


def test_write_jail_quotes_a_path_with_quotes_and_resolves_links(tmp_path):
    real = tmp_path / 'da"ta \\ é'
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    for given in (real, link):
        p = subprocess.run([*lb.write_jail([given]), "/bin/sh", "-c", ': > "$1/x"', "sh",
                            str(real)], capture_output=True, text=True)
        assert p.returncode != 0 and "not permitted" in p.stderr, p
        assert list(real.iterdir()) == []


def test_mp_failing_preflight_refuses_before_check_and_suite(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    seen = []
    bad = {**PF_OK, "ok": False, "problem": "sel: pytest exit 1", "failing": ["t::x"],
           "tail": "E boom"}
    monkeypatch.setattr(lb, "check", lambda *a, **k: pytest.fail("check ran after a failed preflight"))
    rep = run_mp(mp, ["one"], dry_run=False, want_suite=True,
                 run_preflight=lambda main: seen.append(main) or bad)
    assert seen == [mp["root"]]                        # the main checkout, not a worktree
    assert not rep["ok"] and rep["built"] == [] and rep["suite"] is None
    assert rep["refusals"] == [lb.preflight_refusal(bad)]
    assert "the failure is on main, not this branch" in rep["refusals"][0]
    text = lb.render_merge_push(rep)
    assert "live-data preflight: FAIL (0 test(s) in 0.1 s, main checkout)" in text
    assert "  E boom" in text


def test_mp_passing_preflight_continues_and_is_reported(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    pf = {**PF_OK, "runs": [{"collected": 3}, {"collected": 4}]}
    rep = run_mp(mp, ["one"], run_preflight=lambda main: pf)
    assert rep["ok"], rep
    assert rep["preflight"] is pf
    assert lb.render_merge_push(rep).splitlines()[1] == (
        "live-data preflight: ok (7 test(s) in 0.1 s, main checkout)")


def test_mp_default_preflight_is_the_real_one(mp, monkeypatch):
    calls = []
    monkeypatch.setattr(lb, "preflight", lambda main: calls.append(main) or PF_OK)
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], run_preflight=None)
    assert rep["ok"], rep
    assert calls == [mp["root"]]


# Survivors of mutation r2 on 2026-11-24 (output/analysis/112426-s3-mutation-r2-land_branch.json),
# one test each.

def test_preflight_exit_0_without_a_report_is_a_failure(pf_main):
    """`elif counts is None` (line 946): pytest --version exits 0 and writes no JUnit report."""
    pf = lb.preflight(pf_main, runs=(("--version",),))
    assert not pf["ok"]
    assert pf["problem"] == "--version: pytest exit 0 wrote no readable report"


def test_preflight_zero_collected_under_a_forced_exit_0_is_a_failure(pf_main):
    """`elif counts["collected"] <= 0` (line 950): a hook can force exit 0 on an empty run, so
    the report's count decides, not the exit code (the same rule as suite_record)."""
    (pf_main / "tests" / "conftest.py").write_text(
        PF_CONFTEST + "\n\ndef pytest_sessionfinish(session, exitstatus):\n"
                      "    session.exitstatus = 0\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main, runs=(("-m", "no_such_marker", "tests"),))
    assert pf["runs"][0]["rc"] == 0 and pf["runs"][0]["collected"] == 0
    assert not pf["ok"] and pf["problem"] == "-m no_such_marker tests: collected 0 tests"


def test_preflight_removes_its_temp_dir(pf_main, tmp_path, monkeypatch):
    """shutil.rmtree in the finally (line 956): the JUnit reports must not pile up in TMPDIR."""
    parent = tmp_path / "tmpparent"
    parent.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(parent))
    assert lb.preflight(pf_main)["ok"]
    assert list(parent.iterdir()) == []


# ---- 11-24 P1s on the preflight (Grok F1/F2 on s3-preflight-1124, parked) ------------------
# F1, a backup writing during the preflight: test_preflight_passes_while_another_session_writes.
# F2: the checkers-current rule statuses tools/ only, so a dirty tests/ in the main checkout
# could weaken the live check; the preflight now refuses it before pytest, naming the paths.

@pytest.mark.parametrize("dirt", ["modified", "untracked", "deleted"])
def test_a_dirty_tests_dir_in_main_refuses_before_pytest_runs(pf_main, dirt):
    if dirt == "modified":
        rel = "tests/test_live.py"
        (pf_main / rel).write_text(PF_LIVE + "\n# edited\n")
    elif dirt == "untracked":
        rel = "tests/test_new.py"
        (pf_main / rel).write_text("def test_x():\n    pass\n")
    else:
        rel = "tests/scripts/test_workstream_backlog.py"
        (pf_main / rel).unlink()
    pf = lb.preflight(pf_main)
    assert not pf["ok"]
    assert pf["runs"] == []                        # no pytest ran
    assert pf["dirty_tests"] == [rel]
    msg = lb.preflight_refusal(pf)
    assert rel in msg and "uncommitted changes under tests/" in msg
    assert "working-tree dirt" in msg and "the failure is on main" not in msg


def test_dirt_outside_tests_does_not_refuse(pf_main):
    (pf_main / "README.md").write_text("edited\n")
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf
    assert pf["dirty_tests"] == []


def test_an_unreadable_git_status_refuses(pf_main):
    import shutil as _sh
    _sh.rmtree(pf_main / ".git")
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["runs"] == []
    assert "git status" in pf["problem"]


def test_a_renamed_test_file_is_named_by_its_real_paths(pf_main):
    """Codex 11-25 F2 on s5 (P2, b7: fix on s5b): with -z a rename record carries the old
    path as a second field, which the parser read as another record."""
    subprocess.run(["git", "-C", str(pf_main), "mv", "tests/test_live.py",
                    "tests/test_live_renamed.py"], check=True)
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["runs"] == []
    assert pf["dirty_tests"] == ["tests/test_live.py", "tests/test_live_renamed.py"]


def test_an_unreadable_git_status_gets_its_own_refusal_text(pf_main):
    """Grok 11-25 F1 on s5 (P2, b7: fix on s5b): it fell into the 'live-data preflight failed
    ... the failure is on main' text and pointed at a tail never written."""
    import shutil as _sh
    _sh.rmtree(pf_main / ".git")
    msg = lb.preflight_refusal(lb.preflight(pf_main))
    assert "git status" in msg and "could not read" in msg
    assert "the failure is on main" not in msg and "preflight.tail" not in msg
