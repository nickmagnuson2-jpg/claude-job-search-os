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
    report = ll.collect(repo, mem, contract=False)
    assert report["lanes"]["memory"]["due"] == 1
    assert report["due_total"] == 1
    # Contract on: the hook close names no gate file, so it reopens; the open rules do not move.
    on = ll.collect(repo, mem, contract=True)
    assert {r["ref"] for r in on["records"] if r["due"]} == {"feedback_due.md", "feedback_done.md"}


def test_collect_survives_a_repo_with_no_optional_lanes(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    write_rule(mem, "feedback_a.md")
    repo = tmp_path / "repo"; repo.mkdir()
    assert ll.collect(repo, mem)["total"] == 1


def test_main_reads_a_missing_memory_dir_as_an_absent_lane(tmp_path, capsys):
    """S6 2026-11-29 (brief: --memory-dir may be absent for a new user). Before, a missing
    folder exited 1 and hid every other lane with it."""
    repo = tmp_path / "repo"; repo.mkdir()
    assert ll.main(["--memory-dir", str(tmp_path / "nope"), "--repo-root", str(repo),
                    "--json", "--summary"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "memory" in out["absent"]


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
    assert set(out) == {"total", "lanes", "due_total", "absent", "retired"}   # absent and retired lanes named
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


def test_a_closed_candidate_with_no_kind_is_unclassified_never_promoted(tmp_path):
    # Grok 2576.F2: on the default reader (contract off) a close with no close_kind read as
    # promoted. It reads as unclassified, still not due (reopening waits on item 5).
    root, mem = queue_repo(tmp_path, [
        _asked(1), _resolved(1, "correction", why="w"),
        {"type": "candidate-closed", "id": "Q1", "at": "2026-11-22T00:00:00+00:00",
         "to": "memory/feedback_x.md"}])
    report = ll.collect(root, mem, contract=False)
    r = [r for r in report["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is False and r["disposition"] == "unclassified"
    assert "memory/feedback_x.md" in r["evidence"]
    assert report["lanes"]["rulings"]["promoted"] == 0
    assert report["lanes"]["rulings"]["unclassified"] == 1
    # Contract on (RULING Q136): the same close reopens as due, and still counts no promotion.
    on = ll.collect(root, mem, contract=True)
    r = [r for r in on["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is True
    assert r["evidence"] == "contract: a rulings close names no close kind (RULING Q136)"
    assert on["lanes"]["rulings"].get("promoted", 0) == 0


@pytest.mark.parametrize("kind,cls", [("gate", "promoted"), ("memory", "memory"),
                                      ("pointer", "pointer"), ("no-rule", "terminal")])
def test_a_closed_candidate_with_a_kind_reads_as_its_class(tmp_path, kind, cls):
    import decision_write as dw
    outcome = dw.sealed({"type": "candidate-outcome", "id": "Q1",
                         "at": "2026-11-22T00:00:01+00:00", "close_kind": kind})
    root, mem = queue_repo(tmp_path, [
        _asked(1), _resolved(1, "correction", why="w"),
        {"type": "candidate-closed", "id": "Q1", "at": "2026-11-22T00:00:00+00:00",
         "to": "memory/feedback_x.md"}, outcome])
    report = ll.collect(root, mem, contract=False)
    r = [r for r in report["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is False and r["disposition"] == cls
    assert report["lanes"]["rulings"].get("promoted", 0) == (1 if cls == "promoted" else 0)
    # Contract on: close_defects judges the kind against the `to` text. memory/feedback_x.md
    # does not exist in the fixture, so every kind but no-rule reopens.
    on = ll.collect(root, mem, contract=True)
    r = [r for r in on["records"] if r["lane"] == "rulings"][0]
    assert r["due"] is (kind != "no-rule")
    assert r["evidence"].startswith("contract: ") is (kind != "no-rule")
    assert on["lanes"]["rulings"].get("promoted", 0) == 0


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
    # Since Fable r1 F5 a present source prints a zero row; agreements still add no record.
    assert ll.collect(root, mem)["lanes"]["rulings"]["records"] == 0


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


# ---------------------------------------------------------------- absent lanes (S6, 2026-11-29)
# Measured 15:35: run from a worktree, --summary printed 2 lanes where the main checkout
# printed 6. data/, memory/ and coaching/ are gitignored, so the friction, lessons and
# anti-pattern sources did not exist there, and their lanes were dropped without a word.

def test_a_lane_whose_source_is_missing_is_reported_absent(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    repo = tmp_path / "repo"; repo.mkdir()
    report = ll.collect(repo, mem)
    for lane in ("friction", "lessons-1", "lessons-2", "anti-pattern", "swarm-lessons", "rulings"):
        assert lane in report["absent"], lane
    assert "memory" not in report["absent"]


def test_a_present_source_is_not_absent(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    repo = tmp_path / "repo"
    (repo / "memory").mkdir(parents=True)
    (repo / "memory" / "friction-log.md").write_text("# empty\n", encoding="utf-8")
    assert "friction" not in ll.collect(repo, mem)["absent"]


def test_summary_text_prints_absent_lanes(tmp_path, capsys):
    mem = tmp_path / "mem"; mem.mkdir()
    repo = tmp_path / "repo"; repo.mkdir()
    assert ll.main(["--memory-dir", str(mem), "--repo-root", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "friction" in out and "absent" in out


def test_summary_json_carries_the_absent_list(tmp_path, capsys):
    mem = tmp_path / "mem"; mem.mkdir()
    repo = tmp_path / "repo"; repo.mkdir()
    assert ll.main(["--memory-dir", str(mem), "--repo-root", str(repo), "--json", "--summary"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "friction" in out["absent"]


# ---------------------------------------------------------------- swarm lessons lane (S6)

LESSON_MD = """Last updated: 2026-11-28

# Lessons: S1 (proposal mode)

## Mistakes

1. **Guessed a time.** Wrote 13:4x in a log. Same as feedback_log_timestamps_from_date_not_estimates.md.
2. **Two rules named.** feedback_rule_a.md or feedback_rule_b, unclear which.
   Continued on an indented line.
- **A bold bullet lesson** that names feedback_missing_rule.md, which does not exist.

## Inventory

1. branch x at abc123 (an inventory line, not a lesson)
"""


def _swarm_repo(tmp_path, folder="lessons-1128", name="S1-abc.md", text=LESSON_MD):
    repo = tmp_path / "repo"
    d = repo / "output" / folder
    d.mkdir(parents=True)
    (d / name).write_text(text, encoding="utf-8")
    return repo


def _mem_with(tmp_path, *names):
    mem = tmp_path / "mem"; mem.mkdir(exist_ok=True)
    for n in names:
        write_rule(mem, n)
    return mem


def test_the_swarm_lessons_lane_reads_numbered_and_bold_items(tmp_path):
    repo = _swarm_repo(tmp_path)
    mem = _mem_with(tmp_path, "feedback_log_timestamps_from_date_not_estimates.md")
    recs = ll.read_swarm_lessons(repo, mem)
    assert [r["ref"] for r in recs] == ["output/lessons-1128/S1-abc.md#1",
                                        "output/lessons-1128/S1-abc.md#2",
                                        "output/lessons-1128/S1-abc.md#3"]
    assert all(r["lane"] == "swarm-lessons" for r in recs)
    assert recs[0]["when"] == "2026-11-28"
    assert "Continued on an indented line" in recs[1]["what"]


def test_an_inventory_section_is_not_lessons(tmp_path):
    repo = _swarm_repo(tmp_path)
    recs = ll.read_swarm_lessons(repo, _mem_with(tmp_path))
    assert not any("inventory line" in r["what"] for r in recs)


def test_swarm_lessons_before_the_cutoff_are_not_due(tmp_path):
    """Q97 (2026-12-04) replaced "a swarm lesson is never due": a lesson that needs Nick is due
    once its swarm is on or after DISPOSITION_REQUIRED_FROM (tests/scripts/test_lesson_states.py).
    These fixture lessons are from swarm 1128, before it, so none is due; a fire of a rule still
    counts on the rule."""
    repo = _swarm_repo(tmp_path)
    recs = ll.read_swarm_lessons(repo, _mem_with(tmp_path))
    assert all(r["due"] is False for r in recs)


def test_the_lane_reads_the_jsonl_writer_file(tmp_path):
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    row = {"at": "2026-11-29T16:00:00+00:00", "swarm": "1129b", "session": "S6", "kind": "mistake",
           "lesson": "Guessed a time again.", "rule": "feedback_log_timestamps_from_date_not_estimates.md"}
    (d / "lessons.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    mem = _mem_with(tmp_path, "feedback_log_timestamps_from_date_not_estimates.md")
    recs = ll.read_swarm_lessons(repo, mem)
    assert len(recs) == 1
    assert recs[0]["ref"] == "output/lessons-1129b/lessons.jsonl:1"
    assert recs[0]["when"] == "2026-11-29"
    assert recs[0]["rule"] == "feedback_log_timestamps_from_date_not_estimates.md"
    assert recs[0]["match"] == "exact"


def test_a_jsonl_line_that_does_not_parse_is_a_defect_record(tmp_path):
    import os
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "lessons.jsonl").write_text("not json\n", encoding="utf-8")
    t = 1795953600   # 2026-11-29T12:00 UTC: with the real clock this folder is a due one next November
    os.utime(d / "lessons.jsonl", (t, t))
    recs = ll.read_swarm_lessons(repo, _mem_with(tmp_path))
    assert len(recs) == 1 and recs[0]["due"] is False
    assert "defect" in recs[0]["evidence"]


def test_collect_lists_the_swarm_lessons_lane(tmp_path):
    repo = _swarm_repo(tmp_path)
    mem = _mem_with(tmp_path)
    report = ll.collect(repo, mem)
    assert report["lanes"]["swarm-lessons"]["records"] == 3
    assert "swarm-lessons" not in report["absent"]


# ---------------------------------------------------------------- exact match (one function)

def test_exact_match_returns_the_one_named_existing_rule(tmp_path):
    mem = _mem_with(tmp_path, "feedback_x_rule.md")
    assert ll.exact_rule_match("see feedback_x_rule.md here", mem) == ("exact", "feedback_x_rule.md")


def test_exact_match_accepts_a_name_without_the_extension(tmp_path):
    mem = _mem_with(tmp_path, "feedback_x_rule.md")
    assert ll.exact_rule_match("as feedback_x_rule says", mem) == ("exact", "feedback_x_rule.md")


def test_exact_match_refuses_two_named_rules(tmp_path):
    mem = _mem_with(tmp_path, "feedback_a_rule.md", "feedback_b_rule.md")
    assert ll.exact_rule_match("feedback_a_rule.md or feedback_b_rule.md", mem)[0] == "ambiguous"


def test_one_rule_named_twice_is_still_exact(tmp_path):
    mem = _mem_with(tmp_path, "feedback_a_rule.md")
    assert ll.exact_rule_match("feedback_a_rule.md, again feedback_a_rule", mem) == (
        "exact", "feedback_a_rule.md")


def test_a_named_rule_that_does_not_exist_is_no_match(tmp_path):
    mem = _mem_with(tmp_path)
    assert ll.exact_rule_match("feedback_ghost_rule.md", mem) == ("none", None)


def test_no_rule_named_is_no_match(tmp_path):
    assert ll.exact_rule_match("plain words", _mem_with(tmp_path)) == ("none", None)


def test_exact_match_with_no_memory_dir_is_no_match(tmp_path):
    assert ll.exact_rule_match("feedback_x_rule.md", tmp_path / "nope") == ("none", None)


@pytest.mark.live_data(LIVE_MEMORY)
def test_the_live_ledger_lists_a_swarm_lessons_lane():
    main = main_checkout(REPO_ROOT)
    report = ll.collect(main, LIVE_MEMORY)
    assert report["lanes"]["swarm-lessons"]["records"] > 1000   # 1,186 measured 11-28


def test_a_lessons_file_without_last_updated_never_takes_a_date_from_its_text(tmp_path):
    """Superseded by Fable r1 F9: the first date in the text is not trusted as the run date."""
    repo = _swarm_repo(tmp_path, text="# Lessons, run of 2026-11-26\n\n1. **A lesson.** text\n")
    assert ll.read_swarm_lessons(repo, _mem_with(tmp_path))[0]["when"].endswith("-11-28")




# ---- Fable r1 (2026-11-29) F5, F9

def test_F5_a_present_but_empty_lane_prints_a_zero_row(tmp_path):
    mem = tmp_path / "mem"; mem.mkdir()
    repo = tmp_path / "repo"
    (repo / "memory").mkdir(parents=True)
    (repo / "memory" / "friction-log.md").write_text("# empty\n", encoding="utf-8")
    report = ll.collect(repo, mem)
    assert report["lanes"]["friction"]["records"] == 0
    assert "friction" not in report["absent"]


def test_F9_with_no_last_updated_line_the_fire_date_is_the_folder_date(tmp_path):
    """The first date in the file can be a cited rule's origin (2026-08-13), not the run date."""
    import os
    repo = _swarm_repo(tmp_path, folder="lessons-1128",
                       text="# Lessons\n\n1. **A lesson.** Same as the 2026-08-13 incident.\n")
    f = repo / "output" / "lessons-1128" / "S1-abc.md"
    t = 1764288000   # 2025-11-28 UTC: the year comes from the file's mtime
    os.utime(f, (t, t))
    assert ll.read_swarm_lessons(repo, _mem_with(tmp_path))[0]["when"] == "2025-11-28"


@pytest.mark.parametrize("folder,written,want", [
    ("lessons-1231", "2026-12-31T20:00", "2026-12-31"),    # the same day
    ("lessons-1231", "2027-01-01T00:30", "2026-12-31"),    # 16:30 on Dec 31, US Pacific time
    ("lessons-1129b", "2027-01-02T12:00", "2026-11-29"),   # an old folder written again in January
    ("lessons-1128", "2027-08-15T12:00", "2026-11-28"),    # and in August, nearer the next Nov 28
    ("lessons-0102", "2027-01-02T00:30", "2027-01-02"),
    ("lessons-0104", "2026-12-28T12:00", "2027-01-04"),    # a folder named 7 days ahead
    ("lessons-0105", "2026-12-28T12:00", "2026-01-05"),    # 8 days ahead is last year's
    ("lessons-0229", "2028-02-29T12:00", "2028-02-29"),
    ("lessons-0229", "2030-06-01T12:00", "2028-02-29"),    # no Feb 29 in 2030 or 2029
    ("lessons-0229", "2104-02-01T12:00", "2096-02-29"),    # 2100 is no leap year: the longest gap
])
def test_the_folder_year_is_the_newest_one_the_file_time_allows(tmp_path, folder, written, want):
    """A folder name has no year. With the year of the file time alone, a December folder written
    again in January was dated almost a year ahead."""
    import datetime as dt
    import os
    repo = _swarm_repo(tmp_path, folder=folder, text="# Lessons\n\n1. **A lesson.** x\n")
    t = dt.datetime.fromisoformat(written + "+00:00").timestamp()
    os.utime(repo / "output" / folder / "S1-abc.md", (t, t))
    assert ll.read_swarm_lessons(repo, _mem_with(tmp_path))[0]["when"] == want


def test_F9_a_folder_with_no_date_falls_back_to_empty(tmp_path):
    repo = _swarm_repo(tmp_path, folder="lessons-misc", text="# Lessons\n\n1. **A lesson.** x\n")
    assert ll.read_swarm_lessons(repo, _mem_with(tmp_path))[0]["when"] == ""


# ---- S6 mutation survivors (11-29)
def test_a_folder_date_that_is_not_a_calendar_day_is_empty(tmp_path):
    """Kills learning_ledger.py:146 RETURN_NONE .2 (None instead of "")."""
    repo = _swarm_repo(tmp_path, folder="lessons-1340", text="# Lessons\n\n1. **A lesson.** x\n")
    assert ll.read_swarm_lessons(repo, _mem_with(tmp_path))[0]["when"] == ""


def test_a_blank_jsonl_line_is_not_a_defect(tmp_path):
    """Kills learning_ledger.py:178 IF_FALSE and :179 DROP_CONTINUE (blank line read as JSON)."""
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    row = {"at": "2026-11-29T16:00:00+00:00", "swarm": "1129b", "session": "S6", "kind": "mistake",
           "lesson": "Guessed a time again."}
    (d / "lessons.jsonl").write_text(json.dumps(row) + "\n\n", encoding="utf-8")
    recs = ll.read_swarm_lessons(repo, _mem_with(tmp_path))
    assert len(recs) == 1 and "defect" not in recs[0]["evidence"]


def test_a_jsonl_row_that_breaks_the_schema_is_a_defect_record(tmp_path):
    """Kills learning_ledger.py:183 IF_FALSE (a schema failure read as a lesson)."""
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "lessons.jsonl").write_text(json.dumps({"lesson": "no kind or session here"}) + "\n",
                                     encoding="utf-8")
    recs = ll.read_swarm_lessons(repo, _mem_with(tmp_path))
    assert len(recs) == 1 and "row defect" in recs[0]["evidence"]


def test_a_present_lessons_file_and_tracker_are_not_absent(tmp_path):
    """Kills learning_ledger.py:390 IF_TRUE and :394 IF_TRUE (always reported absent)."""
    mem = tmp_path / "mem"; mem.mkdir()
    repo = tmp_path / "repo"
    (repo / "memory").mkdir(parents=True)
    (repo / "coaching").mkdir()
    (repo / "memory" / "lessons.md").write_text("# empty\n", encoding="utf-8")
    (repo / "coaching" / "anti-pattern-tracker.md").write_text("# empty\n", encoding="utf-8")
    absent = ll.absent_lanes(repo, mem)
    assert "lessons-1" not in absent and "lessons-2" not in absent and "anti-pattern" not in absent


# --- L3 units 3-4 (swarm 120226): dispositions in the swarm-lessons lane. ---

import json as _json  # noqa: E402
import subprocess as _sp  # noqa: E402

_LL = Path(__file__).resolve().parents[2] / "tools" / "learning_ledger.py"
_SW = Path(__file__).resolve().parents[2] / "tools" / "swarm_lessons_write.py"


def _cli(*args):
    import os
    p = _sp.run([sys.executable, *map(str, args)], capture_output=True, text=True,
                env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=60)
    return p.returncode, (_json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip()
                          else None)


def _summary(root, mem, contract=False):
    report = ll.collect(root, mem, contract=contract)
    return report["lanes"]["swarm-lessons"]


def _seed_jsonl(root):
    assert _cli(_SW, "--root", root, "add", "--swarm", "1202", "--session", "proj-a1-abc123",
                "--kind", "mistake", "--lesson", "Reported a count without its denominator.")[0] == 0


def test_a_disposed_jsonl_row_reads_closed_in_summary(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    _seed_jsonl(tmp_path)
    assert _summary(tmp_path, mem)["open"] == 1
    (mem / "feedback_count_needs_denominator.md").write_text("rule\n")   # new-rule needs the file
    code, out = _cli(_LL, "dispose", "--repo-root", tmp_path, "--lane", "swarm-lessons",
                     "--ref", "output/lessons-1202/lessons.jsonl:1", "--session",
                     "proj-a1-abc123", "--disposition", "new-rule", "--detail",
                     "feedback_count_needs_denominator.md", "--memory-dir", mem)
    assert code == 0, out
    s = _summary(tmp_path, mem)
    assert s["open"] == 0 and s["promoted"] == 1 and s["records"] == 1
    # Contract on: close_defects accepts the new-rule close, and it counts as memory, never
    # as a promotion (RULING Q122).
    on = _summary(tmp_path, mem, contract=True)
    assert (on["records"], on["due"], on.get("promoted", 0), on["memory"]) == (1, 0, 0, 1), on


def test_a_hand_edited_jsonl_disposition_reads_open_in_summary(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    _seed_jsonl(tmp_path)
    f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
    row = _json.loads(f.read_text(encoding="utf-8").splitlines()[0])
    row["disposition"] = {"kind": "drop", "detail": "closed by hand, no writer", "seal": "x"}
    f.write_text(_json.dumps(row) + "\n", encoding="utf-8")
    assert _summary(tmp_path, mem)["open"] == 1


def test_a_markdown_item_disposes_through_the_sidecar_and_a_text_change_reopens_it(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    d = tmp_path / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "proj-a1.md").write_text("Last updated: 2026-11-29\n\n1. First lesson about logs.\n"
                                  "2. Second lesson about counts.\n", encoding="utf-8")
    assert _summary(tmp_path, mem)["open"] == 2
    code, out = _cli(_LL, "dispose", "--repo-root", tmp_path, "--lane", "swarm-lessons",
                     "--ref", "output/lessons-1129b/proj-a1.md#2", "--session", "proj-a1-abc123",
                     "--disposition", "drop", "--detail", "a recurrence of an existing rule")
    assert code == 0, out
    s = _summary(tmp_path, mem)
    assert s["open"] == 1 and s["terminal"] == 1
    (d / "proj-a1.md").write_text("Last updated: 2026-11-29\n\n1. First lesson about logs.\n"
                                  "2. Second lesson, rewritten.\n", encoding="utf-8")
    assert _summary(tmp_path, mem)["open"] == 2


def test_a_hand_written_sidecar_row_without_a_seal_is_ignored(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    d = tmp_path / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "a.md").write_text("1. Only lesson here.\n", encoding="utf-8")
    (tmp_path / "output" / "learning-dispositions.jsonl").write_text(_json.dumps(
        {"lane": "swarm-lessons", "ref": "output/lessons-1129b/a.md#1",
         "sha": ll.item_sha("1. Only lesson here."), "kind": "drop",
         "detail": "closed by hand, no writer"}) + "\n", encoding="utf-8")
    assert _summary(tmp_path, mem)["open"] == 1


@pytest.mark.parametrize("lane,writer", [
    ("friction", "friction: tools/friction_log.py resolve"),
    ("memory", "memory: tools/memory_write.py"),
    ("rulings", "rulings: tools/decision_write.py close-candidate"),
    ("lessons-1", "lessons-1 and lessons-2: memory/lessons.md Section 2 Promoted cell"),
    ("lessons-2", "lessons-1 and lessons-2: memory/lessons.md Section 2 Promoted cell"),
    ("anti-pattern", "anti-pattern: coaching/anti-pattern-tracker.md **Status:** line"),
])
def test_dispose_refuses_a_lane_with_its_own_writer(tmp_path, lane, writer):
    code, out = _cli(_LL, "dispose", "--repo-root", tmp_path, "--lane", lane, "--ref",
                     "x", "--session", "proj-a1-abc123", "--disposition", "drop", "--detail",
                     "not this writer's lane")
    assert code == 1 and writer in out["reasons"][0] and repr(lane) in out["reasons"][0]


@pytest.mark.parametrize("kind,detail,ok", [
    ("bump", "feedback_x.md", True), ("bump", "x", False),
    ("new-rule", "feedback_new_rule.md", True), ("skill", "standup step 4", True),
    ("skill", "", False), ("drop", "duplicate of row 3", True), ("drop", "dup", False),
    ("fixed", "4d59c267", True), ("fixed", "tools/x.py:12", True), ("fixed", "done", False),
    ("closed", "anything at all here", False)])
def test_disposition_vocabulary(kind, detail, ok):
    # disposition_defects is the FORM check only: sealed_disposition reads existing sealed
    # records with it, and tightening it would reopen closes before the owner's go (item 5).
    # Every writer runs close_defects after it; the next test pins that the contract refuses
    # the forms this check still accepts (Grok 2576.F6).
    assert (ll.disposition_defects(kind, detail) == []) is ok


@pytest.mark.parametrize("kind,detail", [
    ("skill", "standup step 4"), ("fixed", "tools/x.py:12"), ("fixed", "0000000")])
def test_the_contract_refuses_forms_the_form_check_accepts(tmp_path, kind, detail):
    assert ll.disposition_defects(kind, detail) == []
    assert ll.close_defects("swarm-lessons", kind, {"detail": detail}, repo_root=tmp_path,
                            memory_dir=tmp_path)


def test_fires_past_a_gate_reopen_only_a_promoted_close(tmp_path):
    fields = {"past_gate": "2026-12-01, 2026-12-02"}
    record = {"detail": "terminal", "fields": fields}
    assert ll.close_defects("memory", "terminal", record, repo_root=tmp_path, memory_dir=tmp_path) == []
    assert "got past the gate" in ll.close_defects(
        "memory", "hook", dict(record, detail="hook"), repo_root=tmp_path, memory_dir=tmp_path)[0]


@pytest.mark.parametrize("swarm,at,need", [
    ("1202", "2026-12-02T23:00:00+00:00", True), ("1203", "2026-12-03T01:00:00+00:00", True),
    ("1201", "2026-12-01T23:00:00+00:00", False), ("1129b", "2026-11-29T10:00:00+00:00", False),
    ("1231", "2027-01-01T01:00:00+00:00", True), ("0105", "2027-01-05T01:00:00+00:00", True),
    ("1201", "2027-12-01T01:00:00+00:00", True)])
def test_requires_disposition_by_swarm_id(swarm, at, need):
    assert ll.requires_disposition(swarm, at) is need


def test_seal_changes_with_any_field():
    d = ll.make_disposition("drop", "a reason long enough", "proj-a1-abc123",
                            "2026-12-02T00:00:00+00:00")
    assert ll.sealed_disposition(d) is not None
    assert ll.sealed_disposition({**d, "detail": "another reason here"}) is None


# --- L3 unit 5 (swarm 120226): --snapshot and the flow count. Promotions fell from 60 in
# October to 8 in November (kb-deep-dive.md section 2) and no number showed it: due_total is a
# stock, not a flow. captured_7d and closed_7d per lane are the flow. ---

def _report(lanes_refs):
    """A fake collect() report: {lane: [(ref, disposition), ...]}."""
    recs = [{"lane": lane, "ref": ref, "disposition": disp, "due": False}
            for lane, items in lanes_refs.items() for ref, disp in items]
    return {"records": recs, "lanes": {}, "due_total": 0, "total": len(recs), "absent": []}


def test_two_snapshots_compute_closed_7d_and_captured_7d(tmp_path):
    old = ll.snapshot_payload(_report({"friction": [("a", "open"), ("b", "open"),
                                                    ("c", "terminal")],
                                       "memory": [("m1", "open")]}), "2026-11-25")
    now = ll.snapshot_payload(_report({"friction": [("a", "terminal"), ("b", "open"),
                                                    ("c", "terminal"), ("d", "open")],
                                       "memory": [("m1", "promoted"), ("m2", "open"),
                                                  ("m3", "promoted")]}), "2026-12-02")
    f = ll.flow(now, old)
    assert f["baseline"] == "2026-11-25"
    assert f["lanes"]["friction"] == {"captured_7d": 1, "closed_7d": 1}
    # m3 was captured AND closed inside the window: it counts in both.
    assert f["lanes"]["memory"] == {"captured_7d": 2, "closed_7d": 2}


def test_snapshot_writes_a_dated_file_and_uses_a_baseline_at_least_7_days_old(tmp_path):
    d = tmp_path / "output" / "learning-snapshots"
    d.mkdir(parents=True)
    for day, refs in (("2026-11-20", [("x", "open")]), ("2026-11-25", [("x", "open"),
                                                                     ("y", "open")]),
                      ("2026-11-30", [("x", "terminal"), ("y", "open")])):
        (d / f"{day}.json").write_text(_json.dumps(ll.snapshot_payload(
            _report({"friction": refs}), day)), encoding="utf-8")
    now = ll.snapshot_payload(_report({"friction": [("x", "terminal"), ("y", "terminal")]}),
                              "2026-12-02")
    out = ll.write_snapshot(tmp_path, now)
    assert (d / "2026-12-02.json").is_file()
    assert out["baseline"] == "2026-11-25"        # newest on or before 12-02 minus 7 days
    assert out["lanes"]["friction"]["closed_7d"] == 2


def test_no_baseline_old_enough_reports_null_not_zero(tmp_path):
    now = ll.snapshot_payload(_report({"friction": [("x", "open")]}), "2026-12-02")
    out = ll.write_snapshot(tmp_path, now)
    assert out["baseline"] is None and out["lanes"] is None
    assert "no snapshot" in out["reason"]


def test_snapshot_cli_writes_into_the_repo_root(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    code = ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), "--snapshot",
                    "--today", "2026-12-02"])
    assert code == 0
    assert (tmp_path / "output" / "learning-snapshots" / "2026-12-02.json").is_file()


def test_flow_flag_writes_nothing(tmp_path, capsys):
    mem = tmp_path / "mem"
    mem.mkdir()
    assert ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), "--flow",
                    "--today", "2026-12-02"]) == 0
    assert not (tmp_path / "output" / "learning-snapshots").exists()
    assert "baseline" in _json.loads(capsys.readouterr().out)


def test_the_snapshot_plist_runs_snapshot_and_is_optional():
    p = Path(__file__).resolve().parents[2] / "tools" / "launchd" / \
        "com.nickmagnuson.jobsearch.learning-snapshot.plist"
    text = p.read_text(encoding="utf-8")
    assert "tools/learning_ledger.py" in text and "--snapshot" in text
    assert "install: default" not in text      # optional: Nick arms it
    import plistlib
    assert plistlib.loads(text.encode())["Label"] == "com.nickmagnuson.jobsearch.learning-snapshot"


# --- S5 (swarm 122726, Q250): the detector lane is retired, named as such and never read. ---

def _ledger_root(tmp_path, *, runs):
    """A root with or without the folder the retired lane once read, holding one valid report."""
    mem = tmp_path / "mem"
    mem.mkdir()
    if runs:
        d = tmp_path / "output" / "detector-runs"
        d.mkdir(parents=True)
        (d / "2026-12-01.json").write_text(_json.dumps(
            {"date": "2026-12-01", "fires": [{"rule": "feedback_a.md", "session": "s1",
                                              "match": "x", "key": "k1"}]}), encoding="utf-8")
    return mem


@pytest.mark.parametrize("runs", [False, True], ids=["no-folder", "folder-with-a-report"])
def test_the_retired_lane_is_neither_read_nor_absent(tmp_path, runs):
    report = ll.collect(tmp_path, _ledger_root(tmp_path, runs=runs))
    assert report["retired"] == ["detector"]
    assert "detector" not in report["absent"]
    assert "detector" not in report["lanes"]
    assert report["total"] == 0 and report["records"] == []


@pytest.mark.parametrize("flags", [["--json", "--summary"], ["--json"]],
                         ids=["summary", "full"])
def test_the_json_output_names_the_retired_lane(tmp_path, capsys, flags):
    mem = _ledger_root(tmp_path, runs=False)
    assert ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path), *flags]) == 0
    assert _json.loads(capsys.readouterr().out)["retired"] == ["detector"]


def test_the_text_output_names_the_retired_lane(tmp_path, capsys):
    mem = _ledger_root(tmp_path, runs=False)
    assert ll.main(["--memory-dir", str(mem), "--repo-root", str(tmp_path)]) == 0
    rows = [x.split() for x in capsys.readouterr().out.splitlines() if x.startswith("detector")]
    assert rows == [["detector", "retired"]]


def test_no_lane_is_both_live_and_retired():
    assert not set(ll.ALL_LANES) & set(ll.RETIRED_LANES)


# --- Fable 2260.F1 (P0, regression of 291092bb): the markdown dispose path writes the
# sidecar directly, so it must run the same bump evidence check as swarm_lessons_write. ---

def _md_bump_args(tmp_path, mem):
    d = tmp_path / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "proj-a1.md").write_text("1. Same shape again, feedback_x.md.\n", encoding="utf-8")
    return ["dispose", "--repo-root", tmp_path, "--memory-dir", mem, "--lane", "swarm-lessons",
            "--ref", "output/lessons-1129b/proj-a1.md#1", "--session", "proj-a1-abc123",
            "--disposition", "bump", "--detail", "feedback_x.md"]


def test_a_markdown_bump_disposition_without_the_fire_recorded_is_refused(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "feedback_x.md").write_text("no fire of that lesson here\n", encoding="utf-8")
    code, out = _cli(_LL, *_md_bump_args(tmp_path, mem))
    assert code == 1, out
    assert not (tmp_path / "output" / "learning-dispositions.jsonl").exists()
    assert "memory_write.py bump" in " ".join(out["reasons"])
    assert _summary(tmp_path, mem)["open"] == 1   # still open, so bump-from-lessons counts it


def test_a_markdown_bump_disposition_with_the_fire_recorded_is_written(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "feedback_x.md").write_text("fire: swarm lesson output/lessons-1129b/proj-a1.md#1\n",
                                       encoding="utf-8")
    code, out = _cli(_LL, *_md_bump_args(tmp_path, mem))
    assert code == 0, out


# --- Mutation survivors (learning_ledger at 32b38507, 2026-12-02): 25 killed here, 3 allowlisted
# as equivalent. dispose_main is called in-process, so its own return value counts: through the
# CLI, sys.exit(None) reads as exit 0 and hid every RETURN_NONE mutant. ---

def _md_lessons(root, text="1. First lesson about logs.\n2. Second lesson about counts.\n"):
    d = root / "output" / "lessons-1129b"
    d.mkdir(parents=True, exist_ok=True)
    (d / "proj-a1.md").write_text(text, encoding="utf-8")


def _dispose(root, capsys, **over):
    args = {"--lane": "swarm-lessons", "--ref": "output/lessons-1129b/proj-a1.md#2",
            "--session": "proj-a1-abc123", "--disposition": "drop",
            "--detail": "a recurrence of an existing rule"}
    args.update(over)
    argv = ["--repo-root", str(root)]
    for k, v in args.items():
        argv += [k] if v is True else [k, v]
    code = ll.dispose_main(argv)
    lines = capsys.readouterr().out.strip().splitlines()
    return code, (_json.loads(lines[-1]) if lines else None)


def _sidecar(root):
    return root / "output" / "learning-dispositions.jsonl"


@pytest.mark.parametrize("over,reason", [
    ({"--lane": "nonsense"}, "dispose writes only the swarm-lessons lane, not 'nonsense'"),
    ({"--disposition": "closed"}, "disposition: 'closed' is not one of"),
    ({"--session": "Not A Session"}, "session: 'Not A Session' is not name-ref"),
    ({"--ref": "output/lessons-1129b/proj-a1.txt#2"}, "is not output/lessons-S/lessons.jsonl:N"),
    ({"--ref": "output/lessons-1129b/proj-a1.md#3"}, "no lesson item 3 in that file"),
    ({"--ref": "output/lessons-1129b/proj-a1.md#0"}, "no lesson item 0 in that file"),
])
def test_dispose_refuses_each_bad_argument_by_name_and_writes_nothing(tmp_path, capsys, over,
                                                                      reason):
    _md_lessons(tmp_path)
    code, out = _dispose(tmp_path, capsys, **over)
    assert code == 1 and out["action"] == "refused", out
    assert any(reason in r for r in out["reasons"]), out
    assert not _sidecar(tmp_path).exists()


def test_dispose_prints_what_it_wrote_and_returns_zero(tmp_path, capsys):
    _md_lessons(tmp_path)
    code, out = _dispose(tmp_path, capsys)
    assert code == 0
    sha = ll.item_sha("2. Second lesson about counts.")
    assert out == {"action": "disposed", "ref": "output/lessons-1129b/proj-a1.md#2", "sha": sha,
                   "reads_as": ll.DISPOSITION_KINDS["drop"], "file": str(_sidecar(tmp_path))}


def test_a_second_dispose_needs_replace(tmp_path, capsys):
    _md_lessons(tmp_path)
    assert _dispose(tmp_path, capsys)[0] == 0
    code, out = _dispose(tmp_path, capsys, **{"--detail": "a different reason for dropping"})
    assert code == 1 and "already has a disposition" in out["reasons"][0]
    assert len(_sidecar(tmp_path).read_text(encoding="utf-8").splitlines()) == 1
    code, out = _dispose(tmp_path, capsys, **{"--detail": "a different reason for dropping",
                                              "--replace": True})
    assert code == 0 and len(_sidecar(tmp_path).read_text(encoding="utf-8").splitlines()) == 2


def test_dispose_refuses_when_the_sidecar_lock_times_out(tmp_path, capsys, monkeypatch):
    import contextlib
    import inbox_lock
    _md_lessons(tmp_path)

    @contextlib.contextmanager
    def busy(*a, **k):
        raise inbox_lock.LockTimeout("held by a test")
        yield

    monkeypatch.setattr(inbox_lock, "file_lock", busy)
    code, out = _dispose(tmp_path, capsys)
    assert code == 1 and out["reasons"] == ["locked by another writer: held by a test"]
    assert not _sidecar(tmp_path).exists()


def test_disposition_defects_names_the_problem():
    assert ll.disposition_defects("closed", "x") == [
        f"disposition: 'closed' is not one of {'|'.join(ll.DISPOSITION_KINDS)}"]
    assert ll.disposition_defects("skill", "  ") == ["disposition skill: detail missing"]
    assert ll.disposition_defects("bump", "x") == [
        "disposition bump: 'x' is not a rule file name like feedback_x.md"]
    # retro-1204 landing mutation: these two messages were only observed from other files.
    assert ll.disposition_defects("drop", "short") == [
        f"disposition drop: reason under {ll.MIN_DROP_REASON} characters"]
    assert ll.disposition_defects("fixed", "it works now") == [
        "disposition fixed: evidence must name a commit sha or file:line"]
    assert ll.disposition_defects("fixed", "tools/x.py:12") == []


def test_swarm_date_reads_a_december_swarm_on_a_january_row_as_last_year():
    """The year nearest the row (2446.F1, lessons-route-1204): 1231 on a January row is last year's,
    and a swarm a few days after its row stays in the row's year."""
    assert ll.swarm_date("1231", "2027-01-02T10:00:00+00:00") == "2026-12-31"
    assert ll.swarm_date("0103", "2027-01-02T10:00:00+00:00") == "2027-01-03"   # one day later
    assert ll.swarm_date("0104", "2027-01-02T10:00:00+00:00") == "2027-01-04"   # two days later, same year
    assert ll.swarm_date("1202b", "2026-12-02T10:00:00+00:00") == "2026-12-02"


def test_a_sealed_disposition_with_an_invalid_kind_is_still_refused():
    d = {"kind": "closed", "detail": "a reason long enough", "session": "proj-a1-abc123",
         "at": "2026-12-02T10:00:00+00:00"}
    d["seal"] = ll.seal(d)          # a correct seal does not make a bad kind valid
    assert ll.sealed_disposition(d) is None


def test_lesson_cited_accepts_the_swarm_folder_alone():
    ref = "output/lessons-1129b/proj-a1.md#1"
    assert ll.lesson_cited("fires: lessons-1129b (two lessons)", ref)
    assert not ll.lesson_cited("fires: lessons-1129 only", ref)


@pytest.mark.parametrize("swarm,at", [
    ("12x2", "2026-12-02T10:00:00+00:00"),   # not a swarm id
    ("1202", ""),                            # no date on the row
    ("1332", "2026-12-02T10:00:00+00:00"),   # month 13: no such date
])
def test_swarm_date_is_empty_when_it_cannot_date_the_row(swarm, at):
    assert ll.swarm_date(swarm, at) == ""


def test_read_sidecar_skips_a_line_that_is_not_json(tmp_path):
    d = ll.make_disposition("drop", "a recurrence of an existing rule", "proj-a1-abc123",
                            "2026-12-02T10:00:00+00:00", lane="swarm-lessons",
                            ref="output/lessons-1129b/a.md#1", sha="abc")
    _sidecar(tmp_path).parent.mkdir(parents=True)
    _sidecar(tmp_path).write_text("not json\n" + _json.dumps(d) + "\n", encoding="utf-8")
    assert ll.read_sidecar(tmp_path) == {("swarm-lessons", "output/lessons-1129b/a.md#1", "abc"): d}


# ---------------------------------------------------------------- the given roots, not the checkout
# swarm-120726a S1, 2026-12-08: read_memory and read_lessons judged a pointer's path against
# learning_state.REPO_ROOT (the checkout the code runs from), not the repo root collect() was
# given. From a worktree, live SUPERSEDED lessons-2 rows read as due (the run record is
# output/swarm-120726a/s1-reclose.md). One row per reader that judges a pointer path; the
# pointer names a file that exists only under the given root.
ONLY_HERE = "framework/s1_only_in_tmp_root.md"


def _given_root(tmp_path):
    root, mem = tmp_path / "given-repo", tmp_path / "given-mem"
    (root / "framework").mkdir(parents=True)
    (root / ONLY_HERE).write_text("# here\n", encoding="utf-8")
    (root / "memory").mkdir()
    mem.mkdir()
    return root, mem


def _write_lessons(root):
    (root / "memory" / "lessons.md").write_text(
        "## Section 2\n| Pattern | Rule | Occurrences | Promoted | Date |\n|---|---|---|---|---|\n"
        f"| old rule | r | 2 | superseded by {ONLY_HERE} | 2026-02-28 |\n", encoding="utf-8")


def _write_memory(mem):
    (mem / "feedback_superseded.md").write_text(
        "---\nname: feedback_superseded\ndescription: d\nmetadata:\n  occurrences: 3\n"
        f"  promoted: superseded by {ONLY_HERE}\n  reopen_at: 3\n---\nbody\n", encoding="utf-8")


GIVEN_ROOT_ROWS = [("lessons-2", _write_lessons, "root"), ("memory", _write_memory, "mem")]


@pytest.mark.parametrize("lane,write,where", GIVEN_ROOT_ROWS, ids=[r[0] for r in GIVEN_ROOT_ROWS])
@pytest.mark.parametrize("contract", [False, True], ids=["reader-off", "reader-on"])
def test_a_pointer_is_judged_against_the_given_root(tmp_path, monkeypatch, lane, write, where,
                                                    contract):
    root, mem = _given_root(tmp_path)
    write(root if where == "root" else mem)
    monkeypatch.chdir(tmp_path)   # a cwd outside every repo
    assert not (ll.REPO_ROOT / ONLY_HERE).exists()
    [rec] = [r for r in ll.collect(root, mem, contract=contract)["records"] if r["lane"] == lane]
    assert rec["due"] is False, rec
    if lane == "memory":   # lessons-2 counts only a Yes as closed (_disposition); due is the test
        assert rec["disposition"] != ll.DISPOSITION_OPEN, rec


def test_read_lessons_and_read_memory_take_the_roots(tmp_path, monkeypatch):
    root, mem = _given_root(tmp_path)
    _write_lessons(root)
    _write_memory(mem)
    monkeypatch.chdir(tmp_path)
    [les] = ll.read_lessons(root / "memory" / "lessons.md", repo_root=root, memory_dir=mem)
    [m] = ll.read_memory(mem, repo_root=root)
    assert (les["due"], m["due"]) == (False, False)
    # with no roots given, the checkout's root decides (the library default), so both are due
    assert ll.read_lessons(root / "memory" / "lessons.md")[0]["due"] is True
    assert ll.read_memory(mem)[0]["due"] is True
