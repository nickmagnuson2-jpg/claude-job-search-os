"""Every workflow script parses as the Workflow tool runs it: an async function body after `meta`.

A prompt inside a template literal that holds an unescaped backtick is a SyntaxError, and the
workflow then dies before any agent starts. `node --check` is not used: a script may hold a
top-level `return`, which a module refuses and the Workflow tool accepts.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".claude" / "workflows").glob("*.js"))

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

PARSE = """
let src = require('fs').readFileSync(0, 'utf8').replace(/^export const meta/m, 'const meta');
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
new AsyncFunction(src);
"""

RENDER = """
const { fn, cfg } = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const make = new Function('cfg', 'SUBJECT', fn + '; return verifyPhasePrompt;');
process.stdout.write(make(cfg, 'a subject')('output/x/audit.md'));
"""


def _node(script, stdin):
    return subprocess.run([shutil.which("node"), "-e", script], input=stdin,
                          capture_output=True, text=True, timeout=30)


def test_there_are_workflows_to_parse():
    assert len(WORKFLOWS) >= 3


@pytest.mark.parametrize("wf", WORKFLOWS, ids=lambda p: p.name)
def test_a_workflow_script_parses(wf):
    r = _node(PARSE, wf.read_text(encoding="utf-8"))
    assert r.returncode == 0, r.stderr


def test_an_unescaped_backtick_in_a_prompt_is_refused():
    assert _node(PARSE, "export const meta = {}\nreturn `uses `.` and `_` only`\n").returncode != 0


def test_the_research_audit_verify_prompt_renders_the_by_file_rule():
    src = (ROOT / ".claude" / "workflows" / "research-audit.js").read_text(encoding="utf-8")
    start = src.index("function verifyPhasePrompt(")
    fn = src[start:src.index("\n}\n", start) + 2]
    hostile = "$(touch pwned) `id`"
    cfg = {"date": "2026-01-01", "reader": hostile, "purpose": hostile,
           "protect": hostile, "knownErrors": hostile}
    r = _node(RENDER, json.dumps({"fn": fn, "cfg": cfg}))
    assert r.returncode == 0, r.stderr
    assert "digits, `.`, `_`, `-` and `/` and is never made from the value" in r.stdout
    assert "a command shows `<file:NAME>`" in r.stdout
    commands = [ln for ln in r.stdout.splitlines() if "python3 tools/" in ln and ln.startswith("  ")]
    assert len(commands) == 2
    for line in commands:
        assert "pwned" not in line and "`" not in line
    for name in ("reader", "purpose", "protect", "known_errors"):
        assert f'"$(cat -- <file:{name}>)"' in commands[0]
