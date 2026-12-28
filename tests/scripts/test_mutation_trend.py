"""Suite for tools/mutation_trend.py, the longitudinal survival-rate record.

The tool's whole value is that the series is trustworthy, so the tests concentrate on the
two ways a series goes wrong: a row that misreports the corpus, and a duplicate row that
invents a data point. Both are silent -- a wrong percentage looks exactly like a right one.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "mutation_trend.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))

import mutation_trend as mt  # noqa: E402


def row(tool, survived, mutants, own=True, status="survivors"):
    return {"tool": tool, "survived": survived, "mutants": mutants,
            "own": own, "status": status}


# --- summarise --------------------------------------------------------------

def test_survival_pct_is_computed_over_mutants_not_tools():
    """A per-tool average would let one tiny tool outweigh gmail_fetch's 377 mutants."""
    s = mt.summarise([row("a", 1, 100), row("b", 9, 10)])
    assert s["mutants"] == 110
    assert s["survived"] == 10
    assert s["survival_pct"] == pytest.approx(9.09, abs=0.01)


def test_a_tool_with_no_verdict_is_excluded_not_counted_as_clean():
    """An errored tool is UNMEASURED. Folding it in as a zero would report it as
    protected, which is the misreading this whole exercise exists to stop."""
    s = mt.summarise([row("a", 0, 50), {"tool": "b", "survived": None,
                                        "mutants": 30, "status": "error"}])
    assert s["tools_scored"] == 1
    assert s["tools_no_verdict"] == 1
    assert s["mutants"] == 50, "the unmeasured tool's mutants must not enter the denominator"
    assert s["survival_pct"] == 0.0


def test_tools_clean_counts_only_zero_survivor_tools():
    s = mt.summarise([row("a", 0, 10), row("b", 0, 10), row("c", 3, 10)])
    assert s["tools_clean"] == 2


def test_zero_mutant_rows_do_not_divide_by_zero():
    s = mt.summarise([{"tool": "a", "survived": 0, "mutants": 0}])
    assert s["survival_pct"] is None
    assert s["tools_scored"] == 0


def test_empty_baseline_is_reported_as_no_percentage():
    s = mt.summarise([])
    assert s["survival_pct"] is None
    assert s["mutants"] == 0


def test_own_suite_is_counted_and_unknown_is_distinguished_from_false():
    """A baseline written before the `own` field existed must not report as 'no tool has
    its own suite' -- absent and false are different claims."""
    s = mt.summarise([row("a", 1, 5, own=True), row("b", 1, 5, own=False),
                      {"tool": "c", "survived": 1, "mutants": 5}])
    assert s["own_suite"] == 1
    assert s["own_suite_unknown"] == 1


# --- record / show ----------------------------------------------------------

