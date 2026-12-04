#!/usr/bin/env python3
"""
check_swarm_retro.py - PreToolUse hook for the `Workflow` tool: refuse to start a new overnight
swarm while an earlier swarm has no passing retro or has undisposed lessons.

WHY THIS EXISTS
---------------
tools/launch_swarm.py refuses a launch while an earlier swarm's lessons have no disposition
(lesson_problems) and while an earlier swarm has no RETRO.md that passes tools/swarm_retro.py
check (retro_problems). On 2026-12-03 swarm-120326 was started with the Workflow tool (an inline
script named 'swarm-120326'), never through launch_swarm: no brief, no brief review, and 95
lesson rows of swarm 1202 without a disposition, which launch_swarm would have refused. The
Workflow tool is the launch path swarms now take, so the check sits on it.

WHAT IT CHECKS
--------------
The script is the inline `script`, or the file `scriptPath` names (relative to the payload cwd,
CLAUDE_PROJECT_DIR or the process cwd, or absolute). Its `name:` decides:
  - any literal `name:` (comments stripped) containing 'swarm', or starting with 'overnight' (any
    case, leading space allowed), makes it a swarm launch. The stem is the MMDDYY[x] after
    'swarm-' or 'overnight-'. No valid stem ('swarm-tonight', 'swarm-1204'): BLOCK. (Replay of 98
    Workflow calls in the project's transcripts, 2026-12-04: 11 dated swarm launches, 86 not a
    swarm, 1 non-swarm name blocked, 'swarm-comparison'; Codex called that a false positive and
    Grok called the opposite rule a P0; the block is kept, its message says how to name a swarm.)
    A scriptPath that cannot be read and itself names a swarm or overnight: BLOCK.
  - a name that is not one literal (a variable, a template with ${...}, 'swarm-' + d) or no name
    at all, and the
    word 'swarm' anywhere in the script, any case: BLOCK, because the launch cannot be dated
    (red team P0 1).
  - otherwise not a swarm: allow.
For a swarm launch it runs `tools/swarm_retro.py gate --stem <stem> --via workflow --record` as a
subprocess, so the decision has one definition (swarm_retro.gate_problems): the stem must be today
(or yesterday before noon), every OTHER swarm since swarm_retro.RETRO_REQUIRED_FROM must have a
passing retro, and no earlier swarm may have undisposed lessons. A launch that passes is appended
to output/swarm-launches.jsonl, which `due` reads, so a swarm that writes no folder is still due.

STATED SCOPE: only the Workflow tool is seen. A swarm started with Agent fan-out, headless
`claude -p`, or by hand is not; nor is a worktree whose .claude/settings.json does not carry this
hook. See tools/swarm_retro.py STATED SCOPE.

BLOCK tier (exit 2): PreToolUse stderr at exit 0 reaches nobody. FAIL-OPEN (exit 0): an
unparseable payload, another tool, or a Workflow that is not a swarm. FAIL-CLOSED (exit 2) for a
swarm launch when the gate cannot run or answers anything but ok/0 or refused/1.

Origin: owner, 2026-12-04 ("a codified retro template ... wired in correctly into the knowledge
base"); output/swarm-120326/RETRO.md finding F1; red team and reviews of retro-1204.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402

TOOLS = Path(__file__).resolve().parent
NAME_RE = re.compile(r"""\bname\s*:\s*(['"`])(.*?)\1""", re.S)
STEM_RE = re.compile(r"(?:swarm|overnight)-(\d{6}[a-z]?)(?![0-9])", re.I)
SWARM_WORD_RE = re.compile(r"swarm|^\s*overnight", re.I)
COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
NAME_BUILT_RE = re.compile(r"""\bname\s*:\s*(?:[A-Za-z_$(]|`[^`]*\$\{|(['"`])[^'"`]*\1\s*[+.])""")
CHECK_TIMEOUT_S = 90
UNREADABLE = object()


def script_text(tool_input: dict, cwd: str | None = None):
    """The workflow script's text, '' when there is none, (UNREADABLE, path) when scriptPath
    names a file that cannot be read."""
    if isinstance(tool_input.get("script"), str) and tool_input["script"].strip():
        return tool_input["script"]
    sp = tool_input.get("scriptPath")
    if not (isinstance(sp, str) and sp.strip()):
        return ""
    sp = sp.strip()
    cands = [sp] if os.path.isabs(sp) else [os.path.join(r, sp) for r in
                                            (cwd, os.environ.get("CLAUDE_PROJECT_DIR"), os.getcwd()) if r]
    for c in cands:
        if os.path.isfile(c):
            try:
                return Path(c).read_text(errors="replace")
            except OSError:
                return (UNREADABLE, sp)
    return (UNREADABLE, sp)


def classify(text) -> tuple:
    """('none', None) not a swarm; ('stem', '120426b') a dated swarm; ('undated', why)."""
    if isinstance(text, tuple) and text and text[0] is UNREADABLE:
        if re.search(r"swarm|overnight", text[1], re.I):
            return "undated", f"the workflow's scriptPath {text[1]!r} names a swarm and cannot be read"
        return "none", None
    text = COMMENT_RE.sub("", text or "")
    literal = [m.group(2).strip() for m in NAME_RE.finditer(text)
               if "${" not in m.group(2) and not re.match(r"\s*[+.]", text[m.end():])]
    swarmish = [n for n in literal if SWARM_WORD_RE.search(n)]
    for n in swarmish:
        s = STEM_RE.search(n)
        if s:
            return "stem", s.group(1).lower()
    if swarmish:
        return "undated", f"workflow name {swarmish[0]!r} names a swarm but carries no MMDDYY date"
    built = NAME_BUILT_RE.search(text) or not literal
    if built and re.search(r"swarm", text, re.I):
        return "undated", ("the workflow mentions a swarm but its name is not a literal string, so "
                           "the launch cannot be dated; write name: 'swarm-MMDDYY' as a literal")
    return "none", None


def gate(stem: str, tools: Path = TOOLS) -> list:
    """The problems swarm_retro.py gate reports for a launch of swarm `stem`; [] lets it start."""
    try:
        r = subprocess.run([sys.executable, str(tools / "swarm_retro.py"), "gate", "--stem", stem,
                            "--via", "workflow", "--record"], capture_output=True, text=True,
                           timeout=CHECK_TIMEOUT_S, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        d = json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return [f"the retro gate could not run ({type(exc).__name__})"]
    if r.returncode == 0 and d.get("status") == "ok":
        return []
    if r.returncode == 1 and d.get("status") == "refused" and d.get("problems"):
        return [str(x) for x in d["problems"]]
    return [f"the retro gate answered rc={r.returncode}: {(r.stderr or r.stdout)[-300:]}"]


def main() -> None:
    p = read_payload()
    if not p.ok or not isinstance(p.data, dict):
        sys.exit(0)
    data = p.data
    if (data.get("tool_name") or "Workflow") != "Workflow":
        sys.exit(0)
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        sys.exit(0)
    kind, val = classify(script_text(tool_input, data.get("cwd")))
    if kind == "none":
        sys.exit(0)
    probs = [val] if kind == "undated" else gate(val)
    if not probs:
        sys.exit(0)
    label = f"swarm-{val}" if kind == "stem" else "this swarm"
    print(f"BLOCKED: {label} may not start. tools/launch_swarm.py and this hook refuse a new swarm "
          f"that is not named with today's date, or while an earlier swarm has no passing retro or "
          f"has lessons without a disposition:", file=sys.stderr)
    for x in probs:
        print(f"  - {x}", file=sys.stderr)
    print("Write the retro from framework/templates/swarm-retro.md and dispose the lessons; do "
          "not rename the workflow to get past this.", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
