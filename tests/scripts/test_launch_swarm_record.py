"""tools/launch_swarm.py main(): a launch from a swarm folder is written to the launch ledger
swarm_retro reads, and a brief outside one writes nothing (the retro-1204 mutation survivor
'if key:' at main). Helpers come from tests/scripts/test_launch_swarm.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_launch_swarm as T  # noqa: E402

ls = T.ls
LEDGER = Path("output") / "swarm-launches.jsonl"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(ls, "retro_problems", lambda brief, root: [])
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    monkeypatch.setattr(ls.time, "sleep", lambda s: None)


def _folder(tmp_path, name):
    d = tmp_path / "output" / name
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")
    return d


def test_a_launch_from_a_swarm_folder_is_recorded(tmp_path):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    rows = [json.loads(x) for x in (tmp_path / LEDGER).read_text().splitlines()]
    assert [(r["stem"], r["via"]) for r in rows] == [("010126", "launch_swarm")]


def test_a_brief_outside_a_swarm_folder_records_nothing(tmp_path):
    d = _folder(tmp_path, "plain")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert not (tmp_path / LEDGER).exists()


def test_a_dry_run_records_nothing(tmp_path):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_path)]) == 0
    assert not (tmp_path / LEDGER).exists()
