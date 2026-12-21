"""tools/brief_write.py set-field Organizer: the handover's brief change refuses while the
outgoing org wrote no lesson row and no none row since its takeover (swarm 122026 S4, P5).

The check is open_successor.handover_problems, imported; this file runs the same red table as
test_open_successor.py through brief_write's entry point and proves the brief is untouched on
every refusal.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools"))
sys.path.insert(0, str(HERE))
import launch_swarm as ls  # noqa: E402
import test_open_successor as t  # noqa: E402  (the one table and its setups, imported)
from test_launch_swarm import filled_template  # noqa: E402

ORG = t.ORG


@pytest.fixture
def bw(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(ls, "LEDGER_ROOT", tmp_path)
    return importlib.import_module("brief_write")


@pytest.fixture
def brief(tmp_path):
    d = tmp_path / "output" / "swarm-122026"
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")
    (tmp_path / ".git").mkdir()
    p = d / "brief.md"
    p.write_text(filled_template().replace("Organizer: **proj-org**", f"Organizer: **{ORG}**", 1))
    return p


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def set_org(bw, capsys, brief, value):
    code = bw.main(["set-field", str(brief), "Organizer", value])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.mark.parametrize("setup,refused", t.TABLE, ids=[s.__name__[2:] for s, _ in t.TABLE])
def test_handover_table_through_brief_write(bw, brief, capsys, tmp_path, setup, refused):
    setup(tmp_path)
    before = sha(brief)
    code, out = set_org(bw, capsys, brief, "proj-org-122026b")
    if refused:
        assert code == 1 and out["code"] == "handover_refused", out
        assert sha(brief) == before
    else:
        assert code == 0, out
        assert ls.parse_brief(brief.read_text()).org == "proj-org-122026b"


@t.needs_none
def test_a_none_row_lets_the_organizer_change_go(bw, brief, capsys, tmp_path):
    t.takeover(tmp_path, ORG)
    t.lesson(tmp_path, f"{ORG}-4c791f", t.AFTER, kind="none", text="no lesson: a 20 minute tenure, one dispatch")
    assert set_org(bw, capsys, brief, "proj-org-122026b")[0] == 0


def test_the_refusal_carries_every_reason_and_both_commands(bw, brief, capsys, tmp_path):
    t.takeover(tmp_path, ORG)
    code, out = set_org(bw, capsys, brief, "proj-org-122026b")
    assert code == 1
    assert out["reasons"] == t.check(tmp_path)
    assert sum("swarm_lessons_write.py add" in r for r in out["reasons"]) == 2


def test_setting_the_same_organizer_is_no_handover(bw, brief, capsys, tmp_path):
    code, out = set_org(bw, capsys, brief, f"  {ORG}  ")
    assert code == 0, out


def test_other_fields_are_not_checked(bw, brief, capsys, tmp_path):
    code = bw.main(["set-field", str(brief), "Standby org", "proj-standby-2"])
    assert code == 0, capsys.readouterr().out


def test_a_brief_outside_a_swarm_folder_refuses_the_handover(bw, capsys, tmp_path):
    d = tmp_path / "output" / "notes"
    d.mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    p = d / "brief.md"
    p.write_text(filled_template())
    before = sha(p)
    code, out = set_org(bw, capsys, p, "proj-org-2")
    assert code == 1 and out["code"] == "handover_refused"
    assert "is not a swarm stem" in out["message"]
    assert sha(p) == before


def test_a_value_refusal_still_comes_first(bw, brief, capsys, tmp_path):
    """A bad Organizer value is refused for its value, before any handover check."""
    code, out = set_org(bw, capsys, brief, "a**b")
    assert code == 1 and out["code"] == "bad_value"


@pytest.mark.parametrize("session,refused", [(f"{ORG}-4c791f", True), (f"{ORG}-2-abc123", False)])
def test_a_successor_organizer_hands_over_only_on_its_own_row(bw, brief, capsys, tmp_path, session, refused):
    """The brief names the successor (no takeover event); its predecessor's row does not count."""
    brief.write_text(brief.read_text().replace(f"Organizer: **{ORG}**", f"Organizer: **{ORG}-2**", 1))
    t.launch(tmp_path); t.lesson(tmp_path, session, t.AFTER)
    before = sha(brief)
    code, out = set_org(bw, capsys, brief, "proj-org-122026-3")
    assert (code == 1) is refused, out
    if refused:
        assert out["code"] == "handover_refused" and sha(brief) == before


def test_a_brief_in_a_linked_worktree_reads_the_main_checkout(bw, capsys, tmp_path):
    """Codex r1 F1: the takeover and the lesson are in the main checkout only."""
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    t.takeover(main, ORG); t.lesson(main, f"{ORG}-4c791f", t.AFTER)
    wt = t.linked_worktree(main)
    d = wt / "output" / "swarm-122026"
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    (wt / "data" / "workstreams").mkdir(parents=True)
    (wt / "data" / "workstreams" / "filled.md").write_text("# filled\n")
    p = d / "brief.md"
    p.write_text(filled_template().replace("Organizer: **proj-org**", f"Organizer: **{ORG}**", 1))
    code, out = set_org(bw, capsys, p, "proj-org-122026b")
    assert code == 0, out
