"""codex_verify and mutation_check refuse to START after the branch's swarm has ended (brief
122026 S2 Do 5). The reader is swarm_events.ended (test_swarm_events_ends_at.py holds its
table); this file checks that both tools ask it before doing anything, and pass otherwise.
mutation_check cannot mutate itself (SelfMutationRefused), so this test and the hand mutations
recorded with design_checklist.py mutation-record are what measure its check.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import mutation_check as mc  # noqa: E402
import swarm_events as se  # noqa: E402
from tools import codex_verify as cv  # noqa: E402

BRANCH = "feat-end"


def _iso(delta_hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=delta_hours)).isoformat(timespec="seconds")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"],
                 ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    (root / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "a.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "c"], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-qb", BRANCH], cwd=root, check=True)
    return root


def launch_row(root: Path, ends_at: str | None, branch: str = BRANCH) -> None:
    row = {"kind": "launch", "at": _iso(-1), "stem": "122026", "section": "S2", "session": "u",
           "prompt_sha": "ab", "source": "launch", "branch": branch, "prompt_path": "p",
           "brief_path": "b", "rulings": [], "opened": True}
    if ends_at is not None:
        row["ends_at"] = ends_at
    p = se.events_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


CASES = [
    # (name, hours from now to the end, branch on the row, refused). The end is computed inside
    # the test: computed here, at import, it had passed by the time a 49-minute suite ran the row.
    ("ended", -0.5, BRANCH, True),
    ("open", +0.5, BRANCH, False),
    ("no end recorded", None, BRANCH, False),
    ("another branch's swarm", -0.5, "other", False),
]


@pytest.fixture
def no_dispatch(monkeypatch):
    sent = []
    monkeypatch.setattr(cv, "run", lambda *a, **k: sent.append(a) or {"status": "ok"})
    monkeypatch.setattr(cv, "missing_reviewer", lambda model: "")
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_unknown_paths", lambda root, paths: "")
    return sent


@pytest.mark.parametrize("name,ends_in,branch,refused", CASES, ids=[c[0] for c in CASES])
def test_codex_verify_refuses_after_the_end(repo, no_dispatch, capsys, name, ends_in, branch,
                                            refused):
    launch_row(repo, None if ends_in is None else _iso(ends_in), branch)
    rc = cv.main(["--target", "t", "--repo-root", str(repo), "--model", "codex"])
    err = capsys.readouterr().err
    if refused:
        assert rc == cv.SWARM_ENDED_RC and no_dispatch == []
        assert "swarm 122026" in err and "add-next" in err
    else:
        assert rc == 0 and len(no_dispatch) == 1


@pytest.mark.parametrize("name,ends_in,branch,refused", CASES, ids=[c[0] for c in CASES])
def test_mutation_check_refuses_after_the_end(repo, monkeypatch, capsys, name, ends_in, branch,
                                              refused):
    launch_row(repo, None if ends_in is None else _iso(ends_in), branch)
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    # A sentinel one step past the check: reaching it means the run would have started.
    reached = []
    monkeypatch.setattr(mc, "_under_root", lambda t: reached.append(t) or (_ for _ in ()).throw(
        SystemExit(99)))
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "a.py", "--isolation"])
    if refused:
        assert mc.main() == 1
        out = json.loads(capsys.readouterr().out)
        assert out["code"] == "swarm_ended" and "122026" in out["message"]
        assert reached == []
    else:
        with pytest.raises(SystemExit) as e:
            mc.main()
        assert e.value.code == 99 and reached


def test_mutation_check_reads_the_end_before_the_worktree_dispatch(repo, monkeypatch, capsys):
    launch_row(repo, _iso(-0.5))
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: pytest.fail("dispatched"))
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "a.py", "--in-worktree"])
    assert mc.main() == 1
    assert json.loads(capsys.readouterr().out)["code"] == "swarm_ended"
