"""Mandatory skill steps for skills-maintenance rows SM-9, SM-8, SM-25 and SM-26.

Each test reads the step text from the SKILL.md that must carry it. This is a
PRESENCE check: it proves the step is in the skill, not that a session follows it.
Removing a step makes its test fail (shown by hand mutation, recorded with
design_checklist.py mutation-record).

Source rows: output/skills-maintenance/backlog.md (SM-8, SM-9, SM-25, SM-26).
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".claude" / "skills"


def _skill(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def _between(text: str, start: str, end: str) -> str:
    assert start in text, f"anchor missing: {start!r}"
    tail = text.split(start, 1)[1]
    assert end in tail, f"anchor missing after start: {end!r}"
    return tail.split(end, 1)[0]


# --- SM-9: after a voice-hook block, the rewrite is sourced, never a new claim ---

SM9_LABEL = "**If `check_draft_voice.py` blocks the draft (mandatory):**"


@pytest.mark.parametrize("skill", ["draft-email", "follow-up"])
def test_sm9_block_rewrite_step_sits_at_the_open_draft_call(skill):
    """The step must sit where the block happens: between the open_draft.py run and the archive save."""
    section = _between(
        _skill(skill),
        "Then automatically run `python3 tools/open_draft.py`",
        "**After opening the draft**",
    )
    assert SM9_LABEL in section
    step = section.split(SM9_LABEL, 1)[1]
    lowered = step.lower()
    # The replacement comes from a source, never from new wording that adds a claim.
    assert "transcript" in lowered
    assert "dictation" in lowered
    assert "never a new claim" in lowered
    # Every claim in the rewritten sentence is re-checked, not only the blocked phrase.
    assert "re-check every claim in the rewritten sentence" in lowered
    # The origin row, so a later reader can find the fires.
    assert "SM-9" in step
