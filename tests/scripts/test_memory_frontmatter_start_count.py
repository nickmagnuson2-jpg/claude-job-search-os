"""tools/memory_frontmatter.py start_count, called directly (RULING Q233 a).

The memory_write CLI tests (test_memory_write.py) reach start_count only through argparse and
assert the return code, so a refusal removed from start_count is still refused by a later check
and the row stays green. These rows call start_count directly and assert the FIRST refusal,
word for word, so each check is seen on its own. Fixtures are synthetic rule files (public repo).
"""
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import memory_frontmatter as mf  # noqa: E402

BARE = """---
name: feedback_bare_rule
description: "An invented rule with no counting keys."
metadata:
  node_type: memory
  type: feedback
  last_cited: 2026-11-01
---

**Rule:** an invented rule.
"""
# The same file with `type` written twice: read() reports a defect for it.
MALFORMED = BARE.replace("  type: feedback\n", "  type: feedback\n  type: feedback\n")
GOOD = {"promoted": "no", "reopen_gate": "REOPEN on the 3rd fire", "reopen_at": 3}


@pytest.fixture
def claude(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")


def _bare(tmp_path, text=BARE):
    p = tmp_path / "feedback_bare_rule.md"
    p.write_text(text, encoding="utf-8")
    return p


def _refusal(path, **kw):
    with pytest.raises(mf.WriteRefused) as e:
        mf.start_count(path, **{**GOOD, "memory_dir": path.parent, "repo_root": path.parent,
                                **kw})
    return list(e.value.reasons)


def test_the_malformed_fixture_really_has_a_defect():
    """Guards the :406 row: if MALFORMED stopped being a defect, that row would test nothing."""
    assert mf.read(MALFORMED)[1] is not None
    assert mf.read(BARE)[1] is None


def test_without_claudecode_the_first_refusal_is_the_session_check(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDECODE", raising=False)
    p = _bare(tmp_path)
    reasons = _refusal(p)
    assert reasons[0].startswith("start_count runs only inside a Claude Code session")
    assert p.read_text(encoding="utf-8") == BARE


@pytest.mark.parametrize("bad", [0, -2, True, "3", 2.0, None])
def test_a_reopen_at_that_is_not_a_positive_int_is_refused_first(tmp_path, claude, bad):
    p = _bare(tmp_path)
    reasons = _refusal(p, reopen_at=bad)
    assert reasons == [f"reopen_at: {bad!r} is not a positive integer"]
    assert p.read_text(encoding="utf-8") == BARE


def test_a_malformed_frontmatter_is_refused_as_a_defect(tmp_path, claude):
    p = _bare(tmp_path, MALFORMED)
    reasons = _refusal(p)
    assert len(reasons) == 1 and reasons[0].startswith("frontmatter: ")
    assert p.read_text(encoding="utf-8") == MALFORMED


def test_without_memory_dir_the_files_own_folder_is_used(tmp_path, claude):
    p = _bare(tmp_path)
    new = mf.start_count(p, **GOOD, repo_root=tmp_path)
    assert {k: new[k] for k in GOOD} == GOOD and new["occurrences"] == 0
    assert "occurrences: 0" in p.read_text(encoding="utf-8")
