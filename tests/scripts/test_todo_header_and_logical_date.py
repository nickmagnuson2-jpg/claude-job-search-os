"""To-do tables: a task whose text starts with "Task" is a row.

(1) todo_read.is_row and todo_write.is_data_row took any line starting "| Task" for the
table header, so a to-do such as "Task force follow-up" vanished from every reader count
and `done` could not find it. The header is the line whose first cell is exactly "Task".
"""
import sys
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
