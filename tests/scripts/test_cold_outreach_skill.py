"""/cold-outreach applies each user's own voice rules, never one person's.

Ruling 2026-11-29 20:07 / 20:12 (data/workstreams/orchestration.md): a user's voice
rules are built from that user's own email corpus. The skill text is read by every
user's session, so any number, opener, signature or pillar that came from one person's
corpus must instead be read from the running user's own files (framework/voice-reference.md,
data/goals.md, data/professional-identity.md), which are gitignored and per user.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".claude" / "skills" / "cold-outreach" / "SKILL.md"


BAND = r"\b(?:200|50)\s*(?:[-\u2013\u2014]|to)\s*(?:300|150)\b"


def _text() -> str:
    return SKILL.read_text(encoding="utf-8")


def _step(n: str, nxt: str) -> str:
    return _text().split(f"### Step {n}:")[1].split(f"### Step {nxt}")[0]


def test_no_fixed_cold_length_band():
    """The 200-300 band was one person's corpus; another user's cold mail measured 44-70."""
    text = _text()
    assert not re.search(BAND, text)


def test_cold_band_is_read_from_the_users_own_voice_reference():
    step6 = _step("6", "6b")
    email = step6.split("**Email (default):**")[1].split("**LinkedIn")[0]
    assert "framework/voice-reference.md" in email
    assert "Cold outreach" in email  # the exemplar category the counts come from
    assert "data/voice-features-report.md" in email
    assert "/setup-voice" in email  # no reference -> build it, never a default band
    assert not re.search(r"\b\d{2,3}\s*(?:[-\u2013\u2014]|to)?\s*\d{0,3}\s*words?\b", email), email


def test_metrics_line_reports_the_users_band_not_a_number():
    step8 = _step("8", "9")
    line = next(l for l in step8.splitlines() if l.startswith("- Word count:"))
    assert not re.search(r"\d", line), line


def test_warm_opener_guardrail_has_no_one_persons_openers():
    step6 = _step("6", "6b")
    assert "Hope your week" not in step6
    assert "small world" not in step6
    guards = step6.split("**Flow-gap guardrails")[1]
    guard = guards.split("1. **")[1].split("\n2. **")[0]
    assert "voice-reference.md" in guard


def test_no_one_persons_voice_signatures_or_jargon_examples():
    step6 = _step("6", "6b")
    for phrase in ("drawn to", "I'd love to", "15-minute chat", "deployment-strategist", "forward-deployed"):
        assert phrase not in step6, phrase
    assert "data/goals.md" in step6.split("2. **No thesis-jargon")[1].split("\n3. **")[0]


def test_concrete_times_rule_comes_from_the_users_reference():
    step6 = _step("6", "6b")
    item5 = step6.split("**Flow-gap guardrails")[1].split("5. **")[1]
    assert "the user's ruling" not in item5
    assert "voice-reference.md" in item5
    assert "concrete times by default" not in item5.lower()
    assert "Structure" not in item5  # no such section in the starter or /setup-voice output
    ask = step6.split("4. **Low-pressure ask**")[1].split("\n")[0]
    assert "coffee" not in ask and "15" not in ask


def test_pillars_are_the_users_own_not_hard_coded():
    text = _text()
    assert "consulting / operator / builder" not in text
    for row in ("| Consulting |", "| Operator |", "| Builder |"):
        assert row not in text, row
    step7 = _step("7", "8")
    pillars = step7.split("**Pillar coverage")[1].split("**Any")[0]
    assert "data/goals.md" in pillars and "data/professional-identity.md" in pillars
    assert "skip" in pillars.lower()  # none named -> say so, no invented pillars


def test_tone_calibration_names_no_fixed_exemplar_labels():
    step8 = _step("8", "9")
    line = next(l for l in step8.splitlines() if l.startswith("- Tone calibration:"))
    labels = line.split("—", 1)[-1]
    assert " / " not in labels and "," not in labels.split("(")[0], line
    assert "voice-reference.md" in line


def test_the_user_is_they_not_one_persons_pronoun():
    """Any user runs this skill; the text never assumes the user's pronoun."""
    hits = re.findall(r"\b(?:he|his|him|himself)\b", _text(), flags=re.IGNORECASE)
    assert hits == [], hits


