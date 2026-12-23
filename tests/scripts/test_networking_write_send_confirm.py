"""A drafted message counts as a send only once Nick confirms he sent it (8.F1, 4.F3, 5.F3).

THE DEFECT (review round 4, 2026-11-03). /follow-up Step 9 logged its entry as
`(outbound)` when the draft was approved, before anything was sent. That entry closed the
contact's open reply, so a second /follow-up run that got a Yes about the reply already
logged wrote it again with no refusal, and day_check counted two replies (8.F1). /draft-email
logged plain `email` for good, so its real sends never closed a reply, and the contact's next
genuine reply was refused as a possible duplicate (4.F3, 5.F3).

NICK'S DECISION (2026-11-04, option a). The drafting skills log the entry PLAIN at draft
time, linked to the draft's capture (`networking_write.py log --direction none --capture
<id>`). `draft_capture.py confirm <id> unchanged|edited` marks that entry outbound through
`networking_write.py mark-sent`; `not-sent` leaves it plain. A confirm that cannot find the
one entry it should mark fails and records nothing.
"""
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
import reply_classify as rc  # noqa: E402
import sent_artifact_check  # noqa: E402

# A draft-time entry is made on the day the draft opens (G77 a), so these tests date it today.
TODAY = None      # set for each test by today_at_local_noon
ROSTER = "jane@example.com"

NETWORKING = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | — | jane@example.com |

## Interaction Log

### Jane Doe — Acme Corp

