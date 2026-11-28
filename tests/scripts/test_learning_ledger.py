"""One record shape across every lane the learning loop captures into.

The case that carries this file is test_a_friction_rung_is_a_demand_not_a_completion. The
friction Promotion column looks like a done/not-done flag and is not: it records which
ladder rung the row reached. Reading it as "promoted" reported 0 of 303 promoted, a
degenerate zero that was a parser bug, not a finding. The real state is that 79 rows demand
a mandatory script patch and no field anywhere records whether one was written.
"""
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import learning_ledger as ll  # noqa: E402
from hook_runtime import claude_project_dir  # noqa: E402
from vault_paths import main_checkout  # noqa: E402


# ---------------------------------------------------------------- table parsing

def test_a_separator_row_is_not_a_record():
    assert ll._row_cells("|---|---|---|") == []
    assert ll._row_cells("| :--- | ---: |") == []


def test_a_data_row_splits_into_cells():
    assert ll._row_cells("| a | b | c |") == ["a", "b", "c"]


def test_a_non_table_line_yields_nothing():
    assert ll._row_cells("just prose") == []


@pytest.mark.parametrize("raw,expected", [("3", 3), ("occurrences: 5", 5), ("", 1), ("—", 1)])
def test_int_extraction(raw, expected):
    assert ll._int(raw) == expected


def test_int_uses_the_given_default_when_no_digits():
    assert ll._int("—", default=0) == 0


# ---------------------------------------------------------------- friction semantics

def test_a_friction_rung_is_a_demand_not_a_completion(tmp_path):
    p = tmp_path / "friction-log.md"
    p.write_text(
        "| Date | Surface | Nature | Fix | Occurrences | Promotion |\n"
        "|---|---|---|---|---|---|\n"
        "| 2026-08-01 | tool.py | broke | did x | 3 | script-patch (mandatory) |\n"
        "| 2026-08-02 | other.py | broke | did y | 1 | — |\n", encoding="utf-8")
    recs = ll.read_friction(p)
    assert len(recs) == 2
    # Since 2026-11-25 (S1) due is learning_state.friction_state, which needs the Kind
    # column: a row without one is a defect_kind, open and never due, whatever its rung.
    assert [r["due"] for r in recs] == [False, False]
    assert all(r["disposition"] == ll.DISPOSITION_OPEN for r in recs)
    assert "script-patch" in recs[0]["evidence"] and "defect_kind" in recs[0]["evidence"]


def test_friction_due_is_friction_state(tmp_path):
    """Kind and the RESOLVED marker decide, then the ladder (2). The rung is ignored: on
    2026-11-25 the rung read 413 due where friction_state read 300."""
    p = tmp_path / "friction-log.md"
    p.write_text(
        "| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |\n"
        "|---|---|---|---|---|---|---|\n"
        "| 2026-08-01 | a.py | x | did x | 2 | — | friction |\n"
        "| 2026-08-01 | b.py | x | did x | 1 | script-patch (mandatory) | friction |\n"
        "| 2026-08-01 | c.py | x | RESOLVED 2026-09-01 by abc | 9 | script-patch (mandatory) | friction |\n"
        "| 2026-08-01 | d.py | x | did x | 9 | script-patch (mandatory) | block-as-designed |\n"
        "| 2026-08-01 | e.py | x | did x | 3 | — | false-positive-block |\n", encoding="utf-8")
    recs = {r["ref"].split(":")[0]: r for r in ll.read_friction(p)}
    assert {k for k, r in recs.items() if r["due"]} == {"a.py", "e.py"}
    assert recs["c.py"]["disposition"] == "resolved"
    assert recs["d.py"]["disposition"] == "no-action-needed"
    assert recs["b.py"]["disposition"] == ll.DISPOSITION_OPEN


def test_a_rung_of_memory_do_now_also_counts_as_demanded(tmp_path):
    p = tmp_path / "friction-log.md"
    p.write_text("| Date | Surface | Nature | Fix | Occurrences | Promotion |\n"
                 "|---|---|---|---|---|---|\n"
                 "| 2026-08-01 | t.py | b | f | 2 | memory (do now) |\n", encoding="utf-8")
    assert ll.read_friction(p)[0]["disposition"] == ll.DISPOSITION_OPEN


