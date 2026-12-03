"""tools/profile_ready.py: the profile guard's one executable form.

CLAUDE.md's profile guard says a generative or research skill stops when data/profile.md or
data/goals.md is missing or all TODOs. These tests build throwaway repos and check the exit
code a skill reads: 0 ready, 2 not ready.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "profile_ready.py"
GOALS_TEMPLATE = REPO / "framework" / "templates" / "goals.md"
PROFILE_TEMPLATE = REPO / "examples" / "data" / "profile.md"

FILLED_PROFILE = "# Profile\n\n- **Name:** Sam Example\n- **Title:** Operations Lead\n"
FILLED_GOALS = ("# Goals\n\n## Search Thesis\n\nOperations lead at a Series B software "
                "company in a large city.\n")


def _repo(tmp_path: Path, profile: str | None, goals: str | None,
          templates: bool = True) -> Path:
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    if templates:
        (root / "framework" / "templates").mkdir(parents=True)
        (root / "examples" / "data").mkdir(parents=True)
        shutil.copy(GOALS_TEMPLATE, root / "framework" / "templates" / "goals.md")
        shutil.copy(PROFILE_TEMPLATE, root / "examples" / "data" / "profile.md")
    if profile is not None:
        (root / "data" / "profile.md").write_text(profile, encoding="utf-8")
    if goals is not None:
        (root / "data" / "goals.md").write_text(goals, encoding="utf-8")
    return root


def _run(root: Path) -> tuple[int, dict]:
    r = subprocess.run([sys.executable, str(TOOL), "--repo-root", str(root)],
                       capture_output=True, text=True, encoding="utf-8")
    return r.returncode, json.loads(r.stdout)


def _status(out: dict, name: str) -> str:
    return next(f["status"] for f in out["files"] if f["path"].endswith(name))


def test_filled_files_are_ready(tmp_path):
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE, FILLED_GOALS))
    assert rc == 0
    assert out["ready"] is True
    assert _status(out, "profile.md") == "ready"
    assert _status(out, "goals.md") == "ready"


def test_todo_only_profile_exits_2(tmp_path):
    todo = "# Profile\n\n- **Name:** TODO\n- **Title:** TODO\n\n## Target\n\nTODO\n"
    rc, out = _run(_repo(tmp_path, todo, FILLED_GOALS))
    assert rc == 2
    assert out["ready"] is False
    assert _status(out, "profile.md") == "placeholder"
    assert _status(out, "goals.md") == "ready"
    assert "/import-cv" in out["message"]


def test_missing_goals_exits_2(tmp_path):
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE, None))
    assert rc == 2
    assert _status(out, "goals.md") == "missing"
    assert "framework/templates/goals.md" in out["message"]


def test_missing_profile_exits_2(tmp_path):
    rc, out = _run(_repo(tmp_path, None, FILLED_GOALS))
    assert rc == 2
    assert _status(out, "profile.md") == "missing"


def test_unedited_goals_template_is_not_ready(tmp_path):
    """The shipped template has many lines without TODO (labels, instructions, checkboxes).
    Copied over unchanged it is still a placeholder, so a TODO-count rule alone is not enough."""
    template = GOALS_TEMPLATE.read_text(encoding="utf-8")
    assert any(ln.strip() and "TODO" not in ln for ln in template.splitlines())
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE, template))
    assert rc == 2
    assert _status(out, "goals.md") == "placeholder"


def test_template_with_only_the_review_date_changed_is_not_ready(tmp_path):
    template = GOALS_TEMPLATE.read_text(encoding="utf-8")
    dated = template.replace("Last reviewed: YYYY-MM-DD", "Last reviewed: 2026-12-01")
    assert dated != template
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE, dated))
    assert rc == 2
    assert _status(out, "goals.md") == "placeholder"


def test_template_plus_one_real_line_is_ready(tmp_path):
    template = GOALS_TEMPLATE.read_text(encoding="utf-8")
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE,
                         template + "\nOperations lead at a Series B software company.\n"))
    assert rc == 0
    assert _status(out, "goals.md") == "ready"


def test_unedited_example_profile_is_not_ready(tmp_path):
    """The example persona is someone else's profile: copied unchanged it is not yours."""
    rc, out = _run(_repo(tmp_path, PROFILE_TEMPLATE.read_text(encoding="utf-8"),
                         FILLED_GOALS))
    assert rc == 2
    assert _status(out, "profile.md") == "placeholder"


