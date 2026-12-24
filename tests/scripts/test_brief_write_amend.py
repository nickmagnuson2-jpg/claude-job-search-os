"""brief_write.py amend: a ruling that changes a section's Outcome, Target or Done when is recorded
beside the brief, and swarm_retro.py plan-claims reviews the amended text and shows the ruling
(next item of 2026-12-23 on amended promises; 3 cases in swarm 122226)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_swarm_retro_plan_review as P  # noqa: E402
from test_swarm_retro_plan_review import repo  # noqa: E402,F401  the fixture

import brief_write as bw  # noqa: E402
import workstream_write as ww  # noqa: E402

sr = P.sr
RULING = "RULING Q7"
STAMP = "2026-12-22 22:06"
ENTRY = f"data/workstreams/w.md {STAMP}"


@pytest.fixture
def brief(repo, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    root = repo[0] if isinstance(repo, tuple) else repo
    w = root / "data" / "workstreams" / "w.md"
    w.write_text(w.read_text() + "\n" + ww.HEADING_FMT.format(stamp=STAMP, title="ORG: ruled") + "\ntext\n")
    return root / "output" / f"swarm-{P.STEM}" / "brief.md"


def amend(capsys, brief, section="S1", field="Target", new="the count prints 5", ref=RULING):
    code = bw.main(["amend", str(brief), "--section", section, "--field", field, "--new", new, "--ref", ref])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def claim(brief, rid):
    return next(r["claim"] for r in sr.plan_stubs(brief) if r["id"] == rid)


@pytest.mark.parametrize("field,rid,old", [
    ("Outcome", "S1.outcome", "tests pass at any hour"),
    ("Target", "S1.target", "the count prints 0"),
    ("Done when", "S1.done_when", "the branch is READY")])
def test_plan_claims_reviews_the_amended_text_and_shows_the_ruling(brief, capsys, field, rid, old):
    before = brief.read_bytes()
    code, out = amend(capsys, brief, field=field)
    assert code == 0 and out["status"] == "ok" and out["old"] == old
    assert claim(brief, rid) == f"the count prints 5 [amended, {RULING}]"
    assert claim(brief, "S2.target") == "the count prints 1"      # another section keeps its own
    assert brief.read_bytes() == before                            # so its reviews hold
    row = json.loads((brief.parent / sr.AMENDMENTS).read_text())
    assert {k: row[k] for k in ("section", "field", "old", "new", "ref")} == {
        "section": "S1", "field": field, "old": old, "new": "the count prints 5", "ref": RULING}
    assert sr.record_time(row["at"]) is not None


def test_a_second_amendment_replaces_the_first(brief, capsys):
    amend(capsys, brief)
    code, out = amend(capsys, brief, new="the count prints 6", ref=ENTRY)
    assert code == 0 and out["old"] == "the count prints 5"
    assert claim(brief, "S1.target") == f"the count prints 6 [amended, {ENTRY}]"


def test_plan_claims_writes_the_amended_claim_and_keeps_the_old_verdict(brief, capsys):
    root = brief.parents[2]
    p = Path(sr.plan_claims(P.SID, root)["out"])
    rows = [json.loads(x) for x in p.read_text().splitlines()]
    next(r for r in rows if r["id"] == "S1.target")["verdict"] = "NOT MET"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    amend(capsys, brief)
    sr.plan_claims(P.SID, root)
    row = next(r for r in map(json.loads, p.read_text().splitlines()) if r["id"] == "S1.target")
    assert row["claim"].endswith(f"[amended, {RULING}]") and row["previous"]["verdict"] == "NOT MET"


@pytest.mark.parametrize("over,code", [
    ({"ref": ""}, "bad_ref"), ({"ref": "Nick said so"}, "bad_ref"),
    ({"ref": "RULING Q8"}, "bad_ref"),                                      # no such ruling
    ({"ref": "data/workstreams/w.md 2026-12-22 22:07"}, "bad_ref"),         # no such entry
    ({"ref": f"data/workstreams/no.md {STAMP}"}, "bad_ref"),
    ({"ref": "data/workstreams/w.md 2026-12-22"}, "bad_ref"),
    ({"ref": "RULING Q7 and more"}, "bad_ref"),
    ({"section": "S9"}, "no_match"), ({"field": "Baseline"}, "bad_field"),
    ({"new": "the count prints 0"}, "no_change"),
    ({"new": " "}, "bad_value"), ({"new": "a\nb"}, "bad_value"),
])
def test_an_amendment_that_cannot_be_traced_is_refused(brief, capsys, over, code):
    rc, out = amend(capsys, brief, **over)
    assert rc == 1 and out["code"] == code
    assert not (brief.parent / sr.AMENDMENTS).exists()


@pytest.mark.parametrize("line", [
    "not json",
    json.dumps({"section": "S1", "field": "Target", "old": "the count prints 0", "new": "x"}),
    json.dumps({"section": "S1", "field": "Target", "old": "the count prints 0", "new": "x", "ref": "me"}),
    json.dumps({"section": "S1", "field": "Target", "old": "another text", "new": "x", "ref": RULING}),
])
def test_a_hand_written_row_that_does_not_hold_stops_the_plan_review(brief, line):
    (brief.parent / sr.AMENDMENTS).write_text(line + "\n")
    with pytest.raises(ValueError, match=sr.AMENDMENTS):
        sr.plan_stubs(brief)


def test_a_missing_brief_is_refused(brief, capsys):
    assert amend(capsys, brief.with_name("none.md"))[1]["code"] == "not_found"