def test_the_friction_header_row_is_not_a_record(tmp_path):
    p = tmp_path / "friction-log.md"
    p.write_text("| Date | Surface | Nature | Fix | Occurrences | Promotion |\n"
                 "|---|---|---|---|---|---|\n", encoding="utf-8")
    assert ll.read_friction(p) == []


def test_a_missing_friction_file_is_not_an_error(tmp_path):
    assert ll.read_friction(tmp_path / "absent.md") == []


# ---------------------------------------------------------------- lessons

def test_section_2_carries_occurrences_and_promotion(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("## Section 2 — Email\n"
                 "| Pattern | Rule | Occurrences | Promoted | Date |\n"
                 "|---|---|---|---|---|\n"
                 "| flat opener | add warmth | 2 | Yes | 2026-08-13 |\n"
                 "| hedged ask | cut it | 3 | No | 2026-08-14 |\n", encoding="utf-8")
    recs = ll.read_lessons(p)
    assert [r["occurrences"] for r in recs] == [2, 3]
    assert [r["disposition"] for r in recs] == [ll.DISPOSITION_DONE, ll.DISPOSITION_OPEN]


def test_section_2_due_is_lessons_state(tmp_path):
    """Due by learning_state.lessons_state: the ladder (2) on an open Promoted cell. A row
    that is not exactly the five Section 2 cells is never due (mutation r3, 2026-11-25)."""
    p = tmp_path / "lessons.md"
    p.write_text("## Section 2\n"
                 "| Pattern | Rule | Occurrences | Promoted | Date |\n"
                 "|---|---|---|---|---|\n"
                 "| at two | r | 2 | No | 2026-08-13 |\n"
                 "| once | r | 1 | No | 2026-08-13 |\n"
                 "| closed | r | 5 | Yes | 2026-08-13 |\n"
                 "| six cells | r | 4 | No | 2026-08-13 | extra |\n"
                 "| double pipe | r | 4 | No | 2026-08-13 ||\n", encoding="utf-8")
    recs = ll.read_lessons(p)
    assert [r["due"] for r in recs] == [True, False, False, False, False]
    # Rows learning_state.parse_lessons_row cannot read are records with that defect, never
    # due (Grok s1 F4: "||" used to collapse to five cells and read as due).
    assert [r["evidence"].startswith("row defect: 6 cells") for r in recs[3:]] == [True, True]


def test_section_1_has_no_occurrence_column_and_says_so(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("## Section 1 — General\n"
                 "| # | Pattern (what went wrong) | Rule (what to do instead) | Date |\n"
                 "|---|---|---|---|\n"
                 "| 1 | did a thing | do the other thing | 2026-02-24 |\n", encoding="utf-8")
    recs = ll.read_lessons(p)
    assert len(recs) == 1 and recs[0]["occurrences"] == 1
    assert "no occurrence column" in recs[0]["evidence"], (
        "a lane that cannot express a repeat can never trip a count gate; that must be "
        "stated in the record, not silently defaulted to 1"
    )


def test_lines_before_any_section_heading_are_ignored(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("| stray | table | row | here |\n## Section 1\n", encoding="utf-8")
    assert ll.read_lessons(p) == []


def test_a_missing_lessons_file_is_not_an_error(tmp_path):
    assert ll.read_lessons(tmp_path / "absent.md") == []


# ---------------------------------------------------------------- memory

def write_rule(d: Path, name, occ=1, promoted="no", terminal="false", reopen_at=2):
    reopen = "" if reopen_at is None else f"  reopen_at: {reopen_at}\n"
    (d / name).write_text(
        f'---\nname: {name[:-3]}\ndescription: "a rule"\nmetadata:\n'
        f'  occurrences: {occ}\n  promoted: "{promoted}"\n  terminal: {terminal}\n'
        f'  reopen_gate: "3rd fire"\n{reopen}---\nBody\n', encoding="utf-8")


def test_memory_due_is_the_typed_reopen_at_not_two_and_not_the_prose(tmp_path):
    """One definition of due (learning_state.memory_state, 2026-11-25 S1). The prose gate
    says "3rd fire" in every rule here and is never read."""
    write_rule(tmp_path, "feedback_none.md", occ=5, reopen_at=None)   # no_number: never due
    write_rule(tmp_path, "feedback_early.md", occ=4, reopen_at=5)     # below its own number
    write_rule(tmp_path, "feedback_at.md", occ=5, reopen_at=5)        # at it
    write_rule(tmp_path, "feedback_closed.md", occ=9, promoted="yes -- hook", reopen_at=2)
    write_rule(tmp_path, "feedback_term.md", occ=9, terminal="true", reopen_at=2)
    due = {r["ref"] for r in ll.read_memory(tmp_path) if r["due"]}
    assert due == {"feedback_at.md"}


def test_a_non_feedback_record_is_read_like_any_other(tmp_path):
    """Same population as learning_state: every *.md carrying a record key."""
    write_rule(tmp_path, "reference_x.md", occ=3, reopen_at=3)
    (tmp_path / "MEMORY.md").write_text("# index\n", encoding="utf-8")
    assert [(r["ref"], r["due"]) for r in ll.read_memory(tmp_path)] == [("reference_x.md", True)]


def test_an_unparseable_rule_stays_open_and_is_never_due(tmp_path):
    (tmp_path / "feedback_bad.md").write_text(
        "---\nname: x\nmetadata:\n  occurrences: 7\n  promoted: [unclosed\n---\n", encoding="utf-8")
    [rec] = ll.read_memory(tmp_path)
    assert rec["disposition"] == ll.DISPOSITION_OPEN and rec["due"] is False
    assert rec["evidence"].startswith("frontmatter defect")


def test_notes_outside_the_loop_are_not_records(tmp_path):
    """Mutation r3 (2026-11-25): a parseable note with no record key, and an unparseable
    file with no occurrences line, are not learning records."""
    (tmp_path / "reference_note.md").write_text(
        '---\nname: reference_note\ndescription: "a pointer"\nmetadata:\n  type: reference\n'
        '---\nbody\n', encoding="utf-8")
    (tmp_path / "project_broken.md").write_text(
        "---\nname: x\ndescription: [unclosed\n---\nbody\n", encoding="utf-8")
    write_rule(tmp_path, "feedback_real.md", occ=3)
    assert [r["ref"] for r in ll.read_memory(tmp_path)] == ["feedback_real.md"]


def test_a_memory_record_carries_its_count(tmp_path):
    write_rule(tmp_path, "feedback_seven.md", occ=7)
    (tmp_path / "feedback_nocount.md").write_text(
        '---\nname: feedback_nocount\ndescription: "d"\nmetadata:\n  promoted: "no"\n---\nB\n',
        encoding="utf-8")
    recs = {r["ref"]: r["occurrences"] for r in ll.read_memory(tmp_path)}
    assert recs == {"feedback_seven.md": 7, "feedback_nocount.md": 0}


def test_memory_dispositions(tmp_path):
    write_rule(tmp_path, "feedback_a.md", occ=2, promoted="no")
    write_rule(tmp_path, "feedback_b.md", occ=4, promoted="yes -- hook")
    write_rule(tmp_path, "feedback_c.md", occ=5, promoted="no", terminal="true")
    recs = {r["ref"]: r for r in ll.read_memory(tmp_path)}
    assert recs["feedback_a.md"]["disposition"] == ll.DISPOSITION_OPEN
    assert recs["feedback_b.md"]["disposition"] == ll.DISPOSITION_DONE
    assert recs["feedback_c.md"]["disposition"] == ll.DISPOSITION_TERMINAL


def test_partial_is_open_not_promoted(tmp_path):
    write_rule(tmp_path, "feedback_a.md", occ=3, promoted="partial -- half landed")
    assert ll.read_memory(tmp_path)[0]["disposition"] == ll.DISPOSITION_OPEN, (
        "partial means enforcement is half-landed; counting it as done retires it early"
    )


# ---------------------------------------------------------------- anti-patterns

def test_resolved_and_active_antipatterns_are_distinguished(tmp_path):
    p = tmp_path / "anti-pattern-tracker.md"
    p.write_text("## Active Anti-Patterns\n### Filler hedging\n**Status:** Persistent\n"
                 "## Resolved Anti-Patterns\n### Old thing\n**Status:** Fixed\n",
                 encoding="utf-8")
    recs = ll.read_antipatterns(p)
    assert [r["disposition"] for r in recs] == [ll.DISPOSITION_OPEN, ll.DISPOSITION_DONE]


def test_the_status_line_becomes_the_evidence(tmp_path):
    p = tmp_path / "anti-pattern-tracker.md"
    p.write_text("## Active\n### Thing\n**Status:** Persistent\n", encoding="utf-8")
    assert ll.read_antipatterns(p)[0]["evidence"] == "Persistent"


# ---------------------------------------------------------------- aggregate + CLI

def test_due_counts_only_open_records_at_two_or_more(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_due.md", occ=3, promoted="no")
    write_rule(mem, "feedback_once.md", occ=1, promoted="no")
    write_rule(mem, "feedback_done.md", occ=9, promoted="yes -- hook")
    repo = tmp_path / "repo"; (repo / "memory").mkdir(parents=True)
    (repo / "coaching").mkdir()
    report = ll.collect(repo, mem)
    assert report["lanes"]["memory"]["due"] == 1
    assert report["due_total"] == 1


def test_collect_survives_a_repo_with_no_optional_lanes(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_a.md")
    repo = tmp_path / "repo"; repo.mkdir()
    assert ll.collect(repo, mem)["total"] == 1


def test_main_rejects_a_missing_memory_dir(tmp_path, capsys):
    assert ll.main(["--memory-dir", str(tmp_path / "nope")]) == 1
    assert "not a directory" in capsys.readouterr().err


def test_main_prints_a_lane_table(tmp_path, capsys):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_a.md", occ=2)
    ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path)])
    out = capsys.readouterr().out
    assert "memory" in out and "TOTAL" in out


def test_due_flag_lists_only_due_records(tmp_path, capsys):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_due.md", occ=4)
    write_rule(mem, "feedback_quiet.md", occ=1)
    ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), "--due"])
    out = capsys.readouterr().out
    assert "feedback_due.md" in out and "feedback_quiet.md" not in out


