"""A send is recorded only on proof from outside output/draft-captures (G73, G75).

Page DP-121326-S7-1 v582 b244cac1. Rows T10, T24, T26, T32, T34 and C3 (wave 1). The proof is
a Gmail Sent match (test_sent_check.py) or the owner's exact line at a prompt on the controlling
terminal. Nothing a capture folder, a flag, an environment variable or a pipe supplies counts.
"""
import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import sys

import pytest

from frozen_clock import local_noon
from sent_support import (settle, FakeGmail, FakeTty, ROSTER_EMAIL, gmail_message, has_outbound,
                          log_capture, logged_entry, make_repo, networking_text, nw,
                          open_capture, run_tool, run_with_pty, TOOLS_DIR)

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import networking_write as nwmod  # noqa: E402
import sent_artifact_check  # noqa: E402

TODAY = None      # set for each test by today_at_local_noon
REAL_OPEN_TTY = nwmod._open_tty     # the autouse fixture below replaces it for every test


@pytest.fixture(autouse=True)
def today_at_local_noon(monkeypatch):
    """TODAY is set per test, not at import: a suite that crosses midnight would otherwise
    compare the import day with the tool's day."""
    with local_noon() as today:
        monkeypatch.setitem(globals(), "TODAY", today)
        yield


@pytest.fixture(autouse=True)
def no_live_gmail_or_tty(monkeypatch):
    monkeypatch.setattr(sent_artifact_check, "connect",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("connect reached")))
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")),
                        raising=False)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def blank_to_entry(repo, monkeypatch, summary="Blank note"):
    """An entry that holds no stored address because its contact has no roster Email at open
    time (Sam Roe). Unaffected by RULING Q342 b, which changes only a blank TO for a contact
    that HAS a roster Email."""
    cid = open_capture(repo, monkeypatch, to=None, summary=summary, contact="Sam Roe")
    out, rc = log_capture(repo, cid, summary=summary, name="Sam Roe")
    assert rc == 0, out
    return cid, {"date": TODAY, "type": "email", "summary": summary, "capture": cid}


def owner_line(name="Sam Roe"):
    return f"SENT {name} {TODAY}"


# ---- T10 -----------------------------------------------------------------------------------

def test_log_out_and_both_without_proof_are_refused(repo, monkeypatch):
    before = networking_text(repo)
    for direction in ("out", "both"):
        out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email",
                     "--summary", "x", "--direction", direction, "--no-todo")
        assert rc != 0 and out.get("code") == "send_unproven", out
    cid = open_capture(repo, monkeypatch)
    for direction in ("out", "both"):
        out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email",
                     "--summary", "Intro note", "--direction", direction, "--capture", cid,
                     "--artifact", "none", "--no-todo")
        assert rc != 0 and out.get("code") in ("send_unproven", "capture_needs_plain"), out
    assert networking_text(repo) == before


def test_mark_sent_with_no_proof_or_a_screenshot_alone_is_unconfirmed(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    shot = repo / "shot.png"
    shot.write_bytes(b"png")
    for extra in ([], ["--screenshot", str(shot)]):
        out, rc = nw(repo, "mark-sent", "Sam Roe", "--capture", cid, *extra)
        assert rc == 1 and out.get("code") == "send_unconfirmed", out
    assert not has_outbound(repo)


@pytest.mark.parametrize("flag", ["--confirmed", "--owner", "--yes"])
def test_no_flag_stands_for_the_owner(repo, monkeypatch, flag):
    cid, entry = blank_to_entry(repo, monkeypatch)
    out, rc = nw(repo, "mark-sent", "Sam Roe", "--capture", cid, flag)
    assert rc != 0 and not has_outbound(repo)


def test_a_message_id_gmail_does_not_hold_proves_nothing(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    out, rc = nw(repo, "mark-sent", "Jane Doe", "--capture", cid, "--sent-message-id", "nope",
                 "--outcome", "edited")
    assert rc == 1 and out.get("code") == "send_unconfirmed" and not has_outbound(repo)


def test_undo_writes_a_retracted_line_and_the_id_cannot_prove_a_second_entry(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    svc = FakeGmail([gmail_message("m1", ROSTER_EMAIL)])
    assert nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=svc)["status"] == "ok"
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo, undo=True)
    assert res["status"] == "ok"
    text = networking_text(repo)
    assert "(outbound)" not in text and re.search(r"<!-- send: retracted \d{4}-\d\d-\d\d -->", text)
    settle(repo, cid)
    cid2 = open_capture(repo, monkeypatch, summary="Again")
    log_capture(repo, cid2, summary="Again")
    entry2 = {**entry, "summary": "Again", "capture": cid2}
    res2 = nwmod.record_sent("Jane Doe", entry2, repo_root=repo, service=svc)
    assert res2["code"] == "send_unconfirmed" and not has_outbound(repo)


# ---- T34: no stored address -------------------------------------------------------------

def test_blank_to_entry_ignores_an_explicit_id_and_needs_the_owner_line(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    svc = FakeGmail([gmail_message("m1", ROSTER_EMAIL)])
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, service=svc,
                            sent_message_id="m1", outcome="edited")
    assert res["code"] == "send_unconfirmed" and res["reason"] == "no_terminal"
    assert not any(c[0] == "get" for c in svc.calls)
    tty = FakeTty(owner_line())
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, service=svc, tty=tty)
    assert res["status"] == "ok" and res["proof"] == "owner"
    assert "this records a send with no Gmail proof" in tty.text
    assert re.search(r"<!-- sent-proof: owner \d{4}-\d\d-\d\d \d\d:\d\d", networking_text(repo))


