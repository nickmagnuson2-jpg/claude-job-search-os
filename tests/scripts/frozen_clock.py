"""One frozen clock for tests that run a tools/ script as a subprocess and assert today's date.

Why: a test that computes TODAY from the real clock at import, then runs the tool later,
fails whenever the suite crosses the tool's day boundary between the two (midnight for
pipe_write's date.today(); 04:00 for todo_read.logical_today()). Freezing only the test's
constant does not help either, because the tool in the subprocess still reads the real clock.

So run_tool() starts the tool under a small driver that replaces datetime.date and
datetime.datetime with subclasses whose today()/now() return NOW, BEFORE the tool imports
anything, and the test computes its expected date from the same NOW by the tool's own rule.
The tool and the test then read one clock, whatever the wall clock does during the run.

local_noon() is for tests that run_tool() cannot serve: tools called in process, on a pty or
through bash, and tools that compare the clock with a file's mtime. The clock stays real and
only the local zone changes, so the local day cannot end while the test runs.
"""
import contextlib
import os
import subprocess
import sys
import time
from datetime import datetime

import pytest

# A fixed instant well away from either day boundary (midnight, 04:00).
FROZEN_NOW = datetime(2026, 1, 15, 12, 0, 0)

_DRIVER = r"""
import datetime as _dt, os, runpy, sys
_NOW = _dt.datetime.fromisoformat(sys.argv[1])

class _FrozenDate(_dt.date):
    @classmethod
    def today(cls):
        return cls(_NOW.year, _NOW.month, _NOW.day)

class _FrozenDateTime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        base = cls(_NOW.year, _NOW.month, _NOW.day, _NOW.hour, _NOW.minute, _NOW.second,
                   _NOW.microsecond)
        return base if tz is None else base.replace(tzinfo=tz)

    @classmethod
    def today(cls):
        return cls.now()

_dt.date = _FrozenDate
_dt.datetime = _FrozenDateTime
_tool = sys.argv[2]
sys.argv = [_tool] + sys.argv[3:]
sys.path.insert(0, os.path.dirname(_tool))
runpy.run_path(_tool, run_name="__main__")
"""


def run_tool(tool_path, args, now=FROZEN_NOW, cwd=None):
    """Run tools/<script> with its clock frozen at `now`; returns the CompletedProcess."""
    return subprocess.run(
        [sys.executable, "-c", _DRIVER, now.isoformat(), str(tool_path), *[str(a) for a in args]],
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}, cwd=None if cwd is None else str(cwd))


def noon_tz(at):
    """The TZ value under which the instant `at` (epoch seconds) falls in the hour after noon.
    POSIX signs are inverted: NOON-5 is five hours AHEAD of UTC."""
    return f"NOON{time.gmtime(at).tm_hour - 12:+d}"


@contextlib.contextmanager
def local_noon():
    """Set TZ so that it is now between 12:00 and 13:00 local, in this process and in every
    subprocess that inherits the environment. Yields today's date there, YYYY-MM-DD."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = noon_tz(time.time())
    time.tzset()
    try:
        yield datetime.now().strftime("%Y-%m-%d")
    finally:
        if old is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = old
        time.tzset()


@pytest.fixture(autouse=True)
def today_at_local_noon(request, monkeypatch):
    """Import this into a test file: every test there runs at local noon with the module's TODAY
    set to that day. TODAY taken at import is the wrong day once a suite has crossed midnight.
    A fixture that needs the date enters local_noon() itself. It must not take this one as an
    argument: a file that imports that fixture would then fail without importing this one too."""
    with local_noon() as today:
        monkeypatch.setattr(request.module, "TODAY", today, raising=False)
        yield today
