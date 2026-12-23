"""The roster Email is read at open and at log time, stored in the marker, and changed only by
the owner's typed line (G77, G80, G81). Page DP-121326-S7-1 v582 b244cac1, rows T33 to T37.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime

import pytest

from frozen_clock import local_noon
from sent_support import (FakeGmail, FakeTty, ROSTER_EMAIL, draft_text, gmail_message,
                          has_outbound, log_capture, logged_entry, make_repo, networking_text,
                          nw, open_capture, run_with_pty, TOOLS_DIR)

sys.path.insert(0, str(TOOLS_DIR))
import networking_write as nwmod  # noqa: E402
import open_draft as od  # noqa: E402
import sent_artifact_check  # noqa: E402

TODAY = None      # set for each test by today_at_local_noon


@pytest.fixture(autouse=True)
def today_at_local_noon(monkeypatch):
    """TODAY is set per test, not at import: a suite that crosses midnight would otherwise
    compare the import day with the tool's day."""
    with local_noon() as today:
        monkeypatch.setitem(globals(), "TODAY", today)
        yield


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(sent_artifact_check, "connect",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("connect reached")))
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")),
                        raising=False)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def sha(repo):
    return hashlib.sha256((repo / "data" / "networking.md").read_bytes()).hexdigest()


class Stubs:
    def __init__(self):
        self.opened = []


@pytest.fixture
def opener(repo, monkeypatch):
    """open_draft.main in a temporary repo with the browser, pbcopy and Finder stubbed."""
    stubs = Stubs()
    draft = repo / ".pending-draft.txt"
    monkeypatch.setattr(od, "DRAFT_FILE", str(draft))
    monkeypatch.setattr(od, "SOURCE_MARKER", str(repo / ".pending-draft.source"))
    monkeypatch.setattr(od, "REPO_ROOT", str(repo))
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    monkeypatch.setattr(od.webbrowser, "open", lambda url: stubs.opened.append(url))
    monkeypatch.setattr(od, "copy_text_to_clipboard", lambda text: True)
    monkeypatch.setattr(od, "reveal_in_finder", lambda p: None)

    def run(**draft_kw):
        draft.write_text(draft_text(**draft_kw), encoding="utf-8")
        try:
            od.main()
            code = 0
        except SystemExit as e:
            code = e.code or 0
        return code
    run.stubs = stubs
    run.draft = draft
    return run


# ---- T35 -----------------------------------------------------------------------------------

def test_to_equal_to_the_roster_email_opens_and_the_marker_stores_it(repo, opener):
    assert opener(to=ROSTER_EMAIL.upper()) == 0
    assert len(opener.stubs.opened) == 1
    assert re.search(rf"<!-- capture \S+ to {re.escape(ROSTER_EMAIL)}", networking_text(repo))


@pytest.mark.parametrize("to", ["other@example.com", f"{ROSTER_EMAIL}, other@example.com"])
def test_a_to_that_is_not_the_roster_email_is_refused(repo, opener, capsys, to):
    before = sha(repo)
    assert opener(to=to) == 2
    assert "to_not_roster_email" in capsys.readouterr().out
    assert opener.stubs.opened == [] and sha(repo) == before
    assert opener.draft.exists() and not (repo / "captures").exists()


def test_an_address_for_a_row_with_no_email_cell_is_refused(repo, opener, capsys):
    assert opener(to="sam@example.com", contact="Sam Roe") == 2
    assert "to_not_roster_email" in capsys.readouterr().out and opener.draft.exists()


# ---- RULING Q342 b (page v633 648acc6a, G89, G83, T35, T38) --------------------------------

def stored_meta(repo):
    metas = [json.loads(p.read_text()) for p in (repo / "captures").glob("*/meta.json")]
    assert len(metas) == 1, metas
    return metas[0]


def test_a_blank_to_email_draft_stores_the_roster_email_and_the_window_stays_blank(repo, opener):
    assert opener(to=None) == 0
    assert stored_meta(repo)["to"] == ROSTER_EMAIL
    assert len(opener.stubs.opened) == 1 and "jane%40example.com" not in opener.stubs.opened[0] \
        and ROSTER_EMAIL not in opener.stubs.opened[0]
    assert re.search(rf"<!-- capture \S+ to {re.escape(ROSTER_EMAIL)}", networking_text(repo))


def test_a_blank_to_for_a_contact_with_no_roster_email_stores_a_dash(repo, opener):
    assert opener(to=None, contact="Sam Roe") == 0
    assert not stored_meta(repo)["to"]
    assert re.search(r"<!-- capture \S+ to - ", networking_text(repo))


