"""tools/capacity_probe.py: memory and load against live sessions, one row per sample.

Properties under test:
  * a process whose command line only MENTIONS mutation_check or pytest (a claude prompt,
    a grep, an echo) is not counted (planted control from the 11:50 probe, org 9f);
  * a real run is counted however the interpreter is spelled;
  * the reading is the MINIMUM of N memory_pressure readings (org 2f lesson 5);
  * the slot field applies the brief's floor: both >=40% with load1 < 10, one >=25%, none below.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import capacity_probe as cp  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    """A test that reaches a real sleep is a loop that did not stop (mutation r2: a mutant
    that made main() loop forever ran each test to the 300 s timeout). Tests that expect a
    sleep patch their own."""
    def guard(s):
        raise RuntimeError(f"unexpected sleep({s}) in a test")
    monkeypatch.setattr(cp.time, "sleep", guard)

MENTIONS = [
    "claude -p run tools/mutation_check.py on the branch and python3 -m pytest after",
    "/usr/bin/grep mutation_check.py tools/",
    "zsh -c PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py x.py",
    "echo python3 -m pytest",
    "python3 -c import tools.mutation_check",
    "python3 tools/suite_record.py run --branch mutation_check.py",
]
RUNS_MUT = [
    "python3 tools/mutation_check.py tools/x.py --isolation",
    "/opt/homebrew/bin/python3.12 /Users/u/repo/tools/mutation_check.py tools/x.py",
    "/Library/Frameworks/Python.framework/Versions/3.12/Resources/Python.app/Contents/MacOS/Python -u tools/mutation_check.py a",
]
RUNS_PYTEST = [
    "python3 -m pytest tests/scripts -q",
    "/usr/local/bin/python3.11 -I -m pytest -x",
    "/opt/homebrew/bin/python3 /opt/homebrew/bin/pytest tests",
    "/Users/u/.venv/bin/pytest -q",
]


@pytest.mark.parametrize("cmd", MENTIONS)
def test_a_mention_is_not_a_run(cmd):
    assert cp.classify_argv(cmd.split()) is None


@pytest.mark.parametrize("cmd", RUNS_MUT)
def test_mutation_runs_are_counted(cmd):
    assert cp.classify_argv(cmd.split()) == "mutation"


@pytest.mark.parametrize("cmd", RUNS_PYTEST)
def test_pytest_runs_are_counted(cmd):
    assert cp.classify_argv(cmd.split()) == "pytest"


def test_count_processes_over_a_mixed_table():
    table = MENTIONS + RUNS_MUT + RUNS_PYTEST + [""]
    assert cp.count_jobs(table) == {"pytest": len(RUNS_PYTEST), "mutation": len(RUNS_MUT)}


def test_claude_sessions_counted_by_process_name_only():
    comms = ["/Users/u/.local/bin/claude", "claude", "zsh", "/usr/bin/grep", "claude-helper", ""]
    assert cp.count_named(comms, "claude") == 2


def test_free_pct_parse():
    out = "The system has 34359738368 (8388608 pages with a page size of 4096).\n" \
          "System-wide memory free percentage: 37%\n"
    assert cp.parse_free_pct(out) == 37
    assert cp.parse_free_pct("no such line") is None


def test_reading_is_the_minimum_of_n():
    vals = iter([52, 31, 44])
    slept = []
    assert cp.min_free_pct(lambda: next(vals), n=3, gap=5, sleep=slept.append) == 31
    assert slept == [5, 5]  # gaps between readings, none after the last


def test_failed_readings_are_skipped_and_all_failed_is_none():
    vals = iter([None, 40, None])
    assert cp.min_free_pct(lambda: next(vals), n=3, gap=0, sleep=lambda s: None) == 40
    assert cp.min_free_pct(lambda: None, n=3, gap=0, sleep=lambda s: None) is None


@pytest.mark.parametrize("mem,load,want", [
    (40, 9.99, 2), (55, 10.0, 1), (39, 1.0, 1), (25, 1.0, 1), (24, 1.0, 0), (None, 1.0, 0),
])
def test_slots_floor(mem, load, want):
    assert cp.slots(mem, load) == want


def test_slot_thresholds_are_arguments_not_constants():
    # Policy from the brief's Heavy jobs, passed in (org 9f ruling, 2026-11-28).
    assert cp.slots(45, 1.0, both_pct=50, one_pct=30, max_load=10) == 1
    assert cp.slots(28, 1.0, both_pct=50, one_pct=30, max_load=10) == 0
    assert cp.slots(60, 5.0, both_pct=50, one_pct=30, max_load=4) == 1


def test_append_row_writes_header_once_and_refuses_a_foreign_header(tmp_path):
    out = tmp_path / "cap.tsv"
    row = {"time": "2026-11-28 12:00:00", "mem_free_min_pct": 41, "load1": 3.2, "load5": 2.9,
           "claude_sessions": 7, "pytest_procs": 0, "mutation_procs": 1}
    cp.append_row(out, row)
    cp.append_row(out, row)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == list(cp.COLUMNS)
    assert len(lines) == 3
    other = tmp_path / "other.tsv"
    other.write_text("time\tsomething_else\n", encoding="utf-8")
    with pytest.raises(cp.HeaderMismatch):
        cp.append_row(other, row)


def test_cli_rejects_zero_readings(tmp_path):
    r = subprocess.run([sys.executable, str(TOOLS / "capacity_probe.py"), "--out", str(tmp_path / "c.tsv"),
                        "--readings", "0"], capture_output=True, text=True,
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2


# --- mutation r1 survivors (2026-11-28): branch spots, wrappers and main() -------------------

@pytest.mark.parametrize("cmd,want", [
    ("python3 -m tools.mutation_check tools/x.py", "mutation"),   # module run counts
    ("python3 -m mutation_check tools/x.py", "mutation"),
    ("python3 -m pytest_cov report", None),                       # -m with another module
    ("python3 -c mutation_check.py", None),                       # code string, not a script
    ("python3 -W ignore tools/mutation_check.py x.py", "mutation"),  # option that takes a value
    ("python3 -X dev -m pytest -q", "pytest"),
    ("python3 -W ignore x.py tools/mutation_check.py", None),     # the script is x.py
])
def test_interpreter_options_and_modules(cmd, want):
    assert cp.classify_argv(cmd.split()) == want


def test_read_free_pct_runs_memory_pressure(monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "System-wide memory free percentage: 33%\n", "")
    monkeypatch.setattr(cp.subprocess, "run", fake_run)
    assert cp.read_free_pct() == 33
    assert seen == [["memory_pressure"]]

    def broken(cmd, **kw):
        raise OSError("no such tool")
    monkeypatch.setattr(cp.subprocess, "run", broken)
    assert cp.read_free_pct() is None


def test_ps_returns_lines():
    lines = cp._ps("comm")
    assert isinstance(lines, list) and len(lines) > 1 and all(isinstance(l, str) for l in lines)


def test_append_row_creates_missing_directory(tmp_path):
    out = tmp_path / "new" / "dir" / "cap.tsv"
    cp.append_row(out, dict.fromkeys(cp.COLUMNS, 1))
    assert out.read_text(encoding="utf-8").splitlines()[1] == "\t".join(["1"] * len(cp.COLUMNS))


def test_sample_fields(monkeypatch):
    monkeypatch.setattr(cp.time, "sleep", lambda s: None)  # sample(2, 0) sleeps once between readings
    monkeypatch.setattr(cp, "read_free_pct", lambda: None)
    monkeypatch.setattr(cp, "_ps", lambda f: ["claude", "zsh"] if f == "comm" else
                        ["python3 -m pytest -q", "python3 tools/mutation_check.py t.py", "grep pytest"])
    monkeypatch.setattr(cp.os, "getloadavg", lambda: (1.234, 2.5, 3.0))
    row = cp.sample(2, 0)
    assert row["mem_free_min_pct"] == ""
    assert (row["load1"], row["load5"]) == ("1.23", "2.50")
    assert (row["claude_sessions"], row["pytest_procs"], row["mutation_procs"]) == (1, 1, 1)
    monkeypatch.setattr(cp, "read_free_pct", lambda: 41)
    assert cp.sample(1, 0)["mem_free_min_pct"] == 41


ROW = {"time": "2026-11-28 12:00:00", "mem_free_min_pct": 41, "load1": "3.00", "load5": "2.00",
       "claude_sessions": 7, "pytest_procs": 0, "mutation_procs": 1,
       "scope": "scope: processes in ps -axo pid=,ppid=,args= | population 9 | included 1 | excluded: not a pytest or mutation run 8"}


def _fake_sample(monkeypatch, row=ROW):
    calls = []
    monkeypatch.setattr(cp, "sample", lambda r, g: calls.append((r, g)) or dict(row))
    return calls


def test_main_text_mode_writes_row_and_names_the_policy(monkeypatch, tmp_path, capsys):
    calls = _fake_sample(monkeypatch)
    out = tmp_path / "c.tsv"
    assert cp.main(["--out", str(out)]) == 0
    assert calls == [(3, 5.0)]  # defaults: 3 readings, 5 s apart
    printed = capsys.readouterr().out
    assert "slots=2 (both>=40% & load1<10, one>=25%)" in printed
    assert printed.startswith("2026-11-28 12:00:00\t41\t")
    assert out.read_text(encoding="utf-8").splitlines()[1].startswith("2026-11-28 12:00:00\t41")


def test_main_json_mode_with_policy_arguments(monkeypatch, tmp_path, capsys):
    calls = _fake_sample(monkeypatch)
    rc = cp.main(["--out", str(tmp_path / "c.tsv"), "--json", "--readings", "4", "--gap", "1",
                  "--both-pct", "50", "--one-pct", "30", "--max-load", "2"])
    assert rc == 0 and calls == [(4, 1.0)]
    d = __import__("json").loads(capsys.readouterr().out)
    assert d["slots"] == 1 and d["policy"] == {"both_pct": 50.0, "one_pct": 30.0, "max_load": 2.0}
    assert d["readings"] == 4 and d["mem_free_min_pct"] == 41


def test_main_empty_reading_is_zero_slots(monkeypatch, tmp_path, capsys):
    _fake_sample(monkeypatch, {**ROW, "mem_free_min_pct": ""})
    assert cp.main(["--out", str(tmp_path / "c.tsv"), "--json"]) == 0
    assert __import__("json").loads(capsys.readouterr().out)["slots"] == 0


def test_main_header_mismatch_exits_2_and_writes_nothing(monkeypatch, tmp_path, capsys):
    _fake_sample(monkeypatch)
    out = tmp_path / "c.tsv"
    out.write_text("time\tother\n", encoding="utf-8")
    assert cp.main(["--out", str(out)]) == 2
    assert '"header_mismatch"' in capsys.readouterr().out
    assert out.read_text(encoding="utf-8") == "time\tother\n"


@pytest.mark.parametrize("args", [["--gap", "-1"], ["--interval", "-1"], ["--readings", "0"]])
def test_main_usage_errors(monkeypatch, tmp_path, args):
    _fake_sample(monkeypatch)
    with pytest.raises(SystemExit) as e:
        cp.main(["--out", str(tmp_path / "c.tsv"), *args])
    assert e.value.code == 2


def test_main_interval_loops_and_sleeps(monkeypatch, tmp_path):
    slept = []

    class Stop(Exception):
        pass

    calls = []

    def bounded_sample(r, g):
        # A loop that stopped sleeping must still end fast (mutation r3: dropping the sleep
        # made this test spin to the 300 s timeout).
        calls.append(1)
        if len(calls) > 3:
            raise Stop
        return dict(ROW)
    monkeypatch.setattr(cp, "sample", bounded_sample)

    def sleep(s):
        slept.append(s)
        if len(slept) == 2:
            raise Stop
    monkeypatch.setattr(cp.time, "sleep", sleep)
    out = tmp_path / "c.tsv"
    with pytest.raises(Stop):
        cp.main(["--out", str(out), "--interval", "7"])
    assert slept == [7.0, 7.0]
    assert len(out.read_text(encoding="utf-8").splitlines()) == 3  # header + 2 rows


# --- Fable r2 F1 P0 (2026-11-28): one --in-worktree run is one run ---------------------------

def test_in_worktree_parent_and_child_count_once():
    """mutation_check --in-worktree keeps its parent alive while the child runs the worktree's
    copy (mutation_check.py:2285). One run must read as 1, not 2."""
    table = [
        "  100     1 python3 tools/mutation_check.py tools/x.py --in-worktree",
        "  200   100 /opt/homebrew/bin/python3.14 /tmp/s/wt/tools/mutation_check.py tools/x.py",
        "  300   200 /opt/homebrew/bin/python3.14 -m pytest -q tests/scripts/test_x.py",
    ]
    assert cp.count_jobs(table) == {"pytest": 1, "mutation": 1}


def test_two_independent_runs_count_twice():
    table = ["  100     1 python3 tools/mutation_check.py a.py", "  101     1 python3 tools/mutation_check.py b.py"]
    assert cp.count_jobs(table) == {"pytest": 0, "mutation": 2}


def test_ps_rows_carry_pid_and_ppid():
    rows = cp._ps("pid,ppid,args")
    pid, ppid = rows[0].split()[:2]
    assert pid.isdigit() and ppid.isdigit()


# --- suite 76b77d41 (2026-11-28): a printed count states its reach (test_tools_announce_reach) ---

def test_job_counts_state_population_and_exclusions():
    table = [
        "  100     1 python3 tools/mutation_check.py tools/x.py --in-worktree",
        "  200   100 python3 /tmp/s/wt/tools/mutation_check.py tools/x.py",
        "  300   200 python3 -m pytest -q",
        "  400     1 /bin/zsh",
        "  401     1 grep mutation_check.py",
    ]
    counts, population, excluded = cp.job_counts(table)
    assert counts == {"pytest": 1, "mutation": 1}
    assert population == 5
    assert excluded == {"not a pytest or mutation run": 2, "--in-worktree child of a counted run": 1}
    assert population == sum(counts.values()) + sum(excluded.values())
    assert cp.count_jobs(table) == counts


def test_sample_carries_a_count_report_scope_line(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cp, "_ps", lambda f: ["claude"] if f == "comm" else
                        ["  1 0 python3 -m pytest -q", "  2 0 /bin/zsh"])
    monkeypatch.setattr(cp, "read_free_pct", lambda: 50)
    row = cp.sample(1, 0)
    assert row["scope"] == ("scope: processes in ps -axo pid=,ppid=,args= | population 2 | included 1"
                            " | excluded: not a pytest or mutation run 1")
    assert "scope" not in cp.COLUMNS            # the tsv columns stay as they were
    assert cp.main(["--out", str(tmp_path / "c.tsv"), "--readings", "1", "--gap", "0"]) == 0
    captured = capsys.readouterr()
    assert captured.err.strip().endswith("not a pytest or mutation run 1")
    assert "scope:" not in (tmp_path / "c.tsv").read_text(encoding="utf-8")


# --- coverage review 6759ed85 (org 1e ruling): a record is never silently wrong ---------------

def test_a_failed_ps_is_an_error_not_zeros(monkeypatch, tmp_path, capsys):
    """Fable coverage F2: ps's exit code was ignored, so a failed ps wrote 0 runs as data."""
    monkeypatch.setattr(cp.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, "", "ps: sysctl failed"))
    with pytest.raises(cp.PsFailed):
        cp._ps("pid,ppid,args")
    monkeypatch.setattr(cp, "read_free_pct", lambda: 50)
    row = cp.sample(1, 0)
    assert (row["claude_sessions"], row["pytest_procs"], row["mutation_procs"]) == ("ps_failed",) * 3
    assert row["scope"].startswith("scope: ps failed (rc 1)")
    out = tmp_path / "c.tsv"
    assert cp.main(["--out", str(out), "--readings", "1", "--gap", "0"]) == 1
    assert out.read_text(encoding="utf-8").splitlines()[1].endswith("\tps_failed\tps_failed\tps_failed")


