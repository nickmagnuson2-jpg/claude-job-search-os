"""Three guards inside `networking_write.py log` that no other test pins.

Each is a line the mutation run found removable with every test still green:
the weekday refusal ahead of the write, the --check preview that must not write, and
the failure report when the outreach-log row cannot be written after the entry is saved.
Names, companies and addresses are placeholders.
"""
import json
import os
import subprocess
import sys

import pytest

from conftest import write_fixture, TOOLS_DIR, REPO_ROOT

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402

NETWORKING = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | — | — |

## Interaction Log

### Jane Doe — Acme Corp

"""

OUTREACH = """\
# Outreach Log

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-06-18 | follow-up | email | Jane Doe | Acme Corp | Re: intro | Sent | none |
"""

DRAFT = "TO: jane@example.com\nSUBJECT: Re: intro\nBODY:\nHi Jane,\n\nThanks for the note.\n\nNick\n"


def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(tmp_path / "captures"))
    monkeypatch.setenv("LESSONS_PATH", str(tmp_path / "lessons.md"))
    write_fixture(tmp_path, "data/networking.md", NETWORKING)
    write_fixture(tmp_path, "data/outreach-log.md", OUTREACH)


def nw(tmp_path, *args):
    r = subprocess.run(
        [sys.executable, str(TOOLS_DIR / "networking_write.py"), "--repo-root", str(tmp_path),
         *args],
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}, cwd=str(REPO_ROOT))
    try:
        return json.loads(r.stdout), r.returncode
    except ValueError:
        return {"status": "error", "code": "no_json", "stderr": r.stderr}, r.returncode or 1


def networking_text(tmp_path):
    return (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def log_args(*extra, direction="in"):
    return ("log", "Jane Doe", "--date", "2026-06-20", "--type", "email",
            "--summary", "Jane replied", "--direction", direction, *extra)


def test_a_followup_with_a_wrong_weekday_is_refused_before_anything_is_written(
        tmp_path, monkeypatch):
    """1/8/2026 is a Thursday. The refusal comes first: after the entry is saved the old
    follow-up is superseded and the todo add's refusal is ignored, so the follow-up would
    be lost silently."""
    setup(tmp_path, monkeypatch)
    before = networking_text(tmp_path)
    out, code = nw(tmp_path, *log_args("--followup", "Check in Fri 1/8/2026"))
    assert code != 0 and out["reason"] == "weekday_mismatch", out
    assert networking_text(tmp_path) == before


def test_check_reports_a_valid_log_and_writes_nothing(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    before = networking_text(tmp_path)
    out, code = nw(tmp_path, *log_args("--no-todo", "--check"))
    assert code == 0 and out["checked"] is True, out
    assert networking_text(tmp_path) == before


def test_an_outreach_row_that_fails_after_the_save_fails_the_log(
        tmp_path, monkeypatch, capsys):
    """The row check passes, the entry is saved, then the row append fails: the log must
    exit non-zero with logged=True, never a quiet success."""
    import networking_write
    setup(tmp_path, monkeypatch)
    cid = dc.capture(DRAFT, skill="follow-up")
    dc.confirm(cid, "unchanged")

    def boom(_cid):
        raise dc.CaptureError("disk full")

    monkeypatch.setattr(dc, "write_outreach_row", boom)
    monkeypatch.setattr(sys, "argv", [
        "networking_write.py", "--repo-root", str(tmp_path),
        *log_args("--no-todo", "--capture", cid, "--artifact", "none", direction="none")])
    with pytest.raises(SystemExit) as exc:
        networking_write.main()
    out = json.loads(capsys.readouterr().out)
    assert exc.value.code != 0 and out["code"] == "outreach_row_failed", out
    assert out["logged"] is True
    assert "Jane replied" in networking_text(tmp_path)