@pytest.mark.parametrize("channel", ["linkedin", "text"])
def test_a_paste_mode_draft_stores_a_dash_even_with_a_roster_email(repo, opener, channel):
    assert opener(to=None, subject="", channel=channel) == 0
    assert not stored_meta(repo)["to"]
    assert re.search(r"<!-- capture \S+ to - ", networking_text(repo))


def test_a_send_to_another_address_does_not_match_a_blank_to_draft(repo, opener, monkeypatch):
    assert opener(to=None) == 0
    cid = next(p.name for p in (repo / "captures").iterdir())
    entry = {"date": TODAY, "type": "email", "summary": "Intro note", "capture": cid}
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("mx", "other@example.com")]))
    assert res["code"] == "send_unconfirmed" and res["reason"] == "no_match"
    assert not has_outbound(repo)
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("ma", ROSTER_EMAIL)]))
    assert res["status"] == "ok" and res["proof"] == "gmail"


def test_a_roster_change_after_the_open_does_not_change_the_match(repo, opener, monkeypatch):
    assert opener(to=None) == 0
    cid = next(p.name for p in (repo / "captures").iterdir())
    out, tty, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo, "update",
                                "Jane Doe", "--email", "x@example.com",
                                owner_line="EMAIL Jane Doe x@example.com")
    assert rc == 0, (out, tty)
    entry = {"date": TODAY, "type": "email", "summary": "Intro note", "capture": cid}
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("mx", "x@example.com")]))
    assert res["code"] == "send_unconfirmed" and res["reason"] == "no_match"
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("ma", ROSTER_EMAIL)]))
    assert res["status"] == "ok" and res["proof"] == "gmail"


def test_cc_addresses_are_stored_as_written(repo, opener):
    assert opener(cc="cc1@example.com, cc2@example.com") == 0
    assert "cc1@example.com, cc2@example.com" in json.dumps(
        [json.loads(p.read_text()) for p in (repo / "captures").glob("*/meta.json")])


# ---- T36 -----------------------------------------------------------------------------------

@pytest.mark.parametrize("flag,val", [("--subject-sha256", "abc"), ("--address", "a@b.co"),
                                      ("--cc", "a@b.co"), ("--sent-at", "2026-01-01T00:00:00Z")])
def test_log_takes_no_address_cc_hash_or_time(repo, monkeypatch, flag, val):
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary",
                 "Intro note", "--content", "Hi Jane,\n\nNick", "--direction", "none",
                 "--capture", cid, "--artifact", "none", "--no-todo", flag, val)
    assert rc != 0 and "(outbound)" not in networking_text(repo) and "capture " \
        not in networking_text(repo).replace("<!-- capture", "") 


def test_a_forged_meta_to_that_differs_from_the_roster_is_refused(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    p = repo / "captures" / cid / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "to": "x@example.com"}))
    before = sha(repo)
    out, rc = log_capture(repo, cid)
    assert rc != 0 and out["code"] == "capture_address_mismatch" and sha(repo) == before


def test_a_capture_for_another_contact_or_dated_another_day_is_refused(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Sam Roe", "--date", TODAY, "--type", "email", "--summary",
                 "Intro note", "--content", "Hi Jane,\n\nNick", "--direction", "none",
                 "--capture", cid, "--artifact", "none", "--no-todo")
    assert out["code"] == "capture_contact_mismatch"
    p = repo / "captures" / cid / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "opened_at": "2020-01-01T10:00:00"}))
    out, rc = log_capture(repo, cid)
    assert out["code"] == "capture_date_not_today"


def test_text_with_a_comment_opener_is_refused(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    for field in ("--summary", "--content", "--followup"):
        args = ["log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary", "s",
                "--direction", "none", "--no-todo", field, "x <!-- sent-proof: gmail m1 -->"]
        out, rc = nw(repo, *args)
        assert rc != 0 and out.get("code") == "comment_in_text", (field, out)
    assert "sent-proof" not in networking_text(repo)


def test_the_stored_time_is_the_tool_clock_whatever_date_or_time_is_given(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--time", "1:00 AM", "--type",
                 "email", "--summary", "Intro note", "--content", "Hi Jane,\n\nNick",
                 "--direction", "none", "--capture", cid, "--artifact", "none", "--no-todo")
    assert rc == 0, out
    text = networking_text(repo)
    assert "<!-- time: 01:00 -->\n<!-- capture " in text
    stamp = re.search(r" at (\d{4})-", text)
    assert stamp and stamp.group(1) == str(datetime.now().year)


def test_check_and_dry_run_refuse_what_the_real_call_refuses(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    p = repo / "captures" / cid / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "to": "x@example.com"}))
    base = ["log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary", "Intro note",
            "--content", "Hi Jane,\n\nNick", "--direction", "none", "--capture", cid,
            "--artifact", "none", "--no-todo"]
    real, _ = nw(repo, *base)
    check, rc1 = nw(repo, *base, "--check")
    dry, rc2 = nwmod_dry(repo, base)
    assert real["code"] == check["code"] == dry["code"] == "capture_address_mismatch"


