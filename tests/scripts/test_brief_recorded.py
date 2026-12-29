"""launch_swarm refuses a brief whose text brief_write.py did not record (next item c2f49db09d4d).
Every brief here goes through the real writer and the real launcher; no window is opened."""
from __future__ import annotations

import json

import pytest

from test_brief_write import ROW, brief, bw, call  # noqa: F401
from test_brief_write_new import OWNED, VALUES_LINE_START, cut, target  # noqa: F401
from test_launch_swarm import _launched, filled_template, ls, no_retro_state  # noqa: F401

RECORD_PROBLEMS = ls.brief_record_problems      # taken before conftest's stub


@pytest.fixture
def launch(monkeypatch, tmp_path, capsys):
    """Run the launcher on a brief; (exit code, stderr). The two reviews are the one part left out."""
    monkeypatch.setattr(ls, "brief_record_problems", RECORD_PROBLEMS)
    monkeypatch.setattr(ls, "review_check", lambda *a, **k: [])

    def run(path):
        code = ls.main([str(path), "--org", "proj-org", "--repo", str(tmp_path), "--dry-run"])
        return code, capsys.readouterr().err
    return run


@pytest.fixture
def made(bw, target, capsys):  # noqa: F811
    path, src = target
    code, out = call(bw, capsys, "new", path, "--input", src)
    assert code == 0, out
    return path


def test_a_brief_the_writer_made_and_edited_launches(bw, made, launch, capsys):  # noqa: F811
    assert launch(made)[0] == 0
    code, out = call(bw, capsys, "add-row", made, *ROW)
    assert code == 0 and out["changed"], out
    assert launch(made)[0] == 0


@pytest.mark.parametrize("by_hand", [
    lambda p: p.write_text(p.read_text() + "\nA line by hand.\n"),
    lambda p: (p.parent / "brief-writes.jsonl").unlink(),
    lambda p: (p.parent / "brief-writes.jsonl").write_text("no json\n"),
], ids=["edited", "no record", "unreadable record"])
def test_a_text_the_writer_did_not_record_is_refused(made, launch, by_hand):
    by_hand(made)
    code, err = launch(made)
    assert code == 2 and "did not record this text" in err and "brief_write.py new" in err


def test_the_refusal_names_a_way_that_works(bw, made, launch, capsys):  # noqa: F811
    made.write_text(made.read_text().replace("Ranked backlog\n", "Ranked backlog\n\nBy hand.\n", 1))
    assert launch(made)[0] == 2
    aside = made.rename(made.with_name("by-hand.md"))
    text = aside.read_text()
    for h in OWNED:
        text = cut(text, h)
    aside.write_text("\n".join(ln for ln in text.split("\n") if not ln.startswith(VALUES_LINE_START)))
    code, out = call(bw, capsys, "new", made, "--input", aside)
    assert code == 0, out
    assert launch(made)[0] == 0


@pytest.mark.parametrize("row, refused", [
    ({}, False),
    ({"source": "manual"}, True),
    ({"stem": "010226"}, True),
    ({"brief_path": "output/overnight-010126/prompts/frame-plan-1.md"}, True),
], ids=["launched", "not by the launcher", "another swarm", "from a frame"])
def test_a_swarm_that_has_launched_is_not_asked(tmp_path, brief, row, refused):  # noqa: F811
    _launched(tmp_path, "010126", filled_template(), folder_name=brief.parent.name)
    ev = tmp_path / "output" / "swarm-events.jsonl"
    ev.write_text(json.dumps({**json.loads(ev.read_text()), **row}) + "\n")
    assert (RECORD_PROBLEMS(brief, tmp_path) != []) is refused


def test_a_brief_outside_a_swarm_folder_reads_no_other_swarm(tmp_path):
    _launched(tmp_path, "010126", filled_template())
    p = tmp_path / "output" / "notes" / "brief.md"
    p.parent.mkdir()
    p.write_text(filled_template())
    assert RECORD_PROBLEMS(p, tmp_path)
