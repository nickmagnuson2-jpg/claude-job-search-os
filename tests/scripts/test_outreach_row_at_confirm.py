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
import itertools
import json
import os
import subprocess
import sys

import pytest

from frozen_clock import today_at_local_noon  # noqa: F401  (autouse: sets TODAY)
from conftest import write_fixture, TOOLS_DIR, REPO_ROOT
from sent_support import FakeGmail, FakeTty, gmail_message

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import networking_write as nwmod  # noqa: E402
import outreach_status  # noqa: E402
import sent_artifact_check  # noqa: E402
import sent_check  # noqa: E402

# A draft-time entry is dated the day its draft opens (G77 a); a send is proven by a Gmail
# Sent match on the roster Email stored in the entry's marker (G73, G74).
TODAY = None      # set for each test by today_at_local_noon
ROSTER = "jane@example.com"
_ids = itertools.count(1)

NETWORKING = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | — | jane@example.com |
| Lee Roe |  | PM | peer | 2026-01-01 | — | lee@example.com |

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

SUMMARY = "Follow-up #1 — thanks for the reply"
DRAFT = (f"CONTACT: Jane Doe\nSUMMARY: {SUMMARY}\nCHANNEL: email\nTO: {ROSTER}\n"
         "SUBJECT: Re: intro\nBODY:\nHi Jane,\n\nThanks for the note.\n\nNick\n")
BODY = "Hi Jane,\n\nThanks for the note.\n\nNick"


@pytest.fixture(autouse=True)
def no_live_gmail_or_tty(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("test reached sent_artifact_check.connect")
    monkeypatch.setattr(sent_artifact_check, "connect", boom)
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")),
                        raising=False)


def confirm(cid, outcome, **kw):
    """confirm with a fake Gmail Sent holding a new message to the contact each call (a
    retracted proof's message id cannot prove a send again)."""
    meta = dc.read_meta(cid)
    to = meta.get("to") or ROSTER
    kw.setdefault("service", FakeGmail([gmail_message(f"m{next(_ids)}", to,
                                                      subject=meta.get("subject") or "")]))
    return dc.confirm(cid, outcome, **kw)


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


def log_draft(tmp_path, cid, *extra, name="Jane Doe", artifact="none", body=BODY):
    args = ["log", name, "--date", TODAY, "--type", "email", "--summary", SUMMARY,
            "--content", body, "--direction", "none", "--capture", cid, "--no-todo"]
    if artifact is not None:
        args += ["--artifact", artifact]
    return nw(tmp_path, *args, *extra)


def rows(tmp_path):
    return outreach_status.log_records((tmp_path / "data/outreach-log.md").read_text(encoding="utf-8"))


def new_rows(tmp_path):
    return [r for r in rows(tmp_path) if r["date"] != "2026-06-18"]


def capture(skill="follow-up", draft=DRAFT, contact="Jane Doe", to=ROSTER):
    return dc.capture(draft, skill=skill, contact=contact, channel="email", mode="compose",
                      cc="", to=to)


# --- the row is written at confirm, once, from the roster -------------------------------------

@pytest.mark.parametrize("outcome,body", [("unchanged", None), ("edited", "Hi Jane,\n\nThanks.\n")])
def test_a_confirmed_send_writes_one_row_from_the_roster(tmp_path, outcome, body):
    cid = capture()
    out, code = log_draft(tmp_path, cid, artifact="page:output/acme/BUILD-LOG.md")
    assert code == 0, out
    assert new_rows(tmp_path) == [], "logging a draft writes no row: it is not a send"
    meta = confirm(cid, outcome, sent_text=body,
                      no_lesson="test" if outcome == "edited" else None)
    got = new_rows(tmp_path)
    assert [{k: r[k] for k in (*outreach_status.COLUMNS, "artifact")} for r in got] == [{
        "date": TODAY, "skill": "follow-up", "channel": "email",
        "recipient": "Jane Doe", "company": "Acme Corp", "summary": "Re: intro",
        "status": "Sent", "artifact": "page:output/acme/BUILD-LOG.md"}]
    assert meta["outreach_row"]["pointer"] == f"data/outreach-log.md:{got[0]['_line']}"
    assert dc.read_meta(cid)["outreach_row"] == meta["outreach_row"]


def test_not_sent_writes_no_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    meta = confirm(cid, "not-sent")
    assert new_rows(tmp_path) == [] and "outreach_row" not in meta


