"""brief_check refuses a backlog row that cites no evidence sweep row (RULING Q372), for swarms dated
2026-12-24 or later. Helpers come from tests/scripts/test_launch_swarm.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_launch_swarm as T  # noqa: E402
from test_launch_swarm import no_retro_state, tmp_ledger  # noqa: E402,F401  autouse fixtures

import learning_ledger as ll  # noqa: E402

ls = T.ls
RID = "0123456789ab"
CITED = f"evidence-sweep/s.json#{RID}"


def _run(tmp_path: Path, folder: str) -> Path:
    d = tmp_path / "output" / folder
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")
    return d


def _sweep(tmp_path: Path, made_at="2026-12-24T03:00:00+00:00", **row) -> None:
    p = tmp_path / ll.SWEEP_DIR_REL / "s.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"tool": "learning_ledger", "kind": ll.SWEEP_KIND, "made_at": made_at,
                             "rows": [{"id": RID, "hits": 3, **row}]}))


def _problems(tmp_path, evidence, folder="swarm-122426"):
    text = T._backlog_row(T.filled_template(), f"| 1 | an item | speed | {evidence} | S1 |")
    p = T.write_brief(_run(tmp_path, folder), text)
    return [x for x in ls.brief_check(p, org="proj-org") if "evidence sweep" in x]


def test_a_backlog_row_that_cites_no_sweep_row_is_refused(tmp_path):
    problems = _problems(tmp_path, "`output/x/y.md:3`")
    assert len(problems) == 1
    assert problems[0].startswith("backlog row 1: its evidence cites no evidence sweep row")


def test_the_same_row_in_a_122326_brief_passes(tmp_path):
    assert _problems(tmp_path, "`output/x/y.md:3`", folder="swarm-122326") == []


@pytest.mark.parametrize("row", [{}, {"hits": 0}, {"hits": None, "note": "the item names no tool"}])
def test_a_cited_row_passes_whatever_its_count(tmp_path, row):
    _sweep(tmp_path, **row)
    assert _problems(tmp_path, f"`output/{CITED}`; w.md:3") == []


@pytest.mark.parametrize("evidence,made_at,needle", [
    ("evidence-sweep/s.json#ba9876543210", "2026-12-24T03:00:00+00:00", "has no row ba9876543210"),
    (f"evidence-sweep/t.json#{RID}", "2026-12-24T03:00:00+00:00", "cannot be read"),
    (CITED, "2026-12-09T20:00:00+00:00", "more than 14 days"),
    (f"{CITED}, evidence-sweep/s.json#ba9876543210", "2026-12-24T03:00:00+00:00", "has no row"),
])
def test_a_citation_that_does_not_hold_is_refused(tmp_path, evidence, made_at, needle):
    _sweep(tmp_path, made_at=made_at)
    problems = _problems(tmp_path, evidence)
    assert len(problems) == 1 and needle in problems[0]


def test_a_sweep_made_exactly_14_days_before_the_swarm_passes(tmp_path):
    _sweep(tmp_path, made_at="2026-12-10T20:00:00+00:00")
    assert _problems(tmp_path, CITED) == []