def test_json_output_is_parseable(tmp_path, capsys):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_a.md")
    ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), "--json"])
    assert json.loads(capsys.readouterr().out)["total"] == 1


# ---------------------------------------------------------------- the live repo

LIVE_MEMORY = claude_project_dir(main_checkout(REPO_ROOT)) / "memory"


@pytest.mark.live_data(LIVE_MEMORY, "memory/friction-log.md", "memory/lessons.md")
def test_the_live_ledger_reads_every_lane():
    report = ll.collect(REPO_ROOT, LIVE_MEMORY)
    assert set(report["lanes"]) >= {"memory", "friction", "lessons-2"}
    assert report["total"] > 500


# ---------------------------------------------------------------- mutation-driven gaps

@pytest.mark.parametrize("raw,expected", [
    ("Yes", ll.DISPOSITION_DONE), ("promoted 2026-08", ll.DISPOSITION_DONE),
    ("No", ll.DISPOSITION_OPEN), ("partial -- half", ll.DISPOSITION_OPEN),
    ("", ll.DISPOSITION_OPEN),
])
def test_disposition_mapping(raw, expected):
    assert ll._disposition(raw) == expected


def test_a_section_1_row_with_too_few_cells_is_skipped(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("## Section 1\n| 1 | only two |\n", encoding="utf-8")
    assert ll.read_lessons(p) == []


def test_a_section_2_row_with_too_few_cells_is_a_defect_record_never_due(tmp_path):
    """learning_state.parse_lessons_row: never a silent drop."""
    p = tmp_path / "lessons.md"
    p.write_text("## Section 2\n| a | b | c |\nprose, not a row\n", encoding="utf-8")
    [rec] = ll.read_lessons(p)
    assert rec["due"] is False and rec["evidence"].startswith("row defect: 3 cells")


def test_a_section_1_header_row_is_not_a_record(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("## Section 1\n| # | Pattern | Rule | Date |\n"
                 "| 1 | a | b | 2026-01-01 |\n", encoding="utf-8")
    recs = ll.read_lessons(p)
    assert len(recs) == 1 and recs[0]["what"] == "a"


def test_section_1_rows_stop_at_the_section_2_heading(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("## Section 1\n| 1 | one | r | 2026-01-01 |\n"
                 "## Section 2\n| Pattern | Rule | Occurrences | Promoted | Date |\n"
                 "| two | r | 2 | No | 2026-02-02 |\n", encoding="utf-8")
    recs = ll.read_lessons(p)
    assert [r["lane"] for r in recs] == ["lessons-1", "lessons-2"]


def test_a_separator_inside_a_section_is_skipped(tmp_path):
    p = tmp_path / "lessons.md"
    p.write_text("## Section 1\n|---|---|---|---|\n| 1 | a | b | 2026-01-01 |\n",
                 encoding="utf-8")
    assert len(ll.read_lessons(p)) == 1


def test_prose_between_antipattern_entries_does_not_overwrite_evidence(tmp_path):
    p = tmp_path / "anti-pattern-tracker.md"
    p.write_text("## Active\n### Thing\n**Status:** Persistent\nsome prose\n"
                 "### Other\n**Status:** New\n", encoding="utf-8")
    recs = ll.read_antipatterns(p)
    assert [r["evidence"] for r in recs] == ["Persistent", "New"]


def test_a_status_line_before_any_heading_is_ignored(tmp_path):
    p = tmp_path / "anti-pattern-tracker.md"
    p.write_text("**Status:** stray\n## Active\n### Thing\n**Status:** Persistent\n",
                 encoding="utf-8")
    assert [r["evidence"] for r in ll.read_antipatterns(p)] == ["Persistent"]


def test_the_due_boundary_is_two_not_one(tmp_path):
    """Kills the comparison mutant. A rule at exactly 1 fire has not demonstrated
    recurrence and must not enter the backlog; a rule at exactly 2 has."""
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_one.md", occ=1)
    assert ll.collect(tmp_path, mem)["due_total"] == 0
    write_rule(mem, "feedback_two.md", occ=2)
    assert ll.collect(tmp_path, mem)["due_total"] == 1


def test_the_lane_table_prints_its_header_row(tmp_path, capsys):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_a.md", occ=2)
    ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path)])
    out = capsys.readouterr().out
    assert "lane" in out and "records" in out and "due" in out, (
        "a column of numbers with no header is not a report anyone can read"
    )


def test_main_returns_0_on_a_successful_read(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_a.md")
    assert ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path)]) == 0


def test_summary_json_drops_the_records(tmp_path, capsys):
    """S7: the collector reads the per-lane counts only."""
    import json as _json
    import learning_ledger as _ll
    mem = tmp_path / "memory"
    mem.mkdir()
    assert _ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), "--json", "--summary"]) == 0
    out = _json.loads(capsys.readouterr().out)
    assert set(out) == {"total", "lanes", "due_total"}
    assert _ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), "--json"]) == 0
    assert "records" in _json.loads(capsys.readouterr().out)


# ---------------------------------------------------------------- the rulings lane (S6, 11-29)
# Baseline 2026-11-28: `/usr/bin/grep -c questions.jsonl tools/learning_ledger.py` = 0, so a
# correction Nick made in the decision queue never reached any learning lane.

import decision_write as dw  # noqa: E402


def queue_repo(tmp_path, events):
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    q = root / "data" / "run-manifest" / "questions.jsonl"
    q.parent.mkdir(parents=True)
    q.write_text("".join(json.dumps(dw.sealed(e)) + "\n" for e in events), encoding="utf-8")
    mem = tmp_path / "mem"
    mem.mkdir()
    return root, mem


def _asked(i, owner="alpha-work", cls="scope"):
    return {"type": "asked", "id": f"Q{i}", "owner": owner, "class": cls, "question": f"q{i}?"}


