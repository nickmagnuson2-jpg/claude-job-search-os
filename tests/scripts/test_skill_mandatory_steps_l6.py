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


# --- SM-16: prior calls and governing instructions before drill content (/prep-interview) ---

def test_sm16_prior_calls_step_sits_before_context_load():
    text = _skill("prep-interview")
    step = _between(text, "### Step 1c: Prior Calls and Governing Instructions (mandatory", "### Step 2: Load Context")
    assert "data/voice-corpus/granola/*<slug>*.md" in step
    assert "coaching/progress/*<slug>*.md" in step
    assert "Do not build a drill plan from company research alone" in step
    assert "the process lines win" in step


def test_sm16_prep_doc_first_section_carries_the_process_source():
    glance = _between(_skill("prep-interview"), "## At a Glance\n", "## 15-Second Pitch")
    assert "| Process source |" in glance
    assert "### Governing Instructions" in glance


# --- SM-17: no in-room interest statement prescribed (/prep-interview) ---

def test_sm17_closing_strategy_never_prescribes_an_interest_statement():
    closing = _between(_skill("prep-interview"), "## Closing Strategy\n", "## Questions to Ask")
    assert "Never prescribe an in-room statement of interest" in closing
    assert "follow-up note" in closing


# --- SM-18: the verified posting is a fixed fact; a search-index fetch is not a live read (/research-company) ---

def test_sm18_agents_receive_the_verified_posting_as_a_fixed_fact():
    receives = _between(_skill("research-company"), "**Each agent receives:**", "**Important:**")
    assert "The verified current posting" in receives
    assert "`datePosted`" in receives
    assert "careers page does not link to is not the current posting" in receives


def test_sm18_agent3_cannot_tag_verified_from_a_search_index_fetch():
    rule = _between(_skill("research-company"), "**Job posting verification rule:**", "```")
    assert "A search-index fetch is not a live read" in rule
    assert "never tag [VERIFIED] from it" in rule


def test_sm18_step4a_reads_the_linked_jobposting_on_other_boards():
    step = _between(_skill("research-company"), "4a. **Verify the company's open roles", "4b. **Reconcile")
    assert "**Any other board (SM-18):**" in step
    assert "application/ld+json" in step
    assert "tools/skill_cmd.py posting-ld" in step
    assert "curl" not in _skill("research-company")


# --- SM-19: facts supplied in agent prompts are tagged and not counted as findings (/research-company) ---

def test_sm19_supplied_facts_are_tagged_and_not_counted():
    step3 = _between(_skill("research-company"), "### Step 3: Launch 6 Parallel Research Agents", "### Step 4:")
    assert "**Mark every fact you supply (mandatory, SM-19).**" in step3
    assert "[SUPPLIED: <where it came from>]" in step3
    assert "Never count it toward agreement between agents" in step3


# --- SM-21: scan results go to the company note, not networking.md (/scan-contacts) ---

def test_sm21_scan_contacts_writes_options_to_the_company_note():
    text = _skill("scan-contacts")
    step = _between(text, "### Step 6: Record the options in the company note", "### Step 7:")
    assert 'act_apply.py --repo-root . company-note-add "$(cat -- <file:slug>)"' in step
    assert "Never offer to add scan results to `data/networking.md`" in step
    assert "Add any of these to data/networking.md" not in text
    assert "Write(data/networking.md)" not in text.split("---", 2)[1]


# --- SM-22: outreach in flight is checked before a role is shown as new (/scan-jobs) ---

def test_sm22_scan_jobs_checks_networking_and_outreach_log_before_output():
    text = _skill("scan-jobs")
    step = _between(text, "### Step 6b: Check outreach already in flight (mandatory", "### Step 7: Output")
    assert "skill_cmd.py outreach-search" in step
    assert "`data/networking.md` and `data/outreach-log.md`" in step
    assert "never from recall" in step
    head = text.split("---", 2)[1]
    assert "Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*)" in head
    assert "/usr/bin/grep" not in text and "/usr/bin/grep" not in head


# --- SM-11 and SM-12: /generate-cv summary names the latest role, cuts listed, profile dates first ---

