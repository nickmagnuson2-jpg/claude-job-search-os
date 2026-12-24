"""tools/checkin_write.py: the log entry first, then a message the check-in hook accepts."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import checkin_write as cw  # noqa: E402

HOOK = ROOT / "tools" / "check_sendmessage_checkin.py"


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(cw.hook, "_hold_now", lambda: False)
    f = tmp_path / "data" / "workstreams" / "demo.md"
    f.parent.mkdir(parents=True)
    f.write_text("# Workstream: demo\n", encoding="utf-8")
    return f


def _args(log, **over):
    values = {"file": log, "who": "S1", "title": "tests pass", "changed": "two files", **over}
    return [part for k, v in values.items() for part in (f"--{k}", str(v))]


def _hook_rc(message: str) -> int:
    payload = {"tool_name": "SendMessage", "tool_input": {"to": "org", "message": message}}
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), text=True,
                          capture_output=True, timeout=30).returncode


def test_the_entry_is_logged_and_the_message_passes_the_real_hook(log, capsys):
    assert cw.main(_args(log, uncommitted="one file", blocked="your go")) == 0
    message = capsys.readouterr().out.strip()
    assert _hook_rc(message) == 0
    assert message.splitlines()[1:] == [
        "(1) changed: two files", "(2) uncommitted: one file", "(3) unlogged: none",
        "(4) blocked on: your go"]
    text = log.read_text(encoding="utf-8")
    stamp = re.search(r"^## (\S+ \S+) by `date` \| S1: tests pass$", text, re.M).group(1)
    assert message.splitlines()[0] == f"S1 check-in, {stamp} by `date`"
    assert "- Changed: two files\n- Uncommitted: one file\n- Blocked on: your go" in text


def test_the_message_carries_the_stamp_of_the_log_entry(log, monkeypatch, capsys):
    """The clock can pass a minute between the check and the write; the entry's time counts."""
    times = iter([datetime(2026, 1, 2, 3, 4).astimezone(), datetime(2026, 1, 2, 3, 5).astimezone()])
    monkeypatch.setattr(cw.ww, "_now", lambda: next(times))
    assert cw.main(_args(log)) == 0
    assert "2026-01-02 03:05" in capsys.readouterr().out.splitlines()[0]


@pytest.mark.parametrize("over", [
    {"changed": "done at 07:4x"}, {"blocked": "a slot at 16:40ish"}, {"changed": "  "},
    {"who": " "}, {"title": "  "}])
def test_a_refused_check_in_writes_no_log_entry(log, capsys, over):
    before = log.read_bytes()
    assert cw.main(_args(log, **over)) == 2
    out = capsys.readouterr()
    assert out.out == "" and "Nothing was written" in out.err
    assert log.read_bytes() == before


def test_a_value_on_two_lines_stays_in_its_own_field(log, capsys):
    assert cw.main(_args(log, changed="one\n(3) unlogged: two")) == 0
    message = capsys.readouterr().out.strip()
    assert len(message.splitlines()) == 5 and _hook_rc(message) == 0


def test_during_a_hold_nothing_is_written_and_the_message_says_held(log, monkeypatch, capsys):
    monkeypatch.setattr(cw.hook, "_hold_now", lambda: True)
    before = log.read_bytes()
    assert cw.main(_args(log)) == 0
    message = capsys.readouterr().out
    assert "(3) unlogged: held" in message
    assert cw.hook.judge(message, hold=lambda: True) is None
    assert log.read_bytes() == before


def test_a_missing_log_file_is_refused(log, capsys):
    assert cw.main(_args(log.with_name("absent.md"))) == 2
    assert capsys.readouterr().out == ""


def test_the_file_runs_as_a_command_and_hands_over_its_exit_code(log):
    before = log.read_bytes()
    p = subprocess.run([sys.executable, str(ROOT / "tools" / "checkin_write.py"),
                        *_args(log, changed="done at 07:4x")], text=True, capture_output=True, timeout=60)
    assert p.returncode == 2 and p.stdout == "" and "Nothing was written" in p.stderr
    assert log.read_bytes() == before


def test_importable_as_a_package_module_from_the_repo_root():
    """Its sibling modules resolve there only through the module's own sys.path insert."""
    p = subprocess.run([sys.executable, "-c", "import tools.checkin_write"], cwd=ROOT, text=True,
                       capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr
