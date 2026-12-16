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
    ("F1a", "closable"), ("F1b", "closable"), ("F2a", "closable"), ("F3", "closable"),
    ("F8a", "closable"), ("F10struct", "closable"), ("F12", "closable"),
    ("F9", "event"), ("F13", "event"), ("F16", "event"), ("F2b", "event"),
])
def test_the_table_classifies_each_cannot_run_check(rule, kind):
    assert fs.CHECKS[rule].kind == kind
    assert fs.CHECKS[rule].reason.strip()


CANNOT_RUN_SITE_RE = re.compile(r"""Result\(\s*["']([A-Za-z0-9]+)["']\s*,\s*CANNOT_RUN\b""")


def test_every_rule_the_checker_can_return_cannot_run_for_is_in_the_table():
    """Grok r1 F1 (P0): a rule the checker emits as CANNOT_RUN and the table lacks refuses the
    whole launch, so the table must classify every one. Read from the checker's own source."""
    src = (ROOT / "tools" / "check_frame_integrity.py").read_text(encoding="utf-8")
    emitted = set(CANNOT_RUN_SITE_RE.findall(src))
    assert {"F2b", "F9", "F15"} <= emitted                  # the scan itself finds the sites
    assert sorted(emitted - set(fs.CHECKS)) == []


@pytest.mark.parametrize("rule", ["F1a", "F1b", "F2a", "F3", "F8a", "F10struct", "F12"])
def test_each_new_closable_rule_has_a_frame_write_task_and_does_not_touch_the_deck(rule):
    c = fs.CHECKS[rule]
    assert "tools/frame_write.py" in c.task and "--json" in c.task and not c.touches_deck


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
    d = fs.derive(frame(), [res("F99", "CANNOT_RUN")])
    assert d.sections == [] and any("F99" in p and "table" in p for p in d.problems)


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


def test_derive_file_on_the_checkers_clean_frame_has_no_problems(tmp_path):
    """Grok r1 F1 + F4: the checker's own passing fixture (F2b CANNOT_RUN, every first_seen equal)
    derives with no problems, and F2b prints as waiting."""
    import yaml
    sys.path.insert(0, str(ROOT / "tests" / "scripts"))
    import test_check_frame_integrity as tcfi
    p = tmp_path / "frame.yaml"
    p.write_text(yaml.safe_dump(tcfi.clean_frame(), sort_keys=False))
    d = fs.derive_file(p)
    states = {r["rule"]: r["state"] for r in d.results}
    assert states.get("F2b") == "CANNOT_RUN"
    assert d.problems == []
    assert "F2b" in [w.rule for w in d.waiting]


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


def _closable():
    return [r for r, c in fs.CHECKS.items() if c.kind == "closable"]


@pytest.mark.parametrize("make,copy", [
    (lambda ids: "X = (" + ", ".join(f'"{i}"' for i in ids) + ")", True),
    (lambda ids: "X = {" + ",\n ".join(f"'{i}': 1" for i in reversed(ids)) + "}", True),
    (lambda ids: "X = [" + ", ".join(f'"{i}"' for i in ids[1:]) + "]", False),
    (lambda ids: "\n".join(f'f("{i}")' for i in ids), False),
])
def test_the_one_definition_scan_finds_a_copy_in_any_order(make, copy):
    ids = _closable()
    text = make(ids)
    found = any(all(re.search(rf"[\"']{i}[\"']", lit) for i in ids) for lit in fs.LITERAL_RE.findall(text))
    assert found is copy


# ------------------------------------------------------------------ rows added before the mutation run
@pytest.mark.parametrize("surface", ["old.ppt", "deck.odp", " rendered "])
def test_more_deck_spellings_refuse(surface):
    assert fs.is_deck_path(surface, "rendered")


def test_a_list_unknown_without_an_id_gets_a_numbered_id():
    f = frame(unknowns=[{"text": "t", "disposition": "data_request", "owner": "claude"}])
    assert [s.source for s in fs.derive(f, []).sections] == ["unknown-1"]


def test_unknowns_of_another_shape_open_nothing():
    assert fs.derive(frame(unknowns="none"), []).sections == []
    assert fs.derive(frame(unknowns={"u": "not a mapping"}), []).sections == []


