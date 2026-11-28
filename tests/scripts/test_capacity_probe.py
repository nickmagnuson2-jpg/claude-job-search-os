"""tools/capacity_probe.py: memory and load against live sessions, one row per sample.

Properties under test:
  * a process whose command line only MENTIONS mutation_check or pytest (a claude prompt,
    a grep, an echo) is not counted (planted control from the 11:50 probe, org 9f);
  * a real run is counted however the interpreter is spelled;
  * the reading is the MINIMUM of N memory_pressure readings (org 2f lesson 5);
  * the slot field applies the brief's floor: both >=40% with load1 < 10, one >=25%, none below.
"""
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import capacity_probe as cp  # noqa: E402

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
