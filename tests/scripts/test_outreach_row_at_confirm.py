"""The outreach-log row is written once, when a send is confirmed (owner ruling Q280 a, 2026-12-17).

THE DEFECT (workstream record). Every send was written twice by two
separate skill steps: data/networking.md through networking_write.py, and data/outreach-log.md
through `outreach_status.py --append`. The second step was the one that got skipped (some
confirmed sends have no row) or said Sent before anything was confirmed (the
skills said `--status Drafted`, yet no row says Drafted).

THE RULING. draft_capture.py writes the row, from the networking entry the draft was logged as
(the roster name and that contact's roster company), at the moment the capture is both
confirmed sent and linked to that entry: at `confirm` when the entry was logged first, or at
`networking_write.py log --capture` when the send was confirmed first. The skills no longer
append. The Artifact cell rides in on `log --capture --artifact`, the step that knows it.

Names, companies and subjects are placeholders.
"""
import json
import os
import subprocess
import sys

import pytest

from conftest import write_fixture, TOOLS_DIR, REPO_ROOT

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import outreach_status  # noqa: E402

NETWORKING = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | — | — |
| Lee Roe |  | PM | peer | 2026-01-01 | — | — |

## Interaction Log

### Jane Doe — Acme Corp

### Lee Roe

"""

HEADER = """\
# Outreach Log

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""
OUTREACH = HEADER + "| 2026-06-18 | follow-up | email | Jane Doe | Acme Corp | Re: intro | Replied | none |\n"

DRAFT = "TO: jane@example.com\nSUBJECT: Re: intro\nBODY:\nHi Jane,\n\nThanks for the note.\n\nNick\n"
SUMMARY = "Follow-up #1 — thanks for the reply"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    d = tmp_path / "captures"
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(d))
    monkeypatch.setenv("LESSONS_PATH", str(tmp_path / "lessons.md"))
    write_fixture(tmp_path, "data/networking.md", NETWORKING)
    write_fixture(tmp_path, "data/outreach-log.md", OUTREACH)
    return d


def nw(tmp_path, *args):
    r = subprocess.run(
        [sys.executable, str(TOOLS_DIR / "networking_write.py"), "--repo-root", str(tmp_path),
         *[str(a) for a in args]],
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}, cwd=str(REPO_ROOT))
    try:
        return json.loads(r.stdout), r.returncode
    except ValueError:
        return {"status": "error", "code": "no_json", "stderr": r.stderr}, r.returncode or 1


def log_draft(tmp_path, cid, *extra, name="Jane Doe", artifact="none"):
    args = ["log", name, "--date", "2026-06-20", "--type", "email", "--summary", SUMMARY,
            "--direction", "none", "--capture", cid, "--no-todo"]
    if artifact is not None:
        args += ["--artifact", artifact]
    return nw(tmp_path, *args, *extra)


def rows(tmp_path):
    return outreach_status.log_records((tmp_path / "data/outreach-log.md").read_text(encoding="utf-8"))


def new_rows(tmp_path):
    return [r for r in rows(tmp_path) if r["date"] != "2026-06-18"]


def capture(skill="follow-up", draft=DRAFT):
    return dc.capture(draft, skill=skill)


# --- the row is written at confirm, once, from the roster -------------------------------------

@pytest.mark.parametrize("outcome,body", [("unchanged", None), ("edited", "Hi Jane,\n\nThanks.\n")])
def test_a_confirmed_send_writes_one_row_from_the_roster(tmp_path, outcome, body):
    cid = capture()
    out, code = log_draft(tmp_path, cid, artifact="page:output/acme/BUILD-LOG.md")
    assert code == 0, out
    assert new_rows(tmp_path) == [], "logging a draft writes no row: it is not a send"
    meta = dc.confirm(cid, outcome, sent_text=body,
                      no_lesson="test" if outcome == "edited" else None)
    got = new_rows(tmp_path)
    assert [{k: r[k] for k in (*outreach_status.COLUMNS, "artifact")} for r in got] == [{
        "date": "2026-06-20", "skill": "follow-up", "channel": "email",
        "recipient": "Jane Doe", "company": "Acme Corp", "summary": "Re: intro",
        "status": "Sent", "artifact": "page:output/acme/BUILD-LOG.md"}]
    assert meta["outreach_row"]["pointer"] == f"data/outreach-log.md:{got[0]['_line']}"
    assert dc.read_meta(cid)["outreach_row"] == meta["outreach_row"]


