"""Skill instructions that produced a mistake, repaired 2026-12-28.

The changed-public action is tested on a real throwaway repo. The rest are PRESENCE checks:
they prove the step is in the skill a session loads, not that a session follows it.
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import skill_cmd  # noqa: E402


def _skill(name):
    return (ROOT / ".claude" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def _between(text, start, end):
    assert start in text, f"anchor missing: {start!r}"
    tail = text.split(start, 1)[1]
    assert end in tail, f"anchor missing after start: {end!r}"
    return tail.split(end, 1)[0]


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("private/\n")
    (root / "old.md").write_text("x\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--no-verify", "-m", "seed")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setattr(skill_cmd, "ROOT", root)
    return root


def test_changed_public_lists_committed_and_dirty_files(repo, capsys):
    (repo / "committed file.md").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "one")
    (repo / "dirty.md").write_text("x\n")
    (repo / "private").mkdir()
    (repo / "private" / "p.md").write_text("x\n")
    assert skill_cmd.main(["changed-public"]) == 0
    assert capsys.readouterr().out.splitlines() == ["committed file.md", "dirty.md"]


def test_changed_public_prints_nothing_when_nothing_changed(repo, capsys):
    assert skill_cmd.main(["changed-public"]) == 0
    assert capsys.readouterr().out == ""


def test_changed_public_fails_when_the_base_does_not_resolve(repo, capsys):
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert skill_cmd.main(["changed-public"]) == 1
    got = capsys.readouterr()
    assert got.out == "" and "origin/main" in got.err


def test_audit_pii_scans_committed_and_dirty_files_in_one_command():
    step = _between(_skill("audit-pii"), "### Step 1 —", "### Step 1b")
    assert re.search(r"skill_cmd\.py changed-public[^`]*check_public_pii\.py --scan --stdin-paths", step)
    assert "awk" not in step


def test_audit_pii_reads_the_landing_description_as_public_text():
    text = _skill("audit-pii")
    assert "output/landing-descriptions/<branch>.md" in _between(text, "### Step 1c", "### Step 2")
    prompt = _between(text, "Subagent instructions:", "**Why the anti-rationalization")
    assert "landing description" in prompt and "count taken from live data" in prompt


def test_debrief_writes_the_trend_row():
    step = _between(_skill("debrief"), "### Step 9: Propagate updates", "### Step 9b")
    assert "coaching_metrics.py --add-row" in step and "coaching_metrics.py --missing" in step and "Per-Dimension Trend" in step
    assert "Bash(PYTHONIOENCODING=utf-8 python3 tools/coaching_metrics.py:*)" in _skill("debrief")


def test_prep_interview_does_not_prescribe_an_equivalence_bridge():
    line = _between(_skill("prep-interview"), "**Embedded-need rehearsal", "## Frame-Import Guard")
    assert "that's exactly what <one owned proof> was" not in line
    assert "shared work" in line and "never" in line.lower()


def test_pipe_closes_a_thread_in_the_form_the_reader_accepts():
    step = _between(_skill("pipe"), "**Close linked networking threads (mandatory):**", "### → Withdrawn")
    assert "— (closed)" not in step
    assert "--followup" in step and "--no-todo" in step