def test_a_wrong_owner_line_proves_nothing(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    for bad in ("SENT Jane Doe 2020-01-01", "sent jane doe " + TODAY, "yes", "SENT Jane Doe"):
        res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty(bad))
        assert res["code"] == "send_unconfirmed"
    assert not has_outbound(repo)


def test_owner_line_with_a_screenshot_records_its_sha256(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    shot = repo / "shot.png"
    shot.write_bytes(b"png-bytes")
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty(owner_line()),
                            screenshot=str(shot))
    assert res["status"] == "ok"
    assert f" shot {hashlib.sha256(b'png-bytes').hexdigest()}" in networking_text(repo)


def test_two_entries_matching_by_date_type_summary_are_ambiguous(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    settle(repo, cid)
    cid2 = open_capture(repo, monkeypatch, to=None, summary="Blank note", contact="Sam Roe")
    log_capture(repo, cid2, summary="Blank note", name="Sam Roe")
    out, rc = nw(repo, "mark-sent", "Sam Roe", "--date", TODAY, "--type", "email",
                 "--summary", "Blank note")
    assert out.get("code") == "ambiguous_entry" and rc == 1


def test_a_duplicated_capture_marker_is_ambiguous_not_the_first_match(repo, monkeypatch):
    """Two entries carrying the same capture marker (a hand edit or a double write): mark-sent
    by --capture refuses ambiguous_entry and changes neither, instead of taking the first."""
    from sent_support import logged_entry
    cid, entry, text = logged_entry(repo, monkeypatch)
    lines = text.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("#### ") and TODAY in l)
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith(("#### ", "### ")))
    block = lines[start:end]
    assert any(f"capture {cid}" in l for l in block), block
    path = repo / "data" / "networking.md"
    path.write_text("\n".join(lines[:end] + block + lines[end:]), encoding="utf-8")
    before = path.read_bytes()
    assert networking_text(repo).count(f"capture {cid}") == 2
    out, rc = nw(repo, "mark-sent", "Jane Doe", "--capture", cid)
    assert rc != 0 and out.get("code") == "ambiguous_entry", out
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["code"] == "ambiguous_entry"
    assert path.read_bytes() == before and not has_outbound(repo)


def test_a_capture_with_no_entry_gives_capture_has_no_entry(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "mark-sent", "Jane Doe", "--capture", cid)
    assert rc == 1 and out.get("code") == "capture_has_no_entry"
    assert networking_text(repo).count("capture ") == 0


# ---- T24 / T26: the capture folder cannot record a send -----------------------------------

def forge_states(repo, cid):
    """Each state of the store in turn; yields a label after changing it."""
    d = repo / "captures" / cid
    meta = json.loads((d / "meta.json").read_text())
    yield "forged-sent", lambda: (d / "meta.json").write_text(json.dumps(
        {**meta, "status": "edited", "sent_message_id": "forged",
         "networking": {"name": "Jane Doe"}}))
    yield "truncated", lambda: (d / "meta.json").write_text('{"id": ')
    yield "moved", lambda: shutil.move(str(d), str(repo / "moved"))
    yield "deleted", lambda: shutil.rmtree(d, ignore_errors=True)