def test_not_sent_writes_no_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    meta = dc.confirm(cid, "not-sent")
    assert new_rows(tmp_path) == [] and "outreach_row" not in meta


def test_a_blank_roster_company_is_a_dash_and_a_blank_subject_is_the_entry_summary(tmp_path):
    cid = capture(draft="TO: lee@example.com\nBODY:\nHi Lee,\n")
    log_draft(tmp_path, cid, name="Lee Roe")
    dc.confirm(cid, "unchanged")
    (r,) = new_rows(tmp_path)
    assert (r["recipient"], r["company"], r["summary"]) == ("Lee Roe", "—", SUMMARY)


def test_a_capture_with_no_skill_is_recorded_as_unrecorded(tmp_path):
    cid = capture(skill="")
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    assert [r["skill"] for r in new_rows(tmp_path)] == ["unrecorded"]


def test_a_forced_reconfirm_writes_no_second_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    dc.confirm(cid, "edited", sent_text="Hi Jane,\n\nThanks!\n", force=True, no_lesson="test")
    assert len(new_rows(tmp_path)) == 1


def test_a_forced_reconfirm_of_a_written_row_needs_no_writable_log(tmp_path):
    """The row is already written, so a re-confirm does not check the log again: a log
    that has since become unreadable does not refuse the correction."""
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    log = tmp_path / "data/outreach-log.md"
    log.unlink()
    log.mkdir()
    out = dc.confirm(cid, "edited", sent_text="Hi Jane,\n\nThanks!\n", force=True,
                     no_lesson="test")
    assert out["outreach_row"]["pointer"].startswith("data/outreach-log.md:")


def test_a_forced_not_sent_rewrites_the_row_to_drafted(tmp_path):
    """Owner ruling Q302 a: a send corrected to not sent no longer counts as a send."""
    import outreach_sends
    cid = capture()
    log_draft(tmp_path, cid)
    first = dc.confirm(cid, "unchanged")
    assert [outreach_sends.row_is_send(r) for r in new_rows(tmp_path)] == [True]
    out = dc.confirm(cid, "not-sent", force=True)
    got = new_rows(tmp_path)
    assert len(got) == 1 and got[0]["status"] == "Drafted"
    assert not outreach_sends.row_is_send(got[0])
    assert out["outreach_row_left"] == first["outreach_row"]["pointer"]
    assert out["outreach_row_status"] == "Drafted"


def test_a_resend_after_a_forced_not_sent_restores_the_same_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    dc.confirm(cid, "not-sent", force=True)
    dc.confirm(cid, "unchanged", force=True)
    got = new_rows(tmp_path)
    assert len(got) == 1 and got[0]["status"] == "Sent"


def test_a_forced_send_after_not_sent_writes_the_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "not-sent")
    dc.confirm(cid, "unchanged", force=True)
    assert len(new_rows(tmp_path)) == 1


