"""Tests for tools/demo_numbers.py: counts come from the repo, failures never read as 0,
and a bad target writes nothing."""
from __future__ import annotations

import json
import plistlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import demo_numbers as dn  # noqa: E402


def _repo(tmp_path: Path, claims: list[dict] | None = None, targets: list[str] | None = None) -> Path:
    (tmp_path / ".claude").mkdir()
    settings = {"hooks": {"PreToolUse": [
        {"matcher": "Write", "hooks": [{"command": "python3 tools/check_alpha.py"},
                                        {"command": "python3 tools/check_beta.py"}]},
        {"matcher": "Bash", "hooks": [
            {"command": "python3 tools/check_hook_multi.py tools/check_alpha.py"}]},
    ]}}
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(settings))
    ld = tmp_path / "tools" / "launchd"
    ld.mkdir(parents=True)
    (ld / "com.example.morning-page.plist").write_bytes(plistlib.dumps(
        {"StartCalendarInterval": [{"Hour": 7, "Minute": 15}, {"Hour": 6, "Minute": 45}]}))
    (ld / "com.example.other.plist").write_bytes(plistlib.dumps(
        {"StartCalendarInterval": [{"Hour": 5, "Minute": 0}]}))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "demo-claims.json").write_text(json.dumps(
        {"targets": targets or [], "claims": claims or []}))
    return tmp_path


def test_count_checks_counts_distinct_scripts(tmp_path):
    assert dn.count_checks(_repo(tmp_path)) == 2


def test_launchd_count_and_earliest_morning_time(tmp_path):
    assert dn.launchd_jobs(_repo(tmp_path)) == (2, "6:45 AM")


def test_unreadable_source_is_unknown_not_zero(tmp_path, monkeypatch):
    repo = _repo(tmp_path)

    def boom(*_a, **_k):
        raise RuntimeError("tool exit 2")
    monkeypatch.setattr(dn, "run_json", boom)
    lines, ok = dn.collect(repo, dn.dt.date(2026, 1, 1), [])
    text = "\n".join(lines)
    assert ok is False
    assert "unknown (RuntimeError: tool exit 2)" in text


