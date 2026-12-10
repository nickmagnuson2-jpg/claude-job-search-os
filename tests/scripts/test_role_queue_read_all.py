"""role_queue_read --all and the S2 fields in the summary (daily-table-1209).

The daily apply/skip/outreach table (tools/role_decision_write.py) lists EVERY pending row,
not the top 5, and shows each row's source and fit lines. Rows written before S2's research
job carry no `source` and no `secondary_locations`; the reader fills `career-scan` and []
for them (org ruling 2026-12-09 17:06, 2703.F5), so no table cell reads as missing.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools import role_queue_read as rqr  # noqa: E402
from tools.career_scanner import scanner  # noqa: E402
from tools.career_scanner.dedup import role_key  # noqa: E402


def _role(n: int, **extra) -> dict:
    return {"title": f"Deployment Strategist {n}", "company": f"Example Co {n}",
            "url": f"https://jobs.example/{n}", "score": 10 - n,
            "published_at": f"2026-12-0{n % 9 + 1}", "description_plain": "x" * 50, **extra}


def _seed(root: Path, rows: list[dict]) -> None:
    (root / "data").mkdir(exist_ok=True)
    scanner.write_queue_payload(root, scanner._queue_payload(rows, rows, [], []))


# (rows seeded, all_rows, top, expected rows returned)
COUNT_CASES = [
    pytest.param(8, False, 5, 5, id="default-top-5-of-8"),
    pytest.param(8, True, 5, 8, id="all-returns-8-of-8"),
    pytest.param(3, True, 5, 3, id="all-with-fewer-than-top"),
    pytest.param(0, True, 5, 0, id="all-on-empty-queue"),
    pytest.param(8, True, 0, 8, id="all-ignores-top-0"),
]


@pytest.mark.parametrize("seeded,all_rows,top,expected", COUNT_CASES)
def test_all_returns_every_pending_row(tmp_path, seeded, all_rows, top, expected):
    _seed(tmp_path, [_role(i) for i in range(seeded)])
    out = rqr.read_queue(tmp_path, top, all_rows=all_rows)
    assert len(out["roles"]) == expected
    assert len(out["ack_keys"]) == expected
    assert out["new_count"] == seeded


# (extra keys on the stored row, field, expected value in the summary)
DEFAULT_CASES = [
    pytest.param({}, "source", "career-scan", id="pre-S2-row-source-default"),
    pytest.param({"source": ""}, "source", "career-scan", id="empty-source-default"),
    pytest.param({"source": None}, "source", "career-scan", id="null-source-default"),
    pytest.param({"source": "research:exa"}, "source", "research:exa", id="source-kept"),
    pytest.param({}, "secondary_locations", [], id="pre-S2-row-secondary-default"),
    pytest.param({"secondary_locations": None}, "secondary_locations", [], id="null-secondary"),
    pytest.param({"secondary_locations": "Remote"}, "secondary_locations", [],
                 id="string-secondary-not-a-list"),
    pytest.param({"secondary_locations": ["Remote", "NYC"]}, "secondary_locations",
                 ["Remote", "NYC"], id="secondary-kept"),
    pytest.param({"family_match": "A"}, "family_match", "A", id="family-match-kept"),
    pytest.param({"posted_pay": "$180-275K"}, "posted_pay", "$180-275K", id="posted-pay-kept"),
    pytest.param({"board_slug": "exampleco"}, "board_slug", "exampleco", id="board-slug-kept"),
]


@pytest.mark.parametrize("extra,field,expected", DEFAULT_CASES)
def test_summary_carries_s2_fields_with_defaults(tmp_path, extra, field, expected):
    _seed(tmp_path, [_role(1, **extra)])
    row = rqr.read_queue(tmp_path, all_rows=True)["roles"][0]
    assert row[field] == expected


def test_summary_carries_role_key_matching_ack_key(tmp_path):
    rows = [_role(i) for i in range(4)]
    _seed(tmp_path, rows)
    out = rqr.read_queue(tmp_path, all_rows=True)
    assert [r["role_key"] for r in out["roles"]] == out["ack_keys"]
    assert set(out["ack_keys"]) == {role_key(r) for r in rows}


def test_summary_still_omits_description(tmp_path):
    _seed(tmp_path, [_role(1)])
    assert "description_plain" not in rqr.read_queue(tmp_path, all_rows=True)["roles"][0]


def test_cli_all_flag(tmp_path, monkeypatch, capsys):
    import json
    _seed(tmp_path, [_role(i) for i in range(7)])
    monkeypatch.setattr(sys, "argv", ["role_queue_read.py", "--repo-root", str(tmp_path), "--all"])
    assert rqr.main() == 0
    assert len(json.loads(capsys.readouterr().out)["roles"]) == 7
