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


# --- SM-9 source fix: the voice hook's own BLOCK message says the same thing ---
# The skill step reaches a session only if it reads that step; the hook's BLOCK
# message is printed at the moment of every block, from any skill. The change is
# staged under output/overnight-120126/L5-staging/ (brief rule 5): this test is red
# on tools/ until the owner installs it, and green with STAGED_HOOKS_DIR pointed at
# the staged copy.

def test_sm9_voice_hook_block_message_requires_a_sourced_rewrite(monkeypatch, tmp_path, capsys):
    import importlib.util
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _voice_hooks_under_test as vh

    script = vh.tools_dir() / "check_draft_voice.py"
    spec = importlib.util.spec_from_file_location("check_draft_voice_l5_sm9", script)
    cdv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cdv)

    draft = tmp_path / ".pending-draft.txt"
    draft.write_text("TO: a@example.com\nSUBJECT: hi\nBODY:\nI genuinely enjoyed it.\n",
                     encoding="utf-8")
    source = tmp_path / ".pending-draft.source"
    source.write_text("draft-email\n2026-12-01T22:00:00\n", encoding="utf-8")
    monkeypatch.setattr(cdv, "DRAFT_FILE", draft)
    monkeypatch.setattr(cdv, "SOURCE_FILE", source)
    monkeypatch.setattr(cdv, "PERSONAL_RECIPIENTS_FILE", tmp_path / "absent.txt")
    # Pinned gate, never the real files (as in test_check_draft_voice_main._setup):
    # the owner's gate text, which blocks "genuinely"; no per-user table.
    voice_ref = tmp_path / "voice-reference.md"
    voice_ref.write_text("# Voice\n\n" + cdv.owner_gate_text(), encoding="utf-8")
    monkeypatch.setattr(cdv, "VOICE_REFERENCE", voice_ref)
    monkeypatch.setitem(cdv.load_user_table.__globals__, "USER_TABLE_PATH",
                        tmp_path / "no-user-list.txt")
    monkeypatch.setattr(cdv, "read_hook_command",
                        lambda: "PYTHONIOENCODING=utf-8 python3 tools/open_draft.py")
    monkeypatch.delenv("DRAFT_OVERRIDE", raising=False)

    with pytest.raises(SystemExit) as exc:
        cdv.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert "voice anti-patterns" in err
    lowered = err.lower()
    assert "transcript" in lowered and "dictation" in lowered
    assert "never a new claim" in lowered
    assert "re-check every claim in the rewritten sentence" in lowered


# --- SM-8: read the transcript line before a remembered quote drives a decision ---

SM8_LABEL = "**Check a quote before it drives a decision (mandatory):**"


def test_sm8_debrief_reads_the_transcript_line_before_a_quote_drives_a_decision():
    """The check sits in Step 5, where the interviewer-signal and next-step read is made."""
    step5 = _between(_skill("debrief"), "### Step 5: Final scores + interviewer signal",
                     "### Step 6:")
    assert SM8_LABEL in step5
    step = step5.split(SM8_LABEL, 1)[1].split("\n\n", 1)[0]
    lowered = step.lower()
    assert "read the transcript line" in lowered
    # Both directions fired (2026-06-30 transcript wrong; 2026-08-26 recollection wrong).
    assert "neither" in lowered and "authoritative" in lowered
    assert "decision" in lowered and "system change" in lowered
    assert "SM-8" in step


# --- SM-25: /verify lists the active review exceptions, read from the gate's constants ---
# One definition: the exception windows are cross_model_gate.py's `*_UNTIL = date(...)`
# constants. The skill names each constant and never retypes its date, so the skill and
# the gate cannot disagree about which exceptions exist or when they end.

import re as _re

GATE_SRC = ROOT / "tools" / "cross_model_gate.py"
_UNTIL_RE = _re.compile(r"^([A-Z][A-Z0-9_]*_UNTIL)\s*=\s*date\((\d{4}),\s*(\d{1,2}),\s*(\d{1,2})\)",
                        _re.MULTILINE)


def _gate_exceptions() -> dict[str, str]:
    found = {m.group(1): f"{int(m.group(2)):04d}-{int(m.group(3)):02d}-{int(m.group(4)):02d}"
             for m in _UNTIL_RE.finditer(GATE_SRC.read_text(encoding="utf-8"))}
    assert found, "no *_UNTIL exception constants parsed from cross_model_gate.py"
    return found


def test_sm25_verify_skill_names_every_gate_exception_constant():
    text = _skill("verify")
    section = _between(text, "**Active review exceptions (read the gate, not this file):**", "\n\n")
    for name in _gate_exceptions():
        assert f"`{name}`" in section, f"/verify does not name {name}"
    assert "SM-25" in section


def test_sm25_verify_skill_never_retypes_an_exception_date():
    text = _skill("verify")
    for name, iso in _gate_exceptions().items():
        assert iso not in text, f"/verify retypes {name}'s date {iso}; name the constant instead"


def test_sm25_verify_skill_does_not_say_fable_never_counts_unconditionally():
    """The sentence that disagreed with the gate during the sole-reviewer window."""
    text = _skill("verify")
    assert "and `fable` never counts toward the total." not in text
    assert "so Fable alone does not." not in text
