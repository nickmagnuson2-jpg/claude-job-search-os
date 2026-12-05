"""Edge cases of tools/check_swarm_retro.py that its mutation run (retro-1204 landing round,
2026-12-04) showed no test observed: the script_text fallbacks, the gate's could-not-run path,
and main's fail-open exits. Kept apart from tests/scripts/test_check_swarm_retro.py, which is
guard infrastructure."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import check_swarm_retro as hook  # noqa: E402

SCRIPT = "export const meta = {\n  name: '%s',\n  description: 'x',\n}\n"


@pytest.mark.parametrize("tool_input", [{}, {"scriptPath": "   "}, {"scriptPath": 7}, {"script": "  "}])
def test_no_script_and_no_script_path_is_empty_text(tool_input):
    assert hook.script_text(tool_input) == ""


def test_a_later_root_is_tried_when_the_first_has_no_such_file(tmp_path, monkeypatch):
    (tmp_path / "w.js").write_text(SCRIPT % "swarm-120526")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    text = hook.script_text({"scriptPath": "w.js"}, str(tmp_path / "no-such-dir"))
    assert hook.classify(text) == ("stem", "120526")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_an_existing_file_that_cannot_be_read_is_unreadable(tmp_path):
    f = tmp_path / "swarm-120526.js"
    f.write_text(SCRIPT % "swarm-120526")
    f.chmod(0)
    try:
        got = hook.script_text({"scriptPath": str(f)})
    finally:
        f.chmod(0o600)
    assert got == (hook.UNREADABLE, str(f))
    assert hook.classify(got)[0] == "undated"


def test_gate_reports_a_gate_that_prints_no_json(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "swarm_retro.py").write_text("print('not json')\n")
    assert hook.gate("120426", tools) == ["the retro gate could not run (JSONDecodeError)"]


def _run_main(monkeypatch, ok, data, probs):
    monkeypatch.setattr(hook, "read_payload", lambda: SimpleNamespace(ok=ok, data=data))
    seen = []
    monkeypatch.setattr(hook, "gate", lambda stem: seen.append(stem) or probs)
    with pytest.raises(SystemExit) as e:
        hook.main()
    return e.value.code, seen


SWARM = {"script": SCRIPT % "swarm-120426"}


@pytest.mark.parametrize("ok,data", [
    (False, {"tool_name": "Workflow", "tool_input": SWARM}),   # payload not parsed: fail open
    (True, ["not", "a", "dict"]),
    (True, {"tool_name": "Bash", "tool_input": SWARM}),        # another tool, even with a script
    (True, {"tool_name": "Workflow", "tool_input": ["x"]}),    # tool_input not an object
])
def test_main_fails_open_without_running_the_gate(monkeypatch, ok, data):
    assert _run_main(monkeypatch, ok, data, ["swarm 1203: no retro"]) == (0, [])


def test_a_payload_without_tool_name_is_read_as_workflow(monkeypatch):
    assert _run_main(monkeypatch, True, {"tool_input": SWARM}, ["x"]) == (2, ["120426"])


def test_the_block_message_says_what_to_do(monkeypatch, capsys):
    _run_main(monkeypatch, True, {"tool_name": "Workflow", "tool_input": SWARM}, ["x"])
    err = capsys.readouterr().err
    assert "Write the retro from framework/templates/swarm-retro.md" in err
    assert "do not rename the workflow" in err
