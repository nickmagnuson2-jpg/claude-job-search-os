"""The frozen clock reaches the tool in the subprocess, and agrees with the test across both
day boundaries the tools use: midnight (pipe_write, date.today()) and 04:00 (todo_write,
todo_read.logical_today()). If the driver stopped patching, the tool would stamp the real
date and every test here would fail, because NOW is fixed in 2026-01 whatever the wall clock."""
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime

import pytest

from conftest import TOOLS_DIR, write_fixture
from frozen_clock import FROZEN_NOW, local_noon, noon_tz, run_tool

sys.path.insert(0, str(TOOLS_DIR))
import todo_read  # noqa: E402

PIPE = ("# Pipeline\n\n## Active\n\n"
        "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| Acme Corp | PM | Applied | 2026-01-02 | Follow up Fri | cv-acme.pdf | Met at event "
        "| https://acme.example/job |\n")
TODOS = ("# To-Dos\n\n## Active\n\n"
         "| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n"
         "| Prep notes | Low | — | Pending | — |\n"
         "\n## Completed\n\n| Task | Priority | Completed | Notes |\n|---|---|---|---|\n"
         "| Old task | Low | 2026-01-01 | Completed 2026-01-01 |\n")


def _ok(r):
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_driver_freezes_the_clock_the_child_reads():
    r = run_tool(TOOLS_DIR / "todo_read.py", ["--logical-date"], now=datetime(2026, 1, 16, 3, 59))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "2026-01-15"     # before 04:00 the logical day is the previous one
    r = run_tool(TOOLS_DIR / "todo_read.py", ["--logical-date"], now=datetime(2026, 1, 16, 4, 1))
    assert r.stdout.strip() == "2026-01-16"


# (now, the day pipe_write must stamp): just before and just after midnight.
@pytest.mark.parametrize("now,want", [
    (datetime(2026, 1, 15, 23, 59, 59), date(2026, 1, 15)),
    (datetime(2026, 1, 16, 0, 0, 30), date(2026, 1, 16)),
])
def test_pipe_write_stamps_the_frozen_day_across_midnight(tmp_path, now, want):
    p = write_fixture(tmp_path, "data/job-pipeline.md", PIPE)
    _ok(run_tool(TOOLS_DIR / "pipe_write.py",
                 ["--repo-root", tmp_path, "update", "Acme Corp", "Interviewing"], now=now))
    expected = now.date().isoformat()            # the test's date, by pipe_write's own rule
    assert expected == want.isoformat()
    assert f"| Acme Corp | PM | Interviewing | {expected} |" in p.read_text(encoding="utf-8")


# (now, the day todo_write must stamp): around midnight AND around the 04:00 rollover.
@pytest.mark.parametrize("now,want", [
    (datetime(2026, 1, 15, 23, 59, 59), date(2026, 1, 15)),
    (datetime(2026, 1, 16, 0, 0, 30), date(2026, 1, 15)),
    (datetime(2026, 1, 16, 3, 59, 59), date(2026, 1, 15)),
    (datetime(2026, 1, 16, 4, 0, 30), date(2026, 1, 16)),
])
def test_todo_write_stamps_the_frozen_logical_day_across_midnight_and_0400(tmp_path, now, want):
    p = write_fixture(tmp_path, "data/job-todos.md", TODOS)
    _ok(run_tool(TOOLS_DIR / "todo_write.py", ["--repo-root", tmp_path, "done", "Prep notes"],
                 now=now))
    expected = todo_read.logical_today(now).isoformat()   # the test's date, by the tool's rule
    assert expected == want.isoformat()
    assert f"| Prep notes | Low | {expected} | Completed {expected} |" in p.read_text(encoding="utf-8")


def test_frozen_now_sits_away_from_both_boundaries():
    assert FROZEN_NOW.hour not in (23, 0, 3, 4)
    assert todo_read.logical_today(FROZEN_NOW) == FROZEN_NOW.date()


@pytest.fixture
def restore_tz(monkeypatch):
    """Put the process's own zone back whatever the test sets."""
    monkeypatch.setenv("TZ", os.environ.get("TZ", ""))
    yield monkeypatch
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("hour", range(24))
def test_noon_tz_puts_every_utc_hour_in_the_local_noon_hour(restore_tz, hour):
    for minute, second in ((0, 0), (59, 59)):
        at = 1767225600 + hour * 3600 + minute * 60 + second     # 2026-01-01 UTC
        restore_tz.setenv("TZ", noon_tz(at))
        time.tzset()
        assert time.localtime(at)[3:6] == (12, minute, second)


@pytest.mark.parametrize("before", [None, "Etc/GMT+9"])
def test_local_noon_reaches_this_process_and_a_child_and_is_undone(restore_tz, before):
    if before is None:
        restore_tz.delenv("TZ")
    else:
        restore_tz.setenv("TZ", before)
    time.tzset()
    offset = time.localtime().tm_gmtoff
    code = "import datetime as d; print(d.date.today(), d.datetime.now().hour)"
    with local_noon() as today:
        assert datetime.now().hour in (12, 13)      # 13 only when the hour turns inside the test
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
        assert out.split()[0] == today == date.today().isoformat()
        assert out.split()[1] in ("12", "13")
    assert os.environ.get("TZ") == before and time.localtime().tm_gmtoff == offset