def test_scope_names_the_exact_ps_argument():
    """Grok coverage 9.F3: the scope must name the command the code runs."""
    assert cp.SCOPE == "processes in ps -axo pid=,ppid=,args="



def test_each_row_is_flushed_so_a_piped_reader_sees_it(monkeypatch, tmp_path):
    """mutation r3: dropping sys.stdout.flush() survived. The org runs the probe with stdout
    piped to a file it reads while the loop runs; an unflushed row sits in the buffer."""
    _fake_sample(monkeypatch)

    class Recorder:
        def __init__(self):
            self.text, self.flushes = [], 0

        def write(self, t):
            self.text.append(t)

        def flush(self):
            self.flushes += 1
    rec = Recorder()
    monkeypatch.setattr(cp.sys, "stdout", rec)
    assert cp.main(["--out", str(tmp_path / "c.tsv"), "--readings", "1", "--gap", "0"]) == 0
    assert rec.flushes >= 1 and "".join(rec.text).startswith("2026-11-28 12:00:00")


def test_imports_as_part_of_the_tools_package():
    """Grok last round 14.F1 (P0): the module-level sys.path.insert is needed when a caller
    imports the tool as a package (python3 -c "import tools.capacity_probe" from the repo root), which
    test_shared_module_package_import.py does but mutation_check never maps here. Dropping the
    line must fail this file too, so the mutant is killed, not allowlisted as equivalent."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-c", "import tools.capacity_probe"], cwd=REPO_ROOT,
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-600:]


# --- swarm-watch-1211b: the parked swarm-watch-r3-1129 fixes on current main (Q-I a) ---

@pytest.mark.parametrize("cmd,want", [
    ("python3 -mpytest tests", "pytest"),
    ("/usr/local/bin/python3.11 -I -mpytest -x", "pytest"),
    ("python3 -mmutation_check tools/x.py", "mutation"),
    ("python3 -mtools.mutation_check tools/x.py", "mutation"),
    ("python3 -mjson.tool f.json", None),
    ("python3 -m", None),
])
def test_attached_m_form_is_classified_like_the_spaced_form(cmd, want):
    assert cp.classify_argv(cmd.split()) == want


@pytest.mark.parametrize("rows,want", [
    # a mutation_check started by a suite as a fixture, direct child of pytest
    (["10 1 python3 -m pytest tests", "11 10 python3 tools/mutation_check.py x.py"],
     {"pytest": 1, "mutation": 0}),
    # the same through a shell
    (["10 1 python3 -m pytest tests", "11 10 /bin/zsh -c run", "12 11 python3 tools/mutation_check.py x.py"],
     {"pytest": 1, "mutation": 0}),
    # a nested pytest inside a suite is not a second run
    (["10 1 /Users/u/.venv/bin/pytest -q", "11 10 python3 -m pytest inner"],
     {"pytest": 1, "mutation": 0}),
    # the pytest a mutation run starts still counts, and so does the run
    (["20 1 python3 tools/mutation_check.py x.py", "21 20 python3 -m pytest t"],
     {"pytest": 1, "mutation": 1}),
    # a ppid cycle ends the walk; nothing above is pytest, so the run counts
    (["30 31 sh", "31 30 sh", "32 30 python3 tools/mutation_check.py x.py"],
     {"pytest": 0, "mutation": 1}),
    # bare args rows (no pid) have no ancestry and count as before
    (["python3 -m pytest a", "python3 tools/mutation_check.py x.py"],
     {"pytest": 1, "mutation": 1}),
])
def test_a_process_under_a_pytest_run_is_a_fixture_not_a_run(rows, want):
    jobs, population, excluded = cp.job_counts(rows)
    assert jobs == want
    assert population == sum(jobs.values()) + sum(excluded.values())  # count_report conserves
    fixtures = population - sum(jobs.values()) - excluded.get(cp.NOT_A_RUN, 0) - excluded.get(cp.WT_CHILD, 0)
    assert excluded.get(cp.UNDER_PYTEST, 0) == fixtures


def test_min_free_pct_looks_up_sleep_per_call(monkeypatch):
    slept = []
    monkeypatch.setattr(cp.time, "sleep", slept.append)
    vals = iter([50, 45])
    assert cp.min_free_pct(lambda: next(vals), n=2, gap=0.01) == 45
    assert slept == [0.01]


def test_sample_asks_ps_for_pid_ppid_args(monkeypatch):
    """Asked for args alone, every row is a bare args line with no ancestry, and the
    --in-worktree child and fixture exclusions silently stop working (Fable r3 F1)."""
    asked = []
    monkeypatch.setattr(cp, "read_free_pct", lambda: None)
    monkeypatch.setattr(cp, "_ps", lambda f: asked.append(f) or [])
    monkeypatch.setattr(cp.os, "getloadavg", lambda: (0.0, 0.0, 0.0))
    cp.sample(1, 0)
    assert "pid,ppid,args" in asked


@pytest.mark.parametrize("make", [
    lambda p: p.mkdir(),                                   # --out is a directory
    lambda p: p.write_bytes(b"\xff\xfe\x00not text\n"),    # --out exists and is not UTF-8
])
def test_unusable_out_exits_2_and_says_so(monkeypatch, tmp_path, capsys, make):
    _fake_sample(monkeypatch)
    out = tmp_path / "cap.tsv"
    make(out)
    assert cp.main(["--out", str(out), "--json"]) == 2
    assert '"code": "out_unusable"' in capsys.readouterr().out


def _chain(depth: int, top: str | None) -> tuple[dict, dict]:
    """pid 0 with `depth` ancestors 1..depth; the topmost is of kind `top`."""
    parent = {i: i + 1 for i in range(depth)}
    kind = {i: None for i in range(depth + 1)}
    kind[depth] = top
    return parent, kind


@pytest.mark.parametrize("depth,top,limit,want", [
    (1, "pytest", 64, True),       # parent is pytest
    (1, "mutation", 64, False),    # parent is not
    (0, None, 64, False),          # no parent at all
    (3, "pytest", 3, True),        # pytest exactly `limit` steps up is reached
    (4, "pytest", 3, False),       # one step further is not
    (64, "pytest", 64, True),      # the default bound reaches 64 levels
    (65, "pytest", 64, False),
])
def test_pytest_ancestor_walk_returns_a_bool_within_its_step_bound(depth, top, limit, want):
    parent, kind = _chain(depth, top)
    got = cp._has_pytest_ancestor(0, parent, kind) if limit == 64 else \
        cp._has_pytest_ancestor(0, parent, kind, limit=limit)
    assert got is want


def test_pytest_ancestor_walk_ends_on_a_ppid_cycle():
    assert cp._has_pytest_ancestor(1, {1: 2, 2: 3, 3: 2}, {1: None, 2: None, 3: None}) is False
