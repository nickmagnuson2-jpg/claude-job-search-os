"""/research-company works for a second user (O14, S3 fresh-clone run 2026-11-28; S1
2026-11-29): it reads her goals, writes only under output/, ranks by her own target roles,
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
    step2 = BODY.split("### Step 2:", 1)[1].split("\n### ", 1)[0]
    assert re.search(r"(?i)stop", step2) and "/import-cv" in step2 and "/setup-goals" in step2


def test_it_writes_only_under_output():
    writes = re.findall(r"(?:Write|Edit)\(([^)]*)\)", FRONT)
    assert writes and all(w.startswith("output/") for w in writes), writes
    assert not re.search(r"(?i)write (them )?to `data/", BODY)


@pytest.mark.parametrize("owner_word", ["BizOps", "Chief of Staff", "CoS seats", "Strategy & Operations"])
def test_it_ranks_by_the_users_roles_not_the_owners(owner_word):
    assert owner_word not in SKILL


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
