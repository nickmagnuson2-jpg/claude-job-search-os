"""A swarm's end time on its launch rows, read before a review or a mutation run (brief 122026 S2).

launch_swarm.py writes `ends_at` (ISO 8601 with an offset) on each source-launch row through
swarm_events.append; swarm_events.ended() says whether the newest launch row of the branch's
swarm has an end in the past; codex_verify and mutation_check refuse to start when it does.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import swarm_events as se  # noqa: E402

LAUNCH = dict(stem="122026", section="S2", session="u-1", prompt_sha="ab", source="launch",
              branch="round-cap-1220", prompt_path="p.txt", brief_path="brief.md",
              rulings=["Q104"], opened=True)
BACKFILL = dict(stem="122026", section="S1", session="u-1", prompt_sha="ab", source="backfill",
                transcript="t.jsonl", line=6, at_source="2026-12-06T10:00:00Z")
NOW = datetime(2026, 12, 22, 16, 0, tzinfo=timezone(timedelta(hours=-8)))


# ------------------------------------------------------------------ the writer
@pytest.mark.parametrize("value", [
    "2026-12-22T16:00:00-08:00", "2026-12-22T16:00-08:00", "2026-12-23T00:00:00+00:00",
    "2026-12-23T00:00:00Z",
])
def test_a_launch_row_carries_an_end_with_an_offset(tmp_path, value):
    row = se.append(tmp_path, "launch", **LAUNCH, ends_at=value)
    assert se.read(tmp_path)[-1]["ends_at"] == value == row["ends_at"]


def test_ends_at_stays_optional(tmp_path):
    assert "ends_at" not in se.append(tmp_path, "launch", **LAUNCH)


@pytest.mark.parametrize("value,needle", [
    ("2026-12-22T16:00:00", "offset"),          # naive: whose 16:00?
    ("2026-12-22", "offset"),
    ("Tue 2026-12-22 16:00 PST", "ISO"),
    ("", "ISO"),
    (1766448000, "ISO"),
    (None, "ISO"),
])
def test_an_end_without_an_offset_or_unreadable_is_refused(tmp_path, value, needle):
    with pytest.raises(se.EventError, match=needle):
        se.append(tmp_path, "launch", **LAUNCH, ends_at=value)
    assert se.read(tmp_path) == []


def test_a_backfill_row_refuses_an_end(tmp_path):
    with pytest.raises(se.EventError, match="ends_at"):
        se.append(tmp_path, "launch", **BACKFILL, ends_at="2026-12-22T16:00:00-08:00")


@pytest.mark.parametrize("kind,fields", [("gate", dict(stem="1", via="w")),
                                         ("landed", dict(base="a", tip="b", branches=[]))])
def test_other_kinds_refuse_an_end(tmp_path, kind, fields):
    with pytest.raises(se.EventError, match="unknown field"):
        se.append(tmp_path, kind, **fields, ends_at="2026-12-22T16:00:00-08:00")


# ------------------------------------------------------------------ the reader
def write(tmp_path, rows):
    p = se.events_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def launch(**kw):
    return {"kind": "launch", "at": "2026-12-20T17:00:00+00:00", **LAUNCH, **kw}


PAST, FUTURE = "2026-12-22T15:59:00-08:00", "2026-12-22T16:01:00-08:00"
READS = [
    # (name, rows, branch, ended?)
    ("no events", [], "round-cap-1220", False),
    ("branch never launched", [launch(ends_at=PAST)], "other", False),
    ("end in the future", [launch(ends_at=FUTURE)], "round-cap-1220", False),
    ("end in the past", [launch(ends_at=PAST)], "round-cap-1220", True),
    ("end exactly now", [launch(ends_at="2026-12-22T16:00:00-08:00")], "round-cap-1220", True),
    ("same instant, other offset", [launch(ends_at="2026-12-23T00:00:00+00:00")],
     "round-cap-1220", True),
    ("no end recorded (prose era)", [launch()], "round-cap-1220", False),
    ("newest row of the swarm decides: a relaunch moved the end later",
     [launch(ends_at=PAST), launch(section="S4", branch="x", ends_at=FUTURE)],
     "round-cap-1220", False),
    ("newest row of the swarm decides: a later row ended it",
     [launch(ends_at=FUTURE), launch(section="S4", branch="x", ends_at=PAST)],
     "round-cap-1220", True),
    ("another swarm's end does not apply",
     [launch(ends_at=FUTURE), launch(stem="122126", branch="x", ends_at=PAST)],
     "round-cap-1220", False),
    ("the branch's newest swarm decides",
     [launch(stem="121326", ends_at=PAST), launch(ends_at=FUTURE)], "round-cap-1220", False),
    ("a backfill row neither names a branch nor ends a swarm",
     [launch(ends_at=FUTURE), {"kind": "launch", **BACKFILL}], "round-cap-1220", False),
    ("an unreadable end fails closed", [launch(ends_at="soon")], "round-cap-1220", True),
    ("no branch (detached HEAD)", [launch(ends_at=PAST)], None, False),
    # A detached HEAD is no branch even when an ended launch row carries no branch either
    # (mutation c9fd4295: dropping `if not branch` matched None to None and refused).
    ("no branch, a launch row with branch null", [launch(branch=None, ends_at=PAST)], None,
     False),
    ("empty branch name, a launch row with an empty branch", [launch(branch="", ends_at=PAST)],
     "", False),
]


@pytest.mark.parametrize("name,rows,branch,is_ended", READS, ids=[r[0] for r in READS])
def test_ended_reads_the_newest_launch_row_of_the_branchs_swarm(tmp_path, name, rows, branch,
                                                                  is_ended):
    write(tmp_path, rows)
    got = se.ended(tmp_path, branch, now=NOW)
    assert (got is not None) is is_ended, got
    if is_ended:
        assert got["stem"] == "122026"
        assert got["why"] == ("its end does not parse" if name.startswith("an unreadable")
                              else "its window has ended")


def test_the_refusal_names_the_swarm_and_the_next_step(tmp_path):
    write(tmp_path, [launch(ends_at=PAST)])
    msg = se.end_refusal(tmp_path, "round-cap-1220", "codex_verify", now=NOW)
    assert "122026" in msg and PAST in msg and "add-next" in msg and "BLOCKED" in msg
    write(tmp_path, [launch(ends_at=FUTURE)])
    assert se.end_refusal(tmp_path, "round-cap-1220", "codex_verify", now=NOW) == ""


def test_ended_defaults_to_the_clock(tmp_path):
    soon = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")
    gone = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    write(tmp_path, [launch(ends_at=soon)])
    assert se.ended(tmp_path, "round-cap-1220") is None
    write(tmp_path, [launch(ends_at=gone)])
    assert se.ended(tmp_path, "round-cap-1220") is not None