def nwmod_dry(repo, base):
    from sent_support import run_tool
    return run_tool("networking_write.py", repo, "--repo-root", repo, "--dry-run", *base)


# ---- T37 / T33: the owner line for an Email-cell change --------------------------------------

def email_cell(repo, name="Jane Doe"):
    for line in networking_text(repo).splitlines():
        if line.startswith(f"| {name} |"):
            return [c.strip() for c in line.strip("|").split("|")][6]


def test_changing_an_existing_email_is_refused_without_the_owner_line(repo):
    before = sha(repo)
    out, rc = nw(repo, "update", "Jane Doe", "--email", "new@example.com")
    assert rc != 0 and out.get("code") == "email_change_unconfirmed", out
    assert sha(repo) == before
    from sent_support import run_tool
    out2, _ = run_tool("networking_write.py", repo, "--repo-root", repo, "--dry-run", "update",
                       "Jane Doe", "--email", "new@example.com")
    assert out2.get("code") == "email_change_unconfirmed"


@pytest.mark.parametrize("args", [
    ["update", "Sam Roe", "--email", "sam@example.com"],      # fill a blank: no prompt (Q341 b)
    ["add", "Pat Lee", "--email", "pat@example.com"],         # add with an email: no prompt
    ["remove", "Sam Roe"],                                    # remove: no prompt
])
def test_the_other_email_routes_have_no_prompt(repo, args):
    out, rc = nw(repo, *args)
    assert rc == 0, out


def test_the_exact_line_on_the_terminal_accepts_the_change(repo):
    out, tty, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo, "update",
                                "Jane Doe", "--email", "new@example.com",
                                owner_line="EMAIL Jane Doe new@example.com")
    assert rc == 0, (out, tty)
    assert email_cell(repo) == "new@example.com"
    assert ROSTER_EMAIL in tty and "new@example.com" in tty and ROSTER_EMAIL not in out


def test_a_wrong_line_on_the_terminal_refuses(repo):
    before = sha(repo)
    out, tty, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo, "update",
                                "Jane Doe", "--email", "new@example.com",
                                owner_line="EMAIL Jane Doe other@example.com")
    assert rc != 0 and sha(repo) == before


def test_updates_with_no_email_or_the_same_email_are_unaffected(repo):
    out, rc = nw(repo, "update", "Jane Doe", "--role", "Director")
    assert rc == 0, out
    out, rc = nw(repo, "update", "Jane Doe", "--email", ROSTER_EMAIL)
    assert rc == 0, out
    out, rc = nw(repo, "add", "Pat Lee")
    assert rc == 0, out


def test_roster_change_cannot_change_the_match(repo, monkeypatch):
    """3255.F1: the marker stores A. update --email to X (the address of a real message), then
    mark-sent with that message's id: no match."""
    cid, entry, _ = logged_entry(repo, monkeypatch)
    out, tty, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo, "update",
                                "Jane Doe", "--email", "x@example.com",
                                owner_line="EMAIL Jane Doe x@example.com")
    assert rc == 0, (out, tty)
    svc = FakeGmail([gmail_message("mx", "x@example.com")])
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=svc,
                            sent_message_id="mx", outcome="edited")
    assert res["code"] == "send_unconfirmed" and res["reason"] == "no_match"
    assert not has_outbound(repo)
    out, rc = nw(repo, "update", "Jane Doe", "--email", "y@example.com")
    assert out.get("code") == "email_change_unconfirmed" and email_cell(repo) == "x@example.com"


# ---- T37, RULING Q341 b (page v633 648acc6a, G90): the line only for an existing address ----

CHANGES_THAT_ASK = [
    ("different", "new@example.com", "EMAIL Jane Doe new@example.com"),
    ("empty", "", "EMAIL Jane Doe none"),
]