def test_sm11_summary_names_the_most_recent_role():
    rules = _between(_skill("generate-cv"), "### Step 6: Generate the CV YAML", "### Step 5b:")
    assert "**The summary names the most recent role (mandatory, SM-11).**" in rules


def test_sm11_step11_lists_every_bullet_cut_for_space():
    step11 = _between(_skill("generate-cv"), "### Step 11: Display Summary", "## CV Generated")
    assert "**List every bullet cut for space (mandatory, SM-11).**" in step11
    assert "before and after" in step11


def test_sm12_locked_profile_dates_outrank_generic_checks():
    rules = _between(_skill("generate-cv"), "### Step 6: Generate the CV YAML", "### Step 5b:")
    assert "**Dates follow the profile's locked CV decisions first (mandatory, SM-12).**" in rules
    assert "#10" in rules and "#17" in rules


# --- SM-3 and SM-4: /analyze names the lens first and offers the commonplace entry ---

def test_sm3_lens_is_named_before_the_three_reads():
    step3 = _between(_skill("analyze"), "## Step 3: Applicability pass", "## Step 4:")
    lens = step3.index("**Step 3.0: Name the lens first (mandatory, before the three reads).**")
    assert lens < step3.index("- **Systems fit:**")
    assert "data/job-todos.md" in step3
    assert "never which reads RUN" in step3


def test_sm4_route_offers_the_source_articles_entry():
    route = _between(_skill("analyze"), "**Route** (never auto-write to data files):", "## Evolvability seams")
    assert "**Offer the commonplace entry (mandatory on a wisdom-tier artifact, SM-4).**" in route
    assert '/remember "interesting: <title> <url>"' in route
    assert "data/source-articles/" in route


# --- SM-20: reviewers read the shipped PDF text, not the Markdown export (/review-cv-deep) ---

def test_sm20_reviewers_read_the_pdftotext_of_the_shipped_pdf():
    step3 = _between(_skill("review-cv-deep"), "### Step 3: Launch Six Parallel Reviews", "#### Perspective 1:")
    rule = step3.index("**Review the shipped CV, not the export (mandatory, SM-20).**")
    assert rule < step3.index("**Context strategy")
    assert "pdftotext -layout" in step3
    assert "tools/skill_cmd.py pdf-text" in step3, "the extraction is the fixed action, not a bare pdftotext"
    assert "pypdf" in step3
    assert "the extracted shipped text from the step above" in step3


def test_sm10_resonance_guardrail_does_not_contradict_ask_first():
    guard = _between(_skill("cold-outreach"), "**Flow-gap guardrails", "### Step 6b")
    assert "then the ask" not in guard
    assert "place it after the ask" in guard


def test_sm16_process_lines_reach_the_agent_prompts():
    passed = _between(_skill("prep-interview"), "Pass to each agent:\n", "\n\n")
    assert "**The governing instructions from Step 1c**" in passed


# --- Codex review 7 F2-F4: each new step's command is pre-approved in its skill ---

STEP_PERMISSIONS = [
    ("prep-interview", "the Glob tool on `data/voice-corpus/granola/*<slug>*.md`", "Glob(data/*)"),
    ("prep-interview", "pull it with `/granola-pull`", "Skill(granola-pull)"),
    ("research-company", "**Any other board (SM-18):** read the company's careers page", "Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*)"),
    ("research-company", "python3 tools/ats_board.py ashby", "Bash(PYTHONIOENCODING=utf-8 python3 tools/ats_board.py:*)"),
    ("draft-email", "run `python3 tools/open_draft.py`", "Bash(python3 tools/open_draft.py:*)"),
    ("follow-up", "run `python3 tools/open_draft.py`", "Bash(python3 tools/open_draft.py:*)"),
    ("cold-outreach", "run `python3 tools/open_draft.py`", "Bash(python3 tools/open_draft.py:*)"),
    ("checkout", "PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --all-mail --search \"$(cat -- <file:search>)\"", "Bash(PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py:*)"),
    ("prep-interview", "PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add", "Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add:*)"),
    ("checkout", "`/follow-up <person>`", "Skill(follow-up)"),
    ("checkout", "PYTHONIOENCODING=utf-8 python3 tools/todo_write.py done", "Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py:*)"),
]



