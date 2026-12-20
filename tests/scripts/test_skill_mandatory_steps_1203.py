"""Mandatory skill steps for the skills-maintenance rows fixed on branch skills-maint-1203.

Each test reads the step text from the SKILL.md (or framework doc) that must carry it.
This is a PRESENCE check: it proves the step is in the file a session loads, not that a
session follows it. Each test failed on main 8c86c086 text before its row's commit
(red-first), and restoring the pre-commit text makes it fail again (hand mutation).

Source rows: output/skills-maintenance/backlog.md.
"""
from __future__ import annotations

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


# --- SM-30: ownership check before committing files this session did not write (/verify) ---

def test_sm30_blocked_push_checks_ownership_before_committing_unauthored_files():
    section = _between(_skill("verify"), "## Ending a blocked push", "## Before relaying anything it says")
    step = _between(section, "0d. **Before committing a file this session did not write", "1. **Run `/audit-pii`")
    assert "use the Grep tool with the path as the pattern, files-with-matches output, naming `output/` and `data/` as the paths" in step
    assert "output/swarm-*/brief.md" in step
    assert "no ownership\n   claim found in output/ data/" in step
    assert 'before asking "commit it?"' in step


# --- SM-28: every family the gate names runs from round 1 (/verify) ---

def test_sm28_all_required_families_run_in_round_one():
    step0 = _between(_skill("verify"), "0. **Choose reviewers against the `GATE:` line", "0b. **State the stopping rule")
    assert "**Run every family the gate names in\n   round 1, on the same target (mandatory).**" in step0
    assert "Do not run one model until it converges and add\n   the second at the end" in step0


# --- SM-27: model-derived claims carry their evidence access; agreement is not corroboration (/verify) ---

def test_sm27_model_claims_tagged_with_evidence_access():
    tail = _skill("verify").split("## Before relaying anything it says", 1)[1]
    assert "**Tag every model-derived claim carried into a deliverable with its evidence access\n(mandatory).**" in tail
    assert "`[read: <what it read>]`" in tail
    assert "`[blind]`" in tail
    assert "Agreement between models is not corroboration" in tail
    assert "re-derive any number\na finding carries from the source data" in tail


# --- SM-23: newsletter listings never share the edition URL (/scan-jobs) ---

def test_sm23_newsletter_listings_take_their_own_url_or_empty():
    step5 = _between(_skill("scan-jobs"), "### Step 5: Copy each listing into the ad schema", "### Step 6: Assess")
    assert "**Newsletter or digest input (mandatory" in step5
    assert "Never put the edition's URL on every ad" in step5
    assert "check that no two ads share a non-empty `url`" in step5


# --- SM-17 (/debrief half): no in-room interest statement scored as a miss ---

def test_sm17_debrief_never_scores_a_missing_in_room_interest_statement():
    text = _skill("debrief")
    step6 = _between(text, "### Step 6: Anti-pattern check", "### Step 6b:")
    assert "**A call that ends without an in-room statement of interest is not a miss (mandatory).**" in step6
    assert "lowered score" in step6
    step12 = _between(text, "### Step 12: Hand off to /follow-up", "## Anti-patterns this skill is designed against")
    assert "the follow-up note is where that statement goes" in step12


# --- SM-12 (framework half): checks #10 and #17 yield to a locked profile CV decision ---

def test_sm12_application_workflow_checks_10_and_17_name_the_profile_exception():
    text = (ROOT / "framework" / "application-workflow.md").read_text(encoding="utf-8")
    check10 = _between(text, "**10. Month-level dates for short/recent tenures:**", "**11. Causal attribution check:**")
    assert "**Exception: a locked CV decision in `data/profile.md` outranks this check.**" in check10
    assert "#10 yielded" in check10
    check17 = _between(text, "**17. Employment gap detection:**", "**18. ")
    assert "#17 yielded" in check17


# --- SM-7: outreach-paired todos surfaced at checkout, never auto-closed (/checkout) ---

def test_sm7_checkout_surfaces_todos_paired_with_todays_outreach():
    text = _skill("checkout")
    step4c = _between(text, "### Step 4c: Audit unexpected state", "### Step 4d:")
    surface = _between(step4c, "6. **Pending todos paired with today's outreach (mandatory; propose, never close).**", "**Display under")
    assert "`outreach_sent_today`" in surface
    assert "`active_remaining`" in surface
    assert "likely duplicates" in surface
    assert "Never close on a name match alone" in surface
    step4b = _between(text, "### Step 4b: Auto-close prep todos", "### Step 4c:")
    assert "Outreach has no auto-close pattern on purpose" in step4b