@pytest.mark.parametrize("filler", [
    "<!-- Name: Sam Example, Operations Lead -->\n",
    "<!--\nName: Sam Example\nTitle: Operations Lead\n-->\n",
    "> Sam Example, Operations Lead\n",
    "- [ ] Exploring\n",
    "|--------|--------|\n",
    "## Sam Example, Operations Lead\n",
    "   \n\t\n",
    "- **Name:** todo, fill in later\n",
])
def test_lines_that_are_not_content_do_not_count(tmp_path, filler):
    rc, out = _run(_repo(tmp_path, "# Profile\n\n" + filler, FILLED_GOALS))
    assert rc == 2, filler
    assert _status(out, "profile.md") == "placeholder"


def test_checked_box_counts_as_content(tmp_path):
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE, "# Goals\n\n- [x] Active\n"))
    assert rc == 0
    assert _status(out, "goals.md") == "ready"


def test_text_after_a_closed_comment_counts(tmp_path):
    rc, out = _run(_repo(tmp_path, "<!-- note --> Sam Example, Operations Lead\n",
                         FILLED_GOALS))
    assert rc == 0


def test_a_missing_template_fails_closed(tmp_path):
    """Codex 2210.F1: a missing template read as empty, so an unedited template copy passed.
    Without the template the copy check cannot run, so the file is not ready (exit 2)."""
    root = _repo(tmp_path, FILLED_PROFILE, GOALS_TEMPLATE.read_text(encoding="utf-8"))
    (root / "framework" / "templates" / "goals.md").unlink()
    rc, out = _run(root)
    assert rc == 2
    assert _status(out, "goals.md") == "template_missing"
    assert _status(out, "profile.md") == "ready"
    assert "framework/templates/goals.md" in out["message"]
    # The message names the restore command, not the generic fix for a missing data file
    # (mutation of b0e35f60: profile_ready.py:89 IF_FALSE survived without this).
    assert "git checkout -- framework/templates/goals.md" in out["message"]
    assert "copy framework/templates/goals.md to data/goals.md" not in out["message"]


def test_a_missing_example_profile_fails_closed(tmp_path):
    root = _repo(tmp_path, PROFILE_TEMPLATE.read_text(encoding="utf-8"), FILLED_GOALS)
    (root / "examples" / "data" / "profile.md").unlink()
    rc, out = _run(root)
    assert rc == 2
    assert _status(out, "profile.md") == "template_missing"


def test_an_unreadable_template_fails_closed(tmp_path):
    root = _repo(tmp_path, FILLED_PROFILE, FILLED_GOALS)
    t = root / "framework" / "templates" / "goals.md"
    t.unlink()
    t.mkdir()
    rc, out = _run(root)
    assert rc == 2
    assert _status(out, "goals.md") == "template_missing"


def test_no_templates_at_all_is_not_ready(tmp_path):
    rc, out = _run(_repo(tmp_path, FILLED_PROFILE, FILLED_GOALS, templates=False))
    assert rc == 2
    assert {f["status"] for f in out["files"]} == {"template_missing"}


def test_unreadable_file_is_not_ready(tmp_path):
    root = _repo(tmp_path, None, FILLED_GOALS)
    (root / "data" / "profile.md").mkdir()   # a directory where the file should be
    rc, out = _run(root)
    assert rc == 2
    assert _status(out, "profile.md") == "unreadable"


def test_import_api_matches_cli(tmp_path):
    sys.path.insert(0, str(REPO / "tools"))
    try:
        import profile_ready
    finally:
        sys.path.pop(0)
    root = _repo(tmp_path, FILLED_PROFILE, None)
    result = profile_ready.check(root)
    assert result["ready"] is False
    rc, out = _run(root)
    assert out == result


def test_import_cv_placeholder_comments_are_not_content(tmp_path):
    """Fable 19f559ca F2: import-cv writes a missing field as a label plus a TODO comment
    (.claude/skills/import-cv/SKILL.md:72-75). Stripping the comment left a bare label that
    counted as real, so a profile of placeholders read ready."""
    profile = ("# Profile\n\n"
               "- **Location:** <!-- TODO: Add City, ST -->\n"
               "- **Mobile:** <!-- TODO: Add phone number -->\n"
               "- **E-Mail:** <!-- TODO: Add email -->\n")
    rc, out = _run(_repo(tmp_path, profile, FILLED_GOALS))
    assert rc == 2
    assert _status(out, "profile.md") == "placeholder"


def test_a_multiline_todo_comment_marks_its_line(tmp_path):
    rc, out = _run(_repo(tmp_path, "# Profile\n\n- **Mobile:** <!--\nTODO: Add phone\n-->\n",
                         FILLED_GOALS))
    assert rc == 2


def test_a_filled_field_beside_a_plain_comment_still_counts(tmp_path):
    rc, out = _run(_repo(tmp_path, "# Profile\n\n- **Mobile:** 555-0100 <!-- work -->\n",
                         FILLED_GOALS))
    assert rc == 0
