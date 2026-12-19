"""The Gmail Sent match compares the values stored in the entry's capture marker (G73, G74).

Page DP-121326-S7-1 v582 b244cac1. Rows T9, T21, T23 and round-15 finding 3266.F2 (the marker
time is an aware UTC instant; a shifted TZ never lets an earlier message match). Every test
passes a fake Gmail service as the `service` argument; sent_artifact_check.connect is patched
to raise, so no test reaches tools/gmail_token.json.
"""
import os
import re
import sys
import time

import pytest

from sent_support import (settle, FakeGmail, FakeTty, ROSTER_EMAIL, gmail_message, has_outbound,
                          log_capture, logged_entry, make_repo, networking_text, nw,
                          open_capture, TOOLS_DIR)

sys.path.insert(0, str(TOOLS_DIR))
import networking_write as nwmod  # noqa: E402
import sent_artifact_check  # noqa: E402


@pytest.fixture(autouse=True)
def no_live_gmail(monkeypatch):
    """The suite guard of T23: connect raises, so a test that supplies no service gets
    gmail_unreadable on every machine, token or not."""
    def boom(*a, **k):
        raise RuntimeError("test reached sent_artifact_check.connect")
    monkeypatch.setattr(sent_artifact_check, "connect", boom)
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")),
                        raising=False)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def record(repo, entry, service, **kw):
    return nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=service, **kw)


