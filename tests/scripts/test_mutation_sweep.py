#!/usr/bin/env python3
"""Tests for tools/mutation_sweep.py — the harness that measures the whole tool corpus.

This tool drives the sweep that produces the repo's only real number for how much of a
2,842-test suite protects anything. Until now it had no test file of its own, so it was
invisible to the sweep it runs — the gap its own commit named.

The properties worth protecting, in order:

  1. SELECTION IS DETERMINISTIC. It is a mechanical rule, not a judgment call, and it is
     what makes "68 tools unmeasured" a fact rather than an opinion. A bug here silently
     shrinks the corpus and every downstream ratio is then computed over the wrong
     denominator.
  2. AN UNMEASURED TOOL IS NEVER RECORDED AS CLEAN. A timeout, a crash, or unparseable
     output must land as UNAUDITED_*, because "no survivors found" and "nothing was
     looked at" render identically in a report and mean opposite things.
  3. RESUME MUST NOT LOSE OR REDO WORK. Banked tools are skipped and the state file is
     appended, never truncated: an unattended 5-hour run that costs its whole history
     to a reboot is not resumable, whatever the docstring says.
  4. IT MUST NOT SWEEP ITSELF. The runner executes from this file; mutating it rewrites
     live source under the running process.

Driven in-process against a synthetic repo rooted at tmp_path (MUTATION_REPO_ROOT, the
same seam test_mutation_check.py uses), with a stub mutation_check.py standing in for the
real engine. In-process and value-asserting on purpose: a subprocess test that re-raises
an unexpected exit as AssertionError dresses a crash as an assertion and inflates this
tool's own strong-kill count, which is the caveat documented in the runbook.
"""
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "mutation_sweep.py"


# --- harness ----------------------------------------------------------------

