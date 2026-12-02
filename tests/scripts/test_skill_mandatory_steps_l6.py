"""Mandatory skill steps for the skills-maintenance rows fixed in swarm 120226 lane L6.

Each test reads the step text from the SKILL.md that must carry it. This is a
PRESENCE (and where stated, ORDER) check: it proves the step is in the skill a
session loads, not that a session follows it. Removing a step makes its test fail
(shown by hand mutation, recorded with design_checklist.py mutation-record).

Source rows: output/skills-maintenance/backlog.md.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".claude" / "skills"


def _skill(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def _between(text: str, start: str, end: str) -> str:
    assert start in text, f"anchor missing: {start!r}"
    tail = text.split(start, 1)[1]
    assert end in tail, f"anchor missing after start: {end!r}"
    return tail.split(end, 1)[0]


# --- SM-10: the ask goes in the first paragraph (/cold-outreach) ---

def test_sm10_cold_outreach_structure_puts_the_ask_second():
    email = _between(_skill("cold-outreach"), "**Email (default):**", "**LinkedIn connect request:**")
    items = re.findall(r"^\s+(\d)\. \*\*([^*]+)\*\*", email, re.MULTILINE)
    names = [n for _, n in items]
    assert names.index("Low-pressure ask") == 1, names
    assert names.index("Low-pressure ask") < names.index("Credibility line")


def test_sm10_cold_outreach_guardrail_requires_ask_in_first_paragraph():
    guard = _between(_skill("cold-outreach"), "**Flow-gap guardrails", "### Step 6b")
    assert "6. **The ask is in the first paragraph (mandatory).**" in guard
    assert "More than one: move the ask up" in guard
    assert "say so in the Step 8 block" in guard