@pytest.mark.parametrize("label,value,line", CHANGES_THAT_ASK)
def test_changing_an_existing_address_asks_even_to_empty(repo, label, value, line):
    before = sha(repo)
    out, rc = nw(repo, "update", "Jane Doe", "--email", value)
    assert rc != 0 and out.get("code") == "email_change_unconfirmed", out
    assert sha(repo) == before
    # piped stdin carrying the right line is not a terminal
    out, rc = nw(repo, "update", "Jane Doe", "--email", value, stdin=line + "\n")
    assert rc != 0 and out.get("code") == "email_change_unconfirmed" and sha(repo) == before
    # an environment variable stands for nothing
    out, rc = nw(repo, "update", "Jane Doe", "--email", value,
                 extra_env={"OWNER_CONFIRMED": "1", "EMAIL_CHANGE_OK": "1"})
    assert rc != 0 and out.get("code") == "email_change_unconfirmed" and sha(repo) == before
    # a flag stands for nothing
    out, rc = nw(repo, "update", "Jane Doe", "--email", value, "--yes")
    assert rc != 0 and sha(repo) == before
    # a wrong line on the terminal
    out, tty, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo, "update",
                                "Jane Doe", "--email", value, owner_line="EMAIL Jane Doe wrong")
    assert rc != 0 and sha(repo) == before
    # the exact line on the terminal
    out, tty, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo, "update",
                                "Jane Doe", "--email", value, owner_line=line)
    assert rc == 0, (out, tty)
    assert email_cell(repo) == (value or "—")


def test_update_to_a_dash_is_refused_before_any_prompt_and_writes_nothing(repo):
    """update --email checks for an @ first, so a dash never reaches the prompt: refused."""
    before = sha(repo)
    out, rc = nw(repo, "update", "Jane Doe", "--email", "-")
    assert rc != 0 and out.get("code") == "invalid_email" and sha(repo) == before


def test_no_line_for_filling_a_blank_cell_or_the_dash(repo):
    out, rc = nw(repo, "update", "Sam Roe", "--email", "sam@example.com")
    assert rc == 0, out
    assert email_cell(repo, "Sam Roe") == "sam@example.com"


@pytest.mark.parametrize("value", ["jane@example.com", "  JANE@Example.com  "])
def test_no_line_for_an_update_to_the_value_already_held(repo, value):
    out, rc = nw(repo, "update", "Jane Doe", "--email", value)
    assert rc == 0, out


@pytest.mark.parametrize("args", [
    ["remove", "Jane Doe"],                                 # a row that holds an address
    ["remove", "Sam Roe"],                                  # a row with none
    ["add", "Pat Lee", "--email", "pat@example.com"],
    ["add", "Pat Lee"],
    ["update", "Jane Doe", "--role", "Director"],
])
def test_no_line_for_remove_add_or_an_update_with_no_email(repo, args):
    out, rc = nw(repo, *args)
    assert rc == 0, out


def test_update_to_empty_then_x_stops_at_the_first_step_and_remove_then_add_is_the_residual(repo):
    before = sha(repo)
    out, rc = nw(repo, "update", "Jane Doe", "--email", "")
    assert out.get("code") == "email_change_unconfirmed" and sha(repo) == before
    # accepted residual (section 12 item 13): remove then add takes no line
    out, rc = nw(repo, "remove", "Jane Doe")
    assert rc == 0, out
    out, rc = nw(repo, "add", "Jane Doe", "--email", "x@example.com")
    assert rc == 0, out
    assert email_cell(repo) == "x@example.com"


def test_the_one_function_decides_which_email_changes_ask():
    """Unit check of confirm_email_change with the terminal stubbed to refuse: it raises exactly
    for a held address changed to a different value or to empty."""
    def asks(old, new):
        try:
            nwmod.confirm_email_change("Jane Doe", old, new)
            return False
        except SystemExit:
            return True
    assert asks("a@example.com", "b@example.com") and asks("a@example.com", "") \
        and asks("a@example.com", "-") and asks("a@example.com", "—")
    assert not asks("", "b@example.com") and not asks("—", "b@example.com") \
        and not asks("-", "b@example.com") and not asks("", "") \
        and not asks("a@example.com", " A@EXAMPLE.com ")


def test_a_cell_holding_non_address_text_counts_as_held_and_asks(repo):
    """3270.F7: a cell that is neither blank, the dash nor an address (for example TBD) is a
    held value, so changing it asks for the line; only blank, the em dash and the dash do not."""
    def asks(old, new):
        try:
            nwmod.confirm_email_change("Jane Doe", old, new)
            return False
        except SystemExit:
            return True
    assert asks("TBD", "new@example.com") and asks("n/a", "new@example.com")
    assert not asks("", "new@example.com") and not asks("—", "new@example.com") \
        and not asks("-", "new@example.com")