def test_capture_folder_in_any_state_cannot_record_sent(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    for label, change in forge_states(repo, cid):
        change()
        out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email",
                     "--summary", "x", "--direction", "out", "--no-todo")
        assert rc != 0 and out.get("code") in ("send_unproven", "pending_draft",
                                                "capture_store_unreadable"), (label, out)
        res = nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=FakeGmail([]))
        assert res["code"] == "send_unconfirmed", label
        assert not has_outbound(repo), label


def test_a_capture_folder_missing_still_records_the_same_entry_on_a_match(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    shutil.rmtree(repo / "captures")
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["status"] == "ok"


def test_hand_edited_networking_is_found_by_audit_sent(repo, monkeypatch):
    path = repo / "data" / "networking.md"
    path.write_text(path.read_text().replace(
        "### Jane Doe — Acme Corp\n",
        "### Jane Doe — Acme Corp\n\n#### 2026-12-01 | email (outbound) | by hand\n\n"
        "**Follow-up:** —\n"), encoding="utf-8")
    out, rc = nw(repo, "audit-sent")
    assert rc == 0 and out.get("status") == "ok"
    assert out.get("legacy") and not out.get("without_proof_after_landing")


# ---- T32: in process, prompt off stdout ---------------------------------------------------

def test_confirm_runs_in_process_and_the_prompt_stays_on_the_tty(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    meta_path = repo / "captures" / cid / "meta.json"
    link = json.loads(meta_path.read_text())["networking"]
    assert link["repo_root"] == str(repo.resolve())
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("child process"))
    tty = FakeTty(owner_line())
    meta = dc.confirm(cid, "unchanged", service=FakeGmail([]), tty=tty)
    assert meta["status"] == "unchanged"
    assert "Blank note" in tty.text and "this records a send with no Gmail proof" in tty.text
    assert "sent-proof: owner" in networking_text(repo)


def test_confirm_prints_one_json_object_and_the_prompt_only_on_the_terminal(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    out, tty_text, rc = run_with_pty("draft_capture.py", repo, "confirm", cid, "unchanged",
                                     owner_line=owner_line())
    assert rc == 0, (out, tty_text)
    assert json.loads(out)["status"] in ("ok", "unchanged")
    assert "this records a send with no Gmail proof" in tty_text
    assert "this records a send" not in out and "Blank note" not in out.split('"summary"')[0]


# ---- C3: the grid ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind,input_,proven", [
    ("owner-exact", "exact", True),
    ("owner-wrong", "SENT nobody", False),
    ("stdin-piped", "piped", False),
    ("no-terminal", "none", False),
])
def test_sent_recorded_only_on_recognized_proof(repo, monkeypatch, kind, input_, proven):
    cid, entry = blank_to_entry(repo, monkeypatch)
    if input_ in ("exact", "SENT nobody"):
        line = owner_line() if input_ == "exact" else input_
        out, tty_text, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo,
                                         "mark-sent", "Sam Roe", "--capture", cid,
                                         owner_line=line)
    else:
        out, rc = nw(repo, "mark-sent", "Sam Roe", "--capture", cid,
                     stdin=owner_line() if input_ == "piped" else None)
    assert has_outbound(repo) is proven
    assert ("sent-proof" in networking_text(repo)) is proven


# ---- Round 16 findings 3270.F6 and 3269.F4 (page v633 648acc6a) ----------------------------

def test_a_no_match_on_a_stored_address_falls_to_the_owner_line_in_the_same_call(repo, monkeypatch):
    """3270.F6: with a terminal, a Gmail no_match opens the owner prompt in the same record_sent
    call; the right line proves the entry (proof owner), no line leaves send_unconfirmed no_match."""
    from sent_support import logged_entry
    cid, entry, _ = logged_entry(repo, monkeypatch)
    none = FakeGmail([gmail_message("mx", "other@example.com")])
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=none, tty=FakeTty("no"))
    assert res["code"] == "send_unconfirmed" and res["reason"] == "no_match"
    assert not has_outbound(repo)
    tty = FakeTty(f"SENT Jane Doe {TODAY}")
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=none, tty=tty)
    assert res["status"] == "ok" and res["proof"] == "owner" and has_outbound(repo)


