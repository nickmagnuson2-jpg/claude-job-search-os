"""tools/swarm_status.py: three lines, read from records; a source not read is named."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import swarm_status as st  # noqa: E402

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
QUEUE = Path("data/run-manifest/questions.jsonl")
EVENTS = Path("output/swarm-events.jsonl")
GRANTS = Path("output/heavy-grants/grants.jsonl")
FREE = {"rc": 0, "state": "free", "detail": {"status": "free"}}


def _at(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).isoformat()


def _clock(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).astimezone().strftime("%m-%d %H:%M")


def _put(root: Path, rel: Path, *rows) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows),
                 encoding="utf-8")


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A main checkout where every source is present and empty."""
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    for rel in (QUEUE, EVENTS, GRANTS):
        _put(tmp_path, rel)
    monkeypatch.setattr(st.swarm_watch, "suite_status", lambda r: FREE)
    return tmp_path.resolve()


def _asked(n: int) -> dict:
    return {"type": "asked", "id": f"Q{n}", "question": "made up"}


def _grant(root: Path, name: str, kind="suite", start=-10, end=50) -> dict:
    return {"kind": kind, "worktree": str(root / name), "granted_at": _at(start),
            "expires_at": _at(end)}


def _suite(monkeypatch, *held):
    detail = {"status": "held", "held": [{"branch": b, "started_at": s} for b, s in held]}
    monkeypatch.setattr(st.swarm_watch, "suite_status",
                        lambda r: {"rc": 1, "state": "held", "detail": detail})


def test_all_sources_empty(root):
    assert st.status(root, NOW) == (
        ["Needs you: nothing", "Running: nothing recorded", "Next: no time on record"], True)


def test_open_questions_are_on_line_1_newest_first(root):
    _put(root, QUEUE, *[_asked(n) for n in range(1, 7)], {"type": "resolved", "id": "Q5"})
    lines, complete = st.status(root, NOW)
    assert lines[0].startswith("Needs you: answer Q6, Q4, Q3 and 2 older") and complete


def test_a_push_line_shown_and_not_pushed_is_on_line_1(root):
    shown = {"kind": "push_line_shown", "tip": "abcdef0123456789"}
    _put(root, EVENTS, shown)
    assert st.status(root, NOW)[0][0] == "Needs you: push abcdef01 to main"
    _put(root, EVENTS, shown, {"kind": "pushed", "tip": "abcdef0123456789"})
    assert st.status(root, NOW)[0][0] == "Needs you: nothing"


@pytest.mark.parametrize("rel,name", [
    (QUEUE, "decision queue"), (EVENTS, "swarm events"), (GRANTS, "grants")])
@pytest.mark.parametrize("damage", ["missing", "corrupt", "not an object"])
def test_an_unreadable_file_is_named_and_never_shown_as_nothing(root, rel, name, damage):
    if damage == "missing":
        (root / rel).unlink()
    else:
        _put(root, rel, "{broken" if damage == "corrupt" else "[1]")
    lines, complete = st.status(root, NOW)
    assert not complete
    assert "NOT READ: " + name in lines[0] and "nothing" not in lines[0]


@pytest.mark.parametrize("state", ["error", "lock not found"])
def test_an_unread_suite_status_is_named(root, monkeypatch, state):
    monkeypatch.setattr(st.swarm_watch, "suite_status",
                        lambda r: {"rc": 2, "state": state, "detail": {}})
    lines, complete = st.status(root, NOW)
    assert "NOT READ: suite status" in lines[0] and not complete


def test_a_bad_line_does_not_hide_the_good_ones(root):
    _put(root, EVENTS, {"kind": "push_line_shown", "tip": "abcdef0123456789"}, "{broken")
    line = st.status(root, NOW)[0][0]
    assert "push abcdef01" in line and "NOT READ: swarm events" in line


def test_running_and_next_come_from_grants_and_launches(root):
    _put(root, GRANTS, _grant(root, "wt-a", "mutation"), _grant(root, "old", end=-1))
    launch = {"kind": "launch", "stem": "010226"}
    _put(root, EVENTS, {**launch, "ends_at": _at(-5)}, {**launch, "ends_at": _at(30)})
    lines, _ = st.status(root, NOW)
    assert lines[1] == f"Running: mutation grant wt-a since {_clock(-10)}"
    assert lines[2] == f"Next: swarm 010226 ends at {_clock(30)}"


def test_only_the_newest_launched_swarm_gives_an_end_time(root):
    """An earlier swarm that closed before its planned end, or a test row far ahead, is not next."""
    old = [{"kind": "launch", "stem": "010126", "ends_at": _at(20)},
           {"kind": "launch", "stem": "010326", "ends_at": "2099-01-01T06:00-08:00"}]
    _put(root, EVENTS, *old, {"kind": "launch", "stem": "010226", "ends_at": _at(30)},
         {"kind": "push_line_shown", "tip": "abcdef0123456789"})
    assert st.status(root, NOW)[0][2] == f"Next: swarm 010226 ends at {_clock(30)}"
    _put(root, EVENTS, *old, {"kind": "launch", "stem": "010226", "ends_at": _at(-1)})
    assert st.status(root, NOW)[0][2] == "Next: no time on record"


def test_a_suite_and_its_grants_are_one_entry(root, monkeypatch):
    """The run is shown, not its grant; an extended grant ends at its later time."""
    subprocess.run(["git", "init", "-q", "-b", "branch-a", str(root / "wt-a")], check=True)
    subprocess.run(["git", "-C", str(root / "wt-a"), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "commit", "-q", "--allow-empty", "-m", "c"], check=True)
    _suite(monkeypatch, ("branch-a", _at(-9)))
    _put(root, GRANTS, _grant(root, "wt-a", end=20), _grant(root, "wt-a", start=-1, end=70))
    lines, _ = st.status(root, NOW)
    assert lines[1] == f"Running: suite branch-a since {_clock(-9)}"
    assert lines[2] == f"Next: suite grant wt-a ends at {_clock(70)}"


def test_two_grants_of_one_worktree_are_one_entry_since_the_first(root):
    _put(root, GRANTS, _grant(root, "wt-a", end=20), _grant(root, "wt-a", start=-1, end=70))
    assert st.status(root, NOW)[0][1] == f"Running: suite grant wt-a since {_clock(-10)}"


def test_a_suite_with_no_start_time_is_still_shown(root, monkeypatch):
    _suite(monkeypatch, ("branch-a", None))
    assert st.status(root, NOW)[0][1] == "Running: suite branch-a since an unknown time"


def test_the_command_exits_1_when_a_source_is_not_read(root, capsys):
    assert st.main(["--repo-root", str(root)]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 3
    (root / QUEUE).unlink()
    assert st.main(["--repo-root", str(root)]) == 1


def test_the_file_runs_as_a_command_and_hands_over_its_exit_code(root):
    (root / QUEUE).unlink()
    p = subprocess.run([sys.executable, str(ROOT / "tools" / "swarm_status.py"), "--repo-root",
                        str(root)], text=True, capture_output=True, timeout=60)
    assert p.returncode == 1 and "NOT READ: decision queue" in p.stdout.splitlines()[0]


def test_importable_as_a_package_module_from_the_repo_root():
    """Its sibling modules resolve there only through the module's own sys.path insert."""
    p = subprocess.run([sys.executable, "-c", "import tools.swarm_status"], cwd=ROOT, text=True,
                       capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr
