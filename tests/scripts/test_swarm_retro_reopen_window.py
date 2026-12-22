"""tests for swarm_retro's own-retro excuse at reopen (RULING Q368 a, 2026-12-21).

A swarm that is launched and still inside its window is excused from its own RETRO.md, so
launch_swarm can reopen its sections on day 2 after noon. The window is SWARM_MAX_HOURS from the
swarm's FIRST launch row (a reopen writes a newer row and must not extend it). Every other swarm
keeps its retro requirement. One row per case; times carry an explicit offset so the table does
not depend on the machine's timezone."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import swarm_events  # noqa: E402
import swarm_retro as sr  # noqa: E402

PST = timezone(timedelta(hours=-8))
OWN = ("2026-12-04", "")                       # the brief's own swarm, swarm-120426
EARLIER = ("2026-12-03", "")                   # an earlier swarm, swarm-120326
FIRST = "2026-12-05T00:47:00+00:00"            # 12-04 16:47 PST: the own swarm's first launch
BOUND = datetime(2026, 12, 6, 16, 47, tzinfo=PST)   # FIRST + 48 h


def _launch(stem, at, section="S1", source="launch"):
    row = {"kind": "launch", "stem": stem, "section": section, "session": "s", "prompt_sha": "x",
           "source": source}
    if source == "backfill":
        row.update(at_source=at, transcript="t.jsonl", line=1, at="2026-12-10T00:00:00+00:00")
    else:
        row.update(at=at, branch="b", prompt_path="p", brief_path="brief.md", rulings=[],
                   opened=True)
    return row


def _repo(tmp_path, rows, folders=("swarm-120426",)):
    root = tmp_path / "repo"
    for f in folders:
        (root / "output" / f).mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / swarm_events.EVENTS).write_text("".join(json.dumps(r) + "\n" for r in rows))
    mem = tmp_path / "mem"
    mem.mkdir()
    return root, mem


def _own(problems):
    return [p for p in problems if p.startswith("swarm 1204 ")]


def _earlier(problems):
    return [p for p in problems if p.startswith("swarm 1203 ")]


LAUNCHED = [_launch("120426", FIRST)]
REOPENED = LAUNCHED + [_launch("120426", "2026-12-06T20:00:00+00:00", "S2")]   # 12-06 12:00 PST
BACKFILL_FIRST = [_launch("120426", "2026-12-04T20:00:00+00:00", source="backfill"),  # 12:00 PST
                  _launch("120426", FIRST, "S2")]

# id, launch rows, now, own swarm excused
CASES = [
    ("launched_day2_after_noon_inside", LAUNCHED, datetime(2026, 12, 5, 18, 0, tzinfo=PST), True),
    ("launched_day3_inside", LAUNCHED, datetime(2026, 12, 6, 13, 0, tzinfo=PST), True),
    ("launched_one_minute_before_bound", LAUNCHED, BOUND - timedelta(minutes=1), True),
    ("launched_at_bound", LAUNCHED, BOUND, False),
    ("launched_past_bound", LAUNCHED, BOUND + timedelta(minutes=13), False),
    ("launched_days_later", LAUNCHED, datetime(2026, 12, 9, 10, 0, tzinfo=PST), False),
    ("reopen_row_does_not_extend", REOPENED, BOUND + timedelta(minutes=13), False),
    ("backfill_first_row_bounds", BACKFILL_FIRST, datetime(2026, 12, 6, 13, 0, tzinfo=PST), False),
    ("backfill_first_row_inside", BACKFILL_FIRST, datetime(2026, 12, 6, 11, 0, tzinfo=PST), True),
    ("not_launched_past_noon", [], datetime(2026, 12, 5, 18, 0, tzinfo=PST), False),
    ("other_swarm_launched_only", [_launch("120326", FIRST)],
     datetime(2026, 12, 5, 18, 0, tzinfo=PST), False),
    ("launch_row_with_letter_is_another_swarm", [_launch("120426b", FIRST)],
     datetime(2026, 12, 5, 18, 0, tzinfo=PST), False),
]


@pytest.mark.parametrize("rows,now,excused", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_own_retro_excused_only_inside_the_window(tmp_path, rows, now, excused):
    root, mem = _repo(tmp_path, rows)
    assert sr.launched_within_window(OWN, root, now) is excused
    probs = sr.launch_problems(OWN, root, mem, now)
    if any(r["stem"] == "120426" for r in rows):      # launched: its own retro is owed unless excused
        assert bool(_own(probs)) is not excused, probs
    else:                                              # never launched: owes no retro, excused or not
        assert _own(probs) == []


@pytest.mark.parametrize("now", [datetime(2026, 12, 5, 18, 0, tzinfo=PST), BOUND + timedelta(hours=1)],
                         ids=["own_inside", "own_past"])
def test_an_earlier_swarm_without_a_retro_is_refused(tmp_path, now):
    root, mem = _repo(tmp_path, [_launch("120326", "2026-12-04T01:00:00+00:00")] + LAUNCHED,
                      folders=("swarm-120326", "swarm-120426"))
    assert _earlier(sr.launch_problems(OWN, root, mem, now))


def test_the_name_rule_still_refuses_a_stale_stem(tmp_path):
    """The gate CLI and Workflow hook (name_rule) still refuse starting a swarm named for an
    earlier day, even inside the window: only the own-retro excuse changes."""
    root, mem = _repo(tmp_path, LAUNCHED)
    now = datetime(2026, 12, 5, 18, 0, tzinfo=PST)
    probs = sr.gate_problems("120426", root, mem, now, lessons=False)
    assert any("swarm name carries 2026-12-04" in p for p in probs) and not _own(probs)


def test_a_naive_now_is_read_as_local(tmp_path):
    root, mem = _repo(tmp_path, LAUNCHED)
    naive = (BOUND - timedelta(minutes=1)).astimezone().replace(tzinfo=None)
    assert sr.launched_within_window(OWN, root, naive) is True
    assert sr.launched_within_window(OWN, root, naive + timedelta(minutes=2)) is False


def test_first_and_last_launch_read_the_same_rows(tmp_path):
    root, _ = _repo(tmp_path, BACKFILL_FIRST + REOPENED[1:])
    assert sr.first_launch(root, OWN) == datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    assert sr.last_launch(root, OWN) == datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    assert sr.first_launch(root, EARLIER) is None


def test_the_bound_is_48_hours():
    assert sr.SWARM_MAX_HOURS == 48