def test_confirm_takes_sent_message_id_and_no_message_id_spelling(repo):
    """3269.F4: the flag is --sent-message-id on confirm and on mark-sent; --message-id is
    not a flag of either (argparse: unrecognized arguments)."""
    from sent_support import run_tool
    import subprocess
    import sys as _sys
    from sent_support import TOOLS_DIR as T
    def run(script, *argv):
        r = subprocess.run([_sys.executable, str(T / script), *argv], capture_output=True,
                           text=True, encoding="utf-8", env={**__import__("os").environ,
                           "DRAFT_CAPTURE_DIR": str(repo / "captures"), "PYTHONIOENCODING": "utf-8"},
                           start_new_session=True, input="")
        return r.stdout + r.stderr
    assert "unrecognized arguments" not in run("draft_capture.py", "confirm", "ID", "edited",
                                              "--sent-message-id", "m1")
    assert "unrecognized arguments: --message-id" in run("draft_capture.py", "confirm", "ID",
                                                        "edited", "--message-id", "m1")
    assert "unrecognized arguments" not in run("networking_write.py", "--repo-root", str(repo),
                                              "mark-sent", "Jane Doe", "--capture", "x",
                                              "--sent-message-id", "m1")
    assert "--message-id" in run("networking_write.py", "--repo-root", str(repo), "mark-sent",
                                 "Jane Doe", "--capture", "x", "--message-id", "m1") \
        and "unrecognized" in run("networking_write.py", "--repo-root", str(repo), "mark-sent",
                                  "Jane Doe", "--capture", "x", "--message-id", "m1")


# ---- Survivors of tools/networking_write.py (RULING Q347 a) --------------------------------

def test_a_time_marker_above_the_capture_marker_does_not_hide_the_capture(repo, monkeypatch):
    """`log --time` writes `<!-- time: -->` above the capture marker. The capture is still the
    entry's marker: Gmail proves it, an unknown id finds nothing, and the entry is one hit."""
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--time", "9:30 AM", "--type",
                 "email", "--summary", "Intro note", "--content", "Hi Jane,\n\nNick",
                 "--direction", "none", "--capture", cid, "--artifact", "none", "--no-todo")
    assert rc == 0, out
    assert "<!-- time: 09:30 -->\n<!-- capture " in networking_text(repo)
    entry = {"date": TODAY, "type": "email", "summary": "Intro note", "capture": cid}
    before = networking_text(repo)
    res = nwmod.record_sent("Jane Doe", {**entry, "capture": "20200101-000000-nope"},
                            repo_root=repo, service=FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["code"] == "capture_has_no_entry" and networking_text(repo) == before
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["status"] == "ok" and res["proof"] == "gmail", res
    assert "<!-- sent-proof: gmail m1 " in networking_text(repo)


def test_an_unreadable_screenshot_is_refused_and_the_log_is_not_touched(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    before = networking_text(repo)
    missing = repo / "no-such-shot.png"
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty(owner_line()),
                            screenshot=str(missing))
    assert res["status"] == "error" and res["code"] == "screenshot_unreadable", res
    assert networking_text(repo) == before
    out, rc = nw(repo, "mark-sent", "Sam Roe", "--capture", cid, "--screenshot", str(missing))
    assert rc == 1 and out.get("code") == "screenshot_unreadable", out
    assert networking_text(repo) == before
    shot = repo / "shot.png"
    shot.write_bytes(b"png")
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty(owner_line()),
                            screenshot=str(shot))
    assert res["status"] == "ok" and res["proof"] == "owner"


def test_one_unconfirmed_reason_is_written_once_and_a_dry_run_writes_none(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    for _ in range(2):
        out, rc = nw(repo, "mark-sent", "Sam Roe", "--capture", cid)
        assert rc == 1 and out.get("code") == "send_unconfirmed", out
    assert networking_text(repo).count("<!-- send: unconfirmed no_terminal ") == 1
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty("wrong line"))
    assert res["code"] == "send_unconfirmed" and res["reason"] == "owner_line"
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty("wrong line"))
    text = networking_text(repo)
    assert text.count("<!-- send: unconfirmed owner_line ") == 1
    assert text.count("<!-- send: unconfirmed no_terminal ") == 1 and not has_outbound(repo)
    before = text
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty("wrong line"),
                            dry_run=True)
    assert res["code"] == "send_unconfirmed" and networking_text(repo) == before