def _resolved(i, outcome, option="b", why=None):
    e = {"type": "resolved", "id": f"Q{i}", "at": f"2026-11-2{i}T10:00:00+00:00",
         "outcome": outcome, "option": option}
    if why:
        e["why"] = why
        e["predicted"] = "a"
    return e


def test_a_rule_candidate_is_a_due_record_in_the_rulings_lane(tmp_path):
    root, mem = queue_repo(tmp_path, [_asked(1), _resolved(1, "correction", why="w one")])
    report = ll.collect(root, mem)
    recs = [r for r in report["records"] if r["lane"] == "rulings"]
    assert len(recs) == 1
    r = recs[0]
    assert r["ref"] == "questions.jsonl:Q1" and r["what"] == "w one"
    assert r["due"] is True and r["disposition"] == ll.DISPOSITION_OPEN
    assert report["lanes"]["rulings"]["due"] == 1


def test_a_closed_candidate_is_promoted_and_not_due(tmp_path):
    root, mem = queue_repo(tmp_path, [
        _asked(1), _resolved(1, "correction", why="w"),
        {"type": "candidate-closed", "id": "Q1", "at": "2026-11-22T00:00:00+00:00",
         "to": "memory/feedback_x.md"}])
    r = [r for r in ll.collect(root, mem)["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is False and r["disposition"] == ll.DISPOSITION_DONE
    assert "memory/feedback_x.md" in r["evidence"]


def test_the_candidate_is_the_resolved_events_why_with_no_second_event(tmp_path):
    """Grok r1 F3 / Fable r1 F6: a why whose second append failed never drained."""
    root, mem = queue_repo(tmp_path, [_asked(1), _resolved(1, "correction", why="only here")])
    r = [r for r in ll.collect(root, mem)["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is True and r["what"] == "only here"
    assert "alpha-work" in r["evidence"] and "scope" in r["evidence"]


def test_a_correction_from_before_the_why_field_is_listed_never_due(tmp_path):
    root, mem = queue_repo(tmp_path, [_asked(1), _resolved(1, "correction")])
    r = [r for r in ll.collect(root, mem)["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is False and "no why recorded" in r["evidence"]


def test_a_new_direction_is_a_rulings_record(tmp_path):
    root, mem = queue_repo(tmp_path, [_asked(1), _resolved(1, "new-direction", option="none",
                                                           why="redo")])
    recs = [r for r in ll.collect(root, mem)["records"] if r["lane"] == "rulings"]
    assert len(recs) == 1 and recs[0]["due"] is True


def test_agreements_and_amendments_are_not_rulings_records(tmp_path):
    root, mem = queue_repo(tmp_path, [_asked(1), _resolved(1, "agree", option="a"),
                                      _asked(2), _resolved(2, "amendment", option="a")])
    assert "rulings" not in ll.collect(root, mem)["lanes"]


def test_no_queue_or_no_main_checkout_is_not_an_error(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    assert "rulings" not in ll.collect(tmp_path, mem)["lanes"]     # no .git: not a checkout
    (tmp_path / ".git").mkdir()
    assert "rulings" not in ll.collect(tmp_path, mem)["lanes"]     # a checkout, no queue file


def test_a_corrupt_queue_is_a_defect_record_never_due(tmp_path):
    root, mem = queue_repo(tmp_path, [_asked(1)])
    q = root / "data" / "run-manifest" / "questions.jsonl"
    q.write_text(q.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
    recs = [r for r in ll.collect(root, mem)["records"] if r["lane"] == "rulings"]
    assert len(recs) == 1 and recs[0]["due"] is False
    assert "queue defect" in recs[0]["evidence"]


def test_a_worktree_reads_the_main_checkout_queue(tmp_path):
    root, mem = queue_repo(tmp_path, [_asked(1), _resolved(1, "correction", why="w")])
    (root / ".git" / "worktrees" / "x").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {root / '.git' / 'worktrees' / 'x'}\n", encoding="utf-8")
    assert ll.collect(wt, mem)["lanes"]["rulings"]["records"] == 1


@pytest.mark.live_data(LIVE_MEMORY, "data/run-manifest/questions.jsonl")
def test_the_live_ledger_lists_a_rulings_lane():
    report = ll.collect(REPO_ROOT, LIVE_MEMORY)
    assert report["lanes"]["rulings"]["records"] >= 3       # Q32, Q44, Q49 corrections (11-28)


def test_a_queue_path_that_is_not_a_file_is_an_empty_lane(tmp_path):
    """Mutation survivor (S6, b60dbf45, learning_ledger.py:234): read_lines returns empty only
    for a missing path; a directory at the queue's path must read as an empty lane, not raise."""
    root = tmp_path / "main"
    (root / ".git").mkdir(parents=True)
    (root / "data" / "run-manifest" / "questions.jsonl").mkdir(parents=True)
    mem = tmp_path / "mem"
    mem.mkdir()
    assert "rulings" not in ll.collect(root, mem)["lanes"]
