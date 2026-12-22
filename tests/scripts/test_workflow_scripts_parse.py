"""Every workflow script parses as the Workflow tool runs it: an async function body after `meta`.

A prompt inside a template literal that holds an unescaped backtick is a SyntaxError, and the
workflow then dies before any agent starts. `node --check` is not used: a script may hold a
top-level `return`, which a module refuses and the Workflow tool accepts.
"""
import json
import re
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

READ_ARGS = """
const { head, args } = JSON.parse(require('fs').readFileSync(0, 'utf8'));
process.stdout.write(new Function('args', head + '; return `${OUT_DIR}/${cfg.date}`;')(args));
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
    cfg = {"date": "010126", "reader": hostile, "purpose": hostile,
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


def _read_args(**over):
    src = (ROOT / ".claude" / "workflows" / "research-audit.js").read_text(encoding="utf-8")
    head = src[src.index("const cfg ="):src.index("const ANGLES =")]
    args = {"systems": [{"name": "a system", "angles": ["an angle"]}], "date": "010126", **over}
    return _node(READ_ARGS, json.dumps({"head": head, "args": args}))


@pytest.mark.parametrize("over,want", [
    ({}, "output/analysis/010126"),
    ({"outDir": "output/acme-ai"}, "output/acme-ai/010126"),
    ({"outDir": "output/v1.2_x/a-b"}, "output/v1.2_x/a-b/010126"),
])
def test_research_audit_accepts_a_date_and_a_plain_relative_path(over, want):
    r = _read_args(**over)
    assert (r.returncode, r.stdout) == (0, want), r.stderr


SHAPES = ["$(id)", "`id`", ";id", "&id", "|id", "\nid", "\n", "$HOME", "${HOME}", "<<x", ">x", " x",
          '"', "'", "\\", "*", "~", "#x", "\u2028id"]


@pytest.mark.parametrize("value", [v for s in SHAPES for v in (f"010126{s}", f"{s}010126")]
                         + ["today", "2026-01-01", "-10126", "01012026", "10126", ""])
def test_research_audit_refuses_any_other_date(value):
    r = _read_args(date=value)
    assert r.returncode != 0 and "args.date" in r.stderr


@pytest.mark.parametrize("value", [v for s in SHAPES for v in (f"output/a{s}", f"{s}output/a", f"output/{s}/a")]
                         + ["-output", "output/-a", "../a", "output/../a", "/tmp/a", "output/", "output//a", "."])
def test_research_audit_refuses_any_other_out_dir(value):
    r = _read_args(outDir=value)
    assert r.returncode != 0 and "args.outDir" in r.stderr


def test_only_checked_values_are_interpolated_into_the_verify_commands():
    """The command lines hold only the path and date checked above; the ternaries hold fixed text."""
    src = (ROOT / ".claude" / "workflows" / "research-audit.js").read_text(encoding="utf-8")
    assert "verifyPhasePrompt(outPath)" in src
    assert "const outPath = `${OUT_DIR}/${cfg.date}-best-practices-audit.md`" in src
    lines = [ln for ln in src.splitlines() if ln.startswith("  PYTHONIOENCODING=utf-8 python3 tools/")]
    assert len(lines) == 2
    assert set(re.findall(r"\$\{([^}]*)\}", "\n".join(lines))) == {
        "path", "cfg.date",
        "cfg.protect ? ' --protect \"$(cat -- <file:protect>)\"' : ''",
        "cfg.knownErrors ? ' --known-errors \"$(cat -- <file:known_errors>)\"' : ''"}
