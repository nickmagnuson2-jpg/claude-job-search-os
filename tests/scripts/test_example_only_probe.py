"""Tests for tools/example_only_probe.py: open example_only findings across the review ledger."""
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import example_only_probe as eop  # noqa: E402
import finding_write as fw  # noqa: E402


def make_root(tmp_path, rows):
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    fw.ledger_path(tmp_path).write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return tmp_path


def f(fid, eo, disp=None, sev="P2"):
    return {"id": fid, "severity": sev, "location": "tools/x.py:1", "summary": "s",
            "example_only": eo, "disposition": disp}


def test_only_open_example_only_findings_count(tmp_path):
    root = make_root(tmp_path, [
        {"findings": [f("F1", True), f("F2", False), f("F3", True, "fixed")]},
        {"findings": [{"id": "F1", "severity": "P1", "summary": "no flag"}, f("F2", True)]},
    ])
    out = eop.probe(root)
    assert out["open_count"] == 2
    assert [r["addr"] for r in out["open"]] == ["1.F1", "2.F2"]


def test_example_only_must_be_literally_true(tmp_path):
    root = make_root(tmp_path, [{"findings": [f("F1", "yes"), f("F2", 1)]}])
    assert eop.probe(root)["open_count"] == 0


def test_missing_ledger_is_zero(tmp_path):
    assert eop.probe(tmp_path)["open_count"] == 0


def test_cli_json_and_text_exit_zero(tmp_path):
    root = make_root(tmp_path, [{"findings": [f("F1", True)]}])
    tool = REPO_ROOT / "tools" / "example_only_probe.py"
    r = subprocess.run([sys.executable, str(tool), "--repo-root", str(root), "--json"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and json.loads(r.stdout)["open_count"] == 1
    r = subprocess.run([sys.executable, str(tool), "--repo-root", str(root)],
                       capture_output=True, text=True)
    assert r.stdout.splitlines()[0] == "example_only findings open: 1"


def test_standup_collector_runs_the_probe():
    import standup_collect as sc
    argv = sc.commands("2026-01-02")["example_only"]
    assert argv[0] == "tools/example_only_probe.py" and "--json" in argv


def test_standup_skill_names_the_line():
    text = (REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    assert "results.example_only.data" in text


def test_main_in_process_lists_each_row_and_returns_zero(tmp_path, capsys):
    root = make_root(tmp_path, [{"findings": [f("F1", True)]}])
    assert eop.main(["--repo-root", str(root)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "example_only findings open: 1"
    assert len(lines) == 2 and lines[1].endswith("P2 tools/x.py:1")
