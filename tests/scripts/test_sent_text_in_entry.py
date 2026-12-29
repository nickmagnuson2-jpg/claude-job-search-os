"""The contact log holds the text that was sent, not the draft (lesson build 1, 2026-12-27).

An entry in data/networking.md is written when the draft opens, so it quotes the draft. Before
this, `confirm ... edited` marked the entry as sent and left the draft's words in it, and
`unchanged` was believed without a look at the message in Gmail Sent. Names are placeholders.
"""
import json
import sys

import pytest

from frozen_clock import today_at_local_noon  # noqa: F401  (autouse: no midnight inside a test)
from sent_support import (FakeGmail, FakeTty, ROSTER_EMAIL, gmail_message, has_outbound,
                          logged_entry, make_repo, networking_text, nw, TOOLS_DIR)

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import networking_write as nwmod  # noqa: E402
import sent_artifact_check  # noqa: E402
import sent_check  # noqa: E402

DRAFT = "Hi Jane,\n\nI built the tool alone.\n\nNick"
SENT = "Hi Jane,\n\nI helped build the tool.\nSee you Friday.\n\nNick"
QUOTED_DRAFT = "> Hi Jane,\n>\n> I built the tool alone.\n>\n> Nick\n"
QUOTED_SENT = "> Hi Jane,\n>\n> I helped build the tool.\n> See you Friday.\n>\n> Nick\n"
THREAD = "\n\nOn Mon, Jan 5, 2026 at 9:00 AM Jane Doe <jane@example.com>\nwrote:\n\n> Hi Nick,\n> Hello.\n"
TODAY = None      # set for each test by today_at_local_noon