def test_missing_source_and_stale_are_flagged(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    (repo / "here.md").write_text("x")
    monkeypatch.setattr(dn, "run_json", lambda *_a, **_k: {
        "totals": {"touches": 1, "response_rate": 0, "distinct_companies": 1},
        "conversations_and_interviews": {"30d": 0, "90d": 0}})
    claims = [
        {"key": "old", "say": "s", "source": "here.md", "measured": "2025-01-01"},
        {"key": "gone", "say": "s", "source": "missing.md", "measured": "2026-01-01"},
    ]
    lines, ok = dn.collect(repo, dn.dt.date(2026, 1, 2), claims)
    text = "\n".join(lines)
    assert ok is False
    assert "| old |" in text and "STALE" in text.split("| old |")[1].split("\n")[0]
    gone_row = text.split("| gone |")[1].split("\n")[0]
    assert "MISSING SOURCE" in gone_row and "STALE" not in gone_row


def test_write_refuses_all_when_one_target_lacks_markers(tmp_path, monkeypatch):
    good = "a\n" + dn.START + "\nold\n" + dn.END + "\nb\n"
    repo = _repo(tmp_path, targets=["good.md", "bad.md"])
    (repo / "good.md").write_text(good)
    (repo / "bad.md").write_text("no markers")
    monkeypatch.setattr(dn, "collect", lambda *_a: (["NEW"], True))
    assert dn.main(["--repo-root", str(repo), "--write"]) == 2
    assert (repo / "good.md").read_text() == good


def test_write_replaces_only_the_block(tmp_path, monkeypatch):
    repo = _repo(tmp_path, targets=["good.md"])
    (repo / "good.md").write_text("top\n" + dn.START + "\nold\n" + dn.END + "\nbottom\n")
    monkeypatch.setattr(dn, "collect", lambda *_a: (["NEW"], True))
    assert dn.main(["--repo-root", str(repo), "--write"]) == 0
    out = (repo / "good.md").read_text()
    assert out == "top\n" + dn.START + "\nNEW\n" + dn.END + "\nbottom\n"


def _fake_metrics(*_a, **_k):
    return {"totals": {"touches": 12, "response_rate": 50.0, "distinct_companies": 7},
            "conversations_and_interviews": {"30d": 4, "90d": 9}}


def test_every_live_row_carries_its_value(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr(dn, "run_json", _fake_metrics)
    lines, ok = dn.collect(repo, dn.dt.date(2026, 1, 1), [])
    text = "\n".join(lines)
    assert ok is True
    assert "distinct PreToolUse check scripts) | 2 |" in text
    assert "| 2 scheduled jobs; morning page first runs at 6:45 AM |" in text
    assert "| 12 outreach messages logged, 50.0% got a reply, 7 companies |" in text
    assert "| 4 conversations and interviews in 30 days, 9 in 90 |" in text
    assert "| none | no claims in `data/demo-claims.json` | | |" in text


def test_present_fresh_source_has_no_flags(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    (repo / "here.md").write_text("x")
    monkeypatch.setattr(dn, "run_json", _fake_metrics)
    lines, ok = dn.collect(repo, dn.dt.date(2026, 1, 2),
                           [{"key": "fresh", "say": "s", "source": "here.md", "measured": "2026-01-01"}])
    row = "\n".join(lines).split("| fresh |")[1].split("\n")[0]
    assert ok is True and "MISSING" not in row and "STALE" not in row and "| 1 days |" in row
    assert "| none |" not in "\n".join(lines)


def test_single_dict_calendar_interval(tmp_path):
    repo = _repo(tmp_path)
    p = repo / "tools" / "launchd" / "com.example.morning-page.plist"
    p.write_bytes(plistlib.dumps({"StartCalendarInterval": {"Hour": 13, "Minute": 5}}))
    assert dn.launchd_jobs(repo) == (2, "1:05 PM")


def test_morning_time_unknown_without_morning_job(tmp_path):
    repo = _repo(tmp_path)
    (repo / "tools" / "launchd" / "com.example.morning-page.plist").unlink()
    assert dn.launchd_jobs(repo) == (1, None)


def test_run_json_parses_tool_output_and_rejects_failure(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "ok_tool.py").write_text("import json; print(json.dumps({'a': 1}))")
    (tools / "bad_tool.py").write_text("import sys; sys.exit(3)")
    (tools / "silent_tool.py").write_text("pass")
    assert dn.run_json(tmp_path, "ok_tool.py") == {"a": 1}
    for name in ("bad_tool.py", "silent_tool.py"):
        try:
            dn.run_json(tmp_path, name)
        except RuntimeError:
            continue
        raise AssertionError(f"{name} should raise")


def test_load_claims_missing_file_is_empty(tmp_path):
    assert dn.load_claims(tmp_path) == {"targets": [], "claims": []}


def test_print_mode_exit_codes(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    monkeypatch.setattr(dn, "collect", lambda *_a: (["BLOCK"], True))
    assert dn.main(["--repo-root", str(repo)]) == 0
    assert "BLOCK" in capsys.readouterr().out
    monkeypatch.setattr(dn, "collect", lambda *_a: (["BLOCK"], False))
    assert dn.main(["--repo-root", str(repo)]) == 1


def test_write_with_no_targets_is_error(tmp_path, monkeypatch):
    repo = _repo(tmp_path, targets=[])
    monkeypatch.setattr(dn, "collect", lambda *_a: (["X"], True))
    assert dn.main(["--repo-root", str(repo), "--write"]) == 2


def test_write_returns_1_when_a_source_failed(tmp_path, monkeypatch):
    repo = _repo(tmp_path, targets=["good.md"])
    (repo / "good.md").write_text(dn.START + "\n" + dn.END)
    monkeypatch.setattr(dn, "collect", lambda *_a: (["X"], False))
    assert dn.main(["--repo-root", str(repo), "--write"]) == 1


def test_morning_job_without_schedule_is_unknown(tmp_path):
    repo = _repo(tmp_path)
    (repo / "tools" / "launchd" / "com.example.morning-page.plist").write_bytes(plistlib.dumps({}))
    assert dn.launchd_jobs(repo) == (2, None)


def test_write_messages_name_the_file(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path, targets=["good.md"])
    (repo / "good.md").write_text(dn.START + "\n" + dn.END)
    monkeypatch.setattr(dn, "collect", lambda *_a: (["X"], True))
    dn.main(["--repo-root", str(repo), "--write"])
    assert "wrote " in capsys.readouterr().out
    (repo / "good.md").write_text("no markers")
    dn.main(["--repo-root", str(repo), "--write"])
    assert "Nothing written" in capsys.readouterr().err
    dn.main(["--repo-root", str(repo), "--write", "--target", "absent.md"])
    assert "Nothing written" in capsys.readouterr().err
    empty = tmp_path / "empty"
    empty.mkdir()
    dn.main(["--repo-root", str(empty), "--write"])
    assert "no targets" in capsys.readouterr().err
