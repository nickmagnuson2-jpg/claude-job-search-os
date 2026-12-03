"""The profile guard is CALLED at skill entry, never restated.

CLAUDE.md's profile guard (stop when data/profile.md or data/goals.md is missing or all
TODOs) has one executable definition: tools/profile_ready.py (L5, wiring-1202). The
generative and research skills call it as their first step. These tests pin:

  1. each named skill runs the exact call in an "Entry: Profile Guard" step that comes
     before every other step, says what to do on exit 2, and is allowed to run it;
  2. no SKILL.md anywhere restates the TODO test in prose, except the files listed in
     RESTATEMENT_ALLOWED with a reason (a new restatement fails);
  3. none of the named skills keeps a "proceed without a profile" fallback.

This checks the SKILL.md text a session loads, not that a session obeys it.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".claude" / "skills"

CALL = "PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py"
PERM = f"Bash({CALL}:*)"
ENTRY = "### Entry: Profile Guard (mandatory, runs first)"

GUARDED = [
    "generate-cv", "cover-letter", "apply", "cold-outreach",
    "research-company", "research-industry", "prep-interview",
]

# A prose restatement of the guard: a PARAGRAPH (wrapped lines joined) naming profile.md or
# goals.md together with the TODO test ("missing or all TODOs", "real content, not TODOs").
# Paragraph scope, not line scope: a restatement wrapped across two lines must still match.
RESTATEMENT = re.compile(
    r"(?is)(?=.*\b(?:profile|goals)\.md\b)(?=.*(?:all\s+TODOs?|real\s+content|not\s+(?:only\s+)?TODOs?))")


def _paragraphs(text: str):
    """(first line number, paragraph text) for each blank-line-separated block."""
    start, buf = None, []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip():
            if start is None:
                start = n
            buf.append(line.strip())
        elif buf:
            yield start, " ".join(buf)
            start, buf = None, []
    if buf:
        yield start, " ".join(buf)

# Skills that mention the TODO test for a different job than the guard. Each needs a reason.
RESTATEMENT_ALLOWED = {
    "import-cv": "builds profile.md; replaces TODO lines, does not gate on them",
    "start": "first-run setup; shows the TODO lines the import left, does not gate",
    "standup": "degrades (skips the goals section) rather than stopping; a different policy",
    "setup-goals": "writes goals.md; warns before overwriting real content, does not gate",
    "debrief": "matches on a goals.md Non-Negotiables line, not a profile gate",
    # Real restatements in skills outside L6's Owns (swarm 120226). Reported to the org on
    # 2026-12-02 for conversion to the call; remove each entry when its skill is converted.
    "scan-companies": "not L6-owned; restates the goals half; reported to the org 2026-12-02",
    "analyze-stream": "not L6-owned; restates the guard; reported to the org 2026-12-02",
    "discover-companies": "not L6-owned; restates the guard; reported to the org 2026-12-02",
    "outreach-batch": "not L6-owned; restates the guard; reported to the org 2026-12-02",
    "setup-voice": "not L6-owned; restates the profile half; reported to the org 2026-12-02",
    "scan-contacts": "restates the guard across two lines (Fable 1.F4); reported to the org 2026-12-02",
}


def _text(skill: str) -> str:
    return (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")


def _frontmatter(text: str) -> str:
    return text.split("---", 2)[1]


@pytest.mark.parametrize("skill", GUARDED)
def test_entry_step_runs_the_call_before_every_other_step(skill):
    text = _text(skill)
    instructions = text.split("## Instructions", 1)
    assert len(instructions) == 2, f"{skill}: no '## Instructions' section"
    body = instructions[1]
    entry = body.find(ENTRY)
    assert entry >= 0, f"{skill}: no '{ENTRY}' step"
    first_step = re.search(r"^#{3,4} Step ", body, re.MULTILINE)
    assert first_step and entry < first_step.start(), f"{skill}: the profile guard is not the first step"
    step = body[entry: first_step.start()]
    assert f"```bash\n{CALL}\n```" in step
    assert "Exit 2: stop" in step and "`message`" in step


@pytest.mark.parametrize("skill", GUARDED)
def test_skill_is_allowed_to_run_the_call(skill):
    fm = _frontmatter(_text(skill))
    line = next((l for l in fm.splitlines() if l.startswith("allowed-tools:")), None)
    if line is None:
        return  # no allowed-tools line: every tool is allowed
    assert PERM in line or re.search(r"(?:: |, )Bash(?:,|$)", line), f"{skill}: allowed-tools cannot run {CALL}"


# A "carry on without a profile" fallback, in any wording seen so far: "Proceed with
# generic candidate context", "proceed with a generic candidate context", "Proceed
# without personal details". Codex 2219.F1 found the first form the literal check missed.
FALLBACK = re.compile(r"(?i)\bproceed(?:ing)?\s+(?:with(?:out)?)\b[^.]{0,40}\b(?:generic\s+candidate|personal\s+details|candidate\s+context)")


@pytest.mark.parametrize("skill", GUARDED)
def test_no_generic_candidate_fallback_left(skill):
    # Paragraph scope (wrapped lines joined), so a fallback wrapped across lines still matches.
    hits = [f"{n}: {para[:120]}" for n, para in _paragraphs(_text(skill)) if FALLBACK.search(para)]
    assert not hits, f"{skill}: keeps a no-profile fallback: {hits}"


def test_fallback_signature_catches_every_known_wording():
    for old in (
        "- **No profile data**: Proceed with generic candidate context. Note in output:",
        "proceed with a generic candidate context",
        "- **Missing profile.md**: Proceed without personal details",
    ):
        assert FALLBACK.search(old), old
    wrapped = "- **No profile data**: Proceed with\ngeneric candidate context."
    assert any(FALLBACK.search(p) for _, p in _paragraphs(wrapped)), "wrapped fallback missed"
    assert not FALLBACK.search("Never fall back to a generic candidate.")
    assert not FALLBACK.search("Never research against a generic candidate.")


def test_no_skill_restates_the_todo_check():
    offenders = []
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        skill = path.parent.name
        if skill in RESTATEMENT_ALLOWED:
            continue
        for n, para in _paragraphs(path.read_text(encoding="utf-8")):
            if RESTATEMENT.search(para):
                offenders.append(f"{skill}/SKILL.md:{n}: {para[:120]}")
    assert not offenders, "restates the profile guard instead of calling tools/profile_ready.py:\n" + "\n".join(offenders)


def test_allowlist_entries_still_exist_and_have_reasons():
    for skill, reason in RESTATEMENT_ALLOWED.items():
        assert reason.strip(), skill
        assert (SKILLS / skill / "SKILL.md").exists(), f"stale allowlist entry: {skill}"


def test_restatement_signature_catches_the_old_prose():
    """The detector must flag the guard text the skills carried before this change."""
    old = [
        "Verify `data/profile.md` and `data/goals.md` exist with real content, not TODOs. If either is missing or all",
        "**Profile guard first.** `data/profile.md` and `data/goals.md` must exist with real content (not only TODOs).",
        "- If `data/goals.md` is missing or all TODOs: STOP.",
    ]
    for line in old:
        assert RESTATEMENT.search(line), line
    wrapped = "The tool enforces this itself, but confirm `data/profile.md` and `data/goals.md`\nexist with real content."
    assert any(RESTATEMENT.search(p) for _, p in _paragraphs(wrapped)), "two-line restatement missed"
    assert not RESTATEMENT.search(f"Run `{CALL}`; exit 2 means data/profile.md is not ready.")