def test_a_blank_roster_company_is_a_dash_and_a_blank_subject_is_the_entry_summary(tmp_path):
    cid = capture(draft=f"CONTACT: Lee Roe\nSUMMARY: {SUMMARY}\nCHANNEL: email\n"
                        "TO: lee@example.com\nBODY:\nHi Lee,\n",
                  contact="Lee Roe", to="lee@example.com")
    log_draft(tmp_path, cid, name="Lee Roe", body="Hi Lee,")
    confirm(cid, "unchanged")
    (r,) = new_rows(tmp_path)
    assert (r["recipient"], r["company"], r["summary"]) == ("Lee Roe", "—", SUMMARY)


def test_a_capture_with_no_skill_is_recorded_as_unrecorded(tmp_path):
    cid = capture(skill="")
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    assert [r["skill"] for r in new_rows(tmp_path)] == ["unrecorded"]


def test_a_forced_reconfirm_writes_no_second_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    confirm(cid, "edited", sent_text="Hi Jane,\n\nThanks!\n", force=True, no_lesson="test")
    assert len(new_rows(tmp_path)) == 1


def test_a_forced_reconfirm_of_a_written_row_needs_no_writable_log(tmp_path):
    """The row is already written, so a re-confirm does not check the log again: a log
    that has since become unreadable does not refuse the correction."""
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    log = tmp_path / "data/outreach-log.md"
    log.unlink()
    log.mkdir()
    out = confirm(cid, "edited", sent_text="Hi Jane,\n\nThanks!\n", force=True,
                     no_lesson="test")
    assert out["outreach_row"]["pointer"].startswith("data/outreach-log.md:")


def test_a_forced_not_sent_rewrites_the_row_to_drafted(tmp_path):
    """Owner ruling Q302 a: a send corrected to not sent no longer counts as a send."""
    import outreach_sends
    cid = capture()
    log_draft(tmp_path, cid)
    first = confirm(cid, "unchanged")
    assert [outreach_sends.row_is_send(r) for r in new_rows(tmp_path)] == [True]
    out = confirm(cid, "not-sent", force=True)
    got = new_rows(tmp_path)
    assert len(got) == 1 and got[0]["status"] == "Drafted"
    assert not outreach_sends.row_is_send(got[0])
    assert out["outreach_row_left"] == first["outreach_row"]["pointer"]
    assert out["outreach_row_status"] == "Drafted"


def test_a_resend_after_a_forced_not_sent_restores_the_same_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    confirm(cid, "not-sent", force=True)
    confirm(cid, "unchanged", force=True)
    got = new_rows(tmp_path)
    assert len(got) == 1 and got[0]["status"] == "Sent"


def test_a_forced_send_after_not_sent_writes_the_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "not-sent")
    confirm(cid, "unchanged", force=True)
    assert len(new_rows(tmp_path)) == 1


