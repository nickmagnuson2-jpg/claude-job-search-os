"""Tests for tools/mutation_linemap.py, the per-test line recorder behind mutation_check.

Added 2026-12-03 (swarm-120326 L6). The tool had no suite of its own: the mutation sweep
recorded it with own=False, so its survival rate came from tests written for
mutation_check (workstream mutation.md: "A survival rate is only evidence when the tool
has its own tests/scripts/test_<stem>.py"). These tests call each function directly.

The recorder itself (start / _on_start / _on_line) uses a sys.monitoring tool id, which is
process-global. The one test that records runs in a child process, so a held tool id or a
leftover callback cannot leak into the rest of the suite.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import mutation_linemap as ml  # noqa: E402


@pytest.fixture
def fresh_state(monkeypatch):
    """A clean copy of the module state for one test."""
    state = {"tool": None, "target": None, "out": None, "current": None,
             "hits": {}, "names": {}, "rootpath": None}
    monkeypatch.setattr(ml, "_state", state)
    return state


# --- absolute_nodeid ----------------------------------------------------------------------

def test_absolute_nodeid_joins_a_relative_path_to_the_rootpath():
    assert ml.absolute_nodeid("tests/x.py::test_a", "/r") == "/r/tests/x.py::test_a"


def test_absolute_nodeid_keeps_an_absolute_path():
    assert ml.absolute_nodeid("/abs/x.py::test_a", "/r") == "/abs/x.py::test_a"


def test_absolute_nodeid_without_rootpath_is_unchanged():
    assert ml.absolute_nodeid("tests/x.py::test_a", None) == "tests/x.py::test_a"


def test_absolute_nodeid_keeps_parametrize_ids_after_the_first_separator():
    got = ml.absolute_nodeid("t.py::test_a[x::y]", "/r")
    assert got == "/r/t.py::test_a[x::y]"


def test_absolute_nodeid_with_no_separator():
    assert ml.absolute_nodeid("t.py", "/r") == "/r/t.py"


# --- by_line ------------------------------------------------------------------------------

def test_by_line_inverts_and_drops_outside():
    records = {"a": {1, 2}, "b": {2, 3}, ml.OUTSIDE: {1, 9}}
    assert ml.by_line(records) == {1: {"a"}, 2: {"a", "b"}, 3: {"b"}}


def test_by_line_of_nothing_is_empty():
    assert ml.by_line({}) == {}


# --- read_records -------------------------------------------------------------------------

def test_read_records_merges_every_process_file(tmp_path):
    (tmp_path / "1-a.json").write_text(json.dumps({"t1": [1, 2], "t2": [5]}), encoding="utf-8")
    (tmp_path / "2-b.json").write_text(json.dumps({"t1": [3]}), encoding="utf-8")
    assert ml.read_records(str(tmp_path)) == {"t1": {1, 2, 3}, "t2": {5}}


def test_read_records_skips_non_json_names_bad_files_and_bad_shapes(tmp_path):
    (tmp_path / "good.json").write_text(json.dumps({"t": [1, "x", 2.5, 4]}), encoding="utf-8")
    (tmp_path / ml.ORDER_FILE).write_text(json.dumps({"t": [99]}), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "list.json").write_text(json.dumps([["t", [7]]]), encoding="utf-8")
    (tmp_path / "badvals.json").write_text(json.dumps({"t": 8, "u": [6]}), encoding="utf-8")
    (tmp_path / "x.json.tmp").write_text(json.dumps({"t": [42]}), encoding="utf-8")
    assert ml.read_records(str(tmp_path)) == {"t": {1, 4}, "u": {6}}


def test_read_records_of_a_missing_directory_is_empty(tmp_path):
    assert ml.read_records(str(tmp_path / "absent")) == {}


# --- read_order ---------------------------------------------------------------------------

def test_read_order_returns_only_strings(tmp_path):
    (tmp_path / ml.ORDER_FILE).write_text(json.dumps(["a", 1, "b"]), encoding="utf-8")
    assert ml.read_order(str(tmp_path)) == ["a", "b"]


@pytest.mark.parametrize("body", ["{bad", json.dumps({"a": 1}), json.dumps("a")])
def test_read_order_of_an_unusable_file_is_empty(tmp_path, body):
    (tmp_path / ml.ORDER_FILE).write_text(body, encoding="utf-8")
    assert ml.read_order(str(tmp_path)) == []


def test_read_order_of_a_missing_file_is_empty(tmp_path):
    assert ml.read_order(str(tmp_path)) == []


# --- _same_file / _test_id ----------------------------------------------------------------

def test_same_file_matches_by_realpath_and_caches(tmp_path, fresh_state):
    target = tmp_path / "t.py"
    target.write_text("", encoding="utf-8")
    link = tmp_path / "link.py"
    link.symlink_to(target)
    fresh_state["target"] = os.path.realpath(target)
    assert ml._same_file(str(link)) is True
    assert ml._same_file(str(tmp_path / "other.py")) is False
    assert fresh_state["names"] == {str(link): True, str(tmp_path / "other.py"): False}
    fresh_state["target"] = "/elsewhere"
    assert ml._same_file(str(link)) is True, "a cached answer is reused"


def test_test_id_prefers_the_running_test(fresh_state, monkeypatch):
    monkeypatch.setenv(ml.ENV_TEST, "from-parent")
    fresh_state["current"] = "in-process"
    assert ml._test_id() == "in-process"


def test_test_id_falls_back_to_the_parent_then_outside(fresh_state, monkeypatch):
    monkeypatch.setenv(ml.ENV_TEST, "from-parent")
    assert ml._test_id() == "from-parent"
    monkeypatch.delenv(ml.ENV_TEST)
    assert ml._test_id() == ml.OUTSIDE


# --- flush --------------------------------------------------------------------------------

def test_flush_writes_one_sorted_record(tmp_path, fresh_state):
    fresh_state["out"] = str(tmp_path / "out")
    fresh_state["hits"] = {"t": {3, 1}}
    ml.flush()
    files = list((tmp_path / "out").iterdir())
    assert len(files) == 1 and files[0].suffix == ".json"
    assert files[0].name.startswith(f"{os.getpid()}-")
    assert json.loads(files[0].read_text(encoding="utf-8")) == {"t": [1, 3]}


def test_flush_writes_nothing_without_hits_or_out(tmp_path, fresh_state):
    fresh_state["out"] = str(tmp_path / "out")
    ml.flush()
    assert not (tmp_path / "out").exists()
    fresh_state["out"] = None
    fresh_state["hits"] = {"t": {1}}
    ml.flush()
    assert not (tmp_path / "out").exists()


def test_flush_swallows_an_unwritable_out(tmp_path, fresh_state):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    fresh_state["out"] = str(blocker / "sub")
    fresh_state["hits"] = {"t": {1}}
    ml.flush()  # must not raise


# --- pytest hooks -------------------------------------------------------------------------

def test_configure_records_the_rootpath(fresh_state):
    class C:
        rootpath = Path("/root/here")
    ml.pytest_configure(C())
    assert fresh_state["rootpath"] == "/root/here"


def test_logstart_and_logfinish_set_and_clear_the_current_test(fresh_state, monkeypatch):
    monkeypatch.setenv(ml.ENV_TEST, "")
    fresh_state["rootpath"] = "/r"
    ml.pytest_runtest_logstart("t.py::test_a", None)
    assert fresh_state["current"] == "/r/t.py::test_a"
    assert os.environ[ml.ENV_TEST] == "/r/t.py::test_a"
    ml.pytest_runtest_logfinish("t.py::test_a", None)
    assert fresh_state["current"] is None
    assert os.environ[ml.ENV_TEST] == ml.OUTSIDE


def test_collection_finish_writes_the_order(tmp_path, fresh_state):
    class Item:
        def __init__(self, nodeid):
            self.nodeid = nodeid

    class S:
        items = [Item("a.py::t1"), Item("/abs/b.py::t2")]
    fresh_state["out"] = str(tmp_path / "o")
    fresh_state["rootpath"] = "/r"
    ml.pytest_collection_finish(S())
    assert ml.read_order(str(tmp_path / "o")) == ["/r/a.py::t1", "/abs/b.py::t2"]
    assert not list((tmp_path / "o").glob("*.tmp"))


def test_collection_finish_without_out_writes_nothing(tmp_path, fresh_state):
    class S:
        items = []
    ml.pytest_collection_finish(S())  # out is None: returns before touching disk
    assert list(tmp_path.iterdir()) == []


# --- start_from_env -----------------------------------------------------------------------

@pytest.mark.parametrize("env", [{}, {ml.ENV_TARGET: "x"}, {ml.ENV_OUT: "y"}])
def test_start_from_env_needs_both_variables(monkeypatch, fresh_state, env):
    monkeypatch.delenv(ml.ENV_TARGET, raising=False)
    monkeypatch.delenv(ml.ENV_OUT, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert ml.start_from_env() is False
    assert fresh_state["tool"] is None


def test_start_refuses_when_already_started(fresh_state):
    fresh_state["tool"] = 3
    assert ml.start("/x.py", "/out") is False


# --- the recorder, end to end in a child process ------------------------------------------

@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")
def test_recording_attributes_target_lines_to_the_running_test(tmp_path):
    target = tmp_path / "target_mod.py"
    target.write_text("def f(x):\n    if x:\n        return 1\n    return 2\n",
                      encoding="utf-8")
    other = tmp_path / "other_mod.py"
    # other_mod's code sits on lines 11-12, which target_mod (lines 1-4) does not have, so a
    # recorder that also recorded other_mod would add 11 or 12 to a record. With both files
    # on lines 1-2 a record of other_mod was indistinguishable from the right one.
    other.write_text("\n" * 10 + "def g():\n    return 3\n", encoding="utf-8")
    out = tmp_path / "rec"
    script = textwrap.dedent(f"""
        import os, sys
        sys.path[:0] = [{str(TOOLS)!r}, {str(tmp_path)!r}]
        import mutation_linemap as ml
        assert ml.start({str(target)!r}, {str(out)!r}) is True
        assert ml.start({str(target)!r}, {str(out)!r}) is False
        import target_mod, other_mod
        ml._state['rootpath'] = '/r'
        ml.pytest_runtest_logstart('t.py::one', None)
        target_mod.f(True)
        other_mod.g()
        ml.pytest_runtest_logfinish('t.py::one', None)
        ml.pytest_runtest_logstart('t.py::two', None)
        target_mod.f(False)
        ml.pytest_runtest_logfinish('t.py::two', None)
    """)
    env = {k: v for k, v in os.environ.items() if k not in (ml.ENV_TEST, ml.ENV_TARGET, ml.ENV_OUT)}
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          timeout=60, env={**env, "PYTHONDONTWRITEBYTECODE": "1"})
    assert proc.returncode == 0, proc.stderr
    rec = ml.read_records(str(out))
    assert rec["/r/t.py::one"] == {2, 3}
    assert rec["/r/t.py::two"] == {2, 4}
    assert rec[ml.OUTSIDE] == {1}, "the def runs at import, outside any test"
    assert set(rec) == {"/r/t.py::one", "/r/t.py::two", ml.OUTSIDE}
    assert not any(lines & {11, 12} for lines in rec.values()), "other_mod is not recorded"


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")
def test_a_child_attributes_its_lines_to_the_test_the_parent_exported(tmp_path):
    target = tmp_path / "target_mod.py"
    target.write_text("def f():\n    return 1\n", encoding="utf-8")
    out = tmp_path / "rec"
    script = textwrap.dedent(f"""
        import sys
        sys.path[:0] = [{str(TOOLS)!r}, {str(tmp_path)!r}]
        import mutation_linemap as ml
        assert ml.start_from_env() is True
        import target_mod
        target_mod.f()
    """)
    env = {**os.environ, ml.ENV_TARGET: str(target), ml.ENV_OUT: str(out),
           ml.ENV_TEST: "/r/t.py::parent", "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          timeout=60, env=env)
    assert proc.returncode == 0, proc.stderr
    # Line 1 (the def, run at import) and line 2 (the call) both belong to the parent's test.
    assert ml.read_records(str(out)) == {"/r/t.py::parent": {1, 2}}


def test_sitecustomize_shim_is_valid_python_and_starts_the_recorder():
    compile(ml.SITECUSTOMIZE, "sitecustomize.py", "exec")
    assert "start_from_env()" in ml.SITECUSTOMIZE
    assert "_mutation_linemap.py" in ml.SITECUSTOMIZE


# --- second pass (2026-12-03): survivors of the own-suite mutation run ---------------------

def test_a_record_that_does_not_parse_is_skipped_even_when_it_sorts_first(tmp_path):
    (tmp_path / "0-broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "1-good.json").write_text(json.dumps({"t": [1]}), encoding="utf-8")
    assert ml.read_records(str(tmp_path)) == {"t": {1}}
    (tmp_path / "1-good.json").unlink()
    assert ml.read_records(str(tmp_path)) == {}


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")
def test_each_callback_disables_itself_so_a_line_costs_one_call(fresh_state, monkeypatch):
    """The docstring's cost model: PY_START returns DISABLE everywhere, and each LINE event
    returns DISABLE until the next restart_events()."""
    monkeypatch.delenv(ml.ENV_TEST, raising=False)
    fresh_state["target"] = "/no/such/target.py"
    code = test_each_callback_disables_itself_so_a_line_costs_one_call.__code__
    assert ml._on_start(code, 0) is sys.monitoring.DISABLE
    assert ml._on_line(code, 7) is sys.monitoring.DISABLE
    assert fresh_state["hits"] == {ml.OUTSIDE: {7}}


class _FakeMonitoring:
    """Stands in for sys.monitoring so start() can be driven without a real tool id."""

    def __init__(self, taken=(), refuse=()):
        self.events = sys.monitoring.events if hasattr(sys, "monitoring") else None
        self.DISABLE = object()
        self.taken = set(taken)
        self.refuse = set(refuse)
        self.used, self.registered, self.restarts = [], [], 0

    def get_tool(self, i):
        return "someone-else" if i in self.taken else None

    def use_tool_id(self, i, name):
        if i in self.taken or i in self.refuse:
            raise ValueError(f"tool {i} is already in use")
        self.used.append(i)

    def register_callback(self, tool, event, fn):
        self.registered.append((tool, event))

    def set_events(self, tool, events):
        self.registered.append((tool, "set_events"))

    def restart_events(self):
        self.restarts += 1


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")
def test_start_returns_false_when_every_tool_id_is_taken(monkeypatch, fresh_state):
    fake = _FakeMonitoring(taken=range(1, 6))
    monkeypatch.setattr(sys, "monitoring", fake)
    assert ml.start("/x.py", "/out") is False
    assert fresh_state["tool"] is None
    assert fake.registered == [] and fake.used == []


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")
def test_start_skips_an_id_lost_to_a_race_and_takes_the_next(monkeypatch, fresh_state):
    """get_tool said free, use_tool_id refused: someone took it in between."""
    fake = _FakeMonitoring(refuse={1})
    monkeypatch.setattr(sys, "monitoring", fake)
    assert ml.start("/x.py", "/out") is True
    assert fresh_state["tool"] == 2
    assert fake.used == [2]
    assert {t for t, _ in fake.registered} == {2}


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs Python 3.12+")
def test_logstart_restarts_events_only_while_recording(monkeypatch, fresh_state):
    fake = _FakeMonitoring()
    monkeypatch.setattr(sys, "monitoring", fake)
    monkeypatch.setenv(ml.ENV_TEST, "")
    ml.pytest_runtest_logstart("t.py::a", None)
    assert fake.restarts == 0, "not recording: nothing to restart"
    fresh_state["tool"] = 3
    ml.pytest_runtest_logstart("t.py::b", None)
    assert fake.restarts == 1
