"""One executable RenderCV command, in generate-cv/SKILL.md Step 9b.

146.F3 (2026-09-24, open until 2026-11-06): framework/application-workflow.md carried a second
copy of the render command, which drifted to `--output-folder output/<slug>/rendercv_output`
and nested the PNGs below the path Step 9b-verify reads. The fix deleted the copy rather than
syncing it (Codex 938 standing question 1); this test keeps a second copy from returning.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_application_workflow_carries_no_render_command():
    text = (REPO / "framework" / "application-workflow.md").read_text(encoding="utf-8")
    lines = [l for l in text.splitlines() if l.strip().startswith(("rendercv render",
                                                                   "~/.local/bin/rendercv render"))]
    assert not lines, f"a second RenderCV command is back in application-workflow.md: {lines}"


def test_the_skill_still_carries_the_one_command():
    text = (REPO / ".claude" / "skills" / "generate-cv" / "SKILL.md").read_text(encoding="utf-8")
    assert "rendercv render" in text and "--output-folder rendercv_output" in text
    assert "tools/skill_cmd.py render-cv" in text, "the one render command is the fixed action"
