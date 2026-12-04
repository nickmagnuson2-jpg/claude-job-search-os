"""The drafting skills stage the draft BEFORE presenting it in chat.

The check_email_block_in_chat.py Stop hook (L2, ruled 2026-12-02 14:33) exempts an
email block in the final chat message only when its text is in a draft file staged
this session. A skill that presents first and writes tools/.pending-draft.txt after
would be blocked at the end of the turn. These tests pin the order in each drafting
skill's present step: stage, marker, present, then open_draft.py.

This is an ORDER check on the SKILL.md text: it proves the step order a session reads,
not that a session follows it. Swapping the order back makes it fail.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".claude" / "skills"
DRAFTING = ["draft-email", "follow-up", "cold-outreach"]

HEADING = re.compile(r"^#{3,4} Step \d+: Stage, Then Present Draft$", re.MULTILINE)
NEXT_STEP = re.compile(r"^#{3,4} Step \d+:", re.MULTILINE)


def _present_step(skill: str) -> str:
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    m = HEADING.search(text)
    assert m, f"{skill}: no 'Stage, Then Present Draft' step"
    rest = text[m.end():]
    nxt = NEXT_STEP.search(rest)
    return rest[: nxt.start()] if nxt else rest


def _pos(section: str, needle: str, skill: str) -> int:
    i = section.find(needle)
    assert i >= 0, f"{skill}: {needle!r} missing from the present step"
    return i


@pytest.mark.parametrize("skill", DRAFTING)
def test_stage_marker_present_open_in_that_order(skill):
    s = _present_step(skill)
    stage = _pos(s, "**1. Stage the draft.** Write `tools/.pending-draft.txt`", skill)
    marker = _pos(s, "**2. Write the marker.**", skill)
    present = _pos(s, "**3. Present the draft**", skill)
    message = _pos(s, "### Message", skill)
    open_draft = _pos(s, "Then automatically run `python3 tools/open_draft.py`", skill)
    assert stage < marker < present < message < open_draft, (
        f"{skill}: order must be stage < marker < present < message template < open_draft"
    )


@pytest.mark.parametrize("skill", DRAFTING)
def test_presented_message_is_the_staged_body(skill):
    s = _present_step(skill)
    assert "The Message section is the staged `BODY:` verbatim" in s
    assert "restage, refresh the marker, then show the revision" in s
    assert "no Markdown added inside it" in s and "no `[link]` placeholders" in s


@pytest.mark.parametrize("skill", DRAFTING)
def test_no_present_then_stage_wording_left(skill):
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "After presenting the draft" not in text