def test_record_sent_holds_the_networking_lock_unless_locked_or_dry_run(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    taken = []
    real = nwmod.networking_lock

    @contextlib.contextmanager
    def spy(path, dry_run):
        taken.append(dry_run)
        with real(path, dry_run):
            yield
    monkeypatch.setattr(nwmod, "networking_lock", spy)
    nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty("wrong line"))
    assert taken == [False]
    nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty("wrong line"), locked=True)
    nwmod.record_sent("Sam Roe", entry, repo_root=repo, tty=FakeTty("wrong line"), dry_run=True)
    assert taken == [False]


def test_audit_sent_lists_only_the_outbound_entries_that_have_no_proof(repo):
    path = repo / "data" / "networking.md"
    path.write_text(path.read_text().replace(
        "### Jane Doe \u2014 Acme Corp\n",
        "### Jane Doe \u2014 Acme Corp\n\n"
        "#### 2026-12-01 | email (outbound) | old unproven\n\n**Follow-up:** \u2014\n\n"
        "#### 2026-12-02 | email (outbound) | old proven\n"
        "<!-- sent-proof: owner 2026-12-02 09:00 -->\n\n**Follow-up:** \u2014\n\n"
        "#### 2027-01-05 | email (outbound) | new unproven\n\n**Follow-up:** \u2014\n\n"
        "#### 2027-01-06 | email (outbound) | new proven\n"
        "<!-- sent-proof: owner 2027-01-06 09:00 -->\n\n**Follow-up:** \u2014\n"),
        encoding="utf-8")
    out, rc = nw(repo, "audit-sent")
    assert rc == 0 and out.get("status") == "ok", out
    assert [e["summary"] for e in out["legacy"]] == ["old unproven"]
    assert [e["summary"] for e in out["without_proof_after_landing"]] == ["new unproven"]


def test_a_draft_with_no_subject_stores_no_subject_hash_and_matches_any_subject(repo,
                                                                                  monkeypatch):
    cid = open_capture(repo, monkeypatch, subject=None)
    out, rc = log_capture(repo, cid)
    assert rc == 0, out
    marker = next(l for l in networking_text(repo).split("\n") if l.startswith("<!-- capture "))
    assert "subject-sha256" not in marker
    entry = {"date": TODAY, "type": "email", "summary": "Intro note", "capture": cid}
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("m1", ROSTER_EMAIL,
                                                             subject="Anything at all")]))
    assert res["status"] == "ok" and res["proof"] == "gmail", res
    settle(repo, cid)
    cid2 = open_capture(repo, monkeypatch, subject="Hello there", summary="Second note")
    out, rc = log_capture(repo, cid2, summary="Second note")
    assert rc == 0, out
    assert any(l.startswith("<!-- capture " + cid2) and " subject-sha256 " in l
               for l in networking_text(repo).split("\n"))


# ---- The owner's terminal, with a fake /dev/tty: nothing here opens a real terminal ----------

class RecordingDev:
    """A stand-in for one /dev/tty handle that records what is done to it, in order."""

    def __init__(self, log, label, lines=(), fail_read=False):
        self.log, self.label, self.lines, self.fail_read = log, label, list(lines), fail_read
        self.closed = False

    def write(self, text):
        self.log.append((self.label, "write"))
        return len(text)

    def flush(self):
        self.log.append((self.label, "flush"))

    def readline(self):
        self.log.append((self.label, "readline"))
        if self.fail_read:
            raise OSError("terminal gone")
        return (self.lines.pop(0) + "\n") if self.lines else ""

    def close(self):
        self.log.append((self.label, "close"))
        self.closed = True


def test_the_tty_object_opens_dev_tty_twice_and_flushes_and_closes_both(monkeypatch):
    log, opened = [], []

    def fake_open(path, mode="r", **kw):
        opened.append((path, mode))
        return RecordingDev(log, mode)
    monkeypatch.setattr(nwmod, "open", fake_open, raising=False)
    tty = nwmod._Tty()
    assert opened == [("/dev/tty", "w"), ("/dev/tty", "r")]
    tty.write("x")
    tty.flush()
    assert log == [("w", "write"), ("w", "flush")]
    tty.close()
    assert log[-2:] == [("w", "close"), ("r", "close")]