@pytest.mark.parametrize("skill,command,perm", STEP_PERMISSIONS)
def test_step_command_is_in_allowed_tools(skill, command, perm):
    text = _skill(skill)
    body = text.split("---", 2)[2]
    assert command in body, f"{skill}: step command moved: {command!r}"
    allowed = next(l for l in text.split("---", 2)[1].splitlines() if l.startswith("allowed-tools:"))
    assert perm in allowed, f"{skill}: allowed-tools lacks {perm}"


# --- Fable scoped round 2.F1-2.F3: Step 1c is savable, has a fallback, and governs the agents ---

def test_sm16_process_instructions_saved_as_quotes_not_an_email():
    step = _between(_skill("prep-interview"), "### Step 1c: Prior Calls", "### Step 2: Load Context")
    assert "as quoted process lines only" in step
    assert "Leave out the greeting, `Subject:` line and sign-off" in step
    assert "saved verbatim to `output/<slug>/MMDDYY-process-instructions.md`" not in step


def test_sm16_granola_pull_has_a_fallback():
    step = _between(_skill("prep-interview"), "### Step 1c: Prior Calls", "### Step 2: Load Context")
    assert "If `/granola-pull` is not installed, ask the user to paste the transcript" in step


def test_sm16_agent_templates_defer_to_step_1c():
    text = _skill("prep-interview")
    agent1 = _between(text, "Step 1: Generate 10–12 likely questions", "For a recruiter screen")
    assert "The governing instructions from Step 1c, when present, decide the question types" in agent1
    fmt = _between(text, "## Format & Logistics Reminders\n", "- Interview type:")
    assert "the Step 1c governing instructions first" in fmt


def test_prep_interview_never_writes_todos_by_hand():
    text = _skill("prep-interview")
    assert "Write(data/job-todos.md)" not in text
    assert "Read `data/job-todos.md`" not in text


def test_prep_interview_todo_due_is_a_date_not_a_sentence():
    text = _skill("prep-interview")
    assert "holds the interview date as `YYYY-MM-DD` when it is known" in text
    assert "<interview date if known, otherwise today>" not in text
    assert "never put a placeholder or a sentence in the date file" in text
    assert "otherwise today's date" not in text
    assert "with no interview date it holds `--`" in text


def test_checkout_gmail_failure_is_not_no_reply():
    text = _skill("checkout")
    assert "never read a failure as \"no reply\"" in text
    assert "Write(data/job-todos.md)" not in text


def test_checkout_step_3_lists_the_files_of_an_entity_from_three_on():
    """The threshold and both fields stand in the step that writes the entry, and the entry's
    own line repeats the number (Nick, 2026-12-27: step 1b merged into step 3)."""
    step3 = _between(_skill("checkout"), "### Step 3: Write Daily Log Entry", "### Step 4")
    rule = _between(step3, "**Files of an entity:**", "```markdown")
    assert "`substantive_work.outputs_by_entity[entity]` is 3 or more" in rule
    assert "`substantive_work.outputs_paths_by_entity[entity]`" in rule
    assert "do not run `find`" in rule
    assert "(list the paths from 3 files on, otherwise count only)" in step3
    assert "Step 1b" not in _skill("checkout")


def test_standup_monday_step_runs_the_rule_reach_measure():
    """The weekly job that was to run it is retired (2026-12-27); this step is its only
    scheduled run."""
    text = _skill("standup")
    step = _between(text, "### Step 2w:", "### Step 3: Generate the Brief")
    cmd = "PYTHONIOENCODING=utf-8 python3 tools/promotion_schema.py reach"
    assert f"{cmd}\n" in step and "in the background" in step
    assert "Rule reach: <proven> of <rules> rules proven" in step
    assert "not that it tests the right decision" in step
    assert f"Bash({cmd}:*)" in text.split("\n---", 1)[0]
    assert "Rule reach:" in _between(text, "[Mondays only (Step 2w):]", "\n---")