@pytest.fixture(autouse=True)
def no_live_gmail_or_tty(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("test reached sent_artifact_check.connect")
    monkeypatch.setattr(sent_artifact_check, "connect", boom)
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")))


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture
def cid(repo, monkeypatch):
    import sent_support
    real = sent_support.log_capture
    monkeypatch.setattr(sent_support, "log_capture",
                        lambda *a, **k: real(*a, **{**k, "body": DRAFT}))
    capture, _, text = logged_entry(repo, monkeypatch, body=DRAFT + "\n")
    assert QUOTED_DRAFT in text
    return capture


def gmail(body=None, mid="m1", **kw):
    return FakeGmail([gmail_message(mid, ROSTER_EMAIL, body=body, **kw)])


def edited(cid, text=SENT, **kw):
    kw.setdefault("service", gmail())
    return dc.confirm(cid, "edited", sent_text=text, no_lesson="a test", **kw)


# ---- edited: the entry's quote -----------------------------------------------------------------

def test_an_edited_send_leaves_the_sent_text_in_the_entry(repo, cid):
    before = networking_text(repo)
    meta = edited(cid)
    text = networking_text(repo)
    assert QUOTED_SENT in text and "alone" not in text
    assert meta["entry_text"] == "replaced" and "(outbound)" in text
    # Everything outside the quote, the heading and the proof line is as it was.
    assert text.split(QUOTED_SENT)[1] == before.split(QUOTED_DRAFT)[1]
    assert "entry_text" not in dc.read_meta(cid)


def test_an_unchanged_send_keeps_the_draft_in_the_entry(repo, cid):
    meta = dc.confirm(cid, "unchanged", service=gmail(DRAFT))
    assert QUOTED_DRAFT in networking_text(repo) and meta["entry_text"] == "already"


@pytest.mark.parametrize("old, new", [
    ("> I built the tool alone.", "> I built the tool alone. (He asked about price.)"),
    (">\n> Nick\n", ">\n> Nick\n> Note: call back in May\n"),
    (QUOTED_DRAFT, ""),
])
def test_a_quote_changed_by_hand_is_left_alone_and_the_send_is_still_recorded(repo, cid, old, new):
    path = repo / "data" / "networking.md"
    path.write_text(networking_text(repo).replace(old, new), encoding="utf-8")
    meta = edited(cid)
    assert meta["entry_text"] == "left" and has_outbound(repo)
    assert "I helped build" not in networking_text(repo)
    assert new in networking_text(repo)


def test_a_sent_text_with_a_comment_mark_is_not_put_into_the_entry(repo, cid):
    assert edited(cid, SENT + "\n<!-- x -->")["entry_text"] == "left"
    assert QUOTED_DRAFT in networking_text(repo)


def test_trailing_blanks_do_not_make_the_quote_a_different_text(repo, cid):
    path = repo / "data" / "networking.md"
    path.write_text(networking_text(repo).replace(">\n> Nick", "> \n> Nick  "), encoding="utf-8")
    assert edited(cid)["entry_text"] == "replaced"


def test_a_send_taken_back_gets_the_draft_again(repo, cid):
    edited(cid)
    meta = dc.confirm(cid, "not-sent", force=True)
    text = networking_text(repo)
    assert meta["entry_text"] == "replaced"
    assert QUOTED_DRAFT in text and "I helped build" not in text and not has_outbound(repo)


def test_a_second_edited_confirm_replaces_the_first_sent_text(repo, cid):
    edited(cid)
    meta = edited(cid, "Hi Jane,\n\nThird version.\n\nNick", force=True)
    text = networking_text(repo)
    assert meta["entry_text"] == "replaced" and "> Third version." in text
    assert "I helped build" not in text and text.count("sent-proof: gmail") == 1


def test_unchanged_after_edited_puts_the_draft_back(repo, cid):
    edited(cid)
    dc.confirm(cid, "unchanged", force=True, service=gmail(DRAFT))
    assert QUOTED_DRAFT in networking_text(repo)


# ---- a capture write that fails takes the text back too -------------------------------------------

def fail_the_capture_write(monkeypatch):
    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(dc, "_write_confirmation", broken)


def test_a_failed_capture_write_puts_the_draft_text_back(repo, cid, monkeypatch):
    fail_the_capture_write(monkeypatch)
    with pytest.raises(dc.CaptureError, match="rolled back"):
        edited(cid)
    assert QUOTED_DRAFT in networking_text(repo) and not has_outbound(repo)


def test_a_failed_second_confirm_keeps_the_proof_and_the_first_sent_text(repo, cid, monkeypatch):
    edited(cid)
    before = networking_text(repo)
    fail_the_capture_write(monkeypatch)
    with pytest.raises(dc.CaptureError, match="rolled back"):
        edited(cid, "Third version.", force=True)
    assert networking_text(repo) == before


def test_a_failed_taking_back_never_marks_a_plain_entry_as_sent(repo, cid, monkeypatch):
    """The entry is already plain while the capture still says sent (a first attempt failed
    half way) and quotes the sent text: putting that text back must not prove the send again."""
    edited(cid)
    path = repo / "data" / "networking.md"
    path.write_text(networking_text(repo).replace(" (outbound)", ""), encoding="utf-8")
    before = networking_text(repo)
    fail_the_capture_write(monkeypatch)
    with pytest.raises(dc.CaptureError):
        dc.confirm(cid, "not-sent", force=True, service=gmail(mid="m2"))
    assert networking_text(repo) == before


def test_a_draft_that_was_never_sent_does_not_touch_its_entry(repo, cid):
    """The entry may be gone by then: nothing was marked, so nothing is looked up."""
    path = repo / "data" / "networking.md"
    path.write_text(networking_text(repo).replace(cid, "another-capture")
                    .replace("Intro note", "Other"), encoding="utf-8")
    before = networking_text(repo)
    meta = dc.confirm(cid, "not-sent")
    assert meta["status"] == "not-sent" and "entry_text" not in meta
    assert networking_text(repo) == before


# ---- unchanged: the message in Gmail Sent ---------------------------------------------------------

def test_unchanged_with_another_body_in_sent_is_refused_and_the_text_is_kept(repo, cid):
    before = networking_text(repo)
    with pytest.raises(dc.CaptureError) as exc:
        dc.confirm(cid, "unchanged", service=gmail(SENT))
    assert exc.value.code == "sent_text_differs"
    assert networking_text(repo) == before and dc.read_meta(cid)["status"] == "opened"
    saved = dc.store_dir() / cid / dc.GMAIL_SENT_NAME
    assert saved.read_text(encoding="utf-8") == SENT + "\n" and str(saved) in str(exc.value)
    # The saved file is what `edited` needs.
    edited(cid, saved.read_text(encoding="utf-8"))
    assert QUOTED_SENT in networking_text(repo)


def test_the_check_also_runs_on_an_entry_that_already_has_its_proof(repo, cid):
    edited(cid)
    with pytest.raises(dc.CaptureError) as exc:
        dc.confirm(cid, "unchanged", force=True, service=gmail(SENT))
    assert exc.value.code == "sent_text_differs"


@pytest.mark.parametrize("sent", [
    DRAFT, DRAFT + THREAD, DRAFT.replace("\n", "\r\n"), DRAFT.replace("the tool", "the\ntool"),
    DRAFT + "\n\n-- \nNick Example\nexample.com", DRAFT + "\n--\nNick Example",
    DRAFT + "\n\n---------- Forwarded message ---------\nFrom: Sam Roe\nOther text\n",
])
def test_what_gmail_adds_is_not_an_edit(repo, cid, sent):
    assert dc.confirm(cid, "unchanged", service=gmail(sent))["body"] == "same"


@pytest.mark.parametrize("text, words", [
    ("see example.com <http://example.com>.", ["see", "example.com."]),
    ("mail a@example.com <mailto:a@example.com> now", ["mail", "a@example.com", "now"]),
    ("a <b> c", ["a", "<b>", "c"]),
])
def test_a_link_target_added_by_gmail_is_not_a_word(text, words):
    assert sent_check.comparable_words(text) == words


@pytest.mark.parametrize("service, note", [
    (lambda: gmail(None), "could not be read"),
    (lambda: gmail("\n \n"), "no readable text"),
])
def test_a_body_that_cannot_be_compared_is_said_and_does_not_stop_the_send(repo, cid, service, note):
    meta = dc.confirm(cid, "unchanged", service=service())
    assert meta["body"] == "not_compared" and note in meta["body_note"] and has_outbound(repo)


def test_with_no_message_in_sent_the_owner_line_counts_and_the_body_is_not_compared(repo, cid):
    from datetime import datetime
    tty = FakeTty(f"SENT Jane Doe {datetime.now():%Y-%m-%d}")
    meta = dc.confirm(cid, "unchanged", service=FakeGmail([]), tty=tty)
    assert meta["body"] == "not_compared" and "no message" in meta["body_note"]


def test_an_edited_send_does_not_read_the_body(repo, cid):
    service = gmail(SENT)
    assert "body" not in edited(cid, service=service)
    assert {c[1]["format"] for c in service.calls if c[0] == "get"} == {"metadata"}


def test_a_dry_run_changes_no_text(repo, cid):
    before = networking_text(repo)
    res = nwmod.record_sent("Jane Doe", {"capture": cid}, repo_root=repo, service=gmail(),
                            outcome="edited", dry_run=True, text={"new": SENT, "known": [DRAFT]})
    assert res["entry_text"] == "replaced" and networking_text(repo) == before


# ---- correct-text: an old entry that still quotes the draft ----------------------------------------

@pytest.fixture
def old_entry(repo, cid):
    """An edited send from before confirm swapped the text: sent, but the draft is quoted."""
    edited(cid)
    path = repo / "data" / "networking.md"
    path.write_text(networking_text(repo).replace(QUOTED_SENT, QUOTED_DRAFT), encoding="utf-8")
    return cid


def correct(repo, cid, *flags, name="Jane Doe"):
    return nw(repo, *flags, "correct-text", name, "--capture", cid)


def capture_files(cid):
    return {f.name: f.read_bytes() for f in (dc.store_dir() / cid).iterdir() if f.is_file()}


def give_sam_the_same_entry(repo):
    """Sam Roe gets an entry with the same date, type, summary and draft text, no markers."""
    text = networking_text(repo)
    entry = text[text.index("#### "):text.index("### Sam Roe")]
    entry = "\n".join(ln for ln in entry.split("\n") if not ln.startswith("<!-- "))
    (repo / "data" / "networking.md").write_text(text.rstrip("\n") + "\n\n" + entry,
                                                 encoding="utf-8")


def test_correct_text_changes_the_quote_and_nothing_else(repo, old_entry):
    give_sam_the_same_entry(repo)
    before, stored = networking_text(repo), capture_files(old_entry)
    assert before.count(QUOTED_DRAFT) == 2
    out, rc = correct(repo, old_entry, name="jane doe")
    assert rc == 0 and out["entry_text"] == "replaced"
    assert networking_text(repo) == before.replace(QUOTED_DRAFT, QUOTED_SENT, 1)
    assert capture_files(old_entry) == stored


def test_correct_text_does_not_write_an_entry_that_holds_the_sent_text(repo, cid):
    edited(cid)
    path = repo / "data" / "networking.md"
    before, stat = networking_text(repo), path.stat()
    out, rc = correct(repo, cid)
    assert rc == 0 and out["entry_text"] == "already" and networking_text(repo) == before
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == (stat.st_ino, stat.st_mtime_ns)


def test_correct_text_finds_an_entry_without_a_capture_marker(repo, old_entry):
    path = repo / "data" / "networking.md"
    kept = [ln for ln in networking_text(repo).split("\n") if not ln.startswith("<!-- ")]
    path.write_text("\n".join(kept), encoding="utf-8")
    out, rc = correct(repo, old_entry)
    assert rc == 0 and out["entry_text"] == "replaced"
    assert networking_text(repo) == "\n".join(kept).replace(QUOTED_DRAFT, QUOTED_SENT)


def refused(repo, code, *args, **kw):
    before = networking_text(repo)
    out, rc = correct(repo, *args, **kw)
    assert rc == 1 and out["code"] == code, out
    assert networking_text(repo) == before


def test_correct_text_refuses_a_quote_that_is_not_the_draft(repo, old_entry):
    path = repo / "data" / "networking.md"
    path.write_text(networking_text(repo).replace("alone.", "alone. (Asked about price.)"),
                    encoding="utf-8")
    refused(repo, "text_not_draft", old_entry)


def test_correct_text_refuses_two_entries_with_the_same_marker(repo, old_entry):
    path = repo / "data" / "networking.md"
    text = networking_text(repo)
    start, end = text.index("#### "), text.index("### Sam Roe")
    # Another summary: a search by date, type and summary would find only the first one.
    second = text[start:end].replace("Intro note", "Second note")
    path.write_text(text[:end] + second + text[end:], encoding="utf-8")
    refused(repo, "ambiguous_entry", old_entry)


def test_correct_text_refuses_an_unknown_capture_and_a_missing_entry(repo, old_entry):
    refused(repo, "no_sent_text", "20260101-000000-abcdef")
    text = networking_text(repo)
    (repo / "data" / "networking.md").write_text(
        text[:text.index("#### ")] + text[text.index("### Sam Roe"):], encoding="utf-8")
    refused(repo, "entry_not_found", old_entry)


def test_correct_text_refuses_a_contact_the_capture_is_not_for(repo, old_entry):
    give_sam_the_same_entry(repo)
    refused(repo, "capture_contact_mismatch", old_entry, name="Sam Roe")


def test_correct_text_refuses_a_capture_that_is_not_an_edited_send(repo, cid):
    refused(repo, "no_sent_text", cid)                       # opened, nothing sent
    (dc.store_dir() / cid / "sent.txt").write_text(SENT, encoding="utf-8")
    refused(repo, "not_an_edited_send", cid)


def test_correct_text_refuses_a_send_that_is_linked_to_no_entry(repo, old_entry):
    path = dc.store_dir() / old_entry / "meta.json"
    meta = dc.read_meta(old_entry)
    del meta["networking"]
    path.write_text(json.dumps(meta), encoding="utf-8")
    refused(repo, "not_an_edited_send", old_entry)


def test_correct_text_dry_run_writes_nothing(repo, old_entry):
    before = networking_text(repo)
    out, rc = correct(repo, old_entry, "--dry-run")
    assert rc == 0 and out["entry_text"] == "replaced" and out["dry_run"] is True
    assert networking_text(repo) == before


def test_correct_text_waits_for_the_lock_of_another_writer(repo, old_entry, monkeypatch):
    import inbox_lock
    monkeypatch.setenv("NETWORKING_LOCK_TIMEOUT", "0.3")
    with inbox_lock.file_lock(repo / "data" / "networking.md", timeout=5):
        refused(repo, "locked", old_entry)


# ---- the pipeline row of the same company ---------------------------------------------------------

PIPELINE = """# Job Pipeline

| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
|---|---|---|---|---|---|---|---|
| Acme Corp | PM | Applied | 2026-01-02 | Send Jane the note | — | — | — |
| Acme Corp | Lead | Applied | 2026-01-02 | — | — | — | — |
| Acme Corp | Chief | Rejected | 2026-01-02 | Send Jane the note | — | — | — |
| Beta Inc | VP | Applied | 2026-01-02 | Call Sam | — | — | — |
"""


def test_a_send_prints_the_open_rows_of_its_company_with_a_next_action(repo, cid):
    path = repo / "data" / "job-pipeline.md"
    path.write_text(PIPELINE, encoding="utf-8")
    meta = edited(cid)
    assert meta["pipeline_next_actions"] == [
        {"company": "Acme Corp", "role": "PM", "stage": "Applied", "date_updated": "2026-01-02",
         "next_action": "Send Jane the note"}]
    assert path.read_text(encoding="utf-8") == PIPELINE
    assert "pipeline_next_actions" not in dc.read_meta(cid)
    assert "pipeline_next_actions" not in dc.confirm(cid, "not-sent", force=True)


@pytest.mark.parametrize("company", ["", "—", "-", None, "Gamma"])
def test_no_company_or_no_row_prints_nothing(repo, company):
    (repo / "data" / "job-pipeline.md").write_text(
        PIPELINE + "| — | PM | Applied | 2026-01-02 | Call | — | — | — |\n", encoding="utf-8")
    assert dc.pipeline_actions({"company": company, "repo_root": str(repo)}) == []


def test_a_missing_pipeline_does_not_stop_the_send(repo, cid):
    assert "pipeline_next_actions" not in edited(cid) and has_outbound(repo)
    assert dc.pipeline_actions({"company": "Acme Corp", "repo_root": str(repo)}) == []