def test_an_unlinked_confirm_writes_no_row_and_the_late_log_is_plain_until_proven(tmp_path):
    """The confirm-first order (open_draft.py --log after a confirm). Retired: the row written
    at the log. A log supplies no proof (G73), so the entry is written plain and no row is
    written; the confirm repeated with --force, with a Gmail match, marks it and writes the
    row, once."""
    cid = capture()
    meta = confirm(cid, "unchanged")
    assert new_rows(tmp_path) == [] and "outreach_row" not in meta
    out, code = log_draft(tmp_path, cid)
    assert code == 0, out
    assert "outreach_row" not in out and new_rows(tmp_path) == []
    assert "email (outbound)" not in (tmp_path / "data/networking.md").read_text(encoding="utf-8")
    meta = confirm(cid, "unchanged", force=True)
    assert meta["outreach_row"]["pointer"].startswith("data/outreach-log.md:")
    assert [(r["recipient"], r["status"]) for r in new_rows(tmp_path)] == [("Jane Doe", "Sent")]
    assert "email (outbound)" in (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def test_a_link_made_before_the_ruling_writes_no_row(tmp_path):
    """A link with no artifact predates 2026-12-17: its send already had a skill-appended row,
    so confirming it (or re-confirming it with --force) must not add a second."""
    cid = capture()
    dc.link_networking(cid, {"name": "Jane Doe", "date": TODAY, "type": "email",
                             "summary": SUMMARY, "repo_root": str(tmp_path)})
    # the entry the old flow had written, by hand: no capture marker, so no stored address
    p = tmp_path / "data/networking.md"
    heading = "### Jane Doe — Acme Corp\n\n"
    p.write_text(p.read_text(encoding="utf-8").replace(
        heading, heading + f"#### {TODAY} | email | {SUMMARY}\n\n**Follow-up:** —\n\n", 1),
        encoding="utf-8")
    meta = confirm(cid, "unchanged", tty=FakeTty(f"SENT Jane Doe {TODAY}"))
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
    confirm(cid, "unchanged")
    assert [(r["recipient"], r["company"]) for r in new_rows(tmp_path)] == [
        ("Jane Doe", "Acme Corp")]


def test_a_bad_row_cell_refuses_the_confirm_before_anything_is_written(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    meta = dc.read_meta(cid)
    meta["networking"]["artifact"] = "resume:x.pdf"   # not a canonical type
    dc._write_meta(dc.store_dir() / cid, meta)
    with pytest.raises(dc.CaptureError, match="would be refused"):
        confirm(cid, "unchanged")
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
        confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened"
    assert "(outbound)" not in (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def test_a_missing_log_is_started_by_the_first_send(tmp_path):
    (tmp_path / "data/outreach-log.md").unlink()
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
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
    meta = confirm(cid, "unchanged")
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


def _gmail_answers(monkeypatch, cid):
    """The confirm command in process, with the Gmail service it would build replaced by a fake
    holding the sent message (a subprocess would reach tools/gmail_token.json)."""
    to = dc.read_meta(cid).get("to") or ROSTER
    monkeypatch.setattr(sent_check, "default_service", lambda: FakeGmail(
        [gmail_message("cli1", to, subject=dc.read_meta(cid).get("subject") or "")]))


def test_cli_confirm_prints_the_row_pointer(tmp_path, monkeypatch, capsys):
    cid = capture()
    log_draft(tmp_path, cid)
    _gmail_answers(monkeypatch, cid)
    assert dc.main(["confirm", cid, "unchanged"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["outreach_row"]["pointer"].startswith("data/outreach-log.md:")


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
    _gmail_answers(monkeypatch, cid)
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
    out, code = nw(tmp_path, "log", "Jane Doe", "--date", TODAY, "--type", "email",
                   "--summary", "x", "--direction", "out", "--no-todo", "--artifact", "none")
    assert code != 0 and out["code"] == "artifact_needs_capture"


def test_log_capture_stores_the_artifact_on_the_link(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid, artifact="cv:output/acme/cv.pdf")
    assert dc.read_meta(cid)["networking"]["artifact"] == "cv:output/acme/cv.pdf"


def test_confirm_of_a_logged_draft_refuses_before_recording_when_the_row_cannot_be_written(
        tmp_path):
    """The row check moved from the log to the confirm: a log that cannot take the row refuses
    the confirm before the send is recorded, so the entry stays plain and the capture opened."""
    cid = capture()
    log_draft(tmp_path, cid)
    (tmp_path / "data/outreach-log.md").write_text(
        "| Date | Skill | Channel | Recipient | Company | Subject | Status |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| 2026-06-18 | follow-up | email | Jane Doe | Acme Corp | Re: intro | Replied |\n",
        encoding="utf-8")
    with pytest.raises(dc.CaptureError, match="outreach-log row would be refused"):
        confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened"
    assert "(outbound)" not in (tmp_path / "data/networking.md").read_text(encoding="utf-8")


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
    confirm(cid, "unchanged")
    row = new_rows(tmp_path)[0]
    outreach_status.set_status(tmp_path / "data/outreach-log.md", "Jane Doe", row["date"],
                               "none", "Replied")
    confirm(cid, "unchanged", force=True)
    assert new_rows(tmp_path)[0]["status"] == "Replied"


def _set_row(tmp_path, status):
    row = new_rows(tmp_path)[0]
    code, out = outreach_status.set_status(tmp_path / "data/outreach-log.md", "Jane Doe",
                                           row["date"], None, status)
    assert code == 0, out


@pytest.mark.parametrize("artifact", ["none", "page:output/acme/BUILD-LOG.md"])
@pytest.mark.parametrize("later", ["Replied", "Bounced", "No reply"])
def test_a_resend_after_a_forced_not_sent_leaves_a_row_that_moved_on_alone(
        tmp_path, later, artifact):
    cid = capture()
    log_draft(tmp_path, cid, artifact=artifact)
    confirm(cid, "unchanged")
    confirm(cid, "not-sent", force=True)
    _set_row(tmp_path, later)
    out = confirm(cid, "unchanged", force=True)
    assert new_rows(tmp_path)[0]["status"] == later
    assert "reverted" not in out["outreach_row"]
    assert "reverted" not in dc.read_meta(cid)["outreach_row"]


@pytest.mark.parametrize("artifact", ["none", "page:output/acme/BUILD-LOG.md"])
@pytest.mark.parametrize("later", ["Replied", "Bounced", "No reply"])
def test_a_forced_not_sent_leaves_a_row_that_moved_on_alone_and_says_so(
        tmp_path, capsys, later, artifact):
    cid = capture()
    log_draft(tmp_path, cid, artifact=artifact)
    confirm(cid, "unchanged")
    _set_row(tmp_path, later)
    assert dc.main(["confirm", cid, "not-sent", "--force"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert f"the outreach-log row says {later}, so it was left alone" in out["message"]
    assert out["capture_status"] == "not-sent"
    assert new_rows(tmp_path)[0]["status"] == later
    assert "reverted" not in dc.read_meta(cid)["outreach_row"]


@pytest.mark.parametrize("later", ["Delivered", "Drafted"])
def test_a_forced_not_sent_sets_an_open_row_to_drafted(tmp_path, later):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    _set_row(tmp_path, later)
    assert confirm(cid, "not-sent", force=True)["outreach_row_status"] == "Drafted"
    assert new_rows(tmp_path)[0]["status"] == "Drafted"


def test_the_reverted_flag_is_set_by_not_sent_and_cleared_by_a_resend(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    assert "reverted" not in dc.read_meta(cid)["outreach_row"]
    confirm(cid, "not-sent", force=True)
    assert dc.read_meta(cid)["outreach_row"]["reverted"] is True
    confirm(cid, "unchanged", force=True)
    row = dc.read_meta(cid)["outreach_row"]
    assert "reverted" not in row and row["pointer"].startswith("data/outreach-log.md:")


def test_set_row_status_says_why_it_could_not_change_a_row(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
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
    confirm(cid, "unchanged")
    monkeypatch.setattr(dc, "_set_row_status", lambda meta, status: "ERROR: refused")
    out = confirm(cid, "not-sent", force=True)
    assert out["outreach_row_status"] == "ERROR: refused"
    assert "reverted" not in dc.read_meta(cid)["outreach_row"]


@pytest.mark.parametrize("artifact", [
    "none", "page:output/acme/BUILD-LOG.md", "cv:output/acme/cv.pdf",
    "demo:https://example.com/demo", "note:a:b"])
def test_a_forced_not_sent_reaches_the_row_whatever_its_artifact_cell(tmp_path, artifact):
    """set_status matches the type of the Artifact cell. It was given the whole cell, so only
    a row whose cell is its own type (`none`) stopped saying Sent."""
    cid = capture()
    log_draft(tmp_path, cid, artifact=artifact)
    confirm(cid, "unchanged")
    assert [r["status"] for r in new_rows(tmp_path)] == ["Sent"]
    out = confirm(cid, "not-sent", force=True)
    assert out["outreach_row_status"] == "Drafted"
    assert [(r["status"], r["artifact"]) for r in new_rows(tmp_path)] == [("Drafted", artifact)]
    confirm(cid, "unchanged", force=True)
    assert [r["status"] for r in new_rows(tmp_path)] == ["Sent"]


def test_cli_not_sent_exits_1_while_the_row_still_says_sent_and_a_rerun_finishes(
        tmp_path, monkeypatch, capsys):
    cid = capture()
    log_draft(tmp_path, cid, artifact="page:output/acme/BUILD-LOG.md")
    confirm(cid, "unchanged")
    real = outreach_status.set_status
    monkeypatch.setattr(outreach_status, "set_status",
                        lambda *a: (2, {"ok": False, "reason": "refused by test"}))
    assert dc.main(["confirm", cid, "not-sent", "--force"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error" and out["capture_status"] == "not-sent"
    assert "refused by test" in out["message"]
    assert f"confirm {cid} not-sent --force" in out["message"]
    assert new_rows(tmp_path)[0]["status"] == "Sent"
    monkeypatch.setattr(outreach_status, "set_status", real)
    assert dc.main(["confirm", cid, "not-sent", "--force"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "not-sent"
    assert new_rows(tmp_path)[0]["status"] == "Drafted"


def test_cli_resend_exits_1_while_the_row_still_says_drafted(tmp_path, monkeypatch, capsys):
    """The other direction: the send is recorded again but its row could not go back to Sent."""
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    confirm(cid, "not-sent", force=True)
    monkeypatch.setattr(dc, "_set_row_status", lambda meta, status: "ERROR: refused by test")
    monkeypatch.setattr(sent_check, "default_service", lambda: FakeGmail(
        [gmail_message(f"m{next(_ids)}", ROSTER, subject="Re: intro")]))
    assert dc.main(["confirm", cid, "unchanged", "--force"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error" and out["capture_status"] == "unchanged"
    assert "refused by test" in out["message"] and "outreach-row" in out["message"]
    assert dc.read_meta(cid)["outreach_row"]["reverted"] is True


def test_cli_not_sent_of_a_never_sent_draft_is_ok(tmp_path, capsys):
    cid = capture()
    log_draft(tmp_path, cid, artifact="page:output/acme/BUILD-LOG.md")
    assert dc.main(["confirm", cid, "not-sent"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "not-sent"
    assert new_rows(tmp_path) == []


# --- proof of a send: survivors in _record_networking, _set_row_status and main -------------------

from sent_support import FakeGmail as _FG, gmail_message as _gm  # noqa: E402


def _net_text(tmp_path):
    return (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def test_an_edited_send_with_an_explicit_id_is_proven_whatever_its_subject(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    svc = _FG([_gm("mX1", ROSTER, subject="Totally different")])
    out = dc.confirm(cid, "edited", sent_text="Hi Jane,\n\nThanks!\n", no_lesson="test",
                     sent_message_id="mX1", service=svc)
    assert out["status"] == "edited"
    assert "sent-proof: gmail mX1" in _net_text(tmp_path)


def test_an_unchanged_send_with_a_different_subject_is_refused_and_records_nothing(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    svc = _FG([_gm("mX2", ROSTER, subject="Totally different")])
    with pytest.raises(dc.CaptureError) as exc:
        dc.confirm(cid, "unchanged", service=svc)
    assert exc.value.code == "send_unconfirmed"
    assert "sent-proof" not in _net_text(tmp_path)
    assert dc.read_meta(cid)["status"] == "opened"


def _confirm_cli(cid, monkeypatch, capsys, *args, message_id="cliX"):
    to = dc.read_meta(cid).get("to") or ROSTER
    monkeypatch.setattr(sent_check, "default_service", lambda: _FG(
        [_gm(message_id, to, subject="Totally different")]))
    code = dc.main(["confirm", cid, *args])
    return code, json.loads(capsys.readouterr().out)


def test_cli_sent_message_id_with_unchanged_is_refused_and_records_nothing(
        tmp_path, monkeypatch, capsys):
    cid = capture()
    log_draft(tmp_path, cid)
    code, out = _confirm_cli(cid, monkeypatch, capsys, "unchanged", "--sent-message-id", "cliX")
    assert code == 1 and out["status"] == "error"
    assert "goes with the outcome edited" in out["message"]
    assert "sent-proof" not in _net_text(tmp_path)
    assert dc.read_meta(cid)["status"] == "opened"
    assert new_rows(tmp_path) == []


def test_cli_sent_message_id_with_edited_is_accepted_and_proves_the_send(
        tmp_path, monkeypatch, capsys):
    cid = capture()
    log_draft(tmp_path, cid)
    body = tmp_path / "sent.txt"
    body.write_text("Hi Jane,\n\nThanks!\n", encoding="utf-8")
    code, out = _confirm_cli(cid, monkeypatch, capsys, "edited", "--body-file", str(body),
                             "--no-lesson", "test", "--sent-message-id", "cliX")
    assert code == 0 and out["status"] == "edited"
    assert "sent-proof: gmail cliX" in _net_text(tmp_path)


def test_set_row_status_sent_needs_the_entrys_proof_line(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    confirm(cid, "not-sent", force=True)          # the proof is retracted, the row is Drafted
    meta = dc.read_meta(cid)
    before = (tmp_path / "data/outreach-log.md").read_bytes()
    got = dc._set_row_status(meta, "Sent")
    assert isinstance(got, str) and got.startswith("ERROR:") and got != "Sent"
    assert (tmp_path / "data/outreach-log.md").read_bytes() == before
    assert new_rows(tmp_path)[0]["status"] == "Drafted"


def test_set_row_status_sent_is_accepted_with_a_proof_line_and_drafted_needs_none(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    meta = dc.read_meta(cid)
    assert dc._set_row_status(meta, "Drafted") == "Drafted"
    assert new_rows(tmp_path)[0]["status"] == "Drafted"
    assert dc._set_row_status(meta, "Sent") == "Sent"
    assert new_rows(tmp_path)[0]["status"] == "Sent"


def test_set_row_status_reports_an_unreadable_log_as_an_error_string(tmp_path):
    cid = capture()
    log_draft(tmp_path, cid)
    confirm(cid, "unchanged")
    meta = dc.read_meta(cid)
    (tmp_path / "data/outreach-log.md").write_text("no table here\n", encoding="utf-8")
    got = dc._set_row_status(meta, "Drafted")
    assert isinstance(got, str)
    assert got.startswith("ERROR: the outreach-log row could not be set to Drafted (")
