"""/research-company works for a second user (O14, S3 fresh-clone run 2026-11-28; S1
2026-11-29): it reads the user's goals, writes only under output/, ranks by the user's own target roles,
cites no file a clone lacks, and says what it skipped. The skill is prose the model follows;
these checks hold the text to that."""
import re
from pathlib import Path

import pytest

SKILL = (Path(__file__).resolve().parents[2] / ".claude/skills/research-company/SKILL.md"
         ).read_text(encoding="utf-8")
FRONT, BODY = SKILL.split("\n---", 1)[0], SKILL.split("\n---", 1)[1]


def test_it_reads_the_users_goals():
    step2 = BODY.split("### Step 2:", 1)[1].split("\n### ", 1)[0]
    assert "data/goals.md" in step2


def test_the_profile_guard_stops_instead_of_using_a_generic_candidate():
    assert "proceed with a generic candidate" not in SKILL.lower()
    assert "proceed with generic candidate" not in SKILL.lower()
    # The guard is the entry call to tools/profile_ready.py (one definition; its message names
    # the fix). tests/scripts/test_skill_profile_ready_calls.py pins the call and its position.
    entry = BODY.split("### Entry: Profile Guard", 1)[1].split("\n### ", 1)[0]
    assert "python3 tools/profile_ready.py" in entry and re.search(r"(?i)exit 2: stop", entry)


def test_it_writes_only_under_output():
    writes = re.findall(r"(?:Write|Edit)\(([^)]*)\)", FRONT)
    assert writes and all(w.startswith("output/") for w in writes), writes
    assert not re.search(r"(?i)write (them )?to `data/", BODY)


def _owner_target_titles():
    """The machine owner's target titles, read from their own data/goals.md at test time (the
    main checkout's, from a worktree) so no one's search targets sit in this public file. A
    fresh clone has no goals file, so it checks a placeholder title instead."""
    import sys
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "tools"))
    from vault_paths import main_checkout
    from career_scanner.scorer import _extract_target_titles
    goals = main_checkout(root) / "data" / "goals.md"
    try:
        titles = _extract_target_titles(goals.read_text(encoding="utf-8"))
    except OSError:
        titles = []
    return titles or ["Example Target Role"]


def test_it_ranks_by_the_users_roles_not_the_owners():
    """The skill names no fixed target title: ranking uses the user's own goals."""
    present = [t for t in _owner_target_titles() if t in SKILL]
    assert present == [], f"{len(present)} of the owner's target titles appear in the skill"


def test_it_cites_no_file_a_clone_lacks():
    assert "memory/" not in SKILL
    assert not re.search(r"\[\[(feedback|reference|project|user)_", SKILL)


def test_the_pipeline_reconcile_runs_only_with_a_pipeline_file():
    i = BODY.index("pipeline_reconcile.py")
    near = BODY[max(0, i - 900):i]
    assert "data/job-pipeline.md" in near and re.search(r"(?i)skip", near)


def test_the_pdf_is_offered_not_mandatory():
    assert not re.search(r"(?i)PDF \(mandatory", SKILL)


def test_the_final_report_says_what_was_skipped():
    summary = BODY.split("### Step 9:", 1)[1].split("\n### Step 10", 1)[0]
    assert "### Skipped" in summary


def test_the_pdf_is_an_offer_and_a_print_needs_a_yes():
    step = BODY.split("### Step 8b:", 1)[1].split("\n### ", 1)[0]
    assert re.search(r"(?i)offer a printable pdf", step)
    assert 'python3 tools/md_to_pdf_doc.py "$(cat -- <file:dossier_path>)"' in step
    assert 'python3 tools/skill_cmd.py print "$(cat -- <file:pdf_path>)"' in step
    assert step.index("Print only after a yes") < step.index("skill_cmd.py print")
    assert '"Skipped" in the Step 9 summary' in step
    assert len(step.strip().splitlines()) <= 10