def test_research_gate_works_without_exa():
    step4 = _step("4", "5")
    assert "if available" in step4
    assert "WebSearch" in step4 and "WebFetch" in step4
    assert "use Exa (" not in step4


def test_linkedin_connect_block_has_its_header_and_one_limit_line():
    step6 = _step("6", "6b")
    assert "**LinkedIn connect request:**" in step6
    assert step6.count("Under 300 characters total") == 1
    assert "if you have it" in step6
    assert "If Premium lapses" not in step6


def test_private_appendix_is_optional():
    line = next(l for l in _text().splitlines() if "8. **Record line" in l)
    assert "if present" in line


# ORG f6 grant 20:19: the starter guide Step 3 reads on a fresh clone, and the
# global-instructions snippet, carried the same one-person band.
GUIDE = ROOT / "examples" / "framework" / "outreach-guide.md"
SNIPPET = ROOT / "docs" / "global-claude-md-snippet.md"


def test_starter_guide_takes_the_band_from_the_users_own_mail():
    text = GUIDE.read_text(encoding="utf-8")
    channel = text.split("## Channel constraints")[1].split("\n## ")[0]
    assert not re.search(BAND, channel)
    assert not re.search(r"\b\d{2,3}\s*(?:[-\u2013\u2014]|to)\s*\d{2,3}\s*words\b", channel), channel
    assert "framework/voice-reference.md" in channel


def test_snippet_states_no_fixed_email_word_band():
    line = next(l for l in SNIPPET.read_text(encoding="utf-8").splitlines()
                if l.startswith("- Channel constraints:"))
    assert not re.search(BAND + r"|under 50 words", line), line
    assert "sent" in line


def test_pronoun_change_left_no_singular_verb_on_they():
    """r1 F4: 'they reaches' survived the pronoun change."""
    assert not re.search(r"\bthey\s*\n?\s*(?:reaches|has|is|asks|gives|wants|needs)\b", _text())


def test_report_fallback_names_what_the_report_measures():
    """r1 F3: voice_features measures top-level corpus files: held-out emails excluded,
    dictated answers included. With dictated answers in it, it is not a sent-mail band."""
    email = _step("6", "6b").split("**Email (default):**")[1].split("**LinkedIn")[0]
    assert "all of the user's sent emails" not in email
    assert "dictated" in email and "holdout" in email


def test_connect_limit_is_one_rule_everywhere():
    """r1 F5: Step 8 and Edge Cases point at the Step 6 rule, no bare 300."""
    text = _text()
    metrics = next(l for l in text.splitlines() if l.startswith("- Character count:"))
    assert "300" not in metrics and "200" not in metrics
    edge = text.split("## Edge Cases")[1]
    assert "over 300 chars" not in edge
    for path in (GUIDE, SNIPPET):
        body = path.read_text(encoding="utf-8")
        assert "200" in body and "Premium" in body, path


def test_owner_memory_pointer_is_prose_not_a_dead_path():
    """r1 F9: a placeholder inside a path is unresolvable for every reader."""
    assert "<owner>" not in _text()


ONBOARDING = ROOT / "docs" / "onboarding.md"


def test_onboarding_does_not_claim_label_only_gmail_access():
    """ORG f6 grant (S3 cf5a8aa0): gmail_fetch.py signs in with gmail.readonly; its sync
    copies new messages from the whole mailbox and its search covers all mail unless
    a label ID is configured. The page must not say it reads only one label."""
    row = next(l for l in ONBOARDING.read_text(encoding="utf-8").splitlines()
               if "tools/gmail_fetch.py" in l and l.startswith("|"))
    assert "any of your mail" in row
    assert "whole mailbox" in row and "all mail unless you configure a label ID" in row
    assert not re.search(r"read-only; the emails you label", row)
