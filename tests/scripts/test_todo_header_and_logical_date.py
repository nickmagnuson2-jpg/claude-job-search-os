"""To-do tables: a task whose text starts with "Task" is a row, and `done` stamps the logical day.

(1) todo_read.is_row and todo_write.is_data_row took any line starting "| Task" for the
table header, so a to-do such as "Task force follow-up" vanished from every reader count
and `done` could not find it. The header is the line whose first cell is exactly "Task".
(2) `todo_write.py done` stamped date.today(), while every daily tool reads the 04:00
logical day (todo_read.logical_today), so a to-do closed at 01:30 counted toward the
wrong day. `done` now uses that same function, not a copy of it.
"""
import sys
from datetime import date, datetime

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import todo_read as tr  # noqa: E402
import todo_write as tw  # noqa: E402

ACTIVE_HEAD = "| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n"
DONE_HEAD = "| Task | Priority | Completed | Notes |\n|---|---|---|---|\n"
TASK_ROW = "| Task force follow-up | High | 2026-12-03 | Pending | — |"
TASKS_ROW = "| Tasks for the offsite | Low | — | Pending | — |"
FILE = ("# To-Dos\n\n## Active\n\n" + ACTIVE_HEAD + TASK_ROW + "\n" + TASKS_ROW + "\n"
        "| Email Sam | Med | — | Pending | — |\n"
        "\n## Completed\n\n" + DONE_HEAD +
        "| Old task | Low | 2026-01-01 | Completed 2026-01-01 |\n")


# --- (1) header detection -----------------------------------------------------------------

def test_reader_counts_a_task_whose_text_starts_with_task():
    assert tr.section_row_counts(FILE) == (3, 1)


def test_reader_still_skips_both_header_lines_and_separators():
    for line in (ACTIVE_HEAD.splitlines() + DONE_HEAD.splitlines()):
        assert tr.is_row(line) is False, line
    assert tr.is_row("|  Task  | Priority |") is False


def test_reader_and_writer_agree_on_every_line():
    for line in FILE.splitlines():
        assert tr.is_row(line) == tw.is_data_row(line), line
    assert tw.is_data_row(TASK_ROW) and tw.is_data_row(TASKS_ROW)


def test_done_finds_and_closes_a_task_force_row(tmp_path, capsys):
    p = write_fixture(tmp_path, "data/job-todos.md", FILE)
    tw.cmd_done(["task force"], p)
    text = p.read_text(encoding="utf-8")
    assert "Task force follow-up" not in text.split("## Completed")[0]
    assert "| Task force follow-up |" in text.split("## Completed")[1]


# --- (2) done stamps the logical day ------------------------------------------------------

class _At:
    """A datetime whose now() is fixed, patched into todo_read so logical_today sees it.

    The fixed dates are far from any real run date, so neither test can pass by matching
    the wall clock (the first draft used the run's own date and passed red)."""

    def __init__(self, when):
        self.when = when

    def now(self):
        return self.when


def test_done_at_0130_stamps_the_previous_day(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, "datetime", _At(datetime(2031, 3, 10, 1, 30)))
    p = write_fixture(tmp_path, "data/job-todos.md", FILE)
    tw.cmd_done(["email sam"], p)
    done = p.read_text(encoding="utf-8").split("## Completed")[1]
    assert "| Email Sam | Med | 2031-03-09 |" in done
    assert "2031-03-10" not in done


def test_done_at_0400_stamps_the_same_day(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, "datetime", _At(datetime(2031, 3, 10, 4, 0)))
    p = write_fixture(tmp_path, "data/job-todos.md", FILE)
    tw.cmd_done(["email sam"], p)
    assert "| Email Sam | Med | 2031-03-10 |" in p.read_text(encoding="utf-8").split("## Completed")[1]


def test_done_has_no_date_rule_of_its_own():
    import inspect
    src = inspect.getsource(tw.cmd_done)
    assert "logical_today" in src and "date.today()" not in src
    assert date  # imported for readers of this file: the old rule was date.today()
