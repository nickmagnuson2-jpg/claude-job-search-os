"""`log --time` sorts an entry among same-date entries by time of day.

Friction ledger 2026-12-11: backfilling an earlier same-day email put it on top of that day's
block, above a later message already logged. Every same-date entry is newest-first by time
when the time is known (a `<!-- time: HH:MM -->` marker, else an H:MM AM/PM in the summary).
"""
import json
import os
import subprocess
import sys

from conftest import TOOLS_DIR, write_fixture

sys.path.insert(0, str(TOOLS_DIR))
import networking_write as nw  # noqa: E402

DOC = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | 2026-03-02 | — |

## Interaction Log

### Jane Doe — Acme Corp

#### 2026-03-02 | email | Late reply
<!-- time: 10:42 -->

**Follow-up:** —

#### 2026-03-02 | email | Sent the deck 9:34 AM

**Follow-up:** —

#### 2026-03-02 | email | No time known

**Follow-up:** —

#### 2026-03-01 | email | Day before

**Follow-up:** —

### Someone Else

#### 2026-01-01 | email | Unrelated

**Follow-up:** —
"""


def _lines():
    return DOC.split("\n")


def _log(lines, d, t, summary="new"):
    entry = [f"#### {d} | email | {summary}"] + ([nw.time_marker(t)] if t else []) + \
        ["", "**Follow-up:** —", ""]
    assert nw.apply_log(lines, "Jane Doe", d, entry, "none", False, t) is None
    return lines


def _summaries(lines):
    start, end = nw.find_contact_log_section(lines, "Jane Doe")
    return [l.split(" | ", 2)[2] for l in lines[start:end] if l.startswith("#### ")]


def test_earlier_same_day_entry_goes_below_later_ones():
    got = _summaries(_log(_lines(), "2026-03-02", "08:51"))
    assert got[:3] == ["Late reply", "Sent the deck 9:34 AM", "new"]


def test_between_two_timed_entries():
    got = _summaries(_log(_lines(), "2026-03-02", "10:00"))
    assert got[:3] == ["Late reply", "new", "Sent the deck 9:34 AM"]


def test_latest_time_goes_on_top():
    got = _summaries(_log(_lines(), "2026-03-02", "11:00"))
    assert got[0] == "new"


def test_without_time_goes_on_top_of_day_as_before():
    got = _summaries(_log(_lines(), "2026-03-02", None))
    assert got[0] == "new"


def test_other_dates_still_order_by_date():
    got = _summaries(_log(_lines(), "2026-03-01", "23:00"))
    assert got.index("new") > got.index("No time known")
    assert got.index("new") < got.index("Day before")


OUT_OF_ORDER = """\
## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | 2026-03-03 | — |

## Interaction Log

### Jane Doe — Acme Corp

#### 2026-03-02 | email | ten
<!-- time: 10:00 -->

**Follow-up:** —

#### 2026-03-02 | email | eight
<!-- time: 08:00 -->

**Follow-up:** —

#### 2026-03-01 | email | day before

**Follow-up:** —

#### 2026-03-03 | email | later date below

**Follow-up:** —
"""


def test_out_of_order_section_keeps_entry_inside_its_day():
    # Codex review 2026-12-11 F1: a later date physically below the day was the boundary.
    lines = _log(OUT_OF_ORDER.split("\n"), "2026-03-02", "09:00")
    assert _summaries(lines) == ["ten", "new", "eight", "day before", "later date below"]


def test_out_of_order_section_earliest_time_goes_below_day():
    lines = _log(OUT_OF_ORDER.split("\n"), "2026-03-02", "07:00")
    assert _summaries(lines) == ["ten", "eight", "new", "day before", "later date below"]


def test_out_of_order_section_latest_time_tops_its_day():
    lines = _log(OUT_OF_ORDER.split("\n"), "2026-03-02", "11:00")
    assert _summaries(lines) == ["new", "ten", "eight", "day before", "later date below"]


def test_marker_is_written_under_heading():
    lines = _log(_lines(), "2026-03-02", "08:51")
    i = next(k for k, l in enumerate(lines) if l.endswith("| new"))
    assert lines[i + 1] == "<!-- time: 08:51 -->"
    assert nw.entry_time(lines, i) == "08:51"


def test_summary_time_fallback():
    lines = _lines()
    i = next(k for k, l in enumerate(lines) if "Sent the deck" in l)
    assert nw.entry_time(lines, i) == "09:34"


def test_parse_time_arg():
    assert nw.parse_time_arg("2:05 PM") == "14:05"
    assert nw.parse_time_arg("2:05pm") == "14:05"
    assert nw.parse_time_arg("12:10 AM") == "00:10"
    assert nw.parse_time_arg("12:10 PM") == "12:10"
    assert nw.parse_time_arg("14:05") == "14:05"
    for bad in ("25:00", "13:00 PM", "9", "noon", "9:60"):
        assert nw.parse_time_arg(bad) is None


def test_cli_time_flag_orders_and_rejects_bad_time(tmp_path):
    path = write_fixture(tmp_path, "data/networking.md", DOC)
    script = str(TOOLS_DIR / "networking_write.py")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    base = [sys.executable, script, "--repo-root", str(tmp_path), "log", "Jane Doe",
            "--date", "2026-03-02", "--direction", "none", "--summary", "cli entry", "--no-todo"]
    bad = subprocess.run(base + ["--time", "noon"], capture_output=True, text=True, env=env)
    assert bad.returncode != 0 and json.loads(bad.stdout)["code"] == "invalid_time"
    ok = subprocess.run(base + ["--time", "8:51 AM"], capture_output=True, text=True, env=env)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    got = _summaries(path.read_text(encoding="utf-8").split("\n"))
    assert got[:3] == ["Late reply", "Sent the deck 9:34 AM", "cli entry"]
