"""open_draft.py: form B, the --log ID recovery, LOG-ARTIFACT, the --check pre-flight and the
Q342 seam (page DP-121326-S7-1 v582 b244cac1, rows T6, T7, T22, T35, T36 and C2). A temporary
repo; the browser, pbcopy and Finder are stubbed; nothing reads live data.
"""
import json
import re
import sys

import pytest

from sent_support import ROSTER_EMAIL, draft_text, make_repo, networking_text, TOOLS_DIR

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import open_draft as od  # noqa: E402

PERSONAL = "friend@example.com"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture
def opener(repo, monkeypatch):
    opened = []
    draft = repo / ".pending-draft.txt"
    monkeypatch.setattr(od, "DRAFT_FILE", str(draft))
    monkeypatch.setattr(od, "SOURCE_MARKER", str(repo / ".pending-draft.source"))
    monkeypatch.setattr(od, "REPO_ROOT", str(repo))
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    monkeypatch.setattr(od, "only_personal", lambda to: to.strip().lower() == PERSONAL)
    monkeypatch.setattr(od.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.setattr(od, "copy_text_to_clipboard", lambda text: True)
    monkeypatch.setattr(od, "reveal_in_finder", lambda p: None)

    def run(raw):
        draft.write_text(raw, encoding="utf-8")
        try:
            od.main()
            return 0
        except SystemExit as e:
            return e.code or 0
    run.opened, run.draft = opened, draft
    return run


def metas(repo):
    return [json.loads(p.read_text()) for p in (repo / "captures").glob("*/meta.json")]


def test_form_b_opens_and_captures_and_writes_no_entry(repo, opener):
    raw = f"CONTACT: none\nTO: {PERSONAL}\nSUBJECT: Hi\nBODY:\nHello\n"
    assert opener(raw) == 0 and len(opener.opened) == 1
    assert "#### " not in networking_text(repo)
    (meta,) = metas(repo)
    assert "contact" not in meta and "networking" not in meta


def test_form_b_with_a_non_personal_recipient_is_refused(repo, opener):
    raw = f"CONTACT: none\nTO: {ROSTER_EMAIL}\nSUBJECT: Hi\nBODY:\nHello\n"
    assert opener(raw) == 2 and opener.opened == [] and opener.draft.exists()


def test_the_capture_stores_the_roster_email_as_its_address(repo, opener):
    assert opener(draft_text(to=ROSTER_EMAIL.upper())) == 0
    (meta,) = metas(repo)
    assert meta["to"] == ROSTER_EMAIL and meta["contact"] == "Jane Doe"
    assert meta["channel"] == "email" and meta["mode"] == "compose"


def test_the_stored_address_has_one_deciding_function():
    """Q342 b is in review: what a blank TO stores is decided in od.stored_to alone."""
    assert od.stored_to("", ROSTER_EMAIL) == od.stored_to(ROSTER_EMAIL, ROSTER_EMAIL)
    assert od.stored_to("", "") == ""


def test_log_artifact_reaches_the_log_and_is_stored(repo, opener):
    assert opener(draft_text(extra="LOG-ARTIFACT: none")) == 0
    argv = od.networking_log_argv("Jane Doe", "2026-01-01", "email", "s", "b", artifact="cv:x")
    assert "--artifact=cv:x" in argv and "--direction" in argv and "--capture" not in argv


def test_log_id_recovers_after_a_refused_log_and_a_second_is_refused(repo, opener, monkeypatch,
                                                                     capsys):
    real = od.log_entry_for_capture
    monkeypatch.setattr(od, "log_entry_for_capture", lambda cid: (False, "forced: x"))
    assert opener(draft_text()) == 1
    out = capsys.readouterr().out
    cid = metas(repo)[0]["id"]
    assert f"open_draft.py --log {cid}" in out and "#### " not in networking_text(repo)
    monkeypatch.setattr(od, "log_entry_for_capture", real)
    assert od.cli(["--log", cid]) == 0
    assert networking_text(repo).count("#### ") == 1 and metas(repo)[0].get("networking")
    assert od.cli(["--log", cid]) == 1
    assert "capture_already_linked" in capsys.readouterr().out
    assert networking_text(repo).count("#### ") == 1


def test_log_id_refuses_a_capture_with_no_contact_and_an_unknown_one(repo, monkeypatch, capsys):
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    monkeypatch.setattr(od, "REPO_ROOT", str(repo))
    cid = dc.capture(draft_text(), kind="email")
    assert od.cli(["--log", cid]) == 1 and "capture_has_no_contact" in capsys.readouterr().out
    assert od.cli(["--log", "nope"]) == 1 and "capture_not_found" in capsys.readouterr().out


def test_the_preflight_refuses_what_log_would_before_anything_opens(repo, opener, capsys):
    # log refuses '<!--' in a summary (comment_in_text): the open is refused with nothing written
    assert opener(draft_text(summary="a <!-- b")) == 2
    assert "comment_in_text" in capsys.readouterr().out
    assert opener.opened == [] and opener.draft.exists() and not (repo / "captures").exists()
    assert "#### " not in networking_text(repo)


@pytest.mark.parametrize("extra,code", [("CHANNEL: linkedin", "channel_mismatch")])
def test_a_channel_that_does_not_fit_the_mode_is_refused(repo, opener, capsys, extra, code):
    raw = "CONTACT: Jane Doe\nSUMMARY: s\nCHANNEL: linkedin\nTO: " + ROSTER_EMAIL + "\nBODY:\nHi\n"
    assert opener(raw) == 2 and code in capsys.readouterr().out and opener.opened == []


def test_paste_mode_with_linkedin_logs_a_linkedin_entry(repo, opener):
    raw = "CONTACT: Jane Doe\nSUMMARY: Note\nCHANNEL: linkedin\nBODY:\nHi Jane\n"
    assert opener(raw) == 0 and opener.opened == []
    assert re.search(r"#### \d{4}-\d\d-\d\d \| linkedin \| Note", networking_text(repo))
    assert metas(repo)[0]["mode"] == "paste"


# --- Q347 survivors: pending refusal (G77 c), the not-captured finish, the no-argument entry ---

def test_a_second_draft_for_a_contact_with_a_pending_one_is_refused_and_opens_nothing(
        repo, opener, capsys):
    assert opener(draft_text()) == 0
    (first,) = metas(repo)
    capsys.readouterr()
    assert opener(draft_text(summary="A second note")) == 2
    out = capsys.readouterr().out
    assert "pending draft" in out
    assert len(opener.opened) == 1                  # only the first draft ever opened
    assert [m["id"] for m in metas(repo)] == [first["id"]]
    assert opener.draft.exists()                    # the refused draft was not consumed
    assert networking_text(repo).count("#### ") == 1


def test_a_second_draft_is_accepted_once_the_first_is_settled(repo, opener):
    assert opener(draft_text()) == 0
    (first,) = metas(repo)
    dc.confirm(first["id"], "not-sent")
    assert opener(draft_text(summary="A second note")) == 0
    assert len(opener.opened) == 2 and len(metas(repo)) == 2


def test_an_unreadable_capture_store_refuses_the_open_instead_of_skipping_the_check(
        repo, opener, capsys):
    (repo / "captures" / "broken").mkdir(parents=True)     # a store directory with no meta.json
    assert opener(draft_text()) == 2
    assert "capture_store_unreadable" in capsys.readouterr().out
    assert opener.opened == [] and opener.draft.exists()
    assert networking_text(repo).count("#### ") == 0


def test_a_draft_that_could_not_be_captured_exits_one_and_is_consumed(
        repo, opener, monkeypatch, capsys):
    monkeypatch.setattr(od, "record_draft", lambda *a, **k: None)
    assert opener(draft_text()) == 1
    out = capsys.readouterr().out
    assert "the draft was not captured" in out and "Recover it with" not in out
    assert not opener.draft.exists()                # consumed, so it is not opened twice
    assert networking_text(repo).count("#### ") == 0


def test_cli_with_no_arguments_opens_the_pending_draft(monkeypatch):
    calls = []
    monkeypatch.setattr(od, "main", lambda: calls.append("main"))
    assert od.cli([]) == 0 and calls == ["main"]


def test_run_log_reports_a_writer_that_died_without_json_and_reads_a_good_result(monkeypatch):
    class Dead:
        returncode, stdout, stderr = 1, "", "Traceback: boom"

    class Good:
        returncode, stdout, stderr = 0, '{"status": "ok"}\n', ""
    monkeypatch.setattr(od.subprocess, "run", lambda *a, **k: Dead)
    ok, why = od.run_log(["x"])
    assert ok is False and why == "log_failed: exit 1, no JSON (Traceback: boom)"
    monkeypatch.setattr(od.subprocess, "run", lambda *a, **k: Good)
    assert od.run_log(["x"]) == (True, "")


def test_a_followup_line_reaches_the_logged_entry(repo, opener):
    assert opener(draft_text(extra="FOLLOWUP: call her")) == 0
    assert "**Follow-up:** call her" in networking_text(repo)
    assert metas(repo)[0]["networking"]             # linked, so the entry was not refused


def test_a_body_line_that_looks_like_a_form_line_is_body_text(repo, opener):
    assert opener(draft_text(body="Hi,\nSUMMARY: my notes\nNick\n")) == 0
    assert len(opener.opened) == 1 and "> SUMMARY: my notes" in networking_text(repo)


def test_only_personal_is_true_for_listed_recipients_and_false_for_anyone_else(monkeypatch):
    import check_draft_voice
    monkeypatch.setattr(check_draft_voice, "load_personal_recipients", lambda: {PERSONAL})
    assert od.only_personal(PERSONAL) is True
    assert od.only_personal(f"{PERSONAL}, stranger@example.com") is False