def test_gmail_match_writes_outbound_and_a_proof_line(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    svc = FakeGmail([gmail_message("m1", ROSTER_EMAIL)])
    res = record(repo, entry, svc)
    assert res["status"] == "ok" and res["proof"] == "gmail"
    text = networking_text(repo)
    assert "(outbound)" in text
    assert re.search(rf"<!-- sent-proof: gmail m1 \S+ to {re.escape(ROSTER_EMAIL)} -->", text)
    assert all(c[0] != "get" or c[1]["format"] == "metadata" for c in svc.calls)


@pytest.mark.parametrize("messages,reason", [
    ([], "no_match"),
    ([gmail_message("a", ROSTER_EMAIL), gmail_message("b", ROSTER_EMAIL)], "ambiguous"),
    ([gmail_message("d", ROSTER_EMAIL, labels=("DRAFT",))], "no_match"),
    ([gmail_message("o", "other@example.com")], "no_match"),
    ([gmail_message("e", ROSTER_EMAIL, at=time.time() - 3600)], "no_match"),
    ([gmail_message("s", ROSTER_EMAIL, subject="Something else")], "no_match"),
])
def test_unconfirmed_results_leave_the_entry_plain(repo, monkeypatch, messages, reason):
    cid, entry, before = logged_entry(repo, monkeypatch)
    res = record(repo, entry, FakeGmail(messages))
    assert res["status"] == "error" and res["code"] == "send_unconfirmed"
    assert res["reason"] == reason
    text = networking_text(repo)
    assert not has_outbound(repo)
    assert f"<!-- send: unconfirmed {reason} " in text
    assert "(outbound)" not in text and "sent-proof" not in text
    assert (repo / "data" / "outreach-log.md").read_text().count("| Sent |") == 0


def test_service_that_raises_is_gmail_unreadable(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    res = record(repo, entry, FakeGmail(raises=RuntimeError("network")))
    assert res["code"] == "send_unconfirmed" and res["reason"] == "gmail_unreadable"
    assert not has_outbound(repo)


def test_stored_cc_must_be_among_the_recipients(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch, cc="cc1@example.com, cc2@example.com")
    miss = FakeGmail([gmail_message("m", ROSTER_EMAIL, cc="cc1@example.com")])
    assert record(repo, entry, miss)["reason"] == "no_match"
    hit = FakeGmail([gmail_message("m", ROSTER_EMAIL, cc="cc1@example.com",
                                   bcc="cc2@example.com")])
    res = record(repo, entry, hit)
    assert res["status"] == "ok"


def test_stored_address_in_bcc_only_matches(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    res = record(repo, entry, FakeGmail([gmail_message("b", "x@example.com", bcc=ROSTER_EMAIL)]))
    assert res["status"] == "ok"


def test_an_id_claimed_by_another_entry_does_not_match(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    assert record(repo, entry, FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))["status"] == "ok"
    settle(repo, cid)
    cid2 = open_capture(repo, monkeypatch, summary="Second note")
    out, rc = log_capture(repo, cid2, summary="Second note")
    assert rc == 0, out
    entry2 = {**entry, "summary": "Second note", "capture": cid2}
    res = record(repo, entry2, FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["code"] == "send_unconfirmed"


def test_the_roster_email_is_never_read_at_confirm(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    path = repo / "data" / "networking.md"
    path.write_text(path.read_text().replace(f"| {ROSTER_EMAIL} |", "| — |"), encoding="utf-8")
    res = record(repo, entry, FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["status"] == "ok"


def test_edited_with_an_explicit_id_ignores_the_subject(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    svc = FakeGmail([gmail_message("m9", ROSTER_EMAIL, subject="Totally different")])
    res = record(repo, entry, svc, outcome="edited", sent_message_id="m9")
    assert res["status"] == "ok" and res["proof"] == "gmail"
    settle(repo, cid)
    other = FakeGmail([gmail_message("m8", "elsewhere@example.com")])
    cid2 = open_capture(repo, monkeypatch, summary="Third")
    log_capture(repo, cid2, summary="Third")
    res2 = record(repo, {**entry, "summary": "Third", "capture": cid2}, other,
                  outcome="edited", sent_message_id="m8")
    assert res2["reason"] == "no_match"


def test_unchanged_with_a_different_subject_is_no_match(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    svc = FakeGmail([gmail_message("m7", ROSTER_EMAIL, subject="Other subject")])
    assert record(repo, entry, svc, outcome="unchanged")["reason"] == "no_match"


def test_re_prefix_and_case_do_not_change_the_subject_hash(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch, subject="Intro")
    svc = FakeGmail([gmail_message("m6", ROSTER_EMAIL, subject="RE: intro")])
    assert record(repo, entry, svc)["status"] == "ok"


def test_no_service_and_a_raising_connect_is_gmail_unreadable(repo, monkeypatch):
    for var in ("SENT_CHECK_FIXTURE", "GMAIL_FIXTURE"):
        monkeypatch.setenv(var, str(repo / "fixture.json"))
    (repo / "fixture.json").write_text('{"messages": []}')
    cid, entry, _ = logged_entry(repo, monkeypatch)
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo)
    assert res["code"] == "send_unconfirmed" and res["reason"] == "gmail_unreadable"
    assert not has_outbound(repo)


def test_marker_time_is_an_aware_utc_instant_under_a_shifted_tz(repo, monkeypatch):
    """3266.F2: the stored time is the tool clock as an aware instant. Under TZ=Etc/GMT+12 a
    message sent an hour BEFORE the log must not match."""
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Jane Doe", "--date", time.strftime("%Y-%m-%d"), "--type", "email",
                 "--summary", "Intro note", "--content", "Hi Jane,\n\nNick", "--direction",
                 "none", "--capture", cid, "--artifact", "none", "--no-todo",
                 extra_env={"TZ": "Etc/GMT+12"})
    assert rc == 0, out
    marker = re.search(r"<!-- capture \S+ to \S+ (?:subject-sha256 \S+ )?at (\S+) -->",
                       networking_text(repo))
    assert marker and re.search(r"(Z|[+-]00:00)$", marker.group(1)), marker and marker.group(1)
    entry = {"date": time.strftime("%Y-%m-%d"), "type": "email", "summary": "Intro note",
             "capture": cid}
    earlier = FakeGmail([gmail_message("early", ROSTER_EMAIL, at=time.time() - 3600)])
    assert nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=earlier)["reason"] \
        == "no_match"


def test_a_stored_time_with_no_zone_is_refused_no_match(repo, monkeypatch):
    cid, entry, _ = logged_entry(repo, monkeypatch)
    path = repo / "data" / "networking.md"
    text = re.sub(r"( at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(Z|[+-]00:00)", r"\1", path.read_text())
    path.write_text(text, encoding="utf-8")
    res = record(repo, entry, FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["code"] == "send_unconfirmed" and not has_outbound(repo)
