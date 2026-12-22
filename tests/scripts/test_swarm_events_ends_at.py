"""A swarm's end time on its launch rows, read before a review or a mutation run (brief 122026 S2).

launch_swarm.py writes `ends_at` (ISO 8601 with an offset) on each source-launch row through
swarm_events.append; swarm_events.ended() says whether the newest launch row of the branch's
swarm has an end in the past; codex_verify and mutation_check refuse to start when it does.
"""
from __future__ import annotations

import json
import subprocess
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
    ("a later row with no end leaves the end standing (3346.F3)",
     [launch(ends_at=PAST), launch(section="S4", branch="none")], "round-cap-1220", True),
    ("a later row with no end leaves a future end standing",
     [launch(ends_at=FUTURE), launch(section="S4", branch="none")], "round-cap-1220", False),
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


# ------------------------------------------------------------------ which swarm a run belongs to
# launch_swarm writes the brief's whole Branch line on the row, so a bare name is the exception:
# 0 of the 16 rows of stem 122026 were one when an equality match was found here (round 1,
# 3346.F1). Invented names, the shapes of real Branch lines.
PROSE = ("feat-one, then feat-two, each cut from main 6fefddd5 in a worktree under ~/x/; "
         "feat-two merges main after feat-guard lands")
NAMED = [
    # (branch checked out, bound to the swarm?)
    ("feat-one", True), ("feat-two", True),   # a line that declares two
    ("main", False),                 # "cut from main"
    ("feat-guard", False),           # a dependency
    ("feat", False), ("feat-one-r2", False), ("feat-tw", False), ("x/feat-one", False),
    ("feat.one", False), ("worktree", False),
]


@pytest.mark.parametrize("branch,bound", NAMED, ids=[n[0] for n in NAMED])
def test_a_run_is_bound_by_a_branch_the_branch_line_declares(tmp_path, branch, bound):
    write(tmp_path, [launch(branch=PROSE, ends_at=PAST)])
    assert (se.ended(tmp_path, branch, now=NOW, session="") is not None) is bound


DECLARED = [
    ("feat-one", {"feat-one"}), ("`feat-one`", {"feat-one"}), ("f", {"f"}),
    ("feat-one (S9a)", {"feat-one"}), ("feat-one (S9a) and feat-two", {"feat-one", "feat-two"}),
    ("feat-one and feat-two", {"feat-one", "feat-two"}),
    ("feat-one, and `feat-two`, cut from main", {"feat-one", "feat-two"}),
    ("feat-one from main abc after feat-dep lands, then feat-two from main after feat-one lands",
     {"feat-one", "feat-two"}),
    ("feat-one, then feat-two, then feat-three.", {"feat-one", "feat-two", "feat-three"}),
    ("feat-one from main; write the entry, then add-section logs it", {"feat-one"}),
    ("feat-one lands and the org then installs it", {"feat-one"}),
    ("feat-one (S6a); S6b gets its branch at install", {"feat-one"}),
    ("feat-one, cut from main after feat-dep and feat-dep-b land", {"feat-one"}),
    ("none", set()), ("none (read-only section: no branch, no commit)", set()),
    ("main", set()), ("", set()), (None, set()), (7, set()), ("(later)", set()),
]


@pytest.mark.parametrize("line,names", DECLARED, ids=[str(d[0])[:40] for d in DECLARED])
def test_the_branches_a_branch_line_declares(line, names):
    assert se.declared_branches(line) == names


SESSIONS = [
    # (session of the run, session on the row, bound?)
    ("u-1", "u-1", True), ("u-2", "u-1", False), ("", "", False), ("", None, False),
]


@pytest.mark.parametrize("branch", ["feat-new", "main", None])
@pytest.mark.parametrize("mine,row,bound", SESSIONS)
def test_a_run_is_bound_by_the_session_the_swarm_launched(tmp_path, branch, mine, row, bound):
    write(tmp_path, [launch(branch="none", session=row, ends_at=PAST)])
    assert (se.ended(tmp_path, branch, now=NOW, session=mine) is not None) is bound


def test_the_session_defaults_to_the_one_claude_code_names(tmp_path, monkeypatch):
    write(tmp_path, [launch(branch="none", ends_at=PAST)])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "u-1")
    assert se.ended(tmp_path, "feat-new", now=NOW) is not None
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "u-2")
    assert se.ended(tmp_path, "feat-new", now=NOW) is None
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert se.ended(tmp_path, "feat-new", now=NOW) is None


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def commit(root, name):
    (root / name).write_text(name)
    git(root, "add", name)
    git(root, "commit", "-qm", name)


@pytest.fixture
def work(tmp_path):
    """main, and feat-one with one unlanded commit; the swarm that launched feat-one has ended."""
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(root, "base")
    git(root, "checkout", "-qb", "feat-one")
    commit(root, "one")
    write(root, [launch(branch=PROSE, ends_at=PAST)])
    return root


def _new_name(root):
    git(root, "checkout", "-qb", "feat-new")


def _new_commit(root):
    _new_name(root)
    commit(root, "more")


def _detached(root):
    git(root, "checkout", "-q", "--detach")


def _same_patch(root):
    git(root, "checkout", "-qb", "feat-new", "main")
    commit(root, "other")
    git(root, "cherry-pick", "feat-one")


def _fresh(root):
    git(root, "checkout", "-qb", "feat-new", "main")
    commit(root, "other")


def _landed(root):
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "-m", "land", "feat-one")
    _fresh(root)


def _on_main(root):
    git(root, "checkout", "-q", "main")


def _on_dependency(root):
    git(root, "checkout", "-qb", "feat-guard", "main")
    commit(root, "guard")


def _relaunched(root):
    _new_commit(root)
    write(root, [launch(branch=PROSE, ends_at=PAST),
                 launch(stem="122126", branch="feat-new, cut from main", ends_at=FUTURE)])


WORK = [
    ("a new name on the same tip", _new_name, True),
    ("a new name and a new commit", _new_commit, True),
    ("a detached HEAD on the work", _detached, True),
    ("the same patch on a branch cut from main", _same_patch, True),
    ("unrelated work cut from main", _fresh, False),
    ("a later branch after the work landed", _landed, False),
    ("main", _on_main, False),
    ("a dependency the line names", _on_dependency, False),
    ("a later swarm took the work over", _relaunched, False),
]


@pytest.mark.parametrize("name,move,bound", WORK, ids=[w[0] for w in WORK])
def test_a_run_is_bound_by_the_work_not_the_branch_name(work, name, move, bound):
    move(work)
    assert (se.ended(work, se.branch_of(work), now=NOW, session="") is not None) is bound


def test_no_declared_branch_reads_no_lineage(work, monkeypatch):
    """A checkout whose launches declare no branch asks git and review_rounds for nothing: a
    copy of the tool without review_rounds.py still answers."""
    monkeypatch.setitem(sys.modules, "review_rounds", None)   # importing it now raises
    for rows in ([], [launch(branch="none", ends_at=PAST)]):
        write(work, rows)
        assert se.ended(work, "feat-one", now=NOW, session="") is None