def _state(tmp_path: Path, rows: list[dict]) -> Path:
    (tmp_path / "baseline.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return tmp_path


def _run(*args, cwd=None):
    return subprocess.run([sys.executable, str(TOOL), *args],
                          capture_output=True, text=True, cwd=str(cwd or REPO_ROOT))


def test_record_appends_one_row(tmp_path):
    d = _state(tmp_path, [row("a", 5, 10)])
    r = _run("record", "--state-dir", str(d))
    assert r.returncode == 0, r.stderr
    lines = (d / mt.TREND_NAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["survival_pct"] == 50.0


def test_recording_the_same_baseline_twice_does_not_duplicate(tmp_path):
    """Two `record` calls after one sweep would otherwise invent a second data point
    showing zero change, which reads as 'we measured again and nothing moved'."""
    d = _state(tmp_path, [row("a", 5, 10)])
    _run("record", "--state-dir", str(d))
    second = _run("record", "--state-dir", str(d))
    assert second.returncode == 0
    assert json.loads(second.stdout)["status"] == "skipped"
    assert len((d / mt.TREND_NAME).read_text(encoding="utf-8").splitlines()) == 1


def test_a_changed_baseline_appends_a_second_row(tmp_path):
    import os, time
    d = _state(tmp_path, [row("a", 5, 10)])
    _run("record", "--state-dir", str(d))
    (d / "baseline.jsonl").write_text(json.dumps(row("a", 2, 10)) + "\n", encoding="utf-8")
    os.utime(d / "baseline.jsonl", (time.time() + 10, time.time() + 10))
    _run("record", "--state-dir", str(d))
    lines = (d / mt.TREND_NAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["survival_pct"] == 20.0


def test_history_is_never_rewritten(tmp_path):
    """Append-only is the contract: the first row must survive verbatim."""
    import os, time
    d = _state(tmp_path, [row("a", 5, 10)])
    _run("record", "--state-dir", str(d))
    first = (d / mt.TREND_NAME).read_text(encoding="utf-8").splitlines()[0]
    (d / "baseline.jsonl").write_text(json.dumps(row("a", 1, 10)) + "\n", encoding="utf-8")
    os.utime(d / "baseline.jsonl", (time.time() + 10, time.time() + 10))
    _run("record", "--state-dir", str(d))
    assert (d / mt.TREND_NAME).read_text(encoding="utf-8").splitlines()[0] == first


def test_record_on_a_missing_baseline_fails_loudly(tmp_path):
    r = _run("record", "--state-dir", str(tmp_path))
    assert r.returncode == 1
    assert json.loads(r.stdout)["status"] == "error"


def test_show_on_an_empty_trend_says_so_instead_of_printing_a_header(tmp_path):
    r = _run("show", "--state-dir", str(tmp_path))
    assert r.returncode == 0
    assert "no trend recorded yet" in r.stdout


def test_show_prints_a_delta_between_points(tmp_path):
    import os, time
    d = _state(tmp_path, [row("a", 5, 10)])
    _run("record", "--state-dir", str(d))
    (d / "baseline.jsonl").write_text(json.dumps(row("a", 2, 10)) + "\n", encoding="utf-8")
    os.utime(d / "baseline.jsonl", (time.time() + 10, time.time() + 10))
    _run("record", "--state-dir", str(d))
    out = _run("show", "--state-dir", str(d)).stdout
    assert "-30.00" in out, "the movement between points is the whole point of the series"


def test_note_is_recorded_when_given(tmp_path):
    d = _state(tmp_path, [row("a", 5, 10)])
    _run("record", "--state-dir", str(d), "--note", "post schema_guard suite")
    assert json.loads((d / mt.TREND_NAME).read_text(encoding="utf-8").splitlines()[0]
                      )["note"] == "post schema_guard suite"


def test_record_reports_the_row_it_wrote_and_a_repeat_is_no_failure(tmp_path, capsys):
    d = _state(tmp_path, [row("a", 5, 10)])
    argv = ["record", "--state-dir", str(d)]
    assert mt.main(argv) == 0
    said = json.loads(capsys.readouterr().out)
    written = json.loads((d / mt.TREND_NAME).read_text(encoding="utf-8"))
    assert said == {"status": "ok", "appended": written}
    assert "note" not in written, "no note was given"
    assert mt.main(argv) == 0


def _show(tmp_path, capsys, *shares):
    """What `show` prints for one recorded point per share; None is a sweep without a verdict."""
    (tmp_path / mt.TREND_NAME).write_text("".join(json.dumps(
        {"recorded": f"2026-09-0{i}", "survival_pct": pct, "survived": 5, "mutants": 10,
         "tools_clean": 3, "tools_no_verdict": 4}) + "\n"
        for i, pct in enumerate(shares, 1)), encoding="utf-8")
    assert mt.main(["show", "--state-dir", str(tmp_path)]) == 0
    return capsys.readouterr().out.splitlines()


def test_show_prints_every_point_and_measures_across_one_without_a_share(tmp_path, capsys):
    head, rule, *points, blank, total = _show(tmp_path, capsys, 50.0, None, 20.0)
    assert head.split() == ["date", "survival", "delta", "survived", "mutants", "clean",
                            "no", "verdict"]
    assert rule == "-" * 69
    assert [p[:12].strip() for p in points] == ["2026-09-01", "2026-09-02", "2026-09-03"]
    assert [p[22:31].strip() for p in points] == ["", "", "-30.00"]
    assert points[2].split() == ["2026-09-03", "20.0%", "-30.00", "5", "10", "3", "4"]
    assert (blank, total) == ("", "since 2026-09-01: -30.00 points")


def test_show_gives_no_total_for_a_single_point(tmp_path, capsys):
    assert len(_show(tmp_path, capsys, 50.0)) == 3
    assert mt.main(["show", "--state-dir", str(tmp_path / "none")]) == 0


def test_the_module_loads_as_part_of_the_tools_package():
    """Imported as `tools.mutation_trend`, only its own path line finds its sibling modules."""
    r = subprocess.run([sys.executable, "-c", "import tools.mutation_trend"], cwd=REPO_ROOT,
                       env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- first-run ----------------------------------------------------------------
# Whether tests get better: what the FIRST mutation run of a file on a branch missed. The rows
# saved for landing cannot show it, they are written after the repair (swarm 122726 S8).

MONDAY = mt.SERIES_START


def result_row(day, target="tools/a.py", branch="b1", tried=10, missed=1,
               scope="changed_lines_only", clock="12:00:00-08:00"):
    return {"started_at": f"{day.isoformat()}T{clock}", "branch": branch, "target": target,
            "scope": scope, "status": "ok", "tried": tried, "missed": missed}


def week_rows(week, runs=20, tried=10, missed=1):
    """`runs` first runs in the week that starts `week` weeks after the series' first Monday."""
    day = MONDAY + dt.timedelta(weeks=week)
    return [result_row(day, target=f"tools/w{week}_{i}.py", tried=tried, missed=missed)
            for i in range(runs)]


def _missed_of(rows):
    return [r["missed"] for r in mt.first_runs(rows)]


@pytest.mark.parametrize("name, rows, want", [
    ("the repaired second run does not count",
     [result_row(MONDAY, missed=3), result_row(MONDAY, missed=0, clock="13:00:00-08:00")], [3]),
    ("file order does not decide, the start does",
     [result_row(MONDAY, missed=0, clock="13:00:00-08:00"), result_row(MONDAY, missed=3)], [3]),
    ("starts in two time zones are compared as times, not as text",
     [result_row(MONDAY, missed=0, clock="10:00:00-08:00"),
      result_row(MONDAY, missed=3, clock="12:00:00-05:00")], [3]),
    ("another branch has its own first run",
     [result_row(MONDAY, missed=3), result_row(MONDAY, branch="b2", missed=2)], [3, 2]),
    ("another file has its own first run",
     [result_row(MONDAY, missed=3), result_row(MONDAY, target="tools/b.py", missed=2)], [3, 2]),
    ("a whole-file first run is not measured, and the next run is not the first",
     [result_row(MONDAY, scope="whole_file"),
      result_row(MONDAY, missed=0, clock="13:00:00-08:00")], []),
    ("a diff-scope run is not measured", [result_row(MONDAY, scope="diff")], []),
    ("a row without a branch belongs to no piece of work", [result_row(MONDAY, branch=None)], []),
])
def test_what_counts_as_a_first_run(name, rows, want):
    assert _missed_of(rows) == want


def _line(weeks_done, rows):
    """The line as printed on the Monday after `weeks_done` complete weeks."""
    return mt.first_run_line(rows, MONDAY + dt.timedelta(weeks=weeks_done))


LAST_WEEK = ("Tests: share of deliberate breaks that new tests missed on their first run, "
             "last week: ")


def test_before_the_series_starts_the_line_names_every_date():
    assert mt.first_run_line([], MONDAY - dt.timedelta(days=7)) == (
        "Tests: counting starts on 2027-01-04. Baseline until 2027-01-31. "
        "From 2027-03-01 this line can say better or worse.")


def test_one_week_gives_its_share_and_the_date_of_the_first_verdict():
    assert _line(1, week_rows(0)) == (
        LAST_WEEK + "10.0% (20 of 200, 20 runs). Baseline until 2027-01-31. "
        "From 2027-03-01 this line can say better or worse.")


def test_the_line_is_the_same_on_every_day_of_a_week():
    assert mt.first_run_line(week_rows(0), MONDAY + dt.timedelta(days=13)) == \
        _line(1, week_rows(0))


def test_runs_before_the_series_and_in_the_running_week_are_left_out():
    early = [result_row(MONDAY - dt.timedelta(days=1), target=f"tools/e{i}.py", missed=9)
             for i in range(20)]
    assert _line(1, early + week_rows(0) + week_rows(1, missed=9)) == _line(1, week_rows(0))


def test_a_later_run_of_a_file_first_run_before_the_series_is_not_a_first_run():
    rows = [result_row(MONDAY - dt.timedelta(days=1), target="tools/w0_0.py", missed=9)]
    assert "(19 of 190, 19 runs)" in _line(1, rows + week_rows(0))


@pytest.mark.parametrize("runs, compared", [(19, False), (20, True)])
def test_a_week_under_20_first_runs_is_shown_and_not_compared(runs, compared):
    line = _line(1, week_rows(0, runs=runs))
    assert f"10.0% ({runs} of {runs * 10}, {runs} runs)" in line
    assert ("Under 20 runs, so this week is not compared." in line) is not compared
    # A week that is not compared moves both dates by a week.
    assert ("until 2027-01-31. From 2027-03-01" if compared
            else "until 2027-02-07. From 2027-03-08") in line


def test_a_week_without_a_first_run_divides_nothing():
    assert _line(1, []) == ("Tests: no first run last week. Baseline until 2027-02-07. "
                            "From 2027-03-08 this line can say better or worse.")


def test_after_four_weeks_the_baseline_stands_and_the_verdict_has_a_date():
    rows = [r for w in range(3) for r in week_rows(w)] + week_rows(3, missed=2)
    assert _line(4, rows) == (
        LAST_WEEK + "20.0% (40 of 200, 20 runs). Baseline 12.5% (100 of 800, 80 runs). "
        "From 2027-03-01 this line can say better or worse.")


def test_the_baseline_stays_the_first_four_weeks():
    rows = [r for w in range(4) for r in week_rows(w)] + week_rows(4, missed=9)
    assert "Baseline 10.0% (80 of 800, 80 runs). From 2027-03-01" in _line(5, rows)


@pytest.mark.parametrize("old, new, word", [(2, 1, "better"), (1, 2, "worse"),
                                            (1, 1, "no change")])
@pytest.mark.parametrize("before", [0, 1])
def test_eight_weeks_compare_the_last_four_with_the_four_before(old, new, word, before):
    # An older week lies outside both groups of four and must not count.
    rows = [r for w in range(before) for r in week_rows(w, missed=9)]
    rows += [r for w in range(before, before + 4) for r in week_rows(w, missed=old)]
    rows += [r for w in range(before + 4, before + 8) for r in week_rows(w, missed=new)]
    assert _line(before + 8, rows) == (
        LAST_WEEK + f"{new * 10}.0% ({new * 20} of 200, 20 runs). "
        f"Last 4 weeks {new * 10}.0% ({new * 80} of 800, 80 runs), "
        f"the 4 before {old * 10}.0% ({old * 80} of 800, 80 runs): {word}.")


def test_weeks_are_pooled_by_breaks_not_averaged():
    """A mean of week shares would let a week of tiny runs outweigh a week of large ones."""
    rows = week_rows(0, tried=90, missed=9) + week_rows(1, tried=10, missed=10)
    rows += week_rows(2, tried=50, missed=0) + week_rows(3, tried=50, missed=0)
    assert "Baseline 9.5% (380 of 4000, 80 runs)" in _line(4, rows)


def _first_run(tmp_path, text, *extra):
    f = tmp_path / "results.jsonl"
    if text is not None:
        f.write_text(text, encoding="utf-8")
    return _run("first-run", "--rows", str(f), *extra)


def test_the_command_prints_one_line(tmp_path):
    text = "".join(json.dumps(r) + "\n" for r in week_rows(0))
    r = _first_run(tmp_path, text, "--today", "2027-01-13")
    assert (r.returncode, r.stdout) == (0, _line(1, week_rows(0)) + "\n"), r.stderr


@pytest.mark.parametrize("command", ["record", "show"])
@pytest.mark.parametrize("option", [("--rows", "x.jsonl"), ("--today", "2027-01-13")])
def test_the_other_commands_refuse_the_first_run_options(tmp_path, command, option):
    """Taken and ignored, `record --today` would write a row under another date than asked."""
    state = _state(tmp_path, [row("a", 1, 5)])
    r = _run(command, "--state-dir", str(state), *option)
    assert r.returncode == 2 and "only first-run takes --rows and --today" in r.stderr
    assert [p.name for p in state.iterdir()] == ["baseline.jsonl"]


def test_the_rows_left_out_are_counted_on_stderr(tmp_path):
    """Rows that all lose their branch would otherwise read as weeks without a run."""
    rows = week_rows(0, runs=3) + [result_row(MONDAY, branch=None)] * 2
    r = _first_run(tmp_path, "".join(json.dumps(x) + "\n" for x in rows))
    assert r.stderr.startswith("scope: first runs on changed lines in results.jsonl")
    assert "population 5 | included 3 | excluded: later run, other scope or no branch 2" in r.stderr
    assert "scope:" not in r.stdout


@pytest.mark.parametrize("name, text", [
    ("no file", None),
    ("half a row", '{"started_at": "2027-01-04T12:0'),
    ("a row without a start", '{"branch": "b", "target": "tools/a.py"}\n'),
    ("a start that is no time", json.dumps({**result_row(MONDAY), "started_at": "soon"}) + "\n"),
    ("a row that is no object", "[]\n"),
])
def test_rows_that_cannot_be_read_are_said_and_never_counted_as_none(tmp_path, name, text):
    r = _first_run(tmp_path, text)
    assert r.returncode == 1
    assert r.stdout.startswith("Tests: first-run share unavailable (")
    assert "Traceback" not in r.stderr


def test_the_default_file_is_the_one_mutation_check_writes(monkeypatch, capsys, tmp_path):
    import mutation_check
    import vault_paths
    monkeypatch.setattr(vault_paths, "main_checkout", lambda root: tmp_path)
    path = tmp_path / mutation_check.RESULT_ROWS
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in week_rows(0)), encoding="utf-8")
    assert mt.main(["first-run", "--today", "2027-01-11"]) == 0
    assert "(20 of 200, 20 runs)" in capsys.readouterr().out


# --- the line in /standup -------------------------------------------------------

SKILL = (REPO_ROOT / ".claude/skills/standup/SKILL.md").read_text(encoding="utf-8")
COMMAND = "PYTHONIOENCODING=utf-8 python3 tools/mutation_trend.py first-run"


def _step(heading):
    """One `### Step` of the skill, up to the next one."""
    return SKILL.split(f"\n### {heading}", 1)[1].split("\n### Step", 1)[0]


def test_standup_runs_the_line_in_the_weekly_step_outside_the_sweep_step():
    """Step 1c is skipped while the sweep job is not loaded, which is the normal state."""
    assert COMMAND in _step("Step 2w")
    assert COMMAND not in _step("Step 1c")
    assert f"Bash({COMMAND})" in SKILL.split("\n---", 1)[0]


def test_the_sweep_step_does_not_forbid_the_weekly_line():
    step = _step("Step 1c")
    assert "do not run `mutation_trend`." not in step
    assert "`mutation_trend.py record` or `show`" in step


def test_the_weekly_step_prints_the_line_as_it_is():
    after = _step("Step 2w").split(COMMAND, 1)[1]
    assert "Print its one line in the brief, verbatim, under the `Rule reach` line" in after
    monday = _step("Step 3").split("[Mondays only (Step 2w):]", 1)[1].split("\n---", 1)[0]
    assert "\nRule reach: " in monday and "\n[the line of `mutation_trend.py first-run`" in monday
