"""The findings marker is matched whatever its case and spacing (org item, 2026-12-20).

codex_verify asks for "## FINDINGS (machine-readable)"; on S3's round 1 of swarm 122026 Codex
wrote "## Findings (machine-readable)", so a real report was recorded run_failed with 0
findings (has_findings_block False, parse_findings []). Next item orchestration.md:1033.
One row per spelling. Named *_round_cap so it sits in S2's owned test files.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from tools import codex_verify as cv  # noqa: E402

ARRAY = '[{"id": "F1", "severity": "P0", "summary": "x", "location": "tools/a.py:1"}]'

SPELLINGS = [
    ("upper", "## FINDINGS (machine-readable)"),
    ("title", "## Findings (machine-readable)"),
    ("lower", "## findings (machine-readable)"),
    ("mixed", "## FiNdInGs (Machine-Readable)"),
    ("extra spaces", "##   FINDINGS   (machine-readable)"),
    ("space before paren gone", "## FINDINGS(machine-readable)"),
    ("trailing spaces", "## Findings (machine-readable)   "),
    ("three hashes", "### Findings (machine-readable)"),
]


@pytest.mark.parametrize("name,marker", SPELLINGS, ids=[s[0] for s in SPELLINGS])
def test_every_spelling_of_the_marker_is_read(tmp_path, name, marker):
    report = tmp_path / "r.md"
    report.write_text(f"# Review\n\nprose\n\n{marker}\n\n{ARRAY}\n", encoding="utf-8")
    assert cv.has_findings_block(report) is True
    assert [f["id"] for f in cv.parse_findings(report)] == ["F1"]


NOT_MARKERS = [
    ("no marker", "## Summary"),
    ("prose mention", "see the FINDINGS (machine-readable) block"),
    ("other word", "## FINDING (machine-readable)"),
]


@pytest.mark.parametrize("name,line", NOT_MARKERS, ids=[s[0] for s in NOT_MARKERS])
def test_a_line_that_is_not_the_marker_is_not_read(tmp_path, name, line):
    report = tmp_path / "r.md"
    report.write_text(f"# Review\n\n{line}\n\n{ARRAY}\n", encoding="utf-8")
    assert cv.has_findings_block(report) is False
    assert cv.parse_findings(report) == []


def test_the_last_marker_line_wins(tmp_path):
    report = tmp_path / "r.md"
    report.write_text("## findings (machine-readable)\n[]\n\n"
                      "## FINDINGS (machine-readable)\n" + ARRAY + "\n", encoding="utf-8")
    assert [f["id"] for f in cv.parse_findings(report)] == ["F1"]
