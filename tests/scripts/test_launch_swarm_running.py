"""launch_swarm waits once for all the windows it asked for and says which session does not run
(next item 416bbb7a3c29). No window is opened and no time passes."""
from __future__ import annotations

import pytest

import open_successor
import swarm_events
from test_launch_swarm import filled_template, ls, no_retro_state, run_dir, tmp_ledger, write_brief  # noqa: F401

WAIT = ls.windows_not_running      # taken before conftest's stub


@pytest.fixture
def clock(monkeypatch):
    """A clock that only pause moves; `looks` lists each (session, second) that was looked at. No real
    time passes, so a wait that never ends would fill the memory (25 GB, 2026-12-27): it fails here."""
    t = {"now": 0.0, "looks": [], "steps": 0}

    def step():
        t["steps"] += 1
        if t["steps"] > 1000:
            pytest.fail("the wait does not end")

    def now():
        step()
        return t["now"]

    def pause(s):
        step()
        t["now"] += s
    t["step"] = step
    monkeypatch.setattr(ls.time, "monotonic", now)
    monkeypatch.setattr(ls, "pause", pause)
    return t


def _runs_from(monkeypatch, clock, starts: dict):
    def running(root, session, prompt):
        assert (root, prompt) == ("repo", f"prompt {session}")
        clock["step"]()
        clock["looks"].append((session, clock["now"]))
        return None if clock["now"] >= starts[session] else f"{session} is late"
    monkeypatch.setattr(open_successor, "running", running)


def _wait(*sessions):
    return WAIT("repo", {s.upper(): (s, f"prompt {s}") for s in sessions})


def test_it_returns_as_soon_as_all_run_and_asks_a_running_one_only_once(monkeypatch, clock):
    _runs_from(monkeypatch, clock, {"a": 0, "b": 6})
    assert _wait("a", "b") == {}
    assert clock["now"] == 6 and [s for s, _ in clock["looks"]].count("a") == 1


def test_one_wait_covers_all_windows_and_names_each_that_does_not_run(monkeypatch, clock):
    never = float("inf")
    _runs_from(monkeypatch, clock, {"a": never, "b": 4, "c": never})
    assert _wait("a", "b", "c") == {"A": "a is late", "C": "c is late"}
    assert clock["now"] == open_successor.WAIT_S == clock["looks"][-1][1]


def test_the_wait_ends_when_the_clock_does_not_move(monkeypatch, clock):
    _runs_from(monkeypatch, clock, {"a": float("inf")})
    monkeypatch.setattr(ls, "pause", lambda s: None)
    assert _wait("a") == {"A": "a is late"}
    assert len(clock["looks"]) == open_successor.WAIT_S // open_successor.POLL_S + 1


def _launch(run_dir, *extra):
    p = write_brief(run_dir, filled_template())
    return ls.main([str(p), "--org", "proj-org", "--repo", str(run_dir.parents[1]), *extra])


@pytest.fixture
def opened(run_dir, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(run_dir.parents[1] / "locks"))
    monkeypatch.setattr(ls, "pause", lambda s: None)
    out = []
    monkeypatch.setattr(ls, "open_window", out.append)
    return out


def test_main_says_running_and_passes_each_session_with_its_prompt(run_dir, opened, monkeypatch, capsys):
    seen = {}

    def wait(repo, windows):
        [row] = swarm_events.read(run_dir.parents[1], "launch")       # written before the wait
        seen.update(row=row, windows=windows)
        return {}
    monkeypatch.setattr(ls, "windows_not_running", wait)
    assert _launch(run_dir) == 0
    [(sid, (session, text))] = seen["windows"].items()
    assert (sid, session) == ("S1", seen["row"]["session"])
    assert swarm_events.prompt_sha(text) == seen["row"]["prompt_sha"]
    assert "S1: running" in capsys.readouterr().out


def test_main_exits_1_when_a_session_does_not_run(run_dir, opened, monkeypatch, capsys):
    monkeypatch.setattr(ls, "windows_not_running", lambda repo, windows: {"S1": "it has no transcript"})
    assert _launch(run_dir) == 1
    assert "S1: NOT running: it has no transcript" in capsys.readouterr().out


def test_a_window_that_did_not_open_is_not_waited_for(run_dir, opened, monkeypatch, capsys):
    def fail(cmd):
        raise OSError("no Terminal")
    monkeypatch.setattr(ls, "open_window", fail)
    monkeypatch.setattr(ls, "windows_not_running", lambda *a: pytest.fail("waited for no window"))
    assert _launch(run_dir) == 1
    assert "S1: NOT running: its window did not open" in capsys.readouterr().out


def test_a_dry_run_waits_for_nothing(run_dir, opened, monkeypatch, capsys):
    monkeypatch.setattr(ls, "windows_not_running", lambda *a: pytest.fail("waited in a dry run"))
    assert _launch(run_dir, "--dry-run") == 0
    assert "running" not in capsys.readouterr().out