def test_an_unlinked_confirm_writes_no_row_until_the_entry_is_logged(tmp_path):
    """The /draft-email multi-round order: the user says what was sent, then the entry is
    logged. The row is written at the log, which is when the send meets its entry."""
    cid = capture()
    meta = dc.confirm(cid, "unchanged")
    assert new_rows(tmp_path) == [] and "outreach_row" not in meta
    out, code = log_draft(tmp_path, cid)
    assert code == 0, out
    assert out["outreach_row"]["pointer"].startswith("data/outreach-log.md:")
    assert [(r["recipient"], r["status"]) for r in new_rows(tmp_path)] == [("Jane Doe", "Sent")]
    assert "email (outbound)" in (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def test_a_link_made_before_the_ruling_writes_no_row(tmp_path):
    """A link with no artifact predates 2026-12-17: its send already had a skill-appended row,
    so confirming it (or re-confirming it with --force) must not add a second."""
    cid = capture()
    dc.link_networking(cid, {"name": "Jane Doe", "date": "2026-06-20", "type": "email",
                             "summary": SUMMARY, "repo_root": str(tmp_path)})
    nw(tmp_path, "log", "Jane Doe", "--date", "2026-06-20", "--type", "email",
       "--summary", SUMMARY, "--direction", "none", "--no-todo")
    meta = dc.confirm(cid, "unchanged")
    assert new_rows(tmp_path) == [] and "outreach_row" not in meta


# --- nothing is recorded when the row could not be written --------------------------------------

def test_recipient_and_company_are_the_roster_cells_read_when_the_draft_is_logged(tmp_path):
    """Q280 a: the row's Recipient and Company equal the roster's, whatever spelling the
    caller typed (the roster lookup is case-insensitive)."""
    cid = capture()
    out, code = log_draft(tmp_path, cid, name="jane doe")
    assert code == 0, out
    link = dc.read_meta(cid)["networking"]
    assert (link["recipient"], link["company"]) == ("Jane Doe", "Acme Corp")
    dc.confirm(cid, "unchanged")
    assert [(r["recipient"], r["company"]) for r in new_rows(tmp_path)] == [
        ("Jane Doe", "Acme Corp")]


def test_a_bad_row_cell_refuses_the_confirm_before_anything_is_written(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    meta = dc.read_meta(cid)
    meta["networking"]["artifact"] = "resume:x.pdf"   # not a canonical type
    dc._write_meta(dc.store_dir() / cid, meta)
    with pytest.raises(dc.CaptureError, match="would be refused"):
        dc.confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened"
    assert "(outbound)" not in (tmp_path / "data/networking.md").read_text(encoding="utf-8")
    assert new_rows(tmp_path) == []


def test_a_log_with_no_artifact_column_refuses_the_confirm(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    (tmp_path / "data/outreach-log.md").write_text(
        "| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| 2026-06-18 | follow-up | email | Jane Doe | Acme Corp | Re: intro | Replied |\n",
        encoding="utf-8")
    with pytest.raises(dc.CaptureError, match="Artifact column"):
        dc.confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened"
    assert "(outbound)" not in (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def test_a_missing_log_is_started_by_the_first_send(tmp_path):
    (tmp_path / "data/outreach-log.md").unlink()
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    assert [r["recipient"] for r in rows(tmp_path)] == ["Jane Doe"]


def test_a_failed_append_is_reported_and_outreach_row_writes_it_once(tmp_path, monkeypatch):
    cid = capture()
    log_draft(tmp_path, cid)
    real = dc._append

    def fail_the_write(link, values, check):
        if check:
            return real(link, values, check)
        raise dc.CaptureError("the log changed")
    monkeypatch.setattr(dc, "_append", fail_the_write)
    meta = dc.confirm(cid, "unchanged")
    assert meta["status"] == "unchanged"
    assert meta["outreach_row"].startswith("ERROR") and "outreach-row" in meta["outreach_row"]
    assert "outreach_row" not in dc.read_meta(cid)
    monkeypatch.undo()
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(tmp_path / "captures"))
    first = dc.write_outreach_row(cid)
    again = dc.write_outreach_row(cid)
    assert first == again and len(new_rows(tmp_path)) == 1


def test_outreach_row_on_a_capture_that_writes_none_returns_none(tmp_path):
    cid = capture()
    assert dc.write_outreach_row(cid) is None
    assert new_rows(tmp_path) == []


# --- the CLI --------------------------------------------------------------------------------------

def run_dc(*args):
    r = subprocess.run([sys.executable, str(TOOLS_DIR / "draft_capture.py"), *args],
                       capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return json.loads(r.stdout), r.returncode


def test_cli_confirm_prints_the_row_pointer(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    out, code = run_dc("confirm", cid, "unchanged")
    assert code == 0 and out["outreach_row"]["pointer"].startswith("data/outreach-log.md:")


def test_cli_outreach_row_subcommand(tmp_path):
    cid = capture()
    out, code = run_dc("outreach-row", cid)
    assert (code, out) == (0, {"status": "ok", "outreach_row": None})


def test_cli_confirm_refuses_when_the_log_cannot_be_read(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    (tmp_path / "data/outreach-log.md").unlink()
    (tmp_path / "data/outreach-log.md").mkdir()   # there, but not a readable file
    out, code = run_dc("confirm", cid, "unchanged")
    assert code == 1 and out["status"] == "error"
    assert dc.read_meta(cid)["status"] == "opened"


def test_cli_confirm_exits_1_when_the_row_failed_after_the_send_was_recorded(
        tmp_path, monkeypatch, capsys):
    """A send recorded without its row is reported as a failure, never a quiet success."""
    cid = capture()
    log_draft(tmp_path, cid)
    real = dc._append
    monkeypatch.setattr(dc, "_append", lambda link, values, check: (
        real(link, values, check) if check else (_ for _ in ()).throw(dc.CaptureError("x"))))
    assert dc.main(["confirm", cid, "unchanged"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error" and out["capture_status"] == "unchanged"
    assert "outreach-row" in out["message"]


# --- networking_write log --capture carries the artifact ------------------------------------------

def test_log_capture_requires_an_artifact(tmp_path):
    cid = capture()
    out, code = log_draft(tmp_path, cid, artifact=None)
    assert code != 0 and out["code"] == "artifact_required"
    assert "networking" not in dc.read_meta(cid)


def test_log_capture_refuses_an_unknown_artifact_type(tmp_path):
    cid = capture()
    out, code = log_draft(tmp_path, cid, artifact="resume:x.pdf")
    assert code != 0 and out["code"] == "invalid_artifact"
    assert "networking" not in dc.read_meta(cid)


def test_artifact_without_capture_is_refused(tmp_path):
    out, code = nw(tmp_path, "log", "Jane Doe", "--date", "2026-06-20", "--type", "email",
                   "--summary", "x", "--direction", "out", "--no-todo", "--artifact", "none")
    assert code != 0 and out["code"] == "artifact_needs_capture"


def test_log_capture_stores_the_artifact_on_the_link(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid, artifact="cv:output/acme/cv.pdf")
    assert dc.read_meta(cid)["networking"]["artifact"] == "cv:output/acme/cv.pdf"


def test_log_of_a_sent_capture_refuses_before_writing_when_the_row_cannot_be_written(tmp_path):
    cid = capture()
    dc.confirm(cid, "unchanged")
    (tmp_path / "data/outreach-log.md").write_text(
        "| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| 2026-06-18 | follow-up | email | Jane Doe | Acme Corp | Re: intro | Replied |\n",
        encoding="utf-8")
    out, code = log_draft(tmp_path, cid)
    assert code != 0 and out["code"] == "outreach_row_refused", out
    assert "networking" not in dc.read_meta(cid)
    assert SUMMARY not in (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def test_log_of_a_plain_draft_does_not_check_the_row(tmp_path):
    """Only a send writes a row, so a draft logs even while the log needs its migration."""
    (tmp_path / "data/outreach-log.md").write_text("| Date | x |\n", encoding="utf-8")
    cid = capture()
    out, code = log_draft(tmp_path, cid)
    assert code == 0, out


def test_a_reconfirm_leaves_a_row_that_moved_on_alone(tmp_path):
    """Only a row this tool set to Drafted is restored to Sent; a Replied row stays."""
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    row = new_rows(tmp_path)[0]
    outreach_status.set_status(tmp_path / "data/outreach-log.md", "Jane Doe", row["date"],
                               "none", "Replied")
    dc.confirm(cid, "unchanged", force=True)
    assert new_rows(tmp_path)[0]["status"] == "Replied"


def test_the_reverted_flag_is_set_by_not_sent_and_cleared_by_a_resend(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    assert "reverted" not in dc.read_meta(cid)["outreach_row"]
    dc.confirm(cid, "not-sent", force=True)
    assert dc.read_meta(cid)["outreach_row"]["reverted"] is True
    dc.confirm(cid, "unchanged", force=True)
    row = dc.read_meta(cid)["outreach_row"]
    assert "reverted" not in row and row["pointer"].startswith("data/outreach-log.md:")


def test_set_row_status_says_why_it_could_not_change_a_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    meta = dc.read_meta(cid)
    assert dc._set_row_status({k: v for k, v in meta.items() if k != "networking"},
                              "Drafted").startswith("ERROR: no link")
    wrong_day = {**meta, "outreach_row": {**meta["outreach_row"], "date": "2020-01-01"}}
    msg = dc._set_row_status(wrong_day, "Drafted")
    assert msg.startswith("ERROR: the outreach-log row could not be set to Drafted")
    assert new_rows(tmp_path)[0]["status"] == "Sent"


def test_a_failed_status_rewrite_is_reported_and_not_marked_reverted(tmp_path, monkeypatch):
    cid = capture()
    log_draft(tmp_path, cid)
    dc.confirm(cid, "unchanged")
    monkeypatch.setattr(dc, "_set_row_status", lambda meta, status: "ERROR: refused")
    out = dc.confirm(cid, "not-sent", force=True)
    assert out["outreach_row_status"] == "ERROR: refused"
    assert "reverted" not in dc.read_meta(cid)["outreach_row"]
