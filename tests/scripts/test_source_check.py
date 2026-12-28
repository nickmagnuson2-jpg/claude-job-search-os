"""Tests for tools/source_check.py.

Focus is the invariant that motivates the tool: a recurring row must never be
closed without being recreated. The happy path is the least interesting part.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import source_check as sc  # noqa: E402
import todo_write as tw  # noqa: E402
import todo_read  # noqa: E402


TODOS = """# Job To-Dos

## Active

| Task | Priority | Due | Status | Notes |
|---|---|---|---|---|
| Check ACME board for new job postings | High | 2026-09-05 | Pending | Recurring. |
| Unrelated task | Low | — | Pending | noise |

## Completed

| Task | Priority | Completed | Notes |
|---|---|---|---|
| Check ACME board for new job postings | High | 2026-09-02 | old instance |
"""

REGISTRY = {
    "sources": [
        {
            "id": "acme",
            "label": "ACME board",
            "todo_fragment": "Check ACME board for new job postings",
            "cadence_days": 3,
            "priority": "High",
            "note_label": "ACME job board",
        }
    ]
}


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / "data" / "job-todos.md").write_text(TODOS, encoding="utf-8")
    (tmp_path / "data" / "source-checks.json").write_text(
        json.dumps(REGISTRY), encoding="utf-8"
    )
    (tmp_path / "data" / "notes.md").write_text(
        "# Job Search Notes\n\n## Notes\n\n**2026-01-01:** older entry.\n",
        encoding="utf-8",
    )
    return tmp_path


# --- row matching -----------------------------------------------------------

def test_find_pending_row_ignores_completed_section():
    """A Completed row with identical text must not read as live."""
    row = sc.find_pending_row(TODOS, "Check ACME board for new job postings")
    assert row is not None
    assert row[3] == "Pending"
    assert row[2] == "2026-09-05"


def test_find_pending_row_returns_none_when_only_completed():
    only_completed = TODOS.replace("| Pending | Recurring. |", "| Completed | x |")
    assert sc.find_pending_row(only_completed, "Check ACME board") is None


# --- due computation --------------------------------------------------------

def test_missing_pending_row_reports_retired_and_due():
    """The failure the tool exists to catch: source silently dropped."""
    stripped = TODOS.replace(
        "| Check ACME board for new job postings | High | 2026-09-05 | Pending | Recurring. |\n",
        "",
    )
    rows = sc.compute_due(REGISTRY["sources"], stripped, dt.date(2026, 9, 8))
    assert rows[0]["retired"] is True
    assert rows[0]["is_due"] is True


def test_overdue_days_are_counted():
    rows = sc.compute_due(REGISTRY["sources"], TODOS, dt.date(2026, 9, 8))
    assert rows[0]["is_due"] is True
    assert rows[0]["days_overdue"] == 3
    assert rows[0]["retired"] is False


def test_not_yet_due_is_not_flagged():
    rows = sc.compute_due(REGISTRY["sources"], TODOS, dt.date(2026, 9, 4))
    assert rows[0]["is_due"] is False
    assert rows[0]["days_overdue"] == -1


def test_due_on_the_day_counts_as_due():
    rows = sc.compute_due(REGISTRY["sources"], TODOS, dt.date(2026, 9, 5))
    assert rows[0]["is_due"] is True


def test_blank_due_date_is_treated_as_due():
    """A recurring row with no due date must not hide from the report."""
    blank = TODOS.replace("| High | 2026-09-05 | Pending |", "| High | — | Pending |")
    rows = sc.compute_due(REGISTRY["sources"], blank, dt.date(2026, 9, 8))
    assert rows[0]["is_due"] is True
    assert rows[0]["due"] is None


# --- note building ----------------------------------------------------------

def test_note_for_null_check_says_no_roles():
    note = sc.build_note(REGISTRY["sources"][0], dt.date(2026, 9, 8), None)
    assert note.startswith("**2026-09-08:**")
    assert "no available roles" in note
    assert "ACME job board" in note


def test_note_for_positive_check_carries_the_finding():
    note = sc.build_note(REGISTRY["sources"][0], dt.date(2026, 9, 8), "two BizOps roles")
    assert "two BizOps roles" in note
    assert "no available roles" not in note


def test_prepend_note_puts_newest_first(repo: Path):
    notes = repo / "data" / "notes.md"
    sc.prepend_note(notes, "**2026-09-08:** newest.")
    text = notes.read_text(encoding="utf-8")
    assert text.index("2026-09-08") < text.index("2026-01-01")
    assert "## Notes" in text


def test_prepend_note_refuses_file_without_anchor(tmp_path: Path):
    bad = tmp_path / "notes.md"
    bad.write_text("# No anchor here\n", encoding="utf-8")
    with pytest.raises(sc.SourceCheckError, match="no '## Notes' header"):
        sc.prepend_note(bad, "**x:** y")


# --- registry validation ----------------------------------------------------

def test_unknown_source_id_lists_known_ids():
    with pytest.raises(sc.SourceCheckError, match="acme"):
        sc.get_source(REGISTRY["sources"], "nope")


def test_registry_missing_required_key_is_fatal(repo: Path):
    (repo / "data" / "source-checks.json").write_text(
        json.dumps({"sources": [{"id": "x"}]}), encoding="utf-8"
    )
    with pytest.raises(sc.SourceCheckError, match="missing"):
        sc.load_registry(repo)


def test_registry_absent_is_fatal(tmp_path: Path):
    with pytest.raises(sc.SourceCheckError, match="registry not found"):
        sc.load_registry(tmp_path)


def test_registry_empty_sources_is_fatal(repo: Path):
    (repo / "data" / "source-checks.json").write_text(
        json.dumps({"sources": []}), encoding="utf-8"
    )
    with pytest.raises(sc.SourceCheckError, match="no 'sources' list"):
        sc.load_registry(repo)


# --- the load-bearing invariant --------------------------------------------

def test_rotate_is_one_todo_write_call_and_a_failed_rotate_writes_nothing(repo: Path, monkeypatch):
    """There is no close-then-recreate pair any more: one `rotate` call or nothing."""
    todos = repo / "data" / "job-todos.md"
    before = todos.read_text(encoding="utf-8")
    calls = []

    def fake_run(repo_root, args):
        calls.append(args)
        return {"status": "error", "message": "disk full"}

    monkeypatch.setattr(sc, "_run_todo", fake_run)
    with pytest.raises(sc.SourceCheckError, match="could not rotate.*disk full"):
        sc.rotate_todo(repo, REGISTRY["sources"][0], dt.date(2026, 9, 8), "acme:2026-09-08:abc")
    assert [a[0] for a in calls] == ["rotate"]
    args = calls[0]
    assert args[1] == "Check ACME board for new job postings"
    flag = lambda k: args[args.index(k) + 1]  # noqa: E731
    assert flag("--due") == "2026-09-11" and flag("--expect-due") == "2026-09-05"
    assert flag("--op-id") == "acme:2026-09-08:abc" and flag("--closed-on") == "2026-09-08"
    assert flag("--priority") == "High" and "Recurring - check every 3 days" in flag("--notes")
    assert todos.read_text(encoding="utf-8") == before


def test_rotate_refuses_when_no_pending_row_exists(repo: Path):
    todos = repo / "data" / "job-todos.md"
    todos.write_text(
        TODOS.replace(
            "| Check ACME board for new job postings | High | 2026-09-05 | Pending | Recurring. |\n",
            "",
        ),
        encoding="utf-8",
    )
    with pytest.raises(sc.SourceCheckError, match="no live Pending todo row"):
        sc.rotate_todo(repo, REGISTRY["sources"][0], dt.date(2026, 9, 8), "acme:2026-09-08:abc")


# --- CLI --------------------------------------------------------------------

def test_mark_requires_an_outcome_flag(repo: Path, capsys):
    rc = sc.main(["--repo-root", str(repo), "mark", "acme"])
    assert rc == 2
    assert "--none" in capsys.readouterr().err


def test_dry_run_writes_nothing(repo: Path):
    notes_before = (repo / "data" / "notes.md").read_text(encoding="utf-8")
    todos_before = (repo / "data" / "job-todos.md").read_text(encoding="utf-8")
    rc = sc.main(["--repo-root", str(repo), "mark", "acme", "--none",
                  "--date", "2026-09-08", "--dry-run"])
    assert rc == 0
    assert (repo / "data" / "notes.md").read_text(encoding="utf-8") == notes_before
    assert (repo / "data" / "job-todos.md").read_text(encoding="utf-8") == todos_before


def test_unknown_source_exits_nonzero(repo: Path):
    assert sc.main(["--repo-root", str(repo), "mark", "ghost", "--none"]) == 2


# --- gaps found by mutation survival, not by reading the tests --------------

def test_present_flag_is_true_when_row_exists():
    rows = sc.compute_due(REGISTRY["sources"], TODOS, dt.date(2026, 9, 8))
    assert rows[0]["present"] is True


def test_present_flag_is_false_when_row_missing():
    stripped = TODOS.replace(
        "| Check ACME board for new job postings | High | 2026-09-05 | Pending | Recurring. |\n",
        "",
    )
    rows = sc.compute_due(REGISTRY["sources"], stripped, dt.date(2026, 9, 8))
    assert rows[0]["present"] is False


def test_today_uses_target_date_when_given():
    # Deliberately NOT today's date: an earlier version of this test used
    # 2026-09-08 and passed even when the target_date branch was mutated away,
    # because that happened to be the day it was written.
    assert sc._today("2001-03-14") == dt.date(2001, 3, 14)
    assert sc._today("2001-03-14") != dt.date.today()


def test_today_falls_back_to_the_logical_day():
    # The same 04:00 day /standup and todo_write use (todo_read.logical_today).
    assert sc._today(None) == todo_read.logical_today()


class _At:
    """A datetime whose now() is fixed, patched into todo_read (2031: far from any run date)."""

    def __init__(self, when):
        self.when = when

    def now(self):
        return self.when


@pytest.mark.parametrize("argv", [["due"], ["mark", "any-source", "--none"]])
def test_due_and_mark_at_0130_use_the_previous_day(argv, monkeypatch, tmp_path):
    monkeypatch.setattr(todo_read, "datetime", _At(dt.datetime(2031, 3, 10, 1, 30)))
    seen = []
    monkeypatch.setattr(sc, "cmd_due", lambda root, day, as_json: seen.append(day) or 0)
    monkeypatch.setattr(sc, "cmd_mark", lambda root, sid, day, found, dry: seen.append(day) or 0)
    assert sc.main(["--repo-root", str(tmp_path), *argv]) == 0
    assert seen == [dt.date(2031, 3, 9)]


def test_run_todo_hands_its_environment_on(repo: Path, monkeypatch):
    """todo_write locks the to-do file; without JOBSEARCH_LOCK_DIR it would lock elsewhere than
    a caller that has it set."""
    seen = {}

    def run(cmd, **kw):
        seen.update(kw["env"])
        return sc.subprocess.CompletedProcess(cmd, 0, '{"status": "ok"}', "")

    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(repo / "locks"))
    monkeypatch.setattr(sc.subprocess, "run", run)
    sc._run_todo(repo, ["audit"])
    assert seen["JOBSEARCH_LOCK_DIR"] == str(repo / "locks")
    assert seen["PYTHONIOENCODING"] == "utf-8"


def test_run_todo_parses_json_from_last_stdout_line(repo: Path, monkeypatch):
    class P:
        stdout = 'noise\n{"status": "ok", "action": "add"}'
        stderr = ""
    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: P())
    assert sc._run_todo(repo, ["add"])["status"] == "ok"


def test_run_todo_reports_error_on_unparseable_output(repo: Path, monkeypatch):
    class P:
        stdout = "Traceback: boom"
        stderr = ""
    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: P())
    res = sc._run_todo(repo, ["add"])
    assert res["status"] == "error"
    assert "boom" in res["message"]


def test_run_todo_reports_stderr_when_stdout_empty(repo: Path, monkeypatch):
    class P:
        stdout = ""
        stderr = "exploded"
    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: P())
    assert sc._run_todo(repo, ["add"])["message"] == "exploded"


def test_due_json_mode_emits_parseable_payload(repo: Path, capsys):
    rc = sc.cmd_due(repo, dt.date(2026, 9, 8), as_json=True)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["target_date"] == "2026-09-08"
    assert payload["sources"][0]["id"] == "acme"


def test_due_text_mode_marks_overdue_with_day_count(repo: Path, capsys):
    sc.cmd_due(repo, dt.date(2026, 9, 8), as_json=False)
    out = capsys.readouterr().out
    assert out.startswith("DUE")
    assert "3d overdue" in out


def test_due_text_mode_omits_day_count_when_due_today(repo: Path, capsys):
    sc.cmd_due(repo, dt.date(2026, 9, 5), as_json=False)
    out = capsys.readouterr().out
    assert out.startswith("DUE")
    assert "overdue" not in out


def test_due_text_mode_shows_ok_when_not_due(repo: Path, capsys):
    sc.cmd_due(repo, dt.date(2026, 9, 4), as_json=False)
    assert capsys.readouterr().out.startswith("ok")


def test_due_text_mode_shouts_when_source_retired(repo: Path, capsys):
    todos = repo / "data" / "job-todos.md"
    todos.write_text(
        TODOS.replace(
            "| Check ACME board for new job postings | High | 2026-09-05 | Pending | Recurring. |\n",
            "",
        ),
        encoding="utf-8",
    )
    sc.cmd_due(repo, dt.date(2026, 9, 8), as_json=False)
    out = capsys.readouterr().out
    assert out.startswith("RETIRED")
    assert "lead source was dropped" in out


# --- end-to-end: all three writes land, against the REAL todo_write.py ------

@pytest.fixture()
def repo_with_writer(repo: Path) -> Path:
    """The tmp repo, plus the real tools/todo_write.py it shells out to."""
    # Symlink the REAL tools/ rather than copying todo_write.py and chasing its
    # transitive imports. This exercises the actual writer, including its
    # round-trip conservation check, against a throwaway data/ tree.
    (repo / "tools").rmdir()
    (repo / "tools").symlink_to(REPO / "tools")
    return repo


def test_mark_end_to_end_writes_note_and_rotates_row(repo_with_writer: Path):
    repo = repo_with_writer
    rc = sc.main(["--repo-root", str(repo), "mark", "acme", "--none",
                  "--date", "2026-09-08"])
    assert rc == 0

    notes = (repo / "data" / "notes.md").read_text(encoding="utf-8")
    assert "**2026-09-08:**" in notes
    assert "no available roles" in notes
    assert notes.index("2026-09-08") < notes.index("2026-01-01")

    todos = (repo / "data" / "job-todos.md").read_text(encoding="utf-8")
    row = sc.find_pending_row(todos, "Check ACME board for new job postings")
    assert row is not None, "recurring row was not recreated -- source retired"
    assert row[2] == "2026-09-11"
    assert "RECREATED 2026-09-08" in row[4]


def test_mark_end_to_end_records_a_positive_finding(repo_with_writer: Path):
    repo = repo_with_writer
    rc = sc.main(["--repo-root", str(repo), "mark", "acme",
                  "--found", "two BizOps roles worth a look",
                  "--date", "2026-09-08"])
    assert rc == 0
    notes = (repo / "data" / "notes.md").read_text(encoding="utf-8")
    assert "two BizOps roles worth a look" in notes
    assert "no available roles" not in notes


def test_mark_twice_does_not_accumulate_duplicate_pending_rows(repo_with_writer: Path):
    repo = repo_with_writer
    sc.main(["--repo-root", str(repo), "mark", "acme", "--none", "--date", "2026-09-08"])
    sc.main(["--repo-root", str(repo), "mark", "acme", "--none", "--date", "2026-09-11"])
    todos = (repo / "data" / "job-todos.md").read_text(encoding="utf-8")
    pending = [
        c for _, c in tw.active_rows(todos.splitlines())
        if "Check ACME board" in c[0] and c[3] == "Pending"
    ]
    assert len(pending) == 1, f"expected exactly one live row, got {len(pending)}"
    assert pending[0][2] == "2026-09-14"


def test_mark_emits_ok_json_with_next_due(repo_with_writer: Path, capsys):
    sc.main(["--repo-root", str(repo_with_writer), "mark", "acme", "--none",
             "--date", "2026-09-08"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["next_due"] == "2026-09-11"
    assert payload["source"] == "acme"


def test_main_dispatches_due_subcommand(repo: Path, capsys):
    rc = sc.main(["--repo-root", str(repo), "due", "--target-date", "2026-09-08", "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["target_date"] == "2026-09-08"


def test_main_due_respects_target_date_flag(repo: Path, capsys):
    sc.main(["--repo-root", str(repo), "due", "--target-date", "2026-09-04"])
    assert capsys.readouterr().out.startswith("ok")


def test_dry_run_reports_what_it_would_do(repo: Path, capsys):
    """Dry-run must still SHOW the plan; silence would make it useless."""
    sc.main(["--repo-root", str(repo), "mark", "acme", "--none",
             "--date", "2026-09-08", "--dry-run"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry-run"
    assert payload["next_due"] == "2026-09-11"
    assert "no available roles" in payload["note"]


@pytest.mark.parametrize("argv_builder", [
    lambda r: ["--repo-root", r, "due", "--target-date", "2026-09-08", "--json"],
    lambda r: ["due", "--repo-root", r, "--target-date", "2026-09-08", "--json"],
])
def test_repo_root_accepted_on_either_side_of_subcommand(repo: Path, capsys, argv_builder):
    """Regression: `due --repo-root .` died in argparse until 2026-09-08.

    A live smoke test caught it; the unit tests did not, because they all
    happened to pass the flag before the subcommand. The /standup wiring uses
    the after-subcommand form.
    """
    assert sc.main(argv_builder(str(repo))) == 0
    assert json.loads(capsys.readouterr().out)["sources"][0]["id"] == "acme"


def test_repo_root_after_subcommand_works_for_mark(repo: Path, capsys):
    assert sc.main(["mark", "--repo-root", str(repo), "acme", "--none",
                    "--date", "2026-09-08", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "dry-run"


# --- spec 090826 section 5: the upstream rotate (37.F1-F7) -------------------

STRANDED = TODOS.replace(
    "| Check ACME board for new job postings | High | 2026-09-05 | Pending | Recurring. |\n", ""
).replace(
    "| Check ACME board for new job postings | High | 2026-09-02 | old instance |",
    "| Check ACME board for new job postings | High | 2026-09-05 | Pending | stranded |",
)


def test_a_pending_row_stranded_under_completed_is_not_live():
    """37.F1, the finding Nick called most important: the old whole-file scan returned
    this row as live, so a retired source was reported as fine."""
    assert sc.find_pending_row(STRANDED, "Check ACME board") is None
    rows = sc.compute_due(REGISTRY["sources"], STRANDED, dt.date(2026, 9, 8))
    assert rows[0]["retired"] is True and rows[0]["present"] is False


def test_mark_refuses_a_stranded_row_and_writes_nothing(repo_with_writer: Path):
    todos = repo_with_writer / "data" / "job-todos.md"
    todos.write_text(STRANDED, encoding="utf-8")
    notes_before = (repo_with_writer / "data" / "notes.md").read_text(encoding="utf-8")
    assert sc.main(["--repo-root", str(repo_with_writer), "mark", "acme", "--none",
                    "--date", "2026-09-08"]) == 2
    assert todos.read_text(encoding="utf-8") == STRANDED
    assert (repo_with_writer / "data" / "notes.md").read_text(encoding="utf-8") == notes_before


def test_mark_rotates_first_and_tags_row_and_note_with_one_op_id(repo_with_writer: Path, capsys):
    repo = repo_with_writer
    assert sc.main(["--repo-root", str(repo), "mark", "acme", "--none", "--date", "2026-09-08"]) == 0
    out = json.loads(capsys.readouterr().out)
    op = out["op_id"]
    assert op.startswith("acme:2026-09-08:") and out["rotated"] is True
    assert out["note_status"] == "logged"
    row = sc.find_pending_row((repo / "data/job-todos.md").read_text(encoding="utf-8"), "Check ACME")
    assert op in row[4]
    notes = (repo / "data/notes.md").read_text(encoding="utf-8")
    assert f"<!-- source-check:{op} -->" in notes
    closed = [l for l in (repo / "data/job-todos.md").read_text(encoding="utf-8").splitlines()
              if "| 2026-09-08 |" in l]
    assert len(closed) == 1, closed


def test_a_retried_mark_neither_rotates_nor_logs_twice(repo_with_writer: Path, capsys):
    repo = repo_with_writer
    argv = ["--repo-root", str(repo), "mark", "acme", "--none", "--date", "2026-09-08"]
    assert sc.main(argv) == 0
    first = json.loads(capsys.readouterr().out)
    todos_after_first = (repo / "data/job-todos.md").read_text(encoding="utf-8")
    notes_after_first = (repo / "data/notes.md").read_text(encoding="utf-8")
    assert sc.main(argv) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["rotated"] is False and second["note_status"] == "already-logged"
    assert second["op_id"] == first["op_id"] and second["next_due"] == "2026-09-11"
    assert (repo / "data/job-todos.md").read_text(encoding="utf-8") == todos_after_first
    assert (repo / "data/notes.md").read_text(encoding="utf-8") == notes_after_first


def test_a_crash_after_the_rotate_is_finished_by_the_retry(repo_with_writer: Path, monkeypatch, capsys):
    """Rotate committed, note write died: the retry logs the note and does not rotate again."""
    repo = repo_with_writer
    argv = ["--repo-root", str(repo), "mark", "acme", "--none", "--date", "2026-09-08"]
    real = sc.prepend_note

    def die(*a, **k):
        raise OSError("crashed before the note")
    monkeypatch.setattr(sc, "prepend_note", die)
    with pytest.raises(OSError):
        sc.main(argv)
    todos_after_crash = (repo / "data/job-todos.md").read_text(encoding="utf-8")
    assert "2026-09-08" not in (repo / "data/notes.md").read_text(encoding="utf-8")
    monkeypatch.setattr(sc, "prepend_note", real)
    assert sc.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rotated"] is False and out["note_status"] == "logged"
    assert (repo / "data/job-todos.md").read_text(encoding="utf-8") == todos_after_crash
    assert f"<!-- source-check:{out['op_id']} -->" in (repo / "data/notes.md").read_text(encoding="utf-8")


def test_a_row_changed_since_it_was_read_is_not_overwritten(repo_with_writer: Path, monkeypatch):
    """--expect-due is a compare-and-swap: a stale read aborts, nothing is written."""
    repo = repo_with_writer
    todos = repo / "data/job-todos.md"
    before = todos.read_text(encoding="utf-8")
    stale = ["Check ACME board for new job postings", "High", "2026-09-04", "Pending", "Recurring."]
    monkeypatch.setattr(sc, "live_pending_rows", lambda text, frag: [stale])
    with pytest.raises(sc.SourceCheckError, match="could not rotate.*not the expected"):
        sc.rotate_todo(repo, REGISTRY["sources"][0], dt.date(2026, 9, 8), "acme:2026-09-08:abc")
    assert todos.read_text(encoding="utf-8") == before


def test_the_note_write_is_atomic(repo: Path, monkeypatch):
    notes = repo / "data" / "notes.md"
    before = notes.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise OSError("disk gone")
    monkeypatch.setattr(os, "replace", boom)  # the rename is the commit point
    with pytest.raises(OSError):
        sc.prepend_note(notes, "**2026-09-08:** newest.")
    assert notes.read_text(encoding="utf-8") == before


def test_note_already_logged_matches_source_and_date_only():
    src = REGISTRY["sources"][0]
    text = "x <!-- source-check:acme:2026-09-08:abc123 --> y"
    assert sc.note_already_logged(text, src, dt.date(2026, 9, 8)) is True
    assert sc.note_already_logged(text, src, dt.date(2026, 9, 9)) is False
    assert sc.note_already_logged(text, {**src, "id": "acm"}, dt.date(2026, 9, 8)) is False


def _entry(**kw):
    return {**REGISTRY["sources"][0], **kw}


@pytest.mark.parametrize("sources,needle", [
    ([_entry(id="")], "'id' must be a nonempty string"),
    ([_entry(id=7)], "'id' must be a nonempty string"),
    ([_entry(id="acme:portal")], "'id' may hold only"),
    ([_entry(id="acme portal")], "'id' may hold only"),
    ([_entry(label="  ")], "'label' must be a nonempty string"),
    ([_entry(todo_fragment="")], "'todo_fragment' must be a nonempty string"),
    ([_entry(note_label=None)], "'note_label' must be a nonempty string"),
    ([_entry(cadence_days=0)], "positive integer"),
    ([_entry(cadence_days=-3)], "positive integer"),
    ([_entry(cadence_days="3")], "positive integer"),
    ([_entry(cadence_days=2.5)], "positive integer"),
    ([_entry(cadence_days=True)], "positive integer"),
    ([_entry(priority="Urgent")], "'priority' must be one of"),
    ([_entry(), _entry(todo_fragment="Other")], "two entries with id"),
    ([_entry(), _entry(id="b", todo_fragment="CHECK acme BOARD for new job postings")],
     "two entries with todo_fragment"),
    (["not an object"], "is not an object"),
    ([{k: v for k, v in _entry().items() if k != "cadence_days"}], "missing 'cadence_days'"),
])
def test_registry_schema_rejects_each_malformed_shape(repo: Path, sources, needle):
    (repo / "data" / "source-checks.json").write_text(json.dumps({"sources": sources}),
                                                      encoding="utf-8")
    with pytest.raises(sc.SourceCheckError, match=re.escape(needle)):
        sc.load_registry(repo)


def test_registry_without_priority_is_valid(repo: Path):
    (repo / "data" / "source-checks.json").write_text(
        json.dumps({"sources": [{k: v for k, v in _entry().items() if k != "priority"}]}),
        encoding="utf-8")
    assert sc.load_registry(repo)[0]["id"] == "acme"


def test_registry_that_is_a_list_not_an_object_is_fatal(repo: Path):
    (repo / "data" / "source-checks.json").write_text("[]", encoding="utf-8")
    with pytest.raises(sc.SourceCheckError, match="no 'sources' list"):
        sc.load_registry(repo)


def test_source_check_has_no_todo_parser_of_its_own():
    """Spec 3.4: one section-aware parser, todo_write's. No snapshot, no restore branch."""
    src = (REPO / "tools" / "source_check.py").read_text(encoding="utf-8")
    assert "from todo_write import active_rows" in src
    for gone in ("def _active_rows", "write_text(before", '"done"', "rotate_todo(repo_root, src, today, note)"):
        assert gone not in src, gone