def test_the_tty_object_closes_its_first_handle_when_the_second_open_fails(monkeypatch):
    made = []

    def fake_open(path, mode="r", **kw):
        if mode == "r":
            raise OSError("cannot open for reading")
        made.append(RecordingDev([], mode))
        return made[-1]
    monkeypatch.setattr(nwmod, "open", fake_open, raising=False)
    with pytest.raises(OSError):
        nwmod._Tty()
    assert len(made) == 1 and made[0].closed


def test_the_terminal_is_not_opened_unless_stdin_is_a_terminal(monkeypatch):
    opened = []
    monkeypatch.setattr(nwmod, "open", lambda path, mode="r", **kw: opened.append(mode)
                        or RecordingDev([], mode), raising=False)
    monkeypatch.setattr(nwmod.os, "isatty", lambda fd: False)
    with pytest.raises(OSError):
        REAL_OPEN_TTY()
    assert opened == []
    monkeypatch.setattr(nwmod, "_open_tty", REAL_OPEN_TTY)
    assert nwmod.owner_line_prompt("shown", "SENT x") == (False, "no_terminal")
    assert opened == []
    monkeypatch.setattr(nwmod.os, "isatty", lambda fd: True)
    tty = REAL_OPEN_TTY()
    assert isinstance(tty, nwmod._Tty) and opened == ["w", "r"]


def test_the_prompt_is_flushed_before_the_read_and_an_owned_terminal_is_closed(monkeypatch):
    log = []
    own = RecordingDev(log, "own", ["SENT Jane Doe 2026-01-01"])
    monkeypatch.setattr(nwmod, "_open_tty", lambda: own)
    assert nwmod.owner_line_prompt("shown", "SENT Jane Doe 2026-01-01") == (True, "owner_line")
    assert [a for _, a in log] == ["write", "flush", "readline", "close"]
    wrong = RecordingDev([], "own", ["SENT Jane Doe"])
    monkeypatch.setattr(nwmod, "_open_tty", lambda: wrong)
    assert nwmod.owner_line_prompt("shown", "SENT Jane Doe 2026-01-01") == (False, "owner_line")
    assert wrong.closed


def test_a_terminal_handed_in_is_not_closed_and_one_that_fails_to_read_is_no_terminal(
        repo, monkeypatch):
    lent = RecordingDev([], "lent", ["SENT x"])
    assert nwmod.owner_line_prompt("shown", "SENT x", lent) == (True, "owner_line")
    assert not lent.closed
    broken = RecordingDev([], "own", fail_read=True)
    monkeypatch.setattr(nwmod, "_open_tty", lambda: broken)
    assert nwmod.owner_line_prompt("shown", "SENT x") == (False, "no_terminal")
    assert broken.closed
    cid, entry = blank_to_entry(repo, monkeypatch)
    before = networking_text(repo)
    res = nwmod.record_sent("Sam Roe", entry, repo_root=repo,
                            tty=RecordingDev([], "lent", fail_read=True))
    assert res["code"] == "send_unconfirmed" and res["reason"] == "no_terminal", res
    assert networking_text(repo).count("<!-- send: unconfirmed no_terminal ") == 1
    assert not has_outbound(repo) and networking_text(repo) != before


def test_mark_sent_prints_one_result_object_for_a_real_run_and_a_dry_run(repo, monkeypatch):
    cid, entry = blank_to_entry(repo, monkeypatch)
    before = networking_text(repo)
    out, tty_text, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo,
                                     "--dry-run", "mark-sent", "Sam Roe", "--capture", cid,
                                     owner_line=owner_line())
    res = json.loads(out.strip().splitlines()[-1])
    assert rc == 0 and res["status"] == "ok" and res["dry_run"] is True, (out, tty_text)
    assert res["summary"].startswith("Would mark Sam Roe entry (line ")
    assert res["proof"] == "owner" and res["changed"] is True
    assert networking_text(repo) == before
    out, tty_text, rc = run_with_pty("networking_write.py", repo, "--repo-root", repo,
                                     "mark-sent", "Sam Roe", "--capture", cid,
                                     owner_line=owner_line())
    res = json.loads(out.strip().splitlines()[-1])
    assert rc == 0 and res["status"] == "ok" and res["dry_run"] is False, (out, tty_text)
    assert res["summary"].startswith("Marked Sam Roe entry (line ")
    assert res["summary"].endswith("as email (outbound)") and res["action"] == "mark-sent"
    assert res["type"] == "email (outbound)" and res["proof"] == "owner" and res["changed"]
    assert has_outbound(repo)
