"""tests for tools/check_swarm_retro.py (PreToolUse, Workflow): a new swarm is refused when its name
cannot be dated, or while an earlier one has no passing retro or has undisposed lessons.
Red team retro-1204 P0 1 shapes: reuse, older or impossible date, case, leading space, a name
built in a variable, the overnight- form, an unreadable scriptPath."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import check_swarm_retro as hook  # noqa: E402

SCRIPT = "export const meta = {\n  name: '%s',\n  description: 'x',\n}\n"


@pytest.mark.parametrize("name,want", [
    ("swarm-120426", ("stem", "120426")),
    ("swarm-120326-gate", ("stem", "120326")),
    ("swarm-120426b", ("stem", "120426b")),
    ("SWARM-120426B", ("stem", "120426b")),            # case
    (" swarm-120426", ("stem", "120426")),             # leading space
    ("overnight-120426", ("stem", "120426")),          # the overnight- form
    ("swarm-1204", ("undated", None)),                 # too few digits
    ("swarm-tonight", ("undated", None)),              # Grok fix-round F1
    ("swarm-comparison", ("undated", None)),           # 1 of 98 historical calls; kept blocked
    ("Swarm", ("undated", None)),
    ("overnight", ("undated", None)),
    ("plan-hardening", ("none", None)),
    ("promotion-drain-overnight", ("none", None)),     # 'overnight' not at the start
])
def test_classify_literal_names(name, want):
    kind, val = hook.classify(SCRIPT % name)
    assert kind == want[0]
    if kind == "stem":
        assert val == want[1]


def test_an_impossible_date_reaches_the_gate_which_refuses_it():
    """'139926' is six digits, so the hook passes it on; swarm_retro.gate_problems refuses it."""
    assert hook.classify(SCRIPT % "swarm-139926") == ("stem", "139926")


@pytest.mark.parametrize("script", [
    "const N = 'swarm-' + day\nexport const meta = { name: N }\n",
    "export const meta = { name: `swarm-${day}` }\n",
    "export const meta = { description: 'the overnight swarm' }\n",
    "export const meta = { name: 'swarm-' + '120426' }\n",            # Grok fix-round F1
    "export const meta = { name: 'swarm-'.concat(d) }\n",
])
def test_a_swarm_whose_name_is_built_or_missing_is_blocked(script):
    assert hook.classify(script)[0] == "undated"


def test_a_comment_before_meta_does_not_hide_the_swarm_name():
    s = "// name: 'helper'\n" + SCRIPT % "swarm-120426"
    assert hook.classify(s) == ("stem", "120426")


def test_a_commented_swarm_name_does_not_block_an_ordinary_workflow():
    """Codex fix-round F4."""
    assert hook.classify("// name: 'swarm-comparison'\n" + SCRIPT % "research-audit") == ("none", None)
    assert hook.classify("/* name: 'swarm-120426' */\n" + SCRIPT % "research-audit") == ("none", None)


def test_a_non_swarm_workflow_that_mentions_swarm_is_allowed():
    s = SCRIPT % "settle-rerun" + "// reads the swarm's ledger\n"
    assert hook.classify(s) == ("none", None)


def test_script_path_is_read_and_an_unreadable_swarm_path_blocks(tmp_path):
    f = tmp_path / "w.js"
    f.write_text(SCRIPT % "swarm-120526")
    assert hook.classify(hook.script_text({"scriptPath": "w.js"}, str(tmp_path))) == ("stem", "120526")
    assert hook.classify(hook.script_text({"scriptPath": str(f)})) == ("stem", "120526")
    gone = hook.script_text({"scriptPath": "Overnight-120526.js"}, str(tmp_path))
    assert hook.classify(gone)[0] == "undated"
    other = hook.script_text({"scriptPath": "review.js"}, str(tmp_path))
    assert hook.classify(other) == ("none", None)


def _stub(tmp_path, rc, payload):
    """A tools/ dir whose swarm_retro.py prints `payload` and exits `rc`, recording its argv."""
    tools = tmp_path / "tools"
    tools.mkdir(exist_ok=True)
    (tools / "swarm_retro.py").write_text(
        "import json, sys\n"
        f"open({str(tmp_path / 'argv.json')!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print({json.dumps(payload)!r})\n"
        f"sys.exit({rc})\n")
    return tools


def test_gate_passes_ok_and_reports_refusals(tmp_path):
    ok = _stub(tmp_path, 0, {"status": "ok", "problems": []})
    assert hook.gate("120426", ok) == []
    assert json.loads((tmp_path / "argv.json").read_text()) == [
        "gate", "--stem", "120426", "--via", "workflow", "--record"]
    no = _stub(tmp_path, 1, {"status": "refused", "problems": ["swarm 1203 has no passing retro"]})
    assert hook.gate("120426", no) == ["swarm 1203 has no passing retro"]


@pytest.mark.parametrize("rc,payload", [(2, {"status": "error"}), (0, {"status": "refused"}),
                                        (1, {"status": "refused", "problems": []}), (1, {})])
def test_gate_fails_closed_on_any_other_answer(tmp_path, rc, payload):
    assert hook.gate("120426", _stub(tmp_path, rc, payload))


def test_gate_fails_closed_when_the_tool_is_missing(tmp_path):
    (tmp_path / "tools").mkdir()
    probs = hook.gate("120426", tmp_path / "tools")
    assert len(probs) == 1 and "rc=2" in probs[0]


def _run_main(monkeypatch, payload, probs):
    monkeypatch.setattr(hook, "read_payload", lambda: SimpleNamespace(ok=True, data=payload))
    seen = []
    monkeypatch.setattr(hook, "gate", lambda stem: seen.append(stem) or probs)
    with pytest.raises(SystemExit) as e:
        hook.main()
    return e.value.code, seen


def test_main_blocks_a_swarm_with_problems_and_passes_the_rest(monkeypatch, capsys):
    wf = {"tool_name": "Workflow", "tool_input": {"script": SCRIPT % "swarm-120426"}}
    assert _run_main(monkeypatch, wf, ["swarm 1203: no retro"]) == (2, ["120426"])
    assert "BLOCKED: swarm-120426" in capsys.readouterr().err
    assert _run_main(monkeypatch, wf, []) == (0, ["120426"])
    built = {"tool_name": "Workflow", "tool_input": {"script": "const N = 'swarm-' + d\nexport const meta = { name: N }"}}
    assert _run_main(monkeypatch, built, []) == (2, [])          # undated: blocked without the gate
    other = {"tool_name": "Workflow", "tool_input": {"script": SCRIPT % "research-audit"}}
    assert _run_main(monkeypatch, other, ["x"]) == (0, [])
    bash = {"tool_name": "Bash", "tool_input": {"command": "x"}}
    assert _run_main(monkeypatch, bash, ["x"]) == (0, [])


def test_the_hook_runs_end_to_end_against_the_real_gate(tmp_path):
    """Live smoke: the hook process reads a payload on stdin, runs the branch's swarm_retro.py gate,
    and blocks an impossible name (whatever the live retro state is)."""
    payload = {"tool_name": "Workflow", "tool_input": {"script": SCRIPT % "swarm-139926"}}
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "check_swarm_retro.py")],
                       input=json.dumps(payload), capture_output=True, text=True, timeout=120,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 2 and "no valid MMDDYY" in r.stderr, r.stderr