def test_also_printed_on_surfaces_are_carried_and_checked():
    f = frame()
    f["elements"][1]["also_printed_on"] = ["slide-9", "appendix.pdf"]
    d = fs.derive(f, [res("F1b", "FAIL", ["e_two"])])
    assert d.sections[0].surfaces == ["slide-4", "slide-9", "appendix.pdf"]
    assert any("appendix.pdf" in p for p in d.problems)


def test_an_element_named_inside_a_longer_id_is_not_matched():
    f = frame()
    d = fs.derive(f, [res("F1b", "FAIL", ["e_one_more"])])
    assert d.sections[0].surfaces == []


def test_an_element_without_an_id_is_skipped():
    f = frame(elements=[{"name_surface": "x.html"}, {"id": "e_one", "name_surface": "slide-1"}])
    d = fs.derive(f, [res("F1b", "FAIL", ["e_one"])])
    assert d.sections[0].surfaces == ["slide-1"] and d.problems == []


def test_a_fail_gets_the_generic_fix_task_and_only_the_deck_rule_keeps_its_table_task():
    """The table's tasks close a CANNOT_RUN; a FAIL on a closable rule (F3: an input load-bearing
    twice) is not closed by declaring inputs, so it gets the generic task with the detail."""
    d = fs.derive(frame(), [res("F14", "FAIL"), res("F3", "FAIL"), res("F15", "FAIL"), res("F99", "FAIL")])
    for s, rule in zip(d.sections[:2], ("F14", "F3")):
        assert f"so {rule} passes: {rule} FAIL" in s.task and s.task != fs.CHECKS[rule].task
        assert s.kind == "fail" and not s.touches_deck
    assert d.sections[2].task == fs.CHECKS["F15"].task and d.sections[2].touches_deck
    assert "so F99 passes" in d.sections[3].task and not d.sections[3].touches_deck


def test_a_data_request_section_carries_its_text():
    f = frame(unknowns={"u1": {"text": "pull the vendor file", "disposition": "data_request", "owner": "claude"}})
    s = fs.derive(f, []).sections[0]
    assert s.kind == "data_request" and "pull the vendor file" in s.task and not s.touches_deck


def test_derive_file_refuses_an_unreadable_schema(tmp_path):
    p = tmp_path / "frame.yaml"
    p.write_text("schema_version: 3\nunknowns: {}\n")
    assert any("schema" in x for x in fs.derive_file(p, schema=tmp_path / "missing.yaml").problems)


def test_derive_file_refuses_a_missing_frame(tmp_path):
    assert any("cannot read" in x for x in fs.derive_file(tmp_path / "nope.yaml").problems)


# ------------------------------------------------------------------ rows added after mutation survivors (a5eb7d33 run)
@pytest.mark.parametrize("unknowns", [5, 3.5, True])
def test_unknowns_of_a_scalar_shape_open_nothing_and_do_not_crash(unknowns):
    d = fs.derive(frame(unknowns=unknowns), [])
    assert d.sections == [] and d.questions == [] and d.assumptions == []


@pytest.mark.parametrize("disp", ["other", "", "Assumption", "data request"])
def test_an_unknown_disposition_is_no_assumption_question_or_section(disp):
    f = frame(unknowns={"u1": {"text": "t", "disposition": disp, "owner": "claude"}})
    d = fs.derive(f, [])
    assert d.sections == [] and d.questions == [] and d.assumptions == [] and d.owner_requests == []


# ------------------------------------------------------------------ row for the survivor of the 59b0f899 run
LOAD_BY_PATH = ("import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('fs_by_path', sys.argv[1])\n"
                "m = importlib.util.module_from_spec(spec)\n"
                "sys.modules['fs_by_path'] = m   # @dataclass looks its module up here\n"
                "spec.loader.exec_module(m)\n"
                "print('loaded', m.cfi.__name__)\n")


def load_by_path(path: Path, cwd: Path):
    import subprocess
    return subprocess.run([sys.executable, "-I", "-c", LOAD_BY_PATH, str(path)], cwd=cwd,
                          capture_output=True, text=True)


def test_the_module_loads_by_path_from_outside_tools(tmp_path):
    # -I keeps tools/ off sys.path, so only the module's own path line can find the checker.
    r = load_by_path(ROOT / "tools" / "frame_sections.py", tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "loaded check_frame_integrity"