"""

OUTREACH = """\
# Outreach Log

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-06-18 | follow-up | email | Jane Doe | Acme Corp | Re: intro | Sent | none |
"""

SUMMARY = "Follow-up #1 — thanks for the reply"
SUBJECT = "Re: intro"
DRAFT = (f"CONTACT: Jane Doe\nSUMMARY: {SUMMARY}\nCHANNEL: email\nTO: {ROSTER}\n"
         f"SUBJECT: {SUBJECT}\nBODY:\nHi Jane,\n\nThanks for the note.\n\nNick\n")
BODY = "Hi Jane,\n\nThanks for the note.\n\nNick"


def cap():
    """What open_draft.py stores for a form-A draft: the contact, channel, mode and the roster
    Email beside the draft."""
    return dc.capture(DRAFT, skill="follow-up", contact="Jane Doe", channel="email",
                      mode="compose", cc="", to=ROSTER)


def sent_service(subject=SUBJECT):
    """A fake Gmail Sent holding one message to the roster Email, dated after the marker."""
    return FakeGmail([gmail_message("m1", ROSTER, subject=subject)])


def confirm(cid, outcome, **kw):
    """confirm with a fake Gmail service, so a send is proven by a Sent match (G74)."""
    kw.setdefault("service", sent_service())
    return dc.confirm(cid, outcome, **kw)


@pytest.fixture(autouse=True)
def no_live_gmail_or_tty(monkeypatch):
    """No test reaches sent_artifact_check.connect (tools/gmail_token.json) or a terminal."""
    def boom(*a, **k):
        raise RuntimeError("test reached sent_artifact_check.connect")
    monkeypatch.setattr(sent_artifact_check, "connect", boom)
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")),
                        raising=False)


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    """Captures and lessons in a throwaway place; the subprocess inherits the env."""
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


def log_reply(tmp_path, summary="Jane replied", date="2026-06-19", *extra):
    return nw(tmp_path, "log", "Jane Doe", "--date", date, "--type", "email",
              "--summary", summary, "--direction", "in", "--no-todo", *extra)


def log_draft(tmp_path, cid, direction="none", summary=SUMMARY, date=None):
    return nw(tmp_path, "log", "Jane Doe", "--date", date or TODAY, "--type", "email",
              "--summary", summary, "--content", BODY, "--direction", direction,
              "--capture", cid, "--no-todo", "--artifact", "none")


def text(tmp_path):
    return (tmp_path / "data/networking.md").read_text(encoding="utf-8")


def headers(tmp_path):
    return [ln for ln in text(tmp_path).splitlines() if ln.startswith("#### ")]


def open_reply(tmp_path):
    return rc.open_reply(rc.contact_lines(text(tmp_path).splitlines(), "Jane Doe"))


def drafted(tmp_path):
    """A reply is logged, then the follow-up draft opens and Step 9 logs it."""
    r, c = log_reply(tmp_path)
    assert c == 0, r
    cid = cap()
    r, c = log_draft(tmp_path, cid)
    assert c == 0, r
    return cid


# --- draft time: plain, linked, and the reply stays open ------------------------------

def test_a_draft_time_log_is_plain_and_leaves_the_reply_open(tmp_path):
    cid = drafted(tmp_path)
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"
    assert open_reply(tmp_path)[2] == "Jane replied"
    link = dc.read_meta(cid)["networking"]
    assert {k: link[k] for k in ("name", "date", "type", "summary")} == {
        "name": "Jane Doe", "date": TODAY, "type": "email", "summary": SUMMARY}


def test_the_8f1_double_log_is_refused_after_a_draft(tmp_path):
    """The second /follow-up run gets a Yes about the reply already logged."""
    cid = drafted(tmp_path)
    before = text(tmp_path)
    # While the draft is pending, the log is refused outright (G77 b) ...
    r, c = log_reply(tmp_path, "Jane replied (again)", "2026-06-21")
    assert c != 0 and r["code"] == "pending_draft", r
    assert text(tmp_path) == before
    # ... and once it is settled unsent, the duplicate-reply rule still refuses it.
    confirm(cid, "not-sent")
    r, c = log_reply(tmp_path, "Jane replied (again)", "2026-06-21")
    assert c != 0 and r["code"] == "possible_duplicate_reply", r
    assert r["existing"]["summary"] == "Jane replied"
    assert text(tmp_path) == before


@pytest.mark.parametrize("direction", ["in", "out", "both"])
def test_capture_takes_only_a_plain_log(tmp_path, direction):
    cid = cap()
    before = text(tmp_path)
    r, c = log_draft(tmp_path, cid, direction=direction)
    assert c != 0 and r["code"] == "capture_needs_plain", r
    assert text(tmp_path) == before and "networking" not in dc.read_meta(cid)


def test_an_unknown_capture_is_refused_and_writes_nothing(tmp_path):
    before = text(tmp_path)
    r, c = log_draft(tmp_path, "20990101-000000-abcdef")
    assert c != 0 and r["code"] == "capture_not_found", r
    assert text(tmp_path) == before


def test_a_capture_is_linked_to_one_entry_only(tmp_path):
    cid = drafted(tmp_path)
    before = text(tmp_path)
    r, c = log_draft(tmp_path, cid, summary="the same draft logged again")
    assert c != 0 and r["code"] == "capture_already_linked", r
    assert text(tmp_path) == before
    assert dc.read_meta(cid)["networking"]["summary"] == SUMMARY


def test_a_not_sent_capture_cannot_be_logged(tmp_path):
    cid = cap()
    confirm(cid, "not-sent")
    before = text(tmp_path)
    r, c = log_draft(tmp_path, cid)
    assert c != 0 and r["code"] == "capture_not_sent", r
    assert text(tmp_path) == before


@pytest.mark.parametrize("outcome", ["unchanged", "edited"])
def test_a_capture_confirmed_sent_before_the_log_is_logged_plain_until_proven(tmp_path, outcome):
    """The deferred order (confirm first, then log: open_draft.py --log after a confirm). The
    entry is written PLAIN, because a log supplies no proof (G73); confirming again with proof
    (a Gmail match on the address the entry's marker stores) marks it outbound."""
    cid = cap()
    kw = ({"sent_text": DRAFT.replace("Thanks", "Many thanks"), "no_lesson": "typo only"}
          if outcome == "edited" else {})
    confirm(cid, outcome, **kw)
    r, c = log_draft(tmp_path, cid)
    assert c == 0, r
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"
    confirm(cid, outcome, force=True, **kw)
    assert headers(tmp_path)[0] == f"#### {TODAY} | email (outbound) | {SUMMARY}"


def test_dry_run_checks_the_capture_and_writes_nothing(tmp_path):
    cid = cap()
    before = text(tmp_path)
    r, c = nw(tmp_path, "--dry-run", "log", "Jane Doe", "--date", TODAY, "--type",
              "email", "--summary", SUMMARY, "--content", BODY, "--direction", "none",
              "--capture", "nope-id", "--artifact", "none")
    assert c != 0 and r["code"] == "capture_not_found", r
    r, c = nw(tmp_path, "--dry-run", "log", "Jane Doe", "--date", TODAY, "--type",
              "email", "--summary", SUMMARY, "--content", BODY, "--direction", "none",
              "--capture", cid, "--artifact", "none")
    assert c == 0, r
    assert text(tmp_path) == before and "networking" not in dc.read_meta(cid)


@pytest.mark.parametrize("mode", [("--dry-run",), ()])
def test_previews_refuse_an_already_linked_capture(tmp_path, mode):
    """A capture the live log refuses (already linked) is refused by --dry-run and --check
    too: capture_direction runs before either preview returns (S6b Codex r1 F1 check)."""
    cid = drafted(tmp_path)
    before = text(tmp_path)
    extra = () if mode else ("--check",)
    r, c = nw(tmp_path, *mode, "log", "Jane Doe", "--date", "2026-06-21", "--type", "email",
              "--summary", "again", "--content", BODY, "--direction", "none", "--capture", cid,
              "--no-todo",
              "--artifact", "none",
              *extra)
    assert c != 0 and r["code"] == "capture_already_linked", r
    assert text(tmp_path) == before


# --- confirm: sent marks it outbound, not-sent leaves it plain ------------------------

@pytest.mark.parametrize("outcome", ["unchanged", "edited"])
def test_confirming_a_send_marks_the_entry_outbound_and_closes_the_reply(tmp_path, outcome):
    cid = drafted(tmp_path)
    kw = ({"sent_text": DRAFT.replace("Thanks", "Many thanks"), "no_lesson": "typo only"}
          if outcome == "edited" else {})
    meta = confirm(cid, outcome, **kw)
    assert meta["status"] == outcome
    assert headers(tmp_path)[0] == f"#### {TODAY} | email (outbound) | {SUMMARY}"
    assert open_reply(tmp_path) is None
    r, c = log_reply(tmp_path, "Jane answered the follow-up", TODAY)
    assert c == 0, r


def test_not_sent_leaves_the_entry_plain(tmp_path):
    cid = drafted(tmp_path)
    before = text(tmp_path)
    assert confirm(cid, "not-sent")["status"] == "not-sent"
    assert text(tmp_path) == before
    assert open_reply(tmp_path)[2] == "Jane replied"


def test_a_forced_not_sent_after_a_send_puts_the_entry_back_to_plain(tmp_path):
    cid = drafted(tmp_path)
    confirm(cid, "unchanged")
    confirm(cid, "not-sent", force=True)
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"
    assert open_reply(tmp_path)[2] == "Jane replied"


def test_a_forced_reconfirm_of_a_send_keeps_one_outbound_suffix(tmp_path):
    cid = drafted(tmp_path)
    confirm(cid, "unchanged")
    confirm(cid, "edited", sent_text=DRAFT.replace("Thanks", "Many thanks"),
               no_lesson="typo only", force=True)
    assert headers(tmp_path)[0] == f"#### {TODAY} | email (outbound) | {SUMMARY}"


def test_a_capture_with_no_link_confirms_as_before(tmp_path):
    cid = cap()
    before = text(tmp_path)
    assert confirm(cid, "unchanged")["status"] == "unchanged"
    assert text(tmp_path) == before


# --- confirm fails loudly when it cannot find the one entry ---------------------------

def _drop_markers(tmp_path):
    p = tmp_path / "data/networking.md"
    p.write_text("\n".join(ln for ln in text(tmp_path).splitlines()
                           if not ln.startswith("<!-- capture ")) + "\n", encoding="utf-8")
    return p


def test_confirm_errors_when_the_linked_entry_is_gone(tmp_path):
    cid = drafted(tmp_path)
    p = _drop_markers(tmp_path)         # a link made before the marker falls back to the header
    p.write_text(text(tmp_path).replace(f"| email | {SUMMARY}", "| email | renamed by hand"),
                 encoding="utf-8")
    with pytest.raises(dc.CaptureError, match="entry_not_found"):
        confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened"


def test_a_renamed_summary_does_not_hide_an_entry_that_has_its_marker(tmp_path):
    """The entry is found by its capture marker (D98), not by its summary."""
    cid = drafted(tmp_path)
    p = tmp_path / "data/networking.md"
    p.write_text(text(tmp_path).replace(f"| email | {SUMMARY}", "| email | renamed by hand"),
                 encoding="utf-8")
    assert confirm(cid, "unchanged")["status"] == "unchanged"
    assert headers(tmp_path)[0] == f"#### {TODAY} | email (outbound) | renamed by hand"


def test_confirm_errors_when_the_linked_entry_is_ambiguous(tmp_path):
    cid = drafted(tmp_path)
    p = _drop_markers(tmp_path)
    p.write_text(text(tmp_path) + f"#### {TODAY} | email | {SUMMARY}\n\n", encoding="utf-8")
    before = text(tmp_path)
    with pytest.raises(dc.CaptureError, match="ambiguous_entry"):
        confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened" and text(tmp_path) == before


def test_confirm_errors_when_the_entry_now_records_a_reply(tmp_path):
    cid = drafted(tmp_path)
    p = tmp_path / "data/networking.md"
    p.write_text(text(tmp_path).replace(f"| email | {SUMMARY}", f"| email (inbound) | {SUMMARY}"),
                 encoding="utf-8")
    with pytest.raises(dc.CaptureError, match="direction_conflict"):
        confirm(cid, "unchanged")
    assert dc.read_meta(cid)["status"] == "opened"


def test_the_cli_confirm_reports_the_failure(tmp_path, capsys):
    cid = drafted(tmp_path)
    p = tmp_path / "data/networking.md"
    p.write_text(text(tmp_path).replace(f"| email | {SUMMARY}", "| email | gone"), encoding="utf-8")
    assert dc.main(["confirm", cid, "unchanged"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "error"


# --- mark-sent, the one writer of the change -----------------------------------------

def mark(tmp_path, *extra, summary=SUMMARY, date=None, kind="email", name="Jane Doe",
         tty=None, dry_run=False):
    """mark-sent in process: a Gmail match on the stored address, or `tty` for an entry with
    none. (A CLI call would reach Gmail through connect, which no test may do.)"""
    entry = {"date": date or TODAY, "type": kind, "summary": summary}
    r = nwmod.record_sent(name, entry, repo_root=tmp_path, service=sent_service(), tty=tty,
                          undo="--undo" in extra, dry_run=dry_run)
    return r, (0 if r["status"] == "ok" else 1)


def test_mark_sent_changes_only_the_matching_header(tmp_path):
    drafted(tmp_path)
    before = text(tmp_path)
    r, c = mark(tmp_path)
    assert c == 0 and r["changed"] is True, r
    # The header gains (outbound) and one sent-proof line is added; nothing else changes.
    kept = [ln for ln in text(tmp_path).splitlines() if not ln.startswith("<!-- sent-proof:")]
    assert kept == before.replace(f"#### {TODAY} | email | {SUMMARY}",
                                  f"#### {TODAY} | email (outbound) | {SUMMARY}").splitlines()


def test_mark_sent_is_idempotent_and_undo_reverts(tmp_path):
    drafted(tmp_path)
    mark(tmp_path)
    once = text(tmp_path)
    r, c = mark(tmp_path)
    assert c == 0 and r["changed"] is False and text(tmp_path) == once, r
    r, c = mark(tmp_path, "--undo")
    assert c == 0 and r["changed"] is True, r
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"
    r, c = mark(tmp_path, "--undo")
    assert c == 0 and r["changed"] is False, r


@pytest.mark.parametrize("field", ["date", "type", "summary", "name"])
def test_mark_sent_matches_every_field(tmp_path, field):
    drafted(tmp_path)
    before = text(tmp_path)
    wrong = {"date": "2026-06-21", "kind": "linkedin", "summary": SUMMARY + " x",
             "name": "Sam Example"}
    key = "kind" if field == "type" else field
    r, c = mark(tmp_path, **{key: wrong[key]})
    assert c != 0 and r["code"] == "entry_not_found", r
    assert text(tmp_path) == before


def test_mark_sent_ignores_another_contacts_identical_entry(tmp_path):
    drafted(tmp_path)
    p = tmp_path / "data/networking.md"
    p.write_text(text(tmp_path) + f"### Sam Example\n\n#### {TODAY} | email | {SUMMARY}\n\n",
                 encoding="utf-8")
    r, c = mark(tmp_path)
    assert c == 0, r
    assert headers(tmp_path)[-1] == f"#### {TODAY} | email | {SUMMARY}"


def test_mark_sent_finds_the_entry_in_an_archived_section(tmp_path):
    p = tmp_path / "data/networking.md"
    p.write_text(NETWORKING + f"### [ARCHIVED] Jane Doe — Acme Corp\n\n"
                 f"#### {TODAY} | email | {SUMMARY}\n\n", encoding="utf-8")
    # A hand-written entry has no capture marker, so no stored address: only the owner's line
    # proves it (G74, G75).
    r, c = mark(tmp_path, tty=FakeTty(f"SENT Jane Doe {TODAY}"))
    assert c == 0 and r["changed"] is True, r
    assert headers(tmp_path)[0] == f"#### {TODAY} | email (outbound) | {SUMMARY}"


def test_undo_refuses_an_entry_that_records_a_reply(tmp_path):
    p = tmp_path / "data/networking.md"
    p.write_text(NETWORKING + f"#### {TODAY} | email (two-way) | {SUMMARY}\n\n", encoding="utf-8")
    before = text(tmp_path)
    r, c = mark(tmp_path, "--undo")
    assert c != 0 and r["code"] == "direction_conflict", r
    assert text(tmp_path) == before


def test_mark_sent_on_a_missing_file_errors(tmp_path):
    (tmp_path / "data/networking.md").unlink()
    r, c = nw(tmp_path, "mark-sent", "Jane Doe", "--date", TODAY, "--type", "email",
              "--summary", SUMMARY)       # the file is read first, so nothing reaches Gmail
    assert c != 0 and r["status"] == "error", r


# --- review of the mutation run (2026-11-04) --------------------------------------

def test_link_networking_refuses_a_second_link_directly(tmp_path):
    """The CLI checks first, but the function itself must also refuse: one entry per draft."""
    cid = cap()
    dc.link_networking(cid, {"name": "Jane Doe", "date": TODAY, "type": "email",
                             "summary": "first", "repo_root": str(tmp_path)})
    with pytest.raises(dc.CaptureError, match="already linked"):
        dc.link_networking(cid, {"name": "Jane Doe", "date": TODAY, "type": "email",
                                 "summary": "second", "repo_root": str(tmp_path)})
    assert dc.read_meta(cid)["networking"]["summary"] == "first"


def test_not_sent_on_a_never_sent_capture_does_not_need_the_entry(tmp_path):
    """Nothing was marked, so nothing needs undoing: a missing entry is no error here."""
    cid = drafted(tmp_path)
    p = tmp_path / "data/networking.md"
    p.write_text(text(tmp_path).replace(f"| email | {SUMMARY}", "| email | gone"), encoding="utf-8")
    assert confirm(cid, "not-sent")["status"] == "not-sent"


def test_a_link_that_cannot_be_written_writes_no_entry(tmp_path, store):
    """All or nothing (round 5, 9.F2): a capture that cannot be linked leaves no entry, so a
    retry cannot log the draft twice."""
    cid = cap()
    d = store / cid
    before = text(tmp_path)
    d.chmod(0o500)
    try:
        r, c = log_draft(tmp_path, cid)
    finally:
        d.chmod(0o700)
    assert c != 0 and r["code"] == "link_failed", r
    assert text(tmp_path) == before
    assert "networking" not in dc.read_meta(cid)
    r, c = log_draft(tmp_path, cid)
    assert c == 0, r
    assert headers(tmp_path) == [f"#### {TODAY} | email | {SUMMARY}"]


def test_a_save_that_fails_unlinks_the_capture_and_a_retry_logs_once(tmp_path):
    cid = cap()
    data = tmp_path / "data"
    before = text(tmp_path)
    data.chmod(0o500)
    try:
        r, c = log_draft(tmp_path, cid)
    finally:
        data.chmod(0o700)
    assert c != 0 and r.get("code") == "write_failed", r
    assert text(tmp_path) == before
    assert "networking" not in dc.read_meta(cid)
    r, c = log_draft(tmp_path, cid)
    assert c == 0, r
    assert headers(tmp_path) == [f"#### {TODAY} | email | {SUMMARY}"]
    assert dc.read_meta(cid)["networking"]["summary"] == SUMMARY


def test_a_link_claim_holds_while_the_meta_is_not_yet_written(tmp_path):
    """The race (round 5, 9.F2): a second linker that reads the meta before the first one
    writes it must still be refused. The claim, not the meta key, decides."""
    cid = cap()
    link = {"name": "Jane Doe", "date": TODAY, "type": "email", "summary": "first",
            "repo_root": str(tmp_path)}
    dc.link_networking(cid, link)
    meta = dc.read_meta(cid)
    meta.pop("networking")
    dc._write_meta(dc.store_dir() / cid, meta)
    with pytest.raises(dc.CaptureError, match="already linked"):
        dc.link_networking(cid, dict(link, summary="second"))


def test_unlink_releases_the_claim(tmp_path):
    cid = cap()
    link = {"name": "Jane Doe", "date": TODAY, "type": "email", "summary": "first",
            "repo_root": str(tmp_path)}
    dc.link_networking(cid, link)
    dc.unlink_networking(cid)
    assert "networking" not in dc.read_meta(cid)
    dc.link_networking(cid, dict(link, summary="again"))
    assert dc.read_meta(cid)["networking"]["summary"] == "again"


def test_a_capture_write_that_fails_rolls_the_mark_back(tmp_path, monkeypatch):
    """Round 5, 9.F3: confirm marks the entry, then writes the capture. If that write fails,
    the entry goes back to plain, so networking and the capture still agree."""
    cid = drafted(tmp_path)

    def boom(directory, meta):
        raise OSError("disk full")

    real = dc._write_meta
    monkeypatch.setattr(dc, "_write_meta", boom)
    with pytest.raises(dc.CaptureError, match="rolled back"):
        confirm(cid, "unchanged")
    monkeypatch.setattr(dc, "_write_meta", real)
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"
    assert dc.read_meta(cid)["status"] == "opened"
    assert not (dc.store_dir() / cid / "sent.txt").exists()


def test_a_capture_write_that_fails_after_a_retraction_says_so_and_can_be_finished(
        tmp_path, monkeypatch):
    """A retracted proof's message id cannot prove a send again, so a failed capture write
    after `not-sent --force` cannot put the entry back to outbound. The tool says the entry is
    plain and the capture still says sent, and repeating the command finishes it."""
    cid = drafted(tmp_path)
    confirm(cid, "unchanged")

    def boom(directory, meta):
        raise OSError("disk full")

    real = dc._write_meta
    monkeypatch.setattr(dc, "_write_meta", boom)
    with pytest.raises(dc.CaptureError, match="retracted") as exc:
        confirm(cid, "not-sent", force=True)
    assert f"confirm {cid} not-sent --force" in str(exc.value)
    monkeypatch.setattr(dc, "_write_meta", real)
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"
    assert dc.read_meta(cid)["status"] == "unchanged"
    assert confirm(cid, "not-sent", force=True)["status"] == "not-sent"
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"


def test_an_edited_confirm_that_fails_leaves_no_sent_file(tmp_path, monkeypatch):
    cid = drafted(tmp_path)

    def boom(directory, meta):
        raise OSError("disk full")

    real = dc._write_meta
    monkeypatch.setattr(dc, "_write_meta", boom)
    with pytest.raises(dc.CaptureError):
        confirm(cid, "edited", sent_text=DRAFT.replace("Thanks", "Many thanks"),
                   no_lesson="typo only")
    monkeypatch.setattr(dc, "_write_meta", real)
    assert not (dc.store_dir() / cid / "sent.txt").exists()
    assert headers(tmp_path)[0] == f"#### {TODAY} | email | {SUMMARY}"


def test_a_forced_reconfirm_that_fails_keeps_the_earlier_sent_file(tmp_path, monkeypatch):
    cid = drafted(tmp_path)
    first = DRAFT.replace("Thanks", "Many thanks")
    confirm(cid, "edited", sent_text=first, no_lesson="typo only")

    def boom(directory, meta):
        raise OSError("disk full")

    real = dc._write_meta
    monkeypatch.setattr(dc, "_write_meta", boom)
    with pytest.raises(dc.CaptureError):
        confirm(cid, "unchanged", force=True)
    monkeypatch.setattr(dc, "_write_meta", real)
    assert (dc.store_dir() / cid / "sent.txt").read_text(encoding="utf-8") == first
    assert headers(tmp_path)[0] == f"#### {TODAY} | email (outbound) | {SUMMARY}"


def test_mark_sent_dry_run_reports_and_writes_nothing(tmp_path):
    drafted(tmp_path)
    before = text(tmp_path)
    r, c = mark(tmp_path, dry_run=True)
    assert c == 0 and r["changed"] is True, r
    assert r["type"] == "email (outbound)"
    assert text(tmp_path) == before


def test_mark_sent_with_nothing_to_change_leaves_the_file_untouched(tmp_path):
    drafted(tmp_path)
    p = tmp_path / "data/networking.md"
    mark(tmp_path)
    p.write_text(text(tmp_path).replace("\n", "\r\n"), encoding="utf-8")
    raw = p.read_bytes()
    r, c = mark(tmp_path)
    assert c == 0 and r["changed"] is False, r
    assert p.read_bytes() == raw


# --- round-5 mutation review (2026-11-04) -----------------------------------------

def first_link():
    return {"name": "Jane Doe", "date": TODAY, "type": "email", "summary": "first",
            "repo_root": "/nowhere"}


def test_a_link_from_before_the_claim_existed_still_refuses(tmp_path):
    """f47cb99f linked captures with no claim directory. The meta key alone must refuse."""
    cid = cap()
    dc.link_networking(cid, first_link())
    (dc.store_dir() / cid / dc.CLAIM_NAME).rmdir()
    with pytest.raises(dc.CaptureError, match="already linked to a networking entry"):
        dc.link_networking(cid, dict(first_link(), summary="second"))


def test_a_link_whose_meta_cannot_be_written_leaves_no_claim(tmp_path, monkeypatch):
    cid = cap()
    real = dc._write_meta

    def boom(directory, meta):
        raise OSError("disk full")

    monkeypatch.setattr(dc, "_write_meta", boom)
    with pytest.raises(OSError):
        dc.link_networking(cid, first_link())
    monkeypatch.setattr(dc, "_write_meta", real)
    assert not (dc.store_dir() / cid / dc.CLAIM_NAME).exists()
    dc.link_networking(cid, first_link())
    assert dc.read_meta(cid)["networking"]["summary"] == "first"


def test_a_failed_write_on_an_unlinked_capture_reports_rolled_back(tmp_path, monkeypatch):
    cid = cap()
    real = dc._write_meta

    def boom(directory, meta):
        raise OSError("disk full")

    monkeypatch.setattr(dc, "_write_meta", boom)
    with pytest.raises(dc.CaptureError, match="rolled back"):
        confirm(cid, "unchanged")
    monkeypatch.setattr(dc, "_write_meta", real)
    assert dc.read_meta(cid)["status"] == "opened"


def test_a_save_that_fails_without_a_capture_reports_write_failed(tmp_path):
    """The unlink on a failed save is only for a linked draft (round-6 prep mutation:
    cmd_log `if args.capture:` survived). Without --capture there is nothing to unlink, and
    the failure must still come back as write_failed, not a crash."""
    data = tmp_path / "data"
    before = text(tmp_path)
    data.chmod(0o500)
    try:
        r, c = nw(tmp_path, "log", "Jane Doe", "--date", TODAY, "--type", "email",
                  "--summary", "plain note", "--direction", "none", "--no-todo")
    finally:
        data.chmod(0o700)
    assert c != 0 and r.get("code") == "write_failed", r
    assert text(tmp_path) == before


def test_a_file_with_no_contacts_table_is_not_found(tmp_path):
    """find_contact_row with no ## Contacts section: the contact is not on the roster."""
    write_fixture(tmp_path, "data/networking.md", "# Networking\n\n## Interaction Log\n")
    r, c = log_reply(tmp_path)
    assert c != 0 and r.get("code") == "not_found", r


def _lock_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    sys.path.insert(0, str(TOOLS_DIR))
    import inbox_lock
    return inbox_lock


def test_log_waits_for_the_networking_lock(tmp_path, monkeypatch):
    """Round 7 F1: the open-reply check and the save happen under one lock on networking.md,
    so a second writer reads the file only after the first has saved, sees the reply, and
    refuses it instead of logging it twice."""
    inbox_lock = _lock_env(tmp_path, monkeypatch)
    cmd = [sys.executable, str(TOOLS_DIR / "networking_write.py"), "--repo-root", str(tmp_path),
           "log", "Jane Doe", "--date", "2026-06-19", "--type", "email", "--summary", "Jane replied",
           "--direction", "in", "--no-todo"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    with inbox_lock.file_lock(tmp_path / "data/networking.md"):
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=env, cwd=str(REPO_ROOT))
        try:
            p.wait(timeout=2)
            finished_while_locked = True
        except subprocess.TimeoutExpired:
            finished_while_locked = False
    out, _ = p.communicate(timeout=30)
    assert not finished_while_locked, out
    assert json.loads(out)["status"] == "ok", out
    r, c = log_reply(tmp_path)
    assert c != 0 and r["code"] == "possible_duplicate_reply", r


def test_a_lock_that_cannot_be_taken_is_an_error_code_not_a_crash(tmp_path, monkeypatch):
    inbox_lock = _lock_env(tmp_path, monkeypatch)
    monkeypatch.setenv("NETWORKING_LOCK_TIMEOUT", "0.2")
    before = text(tmp_path)
    with inbox_lock.file_lock(tmp_path / "data/networking.md"):
        r, c = log_reply(tmp_path)
    assert c != 0 and r.get("code") == "locked", r
    assert text(tmp_path) == before


@pytest.mark.parametrize("args", [
    ("add", "Sam Carter", "--company", "Northwind"),
    ("update", "Jane Doe", "--role", "Director"),
    ("remove", "Jane Doe"),
])
def test_add_update_and_remove_wait_for_the_networking_lock(tmp_path, monkeypatch, args):
    """Codex 11-27 1655.F1 (P0): add, update and remove read networking.md and replace it
    whole without the lock log and mark-sent take, so a concurrent writer's save between
    the read and the replace was erased while both reported success. Each now runs under
    networking_lock: while another writer holds it, the command refuses and writes nothing."""
    inbox_lock = _lock_env(tmp_path, monkeypatch)
    monkeypatch.setenv("NETWORKING_LOCK_TIMEOUT", "0.2")
    before = text(tmp_path)
    with inbox_lock.file_lock(tmp_path / "data/networking.md"):
        r, c = nw(tmp_path, *args)
    assert c != 0 and r.get("code") == "locked", r
    assert text(tmp_path) == before


def test_a_dry_run_does_not_wait_for_the_lock(tmp_path, monkeypatch):
    """A dry run reads nothing it must protect, so it takes no lock: it answers at once even
    while another writer holds networking.md."""
    inbox_lock = _lock_env(tmp_path, monkeypatch)
    monkeypatch.setenv("NETWORKING_LOCK_TIMEOUT", "0.2")
    with inbox_lock.file_lock(tmp_path / "data/networking.md"):
        r, c = nw(tmp_path, "--dry-run", "log", "Jane Doe", "--date", "2026-06-19", "--type",
                  "email", "--summary", "x", "--direction", "none", "--no-todo")
    assert c == 0 and r.get("dry_run") is True, r


def test_the_lock_is_shared_only_with_the_process_that_holds_it(tmp_path, monkeypatch):
    """remember_apply holds the networking lock for a whole call and runs the writer as a
    child; NETWORKING_LOCK_HELD_BY=<its pid> lets that child skip the lock. Any other value
    is ignored, so the variable cannot open the file to an unrelated process."""
    inbox_lock = _lock_env(tmp_path, monkeypatch)
    monkeypatch.setenv("NETWORKING_LOCK_TIMEOUT", "0.2")
    with inbox_lock.file_lock(tmp_path / "data/networking.md"):
        monkeypatch.setenv("NETWORKING_LOCK_HELD_BY", str(os.getpid() + 100000))
        r, c = log_reply(tmp_path)
        assert c != 0 and r.get("code") == "locked", r
        monkeypatch.setenv("NETWORKING_LOCK_HELD_BY", str(os.getpid()))
        r, c = log_reply(tmp_path)
        assert c == 0 and r["status"] == "ok", r