def test_standup_renders_a_retired_source_once():
    """37.F7: a retired source has is_due=True, so the due loop must exclude it."""
    text = (REPO / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    sec = text[text.index("### Job-Lead Sources"):text.index("### Inbox")]
    assert "[For each source where `is_due` is true and `retired` is false:]" in sec
    assert sec.index("where `retired` is true") < sec.index("where `is_due` is true")


def test_a_retry_refuses_when_a_duplicate_live_row_exists(repo_with_writer: Path):
    """Review 1 (Codex F1): the retry path returned before `rotate` could see 2 matches."""
    repo = repo_with_writer
    argv = ["--repo-root", str(repo), "mark", "acme", "--none", "--date", "2026-09-08"]
    assert sc.main(argv) == 0
    todos = repo / "data/job-todos.md"
    lines = todos.read_text(encoding="utf-8").splitlines()
    tagged = next(i for i, l in enumerate(lines) if "acme:2026-09-08:" in l and "| Pending |" in l)
    # The duplicate goes AFTER the tagged row, so the retry-skip path (which reads the first
    # match) is what runs; before it, `rotate` itself would refuse and hide a missing check.
    lines.insert(tagged + 1, "| Check ACME board for new job postings | High | 2026-09-20 | Pending | dup |")
    text = "\n".join(lines) + "\n"
    todos.write_text(text, encoding="utf-8")
    notes_before = (repo / "data/notes.md").read_text(encoding="utf-8")
    assert sc.main(argv) == 2
    assert todos.read_text(encoding="utf-8") == text
    assert (repo / "data/notes.md").read_text(encoding="utf-8") == notes_before


def test_an_in_progress_row_is_live_like_rotate_says():
    """source_check and todo_write rotate agree on what is live: Pending OR In Progress under
    ## Active. Before, an In Progress recurring row read as RETIRED here while rotate treated it
    as live (final branch review 2026-10-30, Fable 21.F2)."""
    in_progress = TODOS.replace("| 2026-09-05 | Pending | Recurring. |", "| 2026-09-05 | In Progress | Recurring. |")
    rows = sc.live_pending_rows(in_progress, "Check ACME")
    assert [r[3] for r in rows] == ["In Progress"]
    assert sc.find_pending_row(in_progress, "Check ACME")[2] == "2026-09-05"
    done_row = TODOS.replace("| 2026-09-05 | Pending | Recurring. |", "| 2026-09-05 | Done | Recurring. |")
    assert sc.live_pending_rows(done_row, "Check ACME") == []


def test_live_pending_rows_returns_every_live_match():
    two = TODOS.replace("| Unrelated task | Low | — | Pending | noise |",
                        "| Check ACME board for new job postings | Low | — | Pending | dup |")
    assert len(sc.live_pending_rows(two, "Check ACME")) == 2
    assert len(sc.live_pending_rows(TODOS, "Check ACME")) == 1
    assert sc.live_pending_rows(STRANDED, "Check ACME") == []


@pytest.mark.parametrize("cell", ["—", "next week"])
def test_a_row_with_a_blank_or_free_text_due_can_still_be_marked(repo_with_writer: Path, cell, capsys):
    """Review 1 (Grok F3): compute_due calls such a row due, so mark must work on it."""
    todos = repo_with_writer / "data/job-todos.md"
    todos.write_text(TODOS.replace("| High | 2026-09-05 | Pending |", f"| High | {cell} | Pending |"),
                     encoding="utf-8")
    assert sc.main(["--repo-root", str(repo_with_writer), "mark", "acme", "--none",
                    "--date", "2026-09-08"]) == 0
    assert json.loads(capsys.readouterr().out)["rotated"] is True
    row = sc.find_pending_row(todos.read_text(encoding="utf-8"), "Check ACME")
    assert row[2] == "2026-09-11"


def test_an_iso_due_is_sent_as_the_compare_and_swap(repo: Path, monkeypatch):
    calls = []
    monkeypatch.setattr(sc, "_run_todo", lambda r, a: calls.append(a) or {"status": "ok"})
    sc.rotate_todo(repo, REGISTRY["sources"][0], dt.date(2026, 9, 8), "acme:2026-09-08:abc")
    assert calls[0][calls[0].index("--expect-due") + 1] == "2026-09-05"
