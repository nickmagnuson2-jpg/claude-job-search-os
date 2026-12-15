"""Tests for tools/frame_sections.py: which swarm sections a frame.yaml opens.

Design: data/workstreams/analysis-method.md 2026-12-14 14:46 (owner rulings 1-3): every FAIL is a
section; a CANNOT_RUN is a section only when the closable table marks it closable, and an
event-gated one prints as waiting; a data_request owned by claude is a section, questions go to the
decision queue, assumptions open nothing. A section's surfaces are slide ids, never the deck file,
and a run has at most one deck-touching section. Every frame here is a placeholder.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import frame_sections as fs  # noqa: E402


def res(rule, state, offenders=()):
    return {"rule": rule, "state": state, "detail": f"{rule} {state}", "offenders": list(offenders)}


def frame(**extra):
    f = {"schema_version": 3, "elements": [
        {"id": "e_one", "name_surface": "slide-2", "measure_surface": "slide-3"},
        {"id": "e_two", "name_surface": "slide-4", "measure_surface": "slide-4"}],
        "unknowns": {}}
    f.update(extra)
    return f


# ------------------------------------------------------------------ the closable table
@pytest.mark.parametrize("rule,kind", [
    ("F8b", "closable"), ("F14", "closable"), ("F15", "closable"),
    ("F9", "event"), ("F13", "event"), ("F16", "event"),
])
def test_the_table_classifies_each_cannot_run_check(rule, kind):
    assert fs.CHECKS[rule].kind == kind
    assert fs.CHECKS[rule].reason.strip()


def test_only_f15_touches_the_deck():
    assert [r for r, c in fs.CHECKS.items() if c.touches_deck] == ["F15"]


# ------------------------------------------------------------------ derivation, one row per input class
@pytest.mark.parametrize("results,sources,waiting", [
    ([res("F1a", "FAIL", ["e_one"])], ["F1a"], []),                           # a FAIL
    ([res("F3", "FAIL"), res("F5", "FAIL")], ["F3", "F5"], []),               # each FAIL
    ([res("F8b", "CANNOT_RUN")], ["F8b"], []),                                # closable
    ([res("F14", "CANNOT_RUN")], ["F14"], []),
    ([res("F15", "CANNOT_RUN")], ["F15"], []),
    ([res("F9", "CANNOT_RUN")], [], ["F9"]),                                  # event-gated
    ([res("F13", "CANNOT_RUN")], [], ["F13"]),
    ([res("F16", "CANNOT_RUN")], [], ["F16"]),
    ([res("F1a", "PASS"), res("F12", "PASS")], [], []),                       # a PASS opens nothing
])
def test_sections_come_from_fails_and_closable_cannot_runs(results, sources, waiting):
    d = fs.derive(frame(), results)
    assert [s.source for s in d.sections] == sources
    assert [w.rule for w in d.waiting] == waiting
    assert d.problems == []


def test_sections_are_numbered_s1_up_in_order():
    d = fs.derive(frame(), [res("F3", "FAIL"), res("F8b", "CANNOT_RUN"), res("F14", "CANNOT_RUN")])
    assert [s.id for s in d.sections] == ["S1", "S2", "S3"]


def test_a_cannot_run_missing_from_the_table_refuses():
    d = fs.derive(frame(), [res("F1a", "CANNOT_RUN")])
    assert d.sections == [] and any("F1a" in p and "table" in p for p in d.problems)


def test_a_state_the_checker_never_emits_refuses():
    d = fs.derive(frame(), [res("F3", "MAYBE")])
    assert any("MAYBE" in p for p in d.problems)


@pytest.mark.parametrize("owner,section", [
    ("claude", True), ("Claude", True), (" claude ", True),
    ("Owner Name", False), ("operator", False), ("", False),
])
def test_a_data_request_opens_a_section_only_when_claude_owns_it(owner, section):
    f = frame(unknowns={"u1": {"text": "pull the file", "disposition": "data_request",
                               "owner": owner, "due": "2026-01-02"}})
    d = fs.derive(f, [])
    assert [s.source for s in d.sections] == (["u1"] if section else [])
    if not section:
        assert [u.id for u in d.owner_requests] == ["u1"]


def test_a_question_goes_to_the_decision_queue_and_opens_nothing():
    f = frame(unknowns={"q1": {"text": "which rule?", "disposition": "question", "owner": "Owner Name"}})
    d = fs.derive(f, [])
    assert d.sections == [] and [q.id for q in d.questions] == ["q1"]


def test_an_assumption_opens_nothing():
    f = frame(unknowns={"a1": {"text": "x", "disposition": "assumption", "owner": "claude",
                               "basis": "b", "sensitivity": "s"}})
    d = fs.derive(f, [])
    assert d.sections == [] and d.questions == [] and [a.id for a in d.assumptions] == ["a1"]


def test_unknowns_as_a_list_read_the_same_as_a_map():
    f = frame(unknowns=[{"id": "u9", "text": "t", "disposition": "data_request", "owner": "claude"}])
    assert [s.source for s in fs.derive(f, []).sections] == ["u9"]


# ------------------------------------------------------------------ cut surfaces and the deck
def test_a_fail_section_carries_the_surfaces_of_the_elements_it_names():
    d = fs.derive(frame(), [res("F1b", "FAIL", ["e_one: measure not on its surface"])])
    assert d.sections[0].surfaces == ["slide-2", "slide-3"]


@pytest.mark.parametrize("surface", ["deck.html", "out/deck.HTML", "deck.pdf", "slides.pptx", "x/slide-3",
                                     "final.htm", "talk.key"])
def test_a_cut_surface_naming_a_deck_path_refuses(surface):
    f = frame()
    f["elements"][0]["measure_surface"] = surface
    d = fs.derive(f, [res("F1b", "FAIL", ["e_one"])])
    assert any("deck path" in p and surface in p for p in d.problems)


def test_a_surface_equal_to_the_frames_declared_deck_refuses():
    f = frame(deck="rendered")
    f["elements"][0]["measure_surface"] = "rendered"
    d = fs.derive(f, [res("F1b", "FAIL", ["e_one"])])
    assert any("deck path" in p for p in d.problems)


def test_a_slide_id_surface_is_not_a_deck_path():
    assert not fs.is_deck_path("slide-3", None)
    assert not fs.is_deck_path("appendix-1", "deck.html")


def test_the_f15_section_touches_the_deck_and_reads_it_only():
    d = fs.derive(frame(), [res("F15", "CANNOT_RUN")])
    s = d.sections[0]
    assert s.touches_deck and "--deck" in s.task and "writes no deck file" in s.task


def test_two_sections_touching_the_deck_refuse():
    d = fs.derive(frame(), [res("F15", "CANNOT_RUN"), res("F15", "FAIL")])
    assert any("one deck-touching section per run" in p for p in d.problems)


def test_one_deck_section_already_launched_in_the_run_refuses_another():
    d = fs.derive(frame(), [res("F15", "CANNOT_RUN")], deck_sections_launched=1)
    assert any("one deck-touching section per run" in p for p in d.problems)


def test_no_deck_section_tonight_leaves_an_earlier_one_alone():
    d = fs.derive(frame(), [res("F14", "CANNOT_RUN")], deck_sections_launched=1)
    assert d.problems == []


# ------------------------------------------------------------------ the task each section gets
def test_every_section_writes_the_frame_only_through_frame_write_json():
    d = fs.derive(frame(unknowns={"u1": {"text": "t", "disposition": "data_request", "owner": "claude"}}),
                  [res("F3", "FAIL"), res("F8b", "CANNOT_RUN"), res("F14", "CANNOT_RUN")])
    for s in d.sections:
        assert "tools/frame_write.py" in s.task and "--json" in s.task, s.id


# ------------------------------------------------------------------ the checker's own run
def test_derive_file_runs_the_checker_on_the_frame(tmp_path):
    p = tmp_path / "frame.yaml"
    p.write_text("schema_version: 3\nunknowns: {}\n")
    d = fs.derive_file(p)
    assert d.results and all("rule" in r and "state" in r for r in d.results)


def test_derive_file_refuses_an_unreadable_frame(tmp_path):
    p = tmp_path / "frame.yaml"
    p.write_text("- just a list\n")
    assert fs.derive_file(p).problems


def test_derive_file_refuses_a_frame_with_structural_errors(tmp_path, monkeypatch):
    p = tmp_path / "frame.yaml"
    p.write_text("schema_version: 3\nunknowns: {}\n")
    monkeypatch.setattr(fs.cfi, "validate_structure", lambda frame, schema: ["elements is not a list"])
    assert any("structural" in x for x in fs.derive_file(p).problems)


# ------------------------------------------------------------------ one definition
def test_the_closable_table_has_one_copy_in_tools():
    """A second literal naming the closable ids together is a second copy of the table."""
    ids = [r for r, c in fs.CHECKS.items() if c.kind == "closable"]
    assert len(ids) >= 2
    hits = []
    for p in (ROOT / "tools").glob("*.py"):
        if p.name == "frame_sections.py":
            continue
        for lit in fs.LITERAL_RE.findall(p.read_text(encoding="utf-8", errors="replace")):
            if all(re.search(rf"[\"']{i}[\"']", lit) for i in ids):
                hits.append(p.name)
    assert hits == []


@pytest.mark.parametrize("text,copy", [
    ('X = ("F8b", "F14", "F15")', True),
    ("X = {'F15': 1, 'F8b': 2,\n 'F14': 3}", True),
    ('X = ["F14", "F15"]', False),
    ('f("F8b")\ng("F14")\nh("F15")', False),
])
def test_the_one_definition_scan_finds_a_copy_in_any_order(text, copy):
    ids = [r for r, c in fs.CHECKS.items() if c.kind == "closable"]
    found = any(all(re.search(rf"[\"']{i}[\"']", lit) for i in ids) for lit in fs.LITERAL_RE.findall(text))
    assert found is copy
