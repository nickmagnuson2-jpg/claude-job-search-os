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
from datetime import datetime, timezone

import pytest

from frozen_clock import local_noon
from sent_support import (settle, FakeGmail, FakeTty, ROSTER_EMAIL, gmail_message, has_outbound,
                          log_capture, logged_entry, make_repo, networking_text, nw,
                          open_capture, TOOLS_DIR)

sys.path.insert(0, str(TOOLS_DIR))
import networking_write as nwmod  # noqa: E402
import sent_artifact_check  # noqa: E402


@pytest.fixture(autouse=True)
def at_local_noon():
    """No local midnight between a test's open, its log and its entry date."""
    with local_noon():
        yield


@pytest.fixture(autouse=True)
def no_live_gmail(at_local_noon, monkeypatch):    # requested first, so the zone is restored last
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


# Built inside the test, not at collection: gmail_message stamps now + 120 s, and in a full
# suite this test runs long after collection, when that time is already before the marker.
@pytest.mark.parametrize("messages,reason", [
    (lambda: [], "no_match"),
    (lambda: [gmail_message("a", ROSTER_EMAIL), gmail_message("b", ROSTER_EMAIL)], "ambiguous"),
    (lambda: [gmail_message("d", ROSTER_EMAIL, labels=("DRAFT",))], "no_match"),
    (lambda: [gmail_message("o", "other@example.com")], "no_match"),
    (lambda: [gmail_message("e", ROSTER_EMAIL, at=time.time() - 3600)], "no_match"),
    (lambda: [gmail_message("s", ROSTER_EMAIL, subject="Something else")], "no_match"),
])
def test_unconfirmed_results_leave_the_entry_plain(repo, monkeypatch, messages, reason):
    cid, entry, before = logged_entry(repo, monkeypatch)
    res = record(repo, entry, FakeGmail(messages()))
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
    # The tool's local day is the shifted zone's, so the date is taken there. Both zones are
    # behind UTC; GMT+8 replaces GMT+12 in the two hours around GMT+12's midnight.
    behind = 8 if datetime.now(timezone.utc).hour in (11, 12) else 12
    monkeypatch.setenv("TZ", f"Etc/GMT+{behind}")
    time.tzset()
    today = datetime.now().strftime("%Y-%m-%d")
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Jane Doe", "--date", today, "--type", "email",
                 "--summary", "Intro note", "--content", "Hi Jane,\n\nNick", "--direction",
                 "none", "--capture", cid, "--artifact", "none", "--no-todo")
    assert rc == 0, out
    marker = re.search(r"<!-- capture \S+ to \S+ (?:subject-sha256 \S+ )?at (\S+) -->",
                       networking_text(repo))
    assert marker and re.search(r"(Z|[+-]00:00)$", marker.group(1)), marker and marker.group(1)
    entry = {"date": today, "type": "email", "summary": "Intro note",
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


# ------------------------------------------------ match_sent / message_matches survivors

import subprocess  # noqa: E402

import sent_check as sc  # noqa: E402

_ADDR = ["jane@example.com"]
_AT = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
_NOW = datetime.now(timezone.utc)


def _msg(mid="m1", **kw):
    return gmail_message(mid, kw.pop("to", "jane@example.com"), **kw)


def test_match_sent_naive_stored_time_is_refused_as_unreadable():
    res = sc.match_sent(_ADDR, "2026-12-01T10:00:00", service=FakeGmail([_msg()]))
    assert res == {"result": "no_match", "why": "stored time unreadable"}


def test_match_sent_with_no_addresses_is_refused_not_a_false_proof():
    """Without the guard a caller giving no addresses and a message id gets a proof for ANY
    Sent message (an empty set is a subset of everything); without an id it gets
    gmail_unreadable from an IndexError."""
    svc = FakeGmail([_msg("any", to="stranger@example.com")])
    for kw in ({}, {"message_id": "any"}):
        res = sc.match_sent([], _AT, service=svc, **kw)
        assert res == {"result": "no_match", "why": "no stored address"}, kw
    assert svc.calls == []


def test_match_sent_valid_time_and_address_is_found():
    res = sc.match_sent(_ADDR, _AT, service=FakeGmail([_msg("m1")]))
    assert res["result"] == "found" and res["id"] == "m1"
    assert res["addresses"] == ["jane@example.com"]


def test_match_sent_with_a_message_id_reads_only_that_message():
    svc = FakeGmail([_msg("a"), _msg("b")])
    res = sc.match_sent(_ADDR, _AT, message_id="b", service=svc)
    assert res["result"] == "found" and res["id"] == "b"
    assert [c[0] for c in svc.calls] == ["get"] and svc.calls[0][1]["id"] == "b"


def test_match_sent_with_a_message_id_to_someone_else_is_no_match_not_another_message():
    svc = FakeGmail([_msg("other", to="stranger@example.com"), _msg("mine")])
    res = sc.match_sent(_ADDR, _AT, message_id="other", service=svc)
    assert res == {"result": "no_match"}


def test_match_sent_without_a_message_id_searches_sent_and_can_be_ambiguous():
    svc = FakeGmail([_msg("a"), _msg("b")])
    res = sc.match_sent(_ADDR, _AT, service=svc)
    assert res["result"] == "ambiguous" and sorted(res["ids"]) == ["a", "b"]
    assert svc.calls[0][0] == "list"


def test_match_sent_names_the_id_of_a_message_that_carries_none():
    bare = _msg("x")
    del bare["id"]
    svc = FakeGmail([_msg("m5")])
    svc.store["m5"] = bare
    res = sc.match_sent(_ADDR, _AT, message_id="m5", service=svc)
    assert res["result"] == "found" and res["id"] == "m5"
    claimed = sc.match_sent(_ADDR, _AT, message_id="m5", claimed={"m5"}, service=svc)
    assert claimed == {"result": "no_match"}


def test_message_matches_baseline_is_true():
    assert sc.message_matches(_msg(), _ADDR, _NOW, None, "unchanged", frozenset()) is True


@pytest.mark.parametrize("label,msg,claimed", [
    ("no SENT label", _msg(labels=("INBOX",)), frozenset()),
    ("also a DRAFT", _msg(labels=("SENT", "DRAFT")), frozenset()),
    ("id already claimed", _msg("c1"), frozenset({"c1"})),
])
def test_message_matches_is_false_when_only_the_label_or_claim_condition_fails(
        label, msg, claimed):
    assert sc.message_matches(msg, _ADDR, _NOW, None, "unchanged", claimed) is False, label


def test_message_matches_is_false_when_a_stored_address_is_missing():
    assert sc.message_matches(_msg(), _ADDR + ["second@example.com"], _NOW, None,
                              "unchanged", frozenset()) is False
    assert sc.message_matches(_msg(to="jane@example.com, second@example.com"),
                              _ADDR + ["second@example.com"], _NOW, None,
                              "unchanged", frozenset()) is True


@pytest.mark.parametrize("date", ["not-a-number", None])
def test_message_matches_is_false_for_an_unreadable_date(date):
    msg = _msg()
    msg["internalDate"] = date
    assert sc.message_matches(msg, _ADDR, _NOW, None, "unchanged", frozenset()) is False


def test_message_matches_is_false_for_a_message_sent_before_the_instant():
    old = _msg(at=_NOW.timestamp() - 3600)
    assert sc.message_matches(old, _ADDR, _NOW, None, "unchanged", frozenset()) is False


def test_message_matches_checks_the_subject_only_for_unchanged_with_a_stored_hash():
    msg = _msg(subject="Re: Intro")
    good, bad = sc.subject_hash("intro"), sc.subject_hash("something else")
    assert sc.message_matches(msg, _ADDR, _NOW, bad, "unchanged", frozenset()) is False
    assert sc.message_matches(msg, _ADDR, _NOW, good, "unchanged", frozenset()) is True
    assert sc.message_matches(msg, _ADDR, _NOW, bad, "edited", frozenset()) is True
    assert sc.message_matches(msg, _ADDR, _NOW, None, "unchanged", frozenset()) is True


def test_message_subject_is_an_empty_string_when_there_is_no_subject_header():
    assert sc.message_subject({"payload": {"headers": [{"name": "To", "value": "a@b.c"}]}}) == ""
    assert sc.message_subject({}) == ""
    assert sc.message_subject(_msg(subject="Hello")) == "Hello"


def test_default_service_passes_connect_through_without_persisting(monkeypatch):
    sentinel, seen = object(), []

    def fake_connect(tools_dir, persist=True):
        seen.append((tools_dir, persist))
        return sentinel

    monkeypatch.setattr(sent_artifact_check, "connect", fake_connect)
    assert sc.default_service() is sentinel
    assert seen == [(sc.TOOLS_DIR, False)]


def test_default_service_turns_any_connect_failure_into_gmail_unreadable():
    with pytest.raises(sc.GmailUnreadable, match="RuntimeError"):
        sc.default_service()      # the autouse guard makes connect raise RuntimeError


def test_sent_check_imports_when_loaded_from_its_file_with_tools_off_the_path(tmp_path):
    code = ("import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('sc_probe', r'{TOOLS_DIR / 'sent_check.py'}')\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "print('ok', m.subject_hash('x') == m.subject_hash('Re: x'))\n")
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=str(tmp_path),
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "ok True"