def load(root, monkeypatch):
    """Import mutation_sweep as a FRESH module object rooted at `root`.

    A fresh object rather than importlib.reload: REPO_ROOT is computed at import time,
    so reloading a shared module leaks the last test's root into the next one.
    """
    monkeypatch.setenv("MUTATION_REPO_ROOT", str(root))
    spec = importlib.util.spec_from_file_location("mutation_sweep_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _control_the_mutant_counts(mod, Path(root))
    # The sweep refuses to start a tool on battery. These tests must not depend on
    # whether the machine running them is plugged in; the ones about power say so.
    mod.on_ac_power = lambda: True
    return mod


def _control_the_mutant_counts(mod, root):
    """Let control.json dictate a tool's mutant count; fall through to the real counter.

    Enumeration is IN-PROCESS since 2026-10-06 (it used to be one `mutation_check.py
    --list` child per tool, which is what made a whole-repo scan take minutes and write a
    backup of every real tool). The selection, scheduling and accounting tests below need
    chosen counts (5, 50, 500), so they name them in control.json exactly as they did when
    a stub engine answered `--list`. A tool control.json does NOT name is counted by the
    real engine, which is how the tests of the real path reach it. `counted_tools` records
    every tool that was asked about, so "this was never enumerated" stays assertable.
    """
    real = mod.count_mutants
    mod.counted_tools = []

    def counted(tool):
        rel = f"tools/{Path(tool).name}"
        mod.counted_tools.append(rel)
        ctl_file = root / "control.json"
        if ctl_file.exists():
            named = json.loads(ctl_file.read_text(encoding="utf-8")).get("mutants", {})
            if rel in named:
                return named[rel]
        return real(tool)

    mod.count_mutants = counted


STUB = '''\
import json, os, sys, time
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ctl = json.load(open(os.path.join(root, "control.json"), encoding="utf-8"))
target = sys.argv[1]
with open(os.path.join(root, "calls.log"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"target": target, "argv": sys.argv[2:],
                         "encoding": os.environ.get("PYTHONIOENCODING")}) + "\\n")
time.sleep(ctl.get("sleep", {}).get(target, 0))
res = ctl.get("results", {}).get(target)
if res is None:
    print(ctl.get("run_garbage", "<<not json>>")); sys.exit(1)
print(json.dumps(res)); sys.exit(res.get("_rc", 0))
'''


@pytest.fixture
def repo(tmp_path):
    """A synthetic repo: tools/, tests/scripts/, a stub engine, and a control file."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "scripts").mkdir(parents=True)
    (tmp_path / "tools" / "mutation_check.py").write_text(STUB, encoding="utf-8")
    (tmp_path / "control.json").write_text(json.dumps({"mutants": {}}), encoding="utf-8")
    return tmp_path


def add_tool(repo, name, src="import sys\n\n\ndef go(p):\n    return p.read_text()\n",
             tested=True, mutants=None):
    (repo / "tools" / f"{name}.py").write_text(src, encoding="utf-8")
    if tested:
        (repo / "tests" / "scripts" / f"test_{name}.py").write_text(
            "def test_x():\n    assert 1 == 1\n", encoding="utf-8")
    if mutants is not None:
        set_control(repo, mutants={**control(repo).get("mutants", {}),
                                   f"tools/{name}.py": mutants})
    return f"tools/{name}.py"


def control(repo):
    return json.loads((repo / "control.json").read_text(encoding="utf-8"))


def set_control(repo, **kw):
    (repo / "control.json").write_text(json.dumps({**control(repo), **kw}), encoding="utf-8")


def calls(repo):
    p = repo / "calls.log"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] \
        if p.exists() else []


def write_targets(repo, rows, state=None):
    state = state or (repo / "state")
    state.mkdir(parents=True, exist_ok=True)
    (state / "targets.json").write_text(json.dumps(rows), encoding="utf-8")
    return state


def banked(state):
    p = state / "baseline.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] \
        if p.exists() else []


# --- 1. count_tests: AST, not a regex ---------------------------------------

def test_class_nested_and_async_tests_are_counted(repo, monkeypatch):
    """The regression this function exists for. `^def test_` missed class-nested tests
    entirely and undercounted context_file_audit.py as 0 when it has 110 — an undercount
    feeds the ranking that decides which tool gets worked on next."""
    mod = load(repo, monkeypatch)
    f = repo / "t.py"
    f.write_text(textwrap.dedent('''
        def test_module_level():
            pass

        async def test_async():
            pass

        class TestGroup:
            def test_nested_one(self):
                pass

            def test_nested_two(self):
                pass

            def helper(self):
                pass

        def not_a_test():
            pass
    '''), encoding="utf-8")
    assert mod.count_tests(f) == 4


def test_count_tests_returns_zero_for_unparseable_and_missing_files(repo, monkeypatch):
    """0, not a crash: one malformed test file must not abort the whole target build."""
    mod = load(repo, monkeypatch)
    bad = repo / "bad.py"
    bad.write_text("def test_x(:\n", encoding="utf-8")
    assert mod.count_tests(bad) == 0
    assert mod.count_tests(repo / "nope.py") == 0


# --- 2. selection is deterministic ------------------------------------------

def test_only_tools_with_a_matching_test_file_are_selected(repo, monkeypatch):
    add_tool(repo, "has_tests", tested=True, mutants=5)
    add_tool(repo, "no_tests", tested=False)
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == ["tools/has_tests.py"]


def test_an_icloud_conflict_copy_is_not_a_target(repo, monkeypatch):
    """`<name> 2.py` duplicates are sync artefacts, not tools.

    This repo lives inside an iCloud-synced Documents tree and rapid writes produce them
    (reference_repo_is_inside_icloud_and_makes_conflict_copies). On 2026-09-02 a --targets
    rebuild ran while 33 existed and admitted three of them, including `mutation_sweep 2.py`
    -- a copy of the RUNNER, which SELF_NAME does not catch because it compares against
    `mutation_sweep.py`. The sweep would have spent the night mutating a copy of its own
    runner, and the other two named files that were deleted before the run started.

    Selection is the right place to drop them: a target list is built once and used for
    hours, so a copy admitted here survives long after the duplicate on disk is gone.
    """
    add_tool(repo, "real", tested=True, mutants=5)
    # A conflict copy of a tool, and one of the runner itself.
    (repo / "tools" / "real 2.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tools" / "mutation_sweep 2.py").write_text("X = 1\n", encoding="utf-8")
    mod = load(repo, monkeypatch)
    picked = [r["tool"] for r in mod.build_targets()]
    assert picked == ["tools/real.py"], picked
    assert not any(" 2.py" in t for t in picked)


def test_a_legitimate_filename_containing_a_digit_is_still_a_target(repo, monkeypatch):
    """The exclusion is anchored to ` <digit>.py` at the END. A tool legitimately named
    with a digit must not be swept out with the artefacts."""
    add_tool(repo, "base64_helper", tested=True, mutants=3)
    mod = load(repo, monkeypatch)
    assert "tools/base64_helper.py" in [r["tool"] for r in mod.build_targets()]


def test_the_allowlist_is_not_consulted_at_selection_time_at_all(repo, monkeypatch):
    """SUPERSEDED BEHAVIOUR, kept as a regression. This test used to assert the opposite:
    that a `tools/x.py::mutant-7` entry excluded tools/x.py from the corpus. That was the
    bug. `mutation-allow.json` is keyed per MUTANT and mutation_check.py honours it there
    (counting an allowlisted mutant as `allowlisted`, never as a survivor), so excluding
    at selection time meant justifying ONE mutant deleted the whole tool from measurement
    permanently. All 47 live entries are mutant-scoped; not one is a whole-tool key, so
    there is no case this exclusion was serving."""
    add_tool(repo, "guarded", mutants=9)
    (repo / "tools" / "mutation-allow.json").write_text(
        json.dumps({"tools/guarded.py::f::DROP_CALL::abc": "a written reason"}),
        encoding="utf-8")
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == ["tools/guarded.py"]


def test_an_unreadable_allowlist_cannot_affect_selection(repo, monkeypatch):
    """It is not read here any more, so a corrupt one must be a non-event rather than an
    empty corpus that reads downstream as a clean sweep of nothing."""
    add_tool(repo, "plain", mutants=3)
    (repo / "tools" / "mutation-allow.json").write_text("{not json", encoding="utf-8")
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == ["tools/plain.py"]


def test_the_sweep_refuses_to_target_itself(repo, monkeypatch):
    """The runner executes from mutation_sweep.py. Sweeping it rewrites live source under
    the running process — the hazard mutation_check.py already refuses itself for."""
    (repo / "tools" / "mutation_sweep.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "scripts" / "test_mutation_sweep.py").write_text(
        "def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    set_control(repo, mutants={"tools/mutation_sweep.py": 99})
    mod = load(repo, monkeypatch)
    rows = {r["tool"]: r for r in mod.build_targets()}
    assert rows["tools/mutation_sweep.py"]["mutants"] == -1, \
        "must be recorded as non-auditable, not given a real mutant count"
    assert "tools/mutation_sweep.py" not in mod.counted_tools, \
        "must not even be enumerated by the engine"
    assert rows["tools/mutation_sweep.py"]["h"] is False, \
        "the row is skipped from measurement, but its metadata must still be truthful"


def test_self_exclusion_is_visible_in_the_accounting_not_silently_dropped(repo, monkeypatch,
                                                                         capsys):
    """A dropped row would make `selected` and `auditable` agree while a tool went
    unmeasured — exactly the false-completeness this report is built to prevent."""
    (repo / "tools" / "mutation_sweep.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "scripts" / "test_mutation_sweep.py").write_text(
        "def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    add_tool(repo, "real", mutants=4)
    mod = load(repo, monkeypatch)
    mod.main(["--state-dir", str(repo / "state"), "--targets"])
    out = json.loads(capsys.readouterr().out)
    assert out["selected"] == 2 and out["auditable"] == 1
    assert out["self_excluded"] == ["tools/mutation_sweep.py"]


def test_mutant_counts_come_from_the_engine(repo, monkeypatch):
    """Through the REAL counter, with a number worked out by hand.

    One `if` (IF_FALSE, IF_TRUE), one comparison (NEGATE_CMP), two value returns
    (RETURN_NONE x2) = 5. Naming the tool in control.json here would return the harness's
    number and test nothing (cross-model finding 2026-10-06).
    """
    add_tool(repo, "a", src="def f(x):\n    if x > 1:\n        return True\n    return False\n")
    mod = load(repo, monkeypatch)
    assert mod.build_targets()[0]["mutants"] == 5


def test_a_tool_the_engine_cannot_parse_is_an_engine_error_not_a_self_exclusion(repo,
                                                                               monkeypatch):
    """An engine failure and a deliberate exclusion must not share a sentinel.

    Both were -1, and this test previously PINNED that conflation while its own
    docstring described the harm ("would otherwise call an engine failure a
    self-exclusion"). Split 2026-09-03: SELF_EXCLUDED stays -1, ENGINE_ERROR is -2,
    and `--targets` fails rather than measuring a silently smaller corpus.

    Both still filter out of the run via `mutants > 0`, so no downstream reader was
    silently rebucketed by the new value -- audited at the same time, per the rule
    that a third state needs every reader checked.

    2026-10-06: driven through the REAL engine on a file that will not parse. The
    earlier form fed garbage through a stub `--list` child, which stopped existing.
    """
    add_tool(repo, "a", src="def broken(:\n    return\n")   # not in control["mutants"]
    mod = load(repo, monkeypatch)
    assert mod.build_targets()[0]["mutants"] == mod.ENGINE_ERROR
    assert mod.ENGINE_ERROR != mod.SELF_EXCLUDED


def test_a_deliberate_refusal_is_still_a_self_exclusion(repo, monkeypatch):
    """The other half, and the half the first attempt got wrong.

    mutation_check refuses to mutate itself on purpose and returns no mutant count.
    Classifying on "no count" alone filed that decision as a breakage; the real
    signal is the engine saying it REFUSED. Found by running --targets against the
    live repo, where mutation_check.py appeared as an engine error.
    """
    add_tool(repo, "a")
    mod = load(repo, monkeypatch)

    def refuse(_target):
        raise mod.mutation_check.SelfMutationRefused("refusing to mutate the engine")

    monkeypatch.setattr(mod.mutation_check, "count_mutants", refuse)
    assert mod.build_targets()[0]["mutants"] == mod.SELF_EXCLUDED


def test_enumeration_is_in_process_and_spawns_no_engine_child(repo, monkeypatch):
    """`--targets` must not start a `mutation_check.py --list` process per tool.

    Origin 2026-10-05. One child per tool made a whole-repo scan take ~170s, and each
    child took the tree lock, ran stranded-file recovery and wrote a backup of a REAL
    tool before listing anything. Two tests in this file do that scan on the real repo,
    so every tool that maps this file inherited a 430s baseline against a 300s budget
    and was never measured -- and a child killed at the timeout left a backup behind
    that blocked pytest and cross-model dispatch the next morning.
    """
    src = "def f(x):\n    if x > 1:\n        return True\n    return False\n"
    add_tool(repo, "a", src=src)                      # not in control: the real counter
    mod = load(repo, monkeypatch)

    def no_processes(*_a, **_k):
        raise AssertionError("build_targets spawned a process")

    monkeypatch.setattr(mod.subprocess, "run", no_processes)
    monkeypatch.setattr(mod.subprocess, "Popen", no_processes)
    row = mod.build_targets()[0]
    assert row["mutants"] == mod.mutation_check.count_mutants(repo / "tools" / "a.py")
    assert row["mutants"] > 0, "a tool with a branch in it has something to mutate"
    assert calls(repo) == [], "the engine script must not have been executed at all"


def test_writer_detection_flags_every_write_shape(repo, monkeypatch):
    """`w` drives the blast-radius ranking: a writer that corrupts a real data file
    outranks a hook that misfires."""
    add_tool(repo, "w_open", src="def f(p):\n    open(p, 'w').write('x')\n", mutants=1)
    add_tool(repo, "w_append", src="def f(p):\n    open(p, 'a').write('x')\n", mutants=1)
    add_tool(repo, "w_replace", src="import os\n\n\ndef f(a, b):\n    os.replace(a, b)\n",
             mutants=1)
    add_tool(repo, "w_text", src="def f(p):\n    p.write_text('x')\n", mutants=1)
    add_tool(repo, "r_only", src="def f(p):\n    return p.read_text()\n", mutants=1)
    mod = load(repo, monkeypatch)
    flags = {r["tool"]: r["w"] for r in mod.build_targets()}
    assert flags == {"tools/w_open.py": True, "tools/w_append.py": True,
                     "tools/w_replace.py": True, "tools/w_text.py": True,
                     "tools/r_only.py": False}


def test_a_self_excluded_row_is_recorded_as_a_writer(repo, monkeypatch):
    """A self-excluded row (the sweep itself, a runner dependency) is recorded with w:true
    whatever its text, as at 4a8af8a. The infra-1031 merge of the two row builders had
    started taking w from the writer regex, which flipped conftest_guard.py to w:false
    (Codex and Fable review, 2026-11-01)."""
    (repo / "tools" / "mutation_sweep.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "scripts" / "test_mutation_sweep.py").write_text(
        "def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    mod = load(repo, monkeypatch)
    row = {r["tool"]: r for r in mod.build_targets()}["tools/mutation_sweep.py"]
    assert row["mutants"] == mod.SELF_EXCLUDED
    assert row["w"] is True


def test_the_self_excluded_row_still_reports_its_hook_wiring(repo, monkeypatch):
    """Skipped from measurement is not the same as unknown: the row still feeds the
    accounting, so an inverted flag there is a quiet lie in the target list."""
    (repo / "tools" / "mutation_sweep.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "scripts" / "test_mutation_sweep.py").write_text(
        "def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / ".claude").mkdir()
    # Real settings shape, not a bare substring. The wiring flag is now derived by parsing
    # the settings file (union of project/local/global) instead of grepping its text, so a
    # bare mention no longer counts as wiring -- which was a false-positive source.
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [
            {"hooks": [{"command": "tools/mutation_sweep.py"}]}]}}), encoding="utf-8")
    mod = load(repo, monkeypatch)
    rows = {r["tool"]: r for r in mod.build_targets()}
    assert rows["tools/mutation_sweep.py"]["h"] is True


def test_hooked_flag_tracks_the_settings_file(repo, monkeypatch):
    add_tool(repo, "wired_tool", mutants=1)
    add_tool(repo, "loose_tool", mutants=1)
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [
            {"hooks": [{"command": "tools/wired_tool.py"}]}]}}),
        encoding="utf-8")
    mod = load(repo, monkeypatch)
    flags = {r["tool"]: r["h"] for r in mod.build_targets()}
    assert flags == {"tools/wired_tool.py": True, "tools/loose_tool.py": False}


def test_a_missing_settings_file_leaves_everything_unhooked(repo, monkeypatch):
    add_tool(repo, "a", mutants=1)
    mod = load(repo, monkeypatch)
    assert mod.build_targets()[0]["h"] is False


def test_scheduling_is_cheapest_first_so_a_partial_run_measures_the_most(repo, monkeypatch):
    """SUPERSEDED ORDERING, kept as a regression. This used to sort writers-then-hooked-
    then-most-tested, i.e. blast radius first. That is the right order for a HUMAN work
    list and the wrong one for a scheduler: the report ranks worst-first by survivors on
    its own, and a run is far more often stopped or resumed than finished.

    Cost is mutants x mapped test files, because every mutant re-runs every mapped file.
    Measured 2026-08-26 at ~8s/mutant, so the corpus is ~24h. Under the old order the
    first tools were the giants -- todo_write.py is 541 x 15 = 8115 test-runs, exceeds the
    120-minute cap, and a timeout banks NO information -- so a night could end with a
    handful of timeouts and nothing measured.
    """
    add_tool(repo, "cheap", src="def f(p):\n    return p.read_text()\n", mutants=5)
    add_tool(repo, "huge", src="def f(p):\n    p.write_text('x')\n", mutants=500)
    add_tool(repo, "mid", src="def f(p):\n    p.write_text('x')\n", mutants=50)
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == [
        "tools/cheap.py", "tools/mid.py", "tools/huge.py"]


def test_cost_counts_test_files_not_just_mutants(repo, monkeypatch):
    """A 40-mutant tool mapped to 10 files costs more than a 100-mutant tool mapped to 1.
    Sorting on mutants alone would schedule the expensive one first and mis-spend the run."""
    add_tool(repo, "many_files", mutants=40)
    for i in range(9):
        (repo / "tests" / "scripts" / f"test_extra_{i}.py").write_text(
            "import many_files\n\n\ndef test_a():\n    assert 1 == 1\n", encoding="utf-8")
    add_tool(repo, "one_file", mutants=100)
    mod = load(repo, monkeypatch)
    rows = mod.build_targets()
    assert rows[0]["tool"] == "tools/one_file.py", "100x1 is cheaper than 40x10"
    assert rows[1]["test_files"] == 10


def test_the_target_row_records_how_many_test_files_grade_it(repo, monkeypatch):
    """Recorded so the cost is auditable from targets.json rather than recomputed."""
    add_tool(repo, "a", mutants=3)
    mod = load(repo, monkeypatch)
    assert mod.build_targets()[0]["test_files"] == 1


# --- 3. --targets runs no mutations -----------------------------------------

def test_targets_mode_enumerates_but_never_mutates(repo, monkeypatch, capsys):
    """`--targets` is the safe command: it is what you run to look before leaping."""
    add_tool(repo, "a", mutants=4)
    add_tool(repo, "b", mutants=6)
    mod = load(repo, monkeypatch)
    rc = mod.main(["--state-dir", str(repo / "state"), "--targets"])
    out = json.loads(capsys.readouterr().out)

    assert rc == 0
    assert out["mutants"] == 10 and out["auditable"] == 2
    assert (repo / "state" / "targets.json").exists()
    assert calls(repo) == [], \
        "--targets must only enumerate, in-process; any engine call here could mutate the tree"
    assert not (repo / "state" / "baseline.jsonl").exists()


def test_targets_mode_creates_a_missing_state_dir(repo, monkeypatch, capsys):
    add_tool(repo, "a", mutants=1)
    mod = load(repo, monkeypatch)
    mod.main(["--state-dir", str(repo / "deep" / "nested"), "--targets"])
    capsys.readouterr()
    assert (repo / "deep" / "nested" / "targets.json").exists()


def test_targets_refuses_while_another_run_owns_the_tree(repo, monkeypatch, capsys):
    """A target list counted from a tree that is mid-mutation records a MUTANT's shape.

    The per-tool `--list` child used to queue on the tree lock, so `--targets` could not
    read a file another run was rewriting. Enumerating in-process must keep that property
    rather than lose it as a side effect of getting faster.
    """
    add_tool(repo, "a", mutants=4)
    mod = load(repo, monkeypatch)
    monkeypatch.delenv("MUTATION_TREE_LOCK_HELD", raising=False)   # see two tests below
    monkeypatch.setattr(mod.mutation_check, "acquire_run_lock",
                        lambda *a, **k: (False, "pid=4242 since=2026-10-06T06:00:00"))
    rc = mod.main(["--state-dir", str(repo / "state"), "--targets"])
    assert rc == 1
    assert "pid=4242" in capsys.readouterr().err
    assert not (repo / "state" / "targets.json").exists(), \
        "must not write a target list it refused to build"


def test_targets_releases_the_tree_lock_when_it_is_done(repo, monkeypatch, capsys):
    """Holding it past the scan would refuse the sweep this command exists to set up."""
    add_tool(repo, "a", mutants=4)
    mod = load(repo, monkeypatch)
    monkeypatch.delenv("MUTATION_TREE_LOCK_HELD", raising=False)
    events = []
    monkeypatch.setattr(mod.mutation_check, "acquire_run_lock",
                        lambda *a, **k: (events.append("acquire"), (True, ""))[1])
    monkeypatch.setattr(mod.mutation_check, "release_run_lock",
                        lambda: events.append("release"))
    assert mod.main(["--state-dir", str(repo / "state"), "--targets"]) == 0
    capsys.readouterr()
    assert events == ["acquire", "release"]


def test_targets_started_by_a_test_of_a_live_run_is_not_refused_by_that_run(
        repo, monkeypatch, capsys):
    """A `--targets` started by a test that a mutation run is executing sits UNDER that
    run's lock. Refusing there is the run blocking itself: it turned this tool's own
    baseline red in 15s on 2026-10-06, and then failed its isolation pass the same way.

    The holder says so with MUTATION_TREE_LOCK_HELD, and --targets, which only reads,
    is the one caller that honours it. The lock itself is not consulted.
    """
    add_tool(repo, "a", mutants=4)
    mod = load(repo, monkeypatch)
    monkeypatch.setenv("MUTATION_TREE_LOCK_HELD", "1")

    def must_not_be_asked(*_a, **_k):
        raise AssertionError("consulted the tree lock from under a run that holds it")

    monkeypatch.setattr(mod.mutation_check, "acquire_run_lock", must_not_be_asked)
    monkeypatch.setattr(mod.mutation_check, "release_run_lock", must_not_be_asked)
    assert mod.main(["--state-dir", str(repo / "state"), "--targets"]) == 0
    capsys.readouterr()
    assert (repo / "state" / "targets.json").exists()


# --- 4. run_sweep: an unmeasured tool is never recorded as clean -------------

def test_no_target_list_is_an_error_not_an_empty_clean_sweep(repo, monkeypatch, capsys):
    mod = load(repo, monkeypatch)
    state = repo / "state"
    state.mkdir()
    rc = mod.run_sweep(state)
    assert rc == 1
    assert "--targets" in capsys.readouterr().err
    assert not (state / "baseline.jsonl").exists()


def test_a_baseline_red_record_names_the_test_that_failed(repo, monkeypatch, capsys):
    """error_tests is every MAPPED file; failed_tests is the one that died. Five nights of
    baseline_red (2026-09-18..23) were undiagnosable because only the first was kept."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 2, "mutants": 10}])
    set_control(repo, results={"tools/a.py": {
        "status": "error", "code": "baseline_red", "_rc": 1,
        "tests": ["tests/scripts/test_a.py", "tests/scripts/test_b.py"],
        "failed_tests": ["tests/scripts/test_b.py::test_dies"],
        "output_tail": "E   assert False"}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    log = capsys.readouterr().out

    r = banked(state)[0]
    assert r["failed_tests"] == ["tests/scripts/test_b.py::test_dies"]
    assert "assert False" in r["output_tail"]
    assert "first_failed=tests/scripts/test_b.py::test_dies" in log


def test_each_measured_tool_banks_one_record_with_its_result(repo, monkeypatch, capsys):
    state = write_targets(repo, [{"tool": "tools/a.py", "w": True, "h": False,
                                  "tests": 3, "mutants": 10}])
    set_control(repo, results={"tools/a.py": {"status": "survivors", "killed": 7,
                                              "survived": 3, "weak_kill_count": 2,
                                              "isolation_failures": [],
                                              "survivors": ["m1", "m2", "m3"]}})
    mod = load(repo, monkeypatch)
    assert mod.run_sweep(state) == 0
    capsys.readouterr()

    rows = banked(state)
    assert len(rows) == 1
    r = rows[0]
    assert r["tool"] == "tools/a.py" and r["status"] == "survivors"
    assert r["survived"] == 3 and r["killed"] == 7 and r["weak"] == 2
    assert r["mutants"] == 10 and r["tests"] == 3 and r["w"] is True
    assert r["survivors"] == ["m1", "m2", "m3"]
    assert isinstance(r["elapsed"], float)


def test_tools_with_no_mutants_are_never_run(repo, monkeypatch, capsys):
    """A -1 row is a self-exclusion and a 0 row has nothing to mutate; handing either to
    the engine wastes a slot and banks a meaningless record."""
    state = write_targets(repo, [
        {"tool": "tools/skip_neg.py", "w": False, "h": False, "tests": 1, "mutants": -1},
        {"tool": "tools/skip_zero.py", "w": False, "h": False, "tests": 1, "mutants": 0},
        {"tool": "tools/run_me.py", "w": False, "h": False, "tests": 1, "mutants": 2}])
    set_control(repo, results={"tools/run_me.py": {"status": "clean", "killed": 2,
                                                   "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    assert [c["target"] for c in calls(repo)] == ["tools/run_me.py"]
    assert [r["tool"] for r in banked(state)] == ["tools/run_me.py"]


def test_a_timeout_is_recorded_as_unaudited_not_as_zero_survivors(repo, monkeypatch, capsys):
    """The whole point of the status field. A tool that never finished has NO result;
    recording it as 0 survivors would promote silence into evidence."""
    state = write_targets(repo, [{"tool": "tools/slow.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 5}])
    set_control(repo, sleep={"tools/slow.py": 30},
                results={"tools/slow.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.TOOL_TIMEOUT = 1
    mod.run_sweep(state)
    capsys.readouterr()

    r = banked(state)[0]
    assert r["status"] == "UNAUDITED_TIMEOUT"
    assert r.get("survived") is None, "a timeout must not carry a survivor count"
    assert "NOT clean" in r["note"]


def test_unparseable_engine_output_is_recorded_as_unaudited_with_the_evidence(
        repo, monkeypatch, capsys):
    """Keeping stdout/stderr is what makes an unattended failure diagnosable the next
    morning instead of just absent."""
    state = write_targets(repo, [{"tool": "tools/boom.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 5}])
    set_control(repo, run_garbage="Traceback: the engine died")
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()

    r = banked(state)[0]
    assert r["status"] == "UNAUDITED_ERROR"
    assert r.get("survived") is None
    assert "the engine died" in r["stdout"]
    assert r["error"]


# --- 5. resume must not lose or redo work -----------------------------------

def test_banked_tools_are_skipped_on_resume(repo, monkeypatch, capsys):
    state = write_targets(repo, [
        {"tool": "tools/done.py", "w": False, "h": False, "tests": 1, "mutants": 3},
        {"tool": "tools/todo.py", "w": False, "h": False, "tests": 1, "mutants": 3}])
    (state / "baseline.jsonl").write_text(
        json.dumps({"tool": "tools/done.py", "status": "clean", "survived": 0}) + "\n",
        encoding="utf-8")
    set_control(repo, results={"tools/todo.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    assert [c["target"] for c in calls(repo)] == ["tools/todo.py"]


def test_resume_appends_and_never_truncates_the_state_file(repo, monkeypatch, capsys):
    """A 5-hour unattended run that loses its history to a reboot is not resumable,
    whatever the docstring says."""
    state = write_targets(repo, [
        {"tool": "tools/done.py", "w": False, "h": False, "tests": 1, "mutants": 3},
        {"tool": "tools/todo.py", "w": False, "h": False, "tests": 1, "mutants": 3}])
    (state / "baseline.jsonl").write_text(
        json.dumps({"tool": "tools/done.py", "status": "clean", "survived": 0}) + "\n",
        encoding="utf-8")
    set_control(repo, results={"tools/todo.py": {"status": "survivors", "survived": 2}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    assert [r["tool"] for r in banked(state)] == ["tools/done.py", "tools/todo.py"]


def test_blank_lines_in_the_state_file_do_not_break_resume(repo, monkeypatch, capsys):
    """A run killed mid-write leaves ragged output; resume must survive its own crash."""
    state = write_targets(repo, [{"tool": "tools/todo.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    (state / "baseline.jsonl").write_text("\n\n", encoding="utf-8")
    set_control(repo, results={"tools/todo.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    assert mod.run_sweep(state) == 0
    capsys.readouterr()
    assert [c["target"] for c in calls(repo)] == ["tools/todo.py"]


# --- 6. the child environment -----------------------------------------------

def test_the_engine_is_run_with_isolation_and_utf8(repo, monkeypatch, capsys):
    """PYTHONIOENCODING is mandatory — every tools/*.py crashes on Unicode without it,
    and unattended that surfaces as a red baseline recorded as a finding. --isolation is
    what catches a test file that only passes inside the suite."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    set_control(repo, results={"tools/a.py": {"status": "clean", "survived": 0}})
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    c = calls(repo)[0]
    assert c["encoding"] == "utf-8"
    assert "--isolation" in c["argv"] and "--json" in c["argv"]


def test_the_sweep_outwaits_its_mutation_check_childs_stop(repo, monkeypatch, capsys):
    """Fable F1 on S4: the sweep's child is a runner too (mutation_check -> pytest, pytest
    in its own session). The sweep's stop grace must exceed the child's grace plus its
    drain, or the sweep SIGKILLs mutation_check before mutation_check SIGKILLs its pytest."""
    import json as _json
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    mod = load(repo, monkeypatch)
    seen = []

    def capture(cmd, env, timeout, cwd=None, **kw):
        seen.append(kw)
        return subprocess.CompletedProcess(cmd, 0, _json.dumps(
            {"status": "clean", "survived": 0, "killed": 3}), "")

    monkeypatch.setattr(mod.mutation_check, "_run_reaping_descendants", capture)
    mod.run_sweep(state)
    capsys.readouterr()
    mc = mod.mutation_check
    assert seen, "the sweep never ran its child through the runner"
    floor = mc.STOP_GRACE + getattr(mc, "STOP_DRAIN", 10)
    assert seen[0].get("stop_grace", mc.STOP_GRACE) > floor, seen[0]


def test_a_nonzero_engine_exit_is_still_banked_with_its_result(repo, monkeypatch, capsys):
    """mutation_check exits nonzero when survivors exist. That is the normal case for an
    unmeasured corpus, not an error — treating it as one would bank nothing at all."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 4}])
    set_control(repo, results={"tools/a.py": {"status": "survivors", "survived": 4,
                                              "killed": 0, "_rc": 2}})
    mod = load(repo, monkeypatch)
    assert mod.run_sweep(state) == 0
    capsys.readouterr()
    r = banked(state)[0]
    assert r["rc"] == 2 and r["survived"] == 4 and r["status"] == "survivors"


# --- 7. the exit code and the default command -------------------------------
#
# Both of these started as surviving mutants, and both are the kind that only bite
# unattended. `if args.targets:` forced true turns the bare command -- the one the
# runbook tells you to run -- into a silent no-op that re-enumerates and measures
# nothing. Dropping the return value hands sys.exit(None), which is exit 0: a failed
# 5-hour run that reports success to whatever launched it.

def test_the_bare_command_runs_the_sweep_rather_than_rebuilding_targets(repo, monkeypatch,
                                                                        capsys):
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    set_control(repo, results={"tools/a.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    rc = mod.main(["--state-dir", str(state)])
    capsys.readouterr()
    assert rc == 0
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"], \
        "no --targets means MEASURE; re-enumerating instead measures nothing"
    assert banked(state), "a bare run must bank results"


def test_a_failed_sweep_exits_nonzero(repo, monkeypatch, capsys):
    """sys.exit(None) is exit 0. An unattended failure that reports success is worse
    than one that reports nothing."""
    mod = load(repo, monkeypatch)
    (repo / "state").mkdir()
    rc = mod.main(["--state-dir", str(repo / "state")])
    capsys.readouterr()
    assert rc == 1


# --- 8. the log is the only observability an unattended run has -------------
#
# There is no UI. The runbook's "check on it" step is `tail -5 sweep.log`, so these
# three lines ARE the progress bar, the resume receipt, and the did-it-finish signal.
# Each was a surviving mutant: all three could be deleted with the suite green.

def test_the_start_line_reports_how_much_is_left_and_how_much_resumed(repo, monkeypatch,
                                                                     capsys):
    state = write_targets(repo, [
        {"tool": "tools/done.py", "w": False, "h": False, "tests": 1, "mutants": 3},
        {"tool": "tools/todo.py", "w": False, "h": False, "tests": 1, "mutants": 3}])
    (state / "baseline.jsonl").write_text(
        json.dumps({"tool": "tools/done.py", "status": "clean"}) + "\n", encoding="utf-8")
    set_control(repo, results={"tools/todo.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    out = capsys.readouterr().out
    assert "1 tools to measure (1 already banked, 0 wired and skipped)" in out


def test_each_tool_reports_its_verdict_as_it_lands(repo, monkeypatch, capsys):
    """Per tool, not just at the end: a run killed at hour four must still have told you
    what it learned in hours one through three."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 10}])
    set_control(repo, results={"tools/a.py": {"status": "survivors", "survived": 4,
                                              "killed": 6}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    out = capsys.readouterr().out
    assert "[1/1] tools/a.py: status=survivors survived=4 of 10" in out


def test_a_finished_sweep_says_so(repo, monkeypatch, capsys):
    """Without this line a completed run and a killed one look identical in the log,
    and the difference is whether the remaining tools are unmeasured or clean."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    set_control(repo, results={"tools/a.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    assert "SWEEP COMPLETE" in capsys.readouterr().out


# --- 10. the 2026-08-26 contamination, in both directions -------------------
#
# One timeout produced 41 consecutive FALSE `isolation_failed` findings, and separately
# hid a real tool mutated on disk for two hours. Both halves are regressions now.

def test_a_justified_allowlist_entry_does_not_delete_the_tool_from_the_corpus(repo,
                                                                              monkeypatch):
    """mutation-allow.json is keyed per MUTANT and mutation_check honours it that way.
    Excluding the whole TOOL meant justifying one mutant silently removed it from
    measurement forever -- it had removed check_public_pii.py, the always-on hook keeping
    real names out of a PUBLIC repo, plus 8 others. Doing the right thing must not delete
    the measurement."""
    add_tool(repo, "guarded", mutants=40)
    (repo / "tools" / "mutation-allow.json").write_text(
        json.dumps({"tools/guarded.py::f::DROP_CALL::abc123": "justified, see incident"}),
        encoding="utf-8")
    mod = load(repo, monkeypatch)
    rows = {r["tool"]: r for r in mod.build_targets()}
    assert "tools/guarded.py" in rows, "an allowlisted MUTANT must not exclude the TOOL"
    assert rows["tools/guarded.py"]["mutants"] == 40


def test_a_timed_out_tool_is_restored_before_the_next_one_starts(repo, monkeypatch, capsys):
    """subprocess.run(timeout=) kills with SIGKILL, which no handler can catch -- so the
    SIGTERM/SIGINT/SIGHUP restore does NOT cover this path. A file left mutated here
    contaminates every measurement after it: on 2026-08-26 conftest then refused every
    later --isolation run and 41 tools were recorded as isolation_failed."""
    state = write_targets(repo, [
        {"tool": "tools/slow.py", "w": True, "h": False, "tests": 1, "mutants": 5},
        {"tool": "tools/next.py", "w": False, "h": False, "tests": 1, "mutants": 2}])
    target = repo / "tools" / "slow.py"
    target.write_text("PRISTINE = 1\n", encoding="utf-8")
    # Backups live in a cache store outside the working tree since 2026-09-01 (iCloud was
    # making conflict copies of a file rewritten dozens of times per second). Plant it
    # through the SAME function repair_stranded reads, or the wreckage is invisible.
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(repo / "_bakstore"))
    import conftest_guard as _g
    backup = _g.backup_path(target)
    backup.parent.mkdir(parents=True, exist_ok=True)

    # exactly the wreckage SIGKILL leaves: target mutated, backup stranded
    def strand():
        backup.write_text("PRISTINE = 1\n", encoding="utf-8")
        target.write_text("MUTATED = 999\n", encoding="utf-8")
    strand()

    set_control(repo, sleep={"tools/slow.py": 30},
                results={"tools/next.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.TOOL_TIMEOUT = 1
    mod.run_sweep(state)
    out = capsys.readouterr().out

    assert target.read_text(encoding="utf-8") == "PRISTINE = 1\n", \
        "the timed-out target must be restored, not left mutated for the rest of the run"
    assert not backup.exists(), "the stranded backup must be cleared"
    assert "REPAIRED" in out, "a silent repair hides that the run was ever contaminated"
    assert banked(state)[0]["repaired"]


def test_the_repair_is_recorded_not_silent(repo, monkeypatch, capsys):
    """An unattended run that quietly fixes itself teaches you the timeout is harmless."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 2}])
    (repo / "tools" / "a.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(repo / "_bakstore"))
    import conftest_guard as _g
    _b = _g.backup_path(repo / "tools" / "a.py")
    _b.parent.mkdir(parents=True, exist_ok=True)
    _b.write_text("X = 1\n", encoding="utf-8")
    set_control(repo, results={"tools/a.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    assert "restored tools/a.py" in banked(state)[0]["repaired"]


def test_a_clean_tool_records_no_repair(repo, monkeypatch, capsys):
    """The field must mean something: present only when wreckage was actually found."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 2}])
    set_control(repo, results={"tools/a.py": {"status": "clean", "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    assert "repaired" not in banked(state)[0]


def test_the_timeout_cap_covers_the_slowest_known_tool(repo, monkeypatch):
    """pipe_write.py needs 68 minutes and was lost at 45. A cap below it is a cap that
    loses the highest-blast-radius writer in the corpus every single run."""
    mod = load(repo, monkeypatch)
    assert mod.TOOL_TIMEOUT >= 68 * 60


# --- 12. selection must not restate a rule that lives elsewhere -------------
#
# The sweep runs `mutation_check.py <tool>` with NO --tests, so mutation_check's
# map_tests() is what actually decides which tests grade the mutants. Selection used to
# require the exact name tests/scripts/test_<stem>.py, so the two disagreed and 24 tools
# with real tests under other names were dropped as "untested" -- among them
# todo_write.py, which mutates the real data/job-todos.md and has THREE test files.
# Coverage was reported as 76 of 76 while it was really 76 of 145.

def test_a_tool_tested_under_a_prefixed_name_is_selected(repo, monkeypatch):
    """The todo_write.py case: test_todo_write_roundtrip.py and friends exist, but
    test_todo_write.py does not. Note map_tests matches on file CONTENT, not on the
    filename -- only the exact test_<stem>.py is matched by name -- so the covering file
    has to actually mention the module, as a real one does by importing it."""
    (repo / "tools" / "widget.py").write_text("def f(n):\n    return n + 1\n",
                                              encoding="utf-8")
    (repo / "tests" / "scripts" / "test_widget_roundtrip.py").write_text(
        "import widget\n\n\ndef test_a():\n    assert widget.f(1) == 2\n",
        encoding="utf-8")
    set_control(repo, mutants={"tools/widget.py": 12})
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == ["tools/widget.py"]


def test_a_tool_covered_only_by_reference_is_selected(repo, monkeypatch):
    """A test file that drives the tool without being named after it still covers it."""
    (repo / "tools" / "widget.py").write_text("def f(n):\n    return n + 1\n",
                                              encoding="utf-8")
    (repo / "tests" / "scripts" / "test_something_else.py").write_text(
        "import widget\n\n\ndef test_a():\n    assert widget.f(1) == 2\n",
        encoding="utf-8")
    set_control(repo, mutants={"tools/widget.py": 5})
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == ["tools/widget.py"]


def test_a_tool_with_no_test_presence_is_still_excluded(repo, monkeypatch):
    """The gate must still be a gate: broader is not the same as absent."""
    (repo / "tools" / "orphan.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == []


def test_the_test_count_sums_every_mapped_file(repo, monkeypatch):
    """The count feeds the worst-first ranking. Counting one file of three understates
    how much coverage a tool already has and mis-sorts the work list."""
    (repo / "tools" / "widget.py").write_text("def f(n):\n    return n + 1\n",
                                              encoding="utf-8")
    for name, n in (("test_widget.py", 2), ("test_widget_extra.py", 3)):
        (repo / "tests" / "scripts" / name).write_text(
            "import widget\n\n\n" + "".join(
                f"def test_{i}():\n    assert widget.f({i}) == {i + 1}\n\n\n"
                for i in range(n)), encoding="utf-8")
    set_control(repo, mutants={"tools/widget.py": 7})
    mod = load(repo, monkeypatch)
    assert mod.build_targets()[0]["tests"] == 5


def test_selection_agrees_with_mutation_check_on_the_real_repo(repo, monkeypatch):
    """SINGLE SOURCE OF TRUTH guard, per CLAUDE.md: when the same domain rule appears in a
    second tool, it gets one implementation plus a cross-tool parity test. Selection and
    measurement disagreeing is not hypothetical here -- it is the bug this section exists
    for, and a reimplementation would pass every test above while silently diverging."""
    import sys
    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import mutation_check as mc

    mod = load(REPO_ROOT, monkeypatch)
    selected = {r["tool"] for r in mod.build_targets()}
    expected = {f"tools/{p.name}" for p in sorted((REPO_ROOT / "tools").glob("*.py"))
                if mc.map_tests(p, REPO_ROOT)}
    assert selected == expected, (
        "build_targets must select exactly what mutation_check.map_tests covers; "
        f"only in selection: {selected - expected}; only in map_tests: {expected - selected}")


# --- 13. the real tool, end to end -------------------------------------------

def test_the_real_tool_reports_its_own_self_exclusion(tmp_path):
    """Guards the wiring, not just the function: run the shipped file as the runbook
    documents and confirm mutation_sweep.py is named as non-auditable."""
    r = subprocess.run(
        [sys.executable, str(TOOL), "--targets", "--state-dir", str(tmp_path)],
        capture_output=True, text=True, cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert "tools/mutation_sweep.py" in out["self_excluded"]
    assert "tools/mutation_check.py" in out["self_excluded"]
    assert out["selected"] - len(out["self_excluded"]) == out["auditable"]


# --- 14. quiescing the scheduled jobs for the duration -----------------------
#
# The sweep mutates one tools/*.py at a time. launchd jobs shell into those same files
# every 15 minutes, so an unattended overnight run executes mutants against real Gmail
# and real data files. tests/conftest.py cannot help: it guards pytest, not launchd.
# These tests are all about the RESTORE, because turning jobs off is the easy half.

class SpyQuiesce:
    """Stands in for the job_quiesce module on the loaded sweep."""

    def __init__(self, fail_restore=False):
        self.events = []
        self.fail_restore = fail_restore
        self.DEFAULT_MARKER = Path("marker.json")

    def quiesce(self, repo_root, marker, runner=None):
        self.events.append("quiesce")
        return {"quiesced": ["com.nickmagnuson.jobsearch.gmail-fetch"],
                "failed": [], "notes": []}

    def restore(self, repo_root, marker, runner=None):
        self.events.append("restore")
        failed = ["com.nickmagnuson.jobsearch.gmail-fetch"] if self.fail_restore else []
        return {"restored": [] if failed else ["com.nickmagnuson.jobsearch.gmail-fetch"],
                "failed": failed, "notes": []}


def _one_tool_state(repo):
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    set_control(repo, results={"tools/a.py": {"status": "clean", "survived": 0,
                                              "killed": 3}})
    return state


def test_the_scheduled_jobs_are_quiesced_before_the_first_tool_is_mutated(
        repo, monkeypatch, capsys):
    """After the first mutation lands on disk is too late: a 900s job can fire in the
    seconds between. Ordering is asserted against the engine's own call log rather than
    by patching subprocess -- `mod.subprocess` IS the stdlib module, and replacing its
    `run` breaks pytest itself."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    seen = {}

    def record(repo_root, marker, runner=None):
        seen["engine_had_run"] = (repo / "calls.log").exists()
        return {"quiesced": [], "failed": [], "notes": []}

    monkeypatch.setattr(spy, "quiesce", record)
    monkeypatch.setattr(mod, "job_quiesce", spy)
    mod.run_sweep(state)
    capsys.readouterr()

    assert seen["engine_had_run"] is False, "a tool was mutated before the jobs went down"
    assert calls(repo), "the engine must still have run afterwards"


def test_the_jobs_are_restored_when_the_sweep_finishes(repo, monkeypatch, capsys):
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(mod, "job_quiesce", spy)
    mod.run_sweep(state)
    capsys.readouterr()
    assert spy.events == ["quiesce", "restore"]


def test_the_jobs_are_restored_even_when_the_sweep_blows_up_mid_run(
        repo, monkeypatch, capsys):
    """The whole risk of this feature. A sweep that dies between the two calls leaves
    Nick's mail fetch silently off, so the restore cannot sit on the happy path."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(mod, "job_quiesce", spy)

    def boom(_tool):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(mod, "repair_stranded", boom)
    with pytest.raises(RuntimeError):
        mod.run_sweep(state)
    capsys.readouterr()
    assert "restore" in spy.events


def test_a_failed_restore_is_printed_loudly_rather_than_returned_quietly(
        repo, monkeypatch, capsys):
    """Exit status belongs to the measurement. A job left down is a separate debt and
    has to be visible in the log the next morning."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    monkeypatch.setattr(mod, "job_quiesce", SpyQuiesce(fail_restore=True))
    mod.run_sweep(state)
    out = capsys.readouterr().out
    assert "gmail-fetch" in out
    assert "STILL DOWN" in out.upper()


def test_a_terminating_signal_restores_the_jobs_before_dying(repo, monkeypatch, capsys):
    """launchd SIGTERMs a job it wants gone, and Nick may ctrl-C the run. Neither unwinds
    a `finally` on its own, so without a handler the jobs stay down until the next sweep.

    The handler is fired MID-RUN, which is the only moment it matters: invoked after the
    sweep has already returned it is correctly a no-op, because the restore is
    once-only and the `finally` has already paid the debt."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(mod, "job_quiesce", spy)
    installed = {}
    monkeypatch.setattr(mod.signal, "signal",
                        lambda sig, handler: installed.setdefault(sig, handler))

    def sigterm_arrives(_tool):
        installed[mod.signal.SIGTERM](mod.signal.SIGTERM, None)

    monkeypatch.setattr(mod, "repair_stranded", sigterm_arrives)
    with pytest.raises(SystemExit) as exc:
        mod.run_sweep(state)
    capsys.readouterr()

    assert mod.signal.SIGINT in installed, "ctrl-C must be handled too"
    assert exc.value.code == 128 + int(mod.signal.SIGTERM)
    assert spy.events == ["quiesce", "restore"]


def test_the_restore_is_paid_once_not_once_per_exit_path(repo, monkeypatch, capsys):
    """A signal handler AND a `finally` both run on a signalled exit. Bootstrapping a
    job twice is not harmless -- the second call fails, which would report a healthy
    restore as a failed one."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(mod, "job_quiesce", spy)
    installed = {}
    monkeypatch.setattr(mod.signal, "signal",
                        lambda sig, handler: installed.setdefault(sig, handler))
    monkeypatch.setattr(mod, "repair_stranded",
                        lambda _t: installed[mod.signal.SIGTERM](mod.signal.SIGTERM, None))
    with pytest.raises(SystemExit):
        mod.run_sweep(state)
    capsys.readouterr()
    assert spy.events.count("restore") == 1


def test_the_log_records_what_was_quiesced_and_restored_even_on_success(
        repo, monkeypatch, capsys):
    """A clean run that prints nothing leaves no evidence the jobs ever went down. The
    morning read of an unattended 10-hour log has to show the takedown AND the restore,
    or 'did it protect the run?' is unanswerable after the fact."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    monkeypatch.setattr(mod, "job_quiesce", SpyQuiesce())
    mod.run_sweep(state)
    out = capsys.readouterr().out

    assert "quiesce" in out.lower() and "restore" in out.lower()
    assert "gmail-fetch" in out, "the log must name the jobs, not just count them"


def test_a_quiesce_that_took_nothing_down_says_so_rather_than_going_quiet(
        repo, monkeypatch, capsys):
    """Zero jobs quiesced means launchctl was unreachable or nothing was loaded. Both are
    worth seeing: the run went ahead unprotected."""
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(spy, "quiesce",
                        lambda *a, **k: {"quiesced": [], "failed": [], "notes": []})
    monkeypatch.setattr(spy, "restore",
                        lambda *a, **k: {"restored": [], "failed": [], "notes": []})
    monkeypatch.setattr(mod, "job_quiesce", spy)
    mod.run_sweep(state)
    out = capsys.readouterr().out
    assert "no launchd jobs" in out.lower()


def test_the_quiesce_module_is_self_excluded_like_the_runner_itself(repo, monkeypatch):
    """job_quiesce.py is the sweep's own restore path and must never be a target.

    The parent process holds it in sys.modules for the whole run, so mutating it on disk
    is harmless WHILE the run is alive. The hazard is the next run: a SIGKILL mid-mutation
    leaves a mutated job_quiesce.py on disk, and the following sweep imports it AT STARTUP
    and uses it to restore the launchd jobs the previous run stranded. A mutated restorer
    deciding whether Nick's mail fetch comes back is the one failure this module exists to
    prevent.

    Recorded as mutants:-1 rather than dropped, matching how mutation_sweep and
    mutation_check name themselves - the selected-vs-auditable accounting still has to add
    up, and it stays measurable by running mutation_check.py on it directly.
    """
    # mutants=5 matters: without it the stub engine returns unparseable output and the
    # row is -1 anyway, so the test would pass whether the exclusion existed or not.
    add_tool(repo, "job_quiesce", mutants=5)
    mod = load(repo, monkeypatch)
    rows = {r["tool"]: r for r in mod.build_targets()}
    assert "tools/job_quiesce.py" in rows, "must be recorded, not silently dropped"
    assert rows["tools/job_quiesce.py"]["mutants"] == -1


# --- 15. fields the record used to drop -------------------------------------

def test_a_recovery_done_by_mutation_check_reaches_the_banked_record(
        repo, monkeypatch, capsys):
    """`repaired` only sees wreckage left AFTER a tool finishes. mutation_check recovers a
    previous crash's wreckage at ITS OWN startup, so that path left `repaired: None` and
    the run read as pristine -- an unattended sweep that quietly fixes itself teaches you
    the crash was harmless. Verified by hand 2026-09-01: real stranded wreckage was
    repaired correctly and the banked row said nothing about it."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 2}])
    set_control(repo, results={"tools/a.py": {
        "status": "clean", "killed": 2, "survived": 0,
        "recovered_stranded_file": "restored a file stranded by a previous crashed run"}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    assert banked(state)[0]["recovered_stranded_file"] == \
        "restored a file stranded by a previous crashed run"


def test_a_conftest_refusal_reaches_the_banked_record(repo, monkeypatch, capsys):
    """The omission that made the 2026-08-31 diagnosis hard: the row carried
    `status: isolation_unmeasured` while `isolation_refused` was absent, so the record
    contradicted itself and could not say WHICH file caused the refusal."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 2}])
    set_control(repo, results={"tools/a.py": {
        "status": "isolation_unmeasured", "killed": 2, "survived": 0,
        "isolation_failures": [], "isolation_refused": ["tests/scripts/test_a.py"]}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    row = banked(state)[0]
    assert row["isolation_refused"] == ["tests/scripts/test_a.py"], \
        "a refusal must name what refused, or the status cannot be explained"
    assert row["status"] == "isolation_unmeasured"


def test_what_timed_out_reaches_the_banked_record(repo, monkeypatch, capsys):
    """Third time for the same omission (2026-10-06). The checker gained two ways to say
    "not measured" -- a test file that hangs alone, a mutant whose tests ran out of time --
    and the row copied neither, so it could read `isolation_unmeasured` or
    `mutants_timed_out` with no file and no count attached."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 9}])
    set_control(repo, results={"tools/a.py": {
        "status": "isolation_unmeasured", "killed": 5, "survived": 0, "timed_out": 4,
        "isolation_failures": [], "isolation_timed_out": ["tests/scripts/test_a.py"]}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    printed = capsys.readouterr().out
    row = banked(state)[0]
    assert row["isolation_timed_out"] == ["tests/scripts/test_a.py"]
    assert row["timed_out"] == 4
    assert "timed_out=4" in printed, "the night's log must show it without opening the file"


def test_a_run_with_no_timeouts_does_not_print_one(repo, monkeypatch, capsys):
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 2}])
    set_control(repo, results={"tools/a.py": {"status": "ok", "killed": 2, "survived": 0,
                                              "timed_out": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    assert "timed_out" not in capsys.readouterr().out


def test_the_backup_path_module_is_self_excluded_too(repo, monkeypatch):
    """conftest_guard.py computes WHERE backups are written and DELETES orphaned ones, so
    it cannot be a target.

    mutation_check calls prune_orphans() and then backup_path() on every run. Pruning is
    safe only because source_of() correctly resolves a backup to its source -- a mutant
    there makes LIVE backups look orphaned and they are deleted, destroying the only copy
    of the unmutated source for whatever tool is in flight. A mutated backup_path() writes
    the backup somewhere the restore will not look. Both are unattended-overnight data
    loss, not a bad measurement.

    Same treatment and same reason as job_quiesce.py: recorded as mutants:-1 so the
    accounting still names it, and still measurable by running mutation_check.py on it
    directly with no sweep in flight.
    """
    add_tool(repo, "conftest_guard", mutants=7)
    mod = load(repo, monkeypatch)
    rows = {r["tool"]: r for r in mod.build_targets()}
    assert "tools/conftest_guard.py" in rows, "must be recorded, not silently dropped"
    assert rows["tools/conftest_guard.py"]["mutants"] == -1


# =============================================================================
# 2026-09-03: an engine error is not a successful sweep.
#
# Two fail-open paths, both found by cross-model review after a night in which 23
# of 118 tools returned no verdict and the run still reported success:
#
#   1. build_targets() ignored the child's return code and turned any unparseable
#      stdout into `mutants = -1`, which is the SAME marker used for deliberate
#      self-exclusion. A tool the engine could not analyse was therefore filed as
#      one the engine was told to skip, and dropped from the work list silently.
#   2. run_sweep banked `status: error` rows, printed SWEEP COMPLETE and returned 0.
#
# The subtlety that makes a naive fix wrong: mutation_check returns exit 2 for
# GENUINE SURVIVORS, which is a normal, expected result that must keep being banked.
# "child exited non-zero" is not the error condition. The error condition is a
# structured engine failure or an unaudited row.
#
# And the resume path launders it: `done` is built from every banked tool name
# regardless of status, so an errored tool causes one failed run, is skipped the
# next night, and the run after that returns 0 with the tool still unmeasured.
# =============================================================================

def test_engine_error_is_not_filed_as_a_deliberate_self_exclusion(tmp_path, monkeypatch):
    ms = load(tmp_path, monkeypatch)
    """A tool the engine could not analyse must be distinguishable from one it skipped.

    Both used the sentinel -1. `self_excluded` in the --targets output therefore
    mixed "we chose not to measure this" with "we could not", and only the first is
    a decision anyone made.
    """
    assert hasattr(ms, "ENGINE_ERROR"), (
        "no distinct sentinel for an engine failure; -1 still means both "
        "'deliberately excluded' and 'could not be analysed'")
    assert ms.ENGINE_ERROR != ms.SELF_EXCLUDED, (
        "engine failure and deliberate exclusion share a sentinel")


def test_a_survivor_exit_code_is_still_a_normal_banked_result(tmp_path, monkeypatch):
    ms = load(tmp_path, monkeypatch)
    """Guards the fix from over-broad 'non-zero child means failure'.

    mutation_check exits 2 when real survivors exist. That is the tool working.
    Without this test, hardening the sweep would make every imperfect tool an error.
    """
    assert ms.is_engine_failure({"status": "survivors", "killed": 10, "survived": 3}) is False
    assert ms.is_engine_failure({"status": "ok", "killed": 10, "survived": 0}) is False


def test_structured_engine_errors_and_unaudited_rows_are_failures(tmp_path, monkeypatch):
    ms = load(tmp_path, monkeypatch)
    for rec in ({"status": "error", "code": "baseline_red"},
                {"status": "error", "code": "duplicate_mutant_key"},
                {"status": "UNAUDITED_TIMEOUT"},
                {"status": "UNAUDITED_ERROR"}):
        assert ms.is_engine_failure(rec) is True, f"{rec} was not treated as a failure"


def test_resume_does_not_launder_a_banked_error_into_success(tmp_path, monkeypatch):
    ms = load(tmp_path, monkeypatch)
    """The resume hole: `done` was every banked tool NAME, whatever its status.

    So an errored tool is banked, fails one run, is skipped the next night as
    'already done', and the run after that returns 0 with the tool never measured.
    A banked failure must be retried, not counted as complete.
    """
    banked = [{"tool": "tools/a.py", "status": "ok", "killed": 5, "survived": 0},
              {"tool": "tools/b.py", "status": "error", "code": "baseline_red"},
              {"tool": "tools/c.py", "status": "UNAUDITED_TIMEOUT"}]
    done = ms.completed_tools(banked)
    assert done == {"tools/a.py"}, (
        f"errored/unaudited tools were counted as complete: {sorted(done)}")


# --- 2026-10-06: resume is keyed on what was measured, not on a name -----------

def _banked_tool(repo, monkeypatch, row_extra, mutants=3):
    """One banked tool, one target for it, and a result ready if it is run again."""
    add_tool(repo, "a")
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": mutants}])
    mod = load(repo, monkeypatch)
    row = {"tool": "tools/a.py", "status": "ok", "killed": 3, "survived": 0, **row_extra(mod)}
    (state / "baseline.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    set_control(repo, results={"tools/a.py": {"status": "ok", "killed": 3, "survived": 0}})
    return mod, state


def test_a_banked_tool_whose_source_is_unchanged_is_skipped(repo, monkeypatch, capsys):
    mod, state = _banked_tool(
        repo, monkeypatch, lambda m: {"src": m.source_fingerprint("tools/a.py"), "mutants": 3})
    assert mod.run_sweep(state) == 0
    assert calls(repo) == []
    assert "re-measuring" not in capsys.readouterr().out


def test_a_banked_tool_whose_source_changed_is_measured_again(repo, monkeypatch, capsys):
    """The row said "measured" about a file that no longer existed in that form."""
    mod, state = _banked_tool(
        repo, monkeypatch, lambda m: {"src": m.source_fingerprint("tools/a.py"), "mutants": 3})
    (repo / "tools" / "a.py").write_text("def go(p):\n    return p.read_bytes()\n",
                                         encoding="utf-8")
    assert mod.run_sweep(state) == 0
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"]
    out = capsys.readouterr().out
    assert "re-measuring 1 tool(s) whose source changed" in out and "tools/a.py" in out
    assert "previously-errored" not in out, "a changed tool is not a failed one"
    rows = banked(state)
    assert len(rows) == 2, "the old row is history; resume appends, never rewrites"
    assert rows[-1]["src"] == mod.source_fingerprint("tools/a.py")
    assert rows[-1]["src"] != rows[0]["src"]


def test_every_new_row_records_the_source_it_measured(repo, monkeypatch, capsys):
    add_tool(repo, "a")
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    set_control(repo, results={"tools/a.py": {"status": "ok", "killed": 3, "survived": 0}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    src = banked(state)[0]["src"]
    assert src == mod.source_fingerprint("tools/a.py") and len(src) == 16


def test_an_old_row_is_stale_when_the_mutant_count_it_was_scheduled_with_has_moved(
        repo, monkeypatch, capsys):
    """Rows banked before 2026-10-06 carry no fingerprint. The count is all they have."""
    mod, state = _banked_tool(repo, monkeypatch, lambda m: {"mutants": 9}, mutants=3)
    mod.run_sweep(state)
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"]
    assert "re-measuring 1 tool(s)" in capsys.readouterr().out


def test_an_old_row_with_the_same_mutant_count_is_kept(repo, monkeypatch, capsys):
    """Treating every unfingerprinted row as stale would discard the whole baseline."""
    mod, state = _banked_tool(repo, monkeypatch, lambda m: {"mutants": 3}, mutants=3)
    assert mod.run_sweep(state) == 0
    assert calls(repo) == []


def test_a_fingerprint_outranks_the_mutant_count(repo, monkeypatch, capsys):
    """Same source, different count in the target list: the exact evidence wins."""
    mod, state = _banked_tool(
        repo, monkeypatch, lambda m: {"src": m.source_fingerprint("tools/a.py"), "mutants": 9},
        mutants=3)
    mod.run_sweep(state)
    assert calls(repo) == []


def test_a_tool_that_measured_clean_and_then_errored_is_retried(repo, monkeypatch, capsys):
    """Last row speaks for the tool. Any clean row ever banked used to count as done, so
    this tool was skipped by resume and reported unmeasured at the end, every night."""
    add_tool(repo, "a")
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 3}])
    (state / "baseline.jsonl").write_text(
        json.dumps({"tool": "tools/a.py", "status": "ok", "killed": 3, "survived": 0}) + "\n"
        + json.dumps({"tool": "tools/a.py", "status": "error", "code": "baseline_red"}) + "\n",
        encoding="utf-8")
    set_control(repo, results={"tools/a.py": {"status": "ok", "killed": 3, "survived": 0}})
    mod = load(repo, monkeypatch)
    assert mod.run_sweep(state) == 0
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"]
    assert "retrying 1 previously-errored tool(s): tools/a.py" in capsys.readouterr().out


def test_staleness_helpers_on_their_own(repo, monkeypatch):
    add_tool(repo, "a")
    mod = load(repo, monkeypatch)
    fp = mod.source_fingerprint("tools/a.py")
    target = {"tool": "tools/a.py", "mutants": 3}
    assert mod.source_fingerprint("tools/not_there.py") is None
    assert mod.is_stale({"tool": "tools/a.py", "src": fp}, target) is False
    assert mod.is_stale({"tool": "tools/a.py", "src": "0" * 16}, target) is True
    assert mod.is_stale({"tool": "tools/a.py", "src": "0" * 16}, None) is False, \
        "a tool that is not a target is not this run's to re-measure"
    assert mod.is_stale({"tool": "tools/gone.py", "src": "0" * 16},
                        {"tool": "tools/gone.py", "mutants": 3}) is False, \
        "a file that cannot be read cannot be compared"
    assert mod.is_stale({"tool": "tools/a.py"}, target) is False, "no evidence either way"
    rows = [{"tool": "tools/a.py", "status": "ok", "src": "0" * 16},
            {"tool": "tools/b.py", "status": "error", "src": "0" * 16}]
    targets = [target, {"tool": "tools/b.py", "mutants": 1}]
    assert mod.stale_tools(rows, targets) == ["tools/a.py"], "an errored row is retried, not stale"
    assert mod.completed_tools(rows, targets) == set()
    assert mod.completed_tools(rows) == {"tools/a.py"}, "without targets there is nothing to compare"


# --- 2026-10-06: no tool is started on battery power ---------------------------

def _two_tools(repo, monkeypatch):
    for n in ("a", "b"):
        add_tool(repo, n)
    state = write_targets(repo, [
        {"tool": f"tools/{n}.py", "w": False, "h": False, "tests": 1, "mutants": 3}
        for n in ("a", "b")])
    set_control(repo, results={f"tools/{n}.py": {"status": "ok", "killed": 3, "survived": 0}
                               for n in ("a", "b")})
    return load(repo, monkeypatch), state


def test_on_battery_nothing_is_measured_and_the_run_fails(repo, monkeypatch, capsys):
    """caffeinate cannot hold the Mac awake on battery. On 2026-10-02 nine launchd jobs
    stayed unloaded for 8h20m while the run advanced in 45-second wake-ups."""
    mod, state = _two_tools(repo, monkeypatch)
    mod.on_ac_power = lambda: False
    assert mod.run_sweep(state) == 1
    assert calls(repo) == [] and banked(state) == []
    out = capsys.readouterr().out
    assert "STOPPING ON BATTERY POWER" in out and "2 tool(s) not started" in out
    assert "SWEEP COMPLETE" not in out


def test_the_jobs_come_back_when_the_run_stops_for_battery(repo, monkeypatch, capsys):
    mod, state = _two_tools(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(mod, "job_quiesce", spy)
    mod.on_ac_power = lambda: False
    mod.run_sweep(state)
    assert "restore" in capsys.readouterr().out.lower()


def test_power_is_asked_before_every_tool_not_once(repo, monkeypatch, capsys):
    """The charger comes out mid-run."""
    mod, state = _two_tools(repo, monkeypatch)
    answers = iter([True, False])
    mod.on_ac_power = lambda: next(answers)
    assert mod.run_sweep(state) == 1
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"]
    assert [r["tool"] for r in banked(state)] == ["tools/a.py"], "what was measured is kept"
    assert "1 tool(s) not started" in capsys.readouterr().out


def test_an_unknown_power_state_does_not_stop_the_run(repo, monkeypatch, capsys):
    mod, state = _two_tools(repo, monkeypatch)
    mod.on_ac_power = lambda: None
    assert mod.run_sweep(state) == 0
    assert len(calls(repo)) == 2


def test_allow_battery_measures_anyway(repo, monkeypatch, capsys):
    mod, state = _two_tools(repo, monkeypatch)
    mod.on_ac_power = lambda: False
    assert mod.main(["--state-dir", str(state), "--allow-battery"]) == 0
    assert len(calls(repo)) == 2


@pytest.mark.parametrize("text, expected", [
    ("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged;", True),
    ("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t71%; discharging;", False),
    ("something this code has never seen", None),
])
def test_the_power_reading_is_parsed_from_pmset(tmp_path, monkeypatch, text, expected):
    spec = importlib.util.spec_from_file_location("mutation_sweep_power", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _R:
        stdout = text

    seen = []
    monkeypatch.setattr(mod.subprocess, "run", lambda cmd, **k: seen.append(cmd) or _R())
    assert mod.on_ac_power() is expected
    assert seen == [["pmset", "-g", "batt"]]


def test_a_machine_without_pmset_is_not_treated_as_on_battery(monkeypatch):
    spec = importlib.util.spec_from_file_location("mutation_sweep_power", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def missing(*a, **k):
        raise FileNotFoundError("pmset")

    monkeypatch.setattr(mod.subprocess, "run", missing)
    assert mod.on_ac_power() is None


def test_the_baseline_duration_and_its_limit_reach_the_banked_record(repo, monkeypatch, capsys):
    """How much slower a night run is was inferred from two leftover backups. Recording
    the unmutated suite's duration beside the limit makes it a measurement."""
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 2}])
    set_control(repo, results={"tools/a.py": {"status": "ok", "killed": 2, "survived": 0,
                                              "baseline_seconds": 93.4, "timeout": 300}})
    mod = load(repo, monkeypatch)
    mod.run_sweep(state)
    capsys.readouterr()
    row = banked(state)[0]
    assert row["baseline_seconds"] == 93.4 and row["timeout"] == 300


# --- unmeasured accounting --------------------------------------------------
#
# baseline.jsonl is APPEND-ONLY. The sweep's end-of-run "N UNMEASURED TOOL(S)" line
# re-read it raw and counted one entry per ROW, so a tool with six historical rows was
# reported six times and a tool that errored once and was fixed afterwards still counted
# forever. Observed live 2026-09-14: "129 UNMEASURED TOOL(S)" listing artifact_vocab.py
# six times and check_automation_health.py seven times.
#
# tools/mutation_state.latest_per_tool() is the repo's ONE answer to "which row speaks for
# this tool" and already carried this warning in its docstring. It was added to the trend
# recorder and to mutation_report on 2026-09-08 and missed here, making this the third copy
# of one domain rule -- what feedback_consolidate_duplicated_domain_logic forbids.

def test_a_tool_fixed_after_an_earlier_error_is_not_still_unmeasured(repo, monkeypatch):
    """LAST row wins. An old error superseded by a later ok row is measured, not pending."""
    mod = load(repo, monkeypatch)
    rows = [
        {"tool": "tools/a.py", "status": "error"},
        {"tool": "tools/a.py", "status": "ok", "survived": 0},
    ]
    assert mod.unmeasured_tools(rows) == [], \
        "a later ok row must supersede the earlier error; counting both reports a fixed tool as broken"


def test_each_unmeasured_tool_is_reported_once_not_once_per_banked_row(repo, monkeypatch):
    """The count is of distinct TOOLS. Six historical rows for one tool is one tool."""
    mod = load(repo, monkeypatch)
    rows = [{"tool": "tools/b.py", "status": "error"} for _ in range(6)]
    rows.append({"tool": "tools/c.py", "status": "UNAUDITED_ERROR"})
    assert mod.unmeasured_tools(rows) == ["tools/b.py", "tools/c.py"], \
        "per-row counting inflates the total and repeats names in the log line"


def test_a_tool_that_regressed_after_a_clean_run_is_unmeasured_again(repo, monkeypatch):
    """Last-wins cuts both ways. A fresh error after an old ok row must still be reported,
    or the fix for the inflated count would silently hide real new failures."""
    mod = load(repo, monkeypatch)
    rows = [
        {"tool": "tools/d.py", "status": "ok", "survived": 0},
        {"tool": "tools/d.py", "status": "error"},
    ]
    assert mod.unmeasured_tools(rows) == ["tools/d.py"], \
        "the newest row decides; a regression must not be masked by an older clean run"


def test_genuine_survivors_are_not_unmeasured(repo, monkeypatch):
    """mutation_check exits 2 for real survivors -- that is the tool working, and
    is_engine_failure already draws this line. Guard it at the dedupe boundary too."""
    mod = load(repo, monkeypatch)
    rows = [{"tool": "tools/e.py", "status": "survivors", "survived": 12}]
    assert mod.unmeasured_tools(rows) == [], \
        "survivors are a measurement, not a missing one"


def test_unmeasured_tools_are_sorted_not_in_bank_order(repo, monkeypatch):
    """The log line is read by a human scanning for a name. Bank order is arrival order,
    which is arbitrary. Caught by mutation M5 on 2026-09-14: replacing sorted() with list()
    survived, because every other case in this block happened to be alphabetical already."""
    mod = load(repo, monkeypatch)
    rows = [
        {"tool": "tools/zeta.py", "status": "error"},
        {"tool": "tools/alpha.py", "status": "UNAUDITED_ERROR"},
        {"tool": "tools/mid.py", "status": "error"},
    ]
    assert mod.unmeasured_tools(rows) == ["tools/alpha.py", "tools/mid.py", "tools/zeta.py"], \
        "output must be sorted; bank order is arrival order and tells the reader nothing"


# =============================================================================
# 2026-10-06: the failure paths. Each of these `return 1` lines survived mutation.
#
# `sys.exit(None)` is exit 0, so a failure path whose return is lost reports success to
# launchd, to the watchdog and to whoever reads the exit status. The suite either never
# reached these paths (--only and the wired-hook skip had no test at all) or reached them
# without asserting the number.
# =============================================================================

def _spied(repo, monkeypatch, wired=frozenset()):
    """One measurable tool, a spy for the launchd jobs, and a known hook registry.

    currently_wired is pinned because the real one also reads ~/.claude/settings.json,
    and these tests must not depend on what the machine running them has wired."""
    add_tool(repo, "a")
    state = _one_tool_state(repo)
    mod = load(repo, monkeypatch)
    spy = SpyQuiesce()
    monkeypatch.setattr(mod, "job_quiesce", spy)
    monkeypatch.setattr(mod, "currently_wired", lambda *a, **k: set(wired))
    monkeypatch.delenv("CLAUDECODE", raising=False)
    return mod, state, spy


def test_only_naming_an_unknown_tool_fails_before_anything_is_touched(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    assert mod.run_sweep(state, only=["a", "nope"]) == 1
    err = capsys.readouterr().err
    assert "tools/nope.py" in err
    assert "tools/a.py" not in err, "the tool that IS known was reported as missing"
    assert calls(repo) == [] and spy.events == [], "it measured or quiesced before refusing"


@pytest.mark.parametrize("spelling", ["a", "a.py", "tools/a.py"])
def test_only_accepts_a_bare_name_a_file_name_or_a_path(repo, monkeypatch, capsys, spelling):
    mod, state, spy = _spied(repo, monkeypatch)
    assert mod.run_sweep(state, only=[spelling]) == 0
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"]


def test_only_measures_the_named_tools_and_no_others(repo, monkeypatch, capsys):
    add_tool(repo, "b")
    mod, _, spy = _spied(repo, monkeypatch)
    state = write_targets(repo, [
        {"tool": f"tools/{n}.py", "w": False, "h": False, "tests": 1, "mutants": 3}
        for n in ("a", "b")])
    set_control(repo, results={f"tools/{n}.py": {"status": "ok", "killed": 3, "survived": 0}
                               for n in ("a", "b")})
    assert mod.run_sweep(state, only=["b"]) == 0
    assert [c["target"] for c in calls(repo)] == ["tools/b.py"]


def test_only_measures_a_tool_again_even_when_it_is_banked(repo, monkeypatch, capsys):
    """An explicit --only is a request to re-measure; "already banked" would do nothing."""
    mod, state, spy = _spied(repo, monkeypatch)
    (state / "baseline.jsonl").write_text(
        json.dumps({"tool": "tools/a.py", "status": "ok", "killed": 3, "survived": 0}) + "\n",
        encoding="utf-8")
    assert mod.run_sweep(state) == 0 and calls(repo) == []
    assert mod.run_sweep(state, only=["a"]) == 0
    assert [c["target"] for c in calls(repo)] == ["tools/a.py"]


def test_an_empty_target_list_fails_and_takes_no_job_down(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    (state / "targets.json").write_text("[]", encoding="utf-8")
    assert mod.run_sweep(state) == 1
    assert "is EMPTY" in capsys.readouterr().err
    assert spy.events == [] and calls(repo) == []


def test_a_sweep_refused_by_the_tree_lock_fails_and_takes_no_job_down(repo, monkeypatch, capsys):
    """A second sweep that quiesced and then bailed would restore jobs the first still
    needs down. It must fail, by number, before touching launchd."""
    mod, state, spy = _spied(repo, monkeypatch)
    monkeypatch.setattr(mod.mutation_check, "acquire_run_lock",
                        lambda *a, **k: (False, "pid=4242 since=2026-10-06T06:00:00"))
    released = []
    monkeypatch.setattr(mod.mutation_check, "release_run_lock", lambda: released.append(1))
    assert mod.run_sweep(state) == 1
    err = capsys.readouterr().err
    assert "REFUSING" in err and "pid=4242" in err
    assert spy.events == [] and calls(repo) == []
    assert released == [], "released a lock it never held"


def test_the_tree_lock_is_released_when_a_sweep_ends(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    released = []
    real = mod.mutation_check.release_run_lock
    monkeypatch.setattr(mod.mutation_check, "release_run_lock",
                        lambda: (released.append(1), real())[1])
    assert mod.run_sweep(state) == 0
    assert released == [1]


def test_an_unreadable_hook_registry_fails_the_sweep_and_restores_the_jobs(
        repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)

    def unreadable(*a, **k):
        raise ValueError("settings.json: Expecting value")

    monkeypatch.setattr(mod, "currently_wired", unreadable)
    assert mod.run_sweep(state) == 1
    err = capsys.readouterr().err
    assert "cannot determine which hooks are wired" in err and "Expecting value" in err
    assert calls(repo) == [], "a guard was handed to the mutator with the registry unread"
    assert spy.events == ["quiesce", "restore"]


def test_an_empty_registry_beside_a_real_settings_file_fails_the_sweep(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    assert mod.run_sweep(state) == 1
    assert "came back EMPTY" in capsys.readouterr().err
    assert calls(repo) == []


def test_an_empty_registry_with_no_settings_file_is_a_tree_that_wires_nothing(
        repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    assert mod.run_sweep(state) == 0
    assert len(calls(repo)) == 1


def test_a_sweep_that_ends_with_an_unmeasured_tool_exits_one_and_names_it(
        repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    set_control(repo, results={"tools/a.py": {"status": "error", "code": "baseline_red"}})
    assert mod.run_sweep(state) == 1
    out = capsys.readouterr().out
    assert "SWEEP COMPLETE WITH 1 UNMEASURED TOOL(S): tools/a.py" in out


def test_a_clean_sweep_exits_zero_and_says_complete_without_a_caveat(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    assert mod.run_sweep(state) == 0
    out = capsys.readouterr().out
    assert "SWEEP COMPLETE" in out and "UNMEASURED" not in out
    assert "PARTLY MEASURED" not in out, "reported a partial measurement that did not happen"
    assert "STILL DOWN" not in out, "reported jobs down after a restore that failed nothing"


def test_blank_lines_in_the_bank_are_skipped_and_the_rows_around_them_still_count(
        repo, monkeypatch, capsys):
    """Read twice, at the start (resume) and at the end (the exit status)."""
    add_tool(repo, "b")
    mod, _, spy = _spied(repo, monkeypatch)
    state = write_targets(repo, [
        {"tool": f"tools/{n}.py", "w": False, "h": False, "tests": 1, "mutants": 3}
        for n in ("a", "b")])
    (state / "baseline.jsonl").write_text(
        "\n" + json.dumps({"tool": "tools/a.py", "status": "ok", "killed": 3, "survived": 0})
        + "\n\n   \n", encoding="utf-8")
    set_control(repo, results={"tools/b.py": {"status": "error", "code": "no_tests"}})
    assert mod.run_sweep(state) == 1
    assert [c["target"] for c in calls(repo)] == ["tools/b.py"], "a banked row was not read"
    assert "UNMEASURED TOOL(S): tools/b.py" in capsys.readouterr().out


def test_a_sweep_with_nothing_banked_and_nothing_to_do_does_not_need_a_bank_file(
        repo, monkeypatch, capsys):
    """Every target at zero mutants: no row is written, and the end-of-run read must cope."""
    mod, _, spy = _spied(repo, monkeypatch)
    state = write_targets(repo, [{"tool": "tools/a.py", "w": False, "h": False,
                                  "tests": 1, "mutants": 0}])
    assert mod.run_sweep(state) == 0
    assert not (state / "baseline.jsonl").exists()


# --- wired hooks and a live session ------------------------------------------

def _wired_and_loose(repo, monkeypatch, cached_h=False, registry=("wired.py",)):
    for n in ("wired", "loose"):
        add_tool(repo, n)
    mod = load(repo, monkeypatch)
    monkeypatch.setattr(mod, "job_quiesce", SpyQuiesce())
    monkeypatch.setattr(mod, "currently_wired", lambda *a, **k: set(registry))
    state = write_targets(repo, [
        {"tool": "tools/wired.py", "w": False, "h": cached_h, "tests": 1, "mutants": 3},
        {"tool": "tools/loose.py", "w": False, "h": False, "tests": 1, "mutants": 3}])
    set_control(repo, results={f"tools/{n}.py": {"status": "ok", "killed": 3, "survived": 0}
                               for n in ("wired", "loose")})
    return mod, state


def test_a_wired_hook_is_skipped_and_named_while_a_session_is_live(repo, monkeypatch, capsys):
    """For the length of its measurement the live guard IS the mutant, and this session's
    own tool calls answer to it."""
    mod, state = _wired_and_loose(repo, monkeypatch)
    monkeypatch.setenv("CLAUDECODE", "1")
    mod.run_sweep(state)
    assert [c["target"] for c in calls(repo)] == ["tools/loose.py"]
    out = capsys.readouterr().out
    assert "SKIPPING" in out and "tools/wired.py" in out


def test_a_wired_hook_is_measured_when_no_session_is_live(repo, monkeypatch, capsys):
    """Unattended there is nobody for the mutant to judge, and skipping would leave the
    guards, the tools that matter most, permanently out of the baseline."""
    mod, state = _wired_and_loose(repo, monkeypatch)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    assert mod.run_sweep(state) == 0
    assert sorted(c["target"] for c in calls(repo)) == ["tools/loose.py", "tools/wired.py"]
    assert "SKIPPING" not in capsys.readouterr().out


def test_a_cached_wired_flag_still_skips_when_the_live_registry_has_dropped_the_tool(
        repo, monkeypatch, capsys):
    """A stale True is the safe direction."""
    mod, state = _wired_and_loose(repo, monkeypatch, cached_h=True, registry=("other.py",))
    monkeypatch.setenv("CLAUDECODE", "1")
    mod.run_sweep(state)
    assert [c["target"] for c in calls(repo)] == ["tools/loose.py"]


def test_only_cannot_force_a_wired_hook_while_a_session_is_live(repo, monkeypatch, capsys):
    mod, state = _wired_and_loose(repo, monkeypatch)
    monkeypatch.setenv("CLAUDECODE", "1")
    mod.run_sweep(state, only=["wired"])
    assert calls(repo) == []
    assert "tools/wired.py" in capsys.readouterr().out, "skipped without saying which tool"


def test_a_registry_module_that_cannot_be_imported_reads_as_nothing_wired(repo, monkeypatch):
    mod = load(repo, monkeypatch)
    monkeypatch.setitem(sys.modules, "check_hook_warn_tier", None)   # import now raises
    assert mod.currently_wired(repo) == set()


# --- selection details ---------------------------------------------------------

def test_own_records_whether_a_test_file_is_named_for_the_tool(repo, monkeypatch):
    """A survival rate computed from tests written for something else is not evidence
    about the tool, and reads exactly like one that is."""
    add_tool(repo, "named", mutants=2)
    add_tool(repo, "borrowed", tested=False, mutants=2)
    (repo / "tests" / "scripts" / "test_elsewhere.py").write_text(
        "import borrowed\n\n\ndef test_a():\n    assert borrowed\n", encoding="utf-8")
    mod = load(repo, monkeypatch)
    own = {r["tool"]: r["own"] for r in mod.build_targets()}
    assert own == {"tools/named.py": True, "tools/borrowed.py": False}


def test_a_conflict_copy_with_a_test_file_of_its_own_is_still_not_a_target(repo, monkeypatch):
    """The existing conflict-copy test planted copies that no test maps to, so they were
    dropped for having no tests and the conflict rule itself was never exercised."""
    add_tool(repo, "real", mutants=2)
    for n in ("2", "3"):
        (repo / "tools" / f"real {n}.py").write_text("X = 1\n", encoding="utf-8")
        (repo / "tests" / "scripts" / f"test_real {n}.py").write_text(
            "def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    mod = load(repo, monkeypatch)
    assert [r["tool"] for r in mod.build_targets()] == ["tools/real.py"]


# --- the record ------------------------------------------------------------------

def test_mapped_tests_are_recorded_for_an_error_and_only_for_an_error(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    set_control(repo, results={"tools/a.py": {"status": "error", "code": "baseline_red",
                                              "tests": ["tests/scripts/test_a.py"]}})
    mod.run_sweep(state)
    assert banked(state)[-1]["error_tests"] == ["tests/scripts/test_a.py"]
    set_control(repo, results={"tools/a.py": {"status": "survivors", "killed": 2, "survived": 1,
                                              "tests": ["tests/scripts/test_a.py"]}})
    mod.run_sweep(state)
    assert banked(state)[-1]["error_tests"] is None
    capsys.readouterr()


def test_stderr_is_kept_for_every_status_except_ok(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    set_control(repo, results={"tools/a.py": {"status": "survivors", "killed": 2, "survived": 1}})
    mod.run_sweep(state)
    assert banked(state)[-1]["stderr"] == "", "a non-clean row lost its stderr field"
    set_control(repo, results={"tools/a.py": {"status": "ok", "killed": 3, "survived": 0}})
    mod.run_sweep(state, only=["a"])
    assert banked(state)[-1]["stderr"] is None
    capsys.readouterr()


# --- the log --------------------------------------------------------------------

def test_notes_from_a_quiesce_or_restore_are_printed(repo, monkeypatch, capsys):
    mod, state, spy = _spied(repo, monkeypatch)
    monkeypatch.setattr(spy, "quiesce", lambda *a, **k: {
        "quiesced": [], "failed": [], "notes": ["launchctl was not reachable"]})
    mod.run_sweep(state)
    assert "quiesce: launchctl was not reachable" in capsys.readouterr().out


def test_a_signal_during_the_takedown_itself_still_puts_the_jobs_back(repo, monkeypatch, capsys):
    """The handler is installed before the jobs come down and the `try` starts after, so
    in that window the `finally` does not exist yet and only the handler can restore."""
    mod, state, spy = _spied(repo, monkeypatch)
    installed = {}
    monkeypatch.setattr(mod.signal, "signal",
                        lambda sig, handler: installed.setdefault(sig, handler))

    def signalled_mid_takedown(repo_root, marker, runner=None):
        spy.events.append("quiesce")
        installed[mod.signal.SIGTERM](mod.signal.SIGTERM, None)

    monkeypatch.setattr(spy, "quiesce", signalled_mid_takedown)
    with pytest.raises(SystemExit):
        mod.run_sweep(state)
    capsys.readouterr()
    assert spy.events == ["quiesce", "restore"]


def test_the_module_imports_by_path_from_a_process_that_knows_nothing_about_tools():
    """Its own tests load it by path, and so does anything else that is not `python3
    tools/mutation_sweep.py`. The bare imports of its siblings only work because the
    module puts its own directory on sys.path first."""
    code = ("import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('ms', %r)\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "print(mod.SELF_NAME)\n" % str(TOOL))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       cwd="/", env=env)
    assert r.returncode == 0, r.stderr[-400:]
    assert r.stdout.strip() == "mutation_sweep.py"


# --- 2026-10-06, from cross-model review of the changes above -----------------

def test_a_takedown_that_raises_partway_still_restores_the_jobs(repo, monkeypatch, capsys):
    """The takedown sat just above the try, so anything that went wrong between unloading
    the jobs and entering it left them down."""
    mod, state, spy = _spied(repo, monkeypatch)

    def unloads_then_breaks(repo_root, marker, runner=None):
        spy.events.append("quiesce")
        raise RuntimeError("launchctl went away after the third job")

    monkeypatch.setattr(spy, "quiesce", unloads_then_breaks)
    with pytest.raises(RuntimeError):
        mod.run_sweep(state)
    capsys.readouterr()
    assert spy.events == ["quiesce", "restore"]
    assert calls(repo) == []


def test_a_row_with_timed_out_mutants_is_named_at_the_end_and_not_retried(
        repo, monkeypatch, capsys):
    """Not an engine failure, so resume leaves it: a mutant that really hangs would cost
    its full time limit every night. It must not pass for a clean row either."""
    mod, state, spy = _spied(repo, monkeypatch)
    set_control(repo, results={"tools/a.py": {"status": "mutants_timed_out", "killed": 2,
                                              "survived": 0, "timed_out": 1}})
    assert mod.run_sweep(state) == 0
    out = capsys.readouterr().out
    assert "1 TOOL(S) PARTLY MEASURED" in out and "tools/a.py" in out
    assert "SWEEP COMPLETE WITH 1 PARTLY MEASURED" in out
    assert mod.run_sweep(state) == 0
    assert len(calls(repo)) == 1, "a partly measured tool was retried on resume"
    assert "SWEEP COMPLETE WITH 1 PARTLY MEASURED" in capsys.readouterr().out


@pytest.mark.parametrize("row, partial", [
    ({"status": "survivors", "timed_out": 2}, True),
    ({"status": "mutants_timed_out"}, True),
    ({"status": "isolation_unmeasured", "timed_out": 0}, True),
    ({"status": "ok", "timed_out": 0}, False),
    ({"status": "survivors"}, False),
    ({"status": "error", "timed_out": 3}, False),
])
def test_which_rows_count_as_partly_measured(repo, monkeypatch, row, partial):
    mod = load(repo, monkeypatch)
    rows = [{"tool": "tools/old.py", "status": "mutants_timed_out"},
            {"tool": "tools/old.py", "status": "ok"},
            {"tool": "tools/a.py", **row}]
    assert mod.partially_measured_tools(rows) == (["tools/a.py"] if partial else [])


def test_an_unknown_power_state_is_said_once_in_the_log(repo, monkeypatch, capsys):
    mod, state = _two_tools(repo, monkeypatch)
    mod.on_ac_power = lambda: None
    assert mod.run_sweep(state) == 0
    out = capsys.readouterr().out
    assert out.count("power source UNKNOWN") == 1
    assert len(calls(repo)) == 2


def test_allow_battery_does_not_ask_about_power_at_all(repo, monkeypatch, capsys):
    mod, state = _two_tools(repo, monkeypatch)

    def must_not_be_asked():
        raise AssertionError("asked for the power source with --allow-battery")

    mod.on_ac_power = must_not_be_asked
    assert mod.run_sweep(state, allow_battery=True) == 0
    assert "UNKNOWN" not in capsys.readouterr().out

