"""swarm_retro.check refuses a retro that names no evidence sweep (RULING Q371), from the start
date on. The repo fixture is test_swarm_retro's; its swarm is 1203, so the start date is moved."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm_retro as T  # noqa: E402
from test_swarm_retro import _clock, _transcripts_root  # noqa: E402,F401  autouse fixtures

import learning_ledger as ll  # noqa: E402

sr = T.sr
LAUNCH, LATER = "2026-12-04T01:00:00+00:00", "2026-12-04T01:00:00+00:00"   # equal passes
EARLIER = "2026-12-04T00:59:59+00:00"


def _sweep_line(root: Path, made_at: str = LATER, **over) -> str:
    p = root / ll.SWEEP_DIR_REL / "s.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"tool": "learning_ledger", "kind": ll.SWEEP_KIND, "made_at": made_at,
                             "rows": [], **over}))
    return f"Evidence sweep: `{p.relative_to(root)}` sha256:{hashlib.sha256(p.read_bytes()).hexdigest()}"


def _check(tmp_path, monkeypatch, line=None, **over):
    monkeypatch.setattr(ll, "SWEEP_REQUIRED_FROM", "2026-12-03")
    root, mem = T._repo(tmp_path)
    retro = root / "output" / "swarm-120326" / "RETRO.md"
    line = _sweep_line(root, **over) if line is None else line
    retro.write_text(retro.read_text().replace("\nClaims:", f"\n{line}\nClaims:", 1))
    return root, sr.check("1203", root, mem)


def test_refuses_retro_with_no_evidence_file(tmp_path, monkeypatch):
    _, problems = _check(tmp_path, monkeypatch, line="")
    assert len(problems) == 1
    assert "no 'Evidence sweep:" in problems[0] and "learning_ledger.py sweep" in problems[0]


def test_a_retro_that_names_a_sweep_made_after_the_last_launch_passes(tmp_path, monkeypatch):
    assert _check(tmp_path, monkeypatch)[1] == []


@pytest.mark.parametrize("over,needle", [
    ({"kind": "flow"}, "was not written by learning_ledger.py sweep"),
    ({"made_at": "2026-12-05T00:00:00"}, "no made_at time with an offset"),
    ({"rows": None}, "no row list"),
])
def test_a_file_that_is_no_sweep_of_this_swarm_is_refused(tmp_path, monkeypatch, over, needle):
    problems = _check(tmp_path, monkeypatch, **over)[1]
    assert len(problems) == 1 and needle in problems[0]


@pytest.mark.parametrize("made_at,ok", [(EARLIER, False), (LATER, True)])
def test_a_sweep_made_before_the_last_launch_is_refused(tmp_path, monkeypatch, made_at, ok):
    monkeypatch.setattr(sr, "last_launch", lambda root, key: sr.record_time(LAUNCH))
    problems = [x for x in _check(tmp_path, monkeypatch, made_at=made_at)[1] if "Evidence sweep" in x]
    assert (problems == []) is ok
    assert ok or "before the swarm's last launch" in problems[0]


def test_a_sweep_changed_after_the_retro_named_it_is_refused(tmp_path, monkeypatch):
    root, problems = _check(tmp_path, monkeypatch)
    assert problems == []
    p = root / ll.SWEEP_DIR_REL / "s.json"
    p.write_text(p.read_text() + " ")
    assert any("Evidence sweep" in x and "sha256" in x for x in sr.check("1203", root, tmp_path / "mem"))


@pytest.mark.parametrize("day,owes", [("2026-12-23", False), ("2026-12-24", True), ("2027-01-02", True)])
def test_the_start_date_is_inclusive_and_leaves_swarm_122326_out(tmp_path, day, owes):
    problems = sr.sweep_problems("Swarm: x\n", (day, ""), tmp_path)
    assert (len(problems) == 1) if owes else problems == []


def test_the_template_carries_the_line_and_the_command():
    tpl = (T.ROOT / "framework" / "templates" / "swarm-retro.md").read_text()
    assert "\nEvidence sweep: `" in tpl and "tools/learning_ledger.py sweep" in tpl
